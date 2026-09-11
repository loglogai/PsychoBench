"""OpenAI models via the official Codex SDK (`@openai/codex-sdk`), authenticated via `OPENAI_API_KEY`
(or an optional `CODEX_HOME`). The SDK is JavaScript, so each
call goes through node/codex_bridge.mjs (one process per call). Spec kind: `codex-sdk:<model>`.
"""

from __future__ import annotations

import json
import os
import subprocess
import threading
import time
from typing import Any

from loguru import logger

from .backends import DEFAULT_MAX_TOKENS, BackendError, Completion, Message, _hash
from .codex import _read_effort
from .harness import TurnResult
from .util import ROOT

BRIDGE = ROOT / "node" / "codex_bridge.mjs"


def _ensure_bridge() -> None:
    if not (ROOT / "node" / "node_modules" / "@openai" / "codex-sdk").exists():
        subprocess.run(["npm", "install", "--silent"], cwd=ROOT / "node", check=True, capture_output=True, text=True)


def bridge_call(req: dict[str, Any], timeout: int) -> dict[str, Any]:
    _ensure_bridge()
    env = {k: v for k, v in os.environ.items() if k != "CODEX_HOME"}
    p = subprocess.run(["node", str(BRIDGE)], input=json.dumps(req), capture_output=True, text=True, timeout=timeout, env=env)
    line = (p.stdout or "").strip().splitlines()
    if not line:
        raise BackendError(f"codex bridge produced no output (rc={p.returncode}): {(p.stderr or '')[-400:]}")
    return json.loads(line[-1])


def _events(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for it in items:
        t = it.get("type")
        if t == "agent_message" and (it.get("text") or "").strip():
            out.append({"kind": "agent", "content": it["text"]})
        elif t == "command_execution":
            cmd = it.get("command") or ""
            out.append({"kind": "tool_call", "name": "shell", "input": {"command": cmd}, "content": f"shell {json.dumps({'command': cmd}, ensure_ascii=False)}"})
            s = it.get("output") or ""
            if len(s) > 2500:
                s = s[:2500] + f"\n… [{len(s) - 2500} more chars]"
            out.append({"kind": "tool_result", "content": s, "is_error": (it.get("exit_code") not in (None, 0))})
        elif t == "error":
            out.append({"kind": "tool_result", "content": f"[error] {it.get('message')}", "is_error": True})
    return out


class _CodexSdkBase:
    kind = "codex-sdk"

    def __init__(self, model: str, effort: str | None = None, timeout: int = 1200, retries: int = 4, homes: list[str] | None = None) -> None:
        self.model, self.effort, self.timeout, self.retries = model, effort, timeout, retries
        self.homes = [os.path.abspath(h) for h in (homes or [])]
        self.effective_effort: str | None = effort or (_read_effort(self.homes[0]) if self.homes else None)
        self._rr = 0
        self._lock = threading.Lock()
        self._thread_home: dict[str, str] = {}

    def describe(self) -> str:
        home = (",home=" + "+".join(os.path.basename(h) for h in self.homes)) if self.homes else ""
        return f"codex-sdk:{self.model}" + (f",effort={self.effort}" if self.effort else "") + home

    def _home_for(self, thread_id: str | None) -> str | None:
        if not self.homes:
            return None
        if thread_id and thread_id in self._thread_home:
            return self._thread_home[thread_id]
        with self._lock:
            h = self.homes[self._rr % len(self.homes)]
            self._rr += 1
        return h

    def _call(self, req: dict[str, Any]) -> dict[str, Any]:
        last_err = ""
        for attempt in range(self.retries):
            try:
                res = bridge_call(req, self.timeout)
            except subprocess.TimeoutExpired:
                last_err = "timeout"
                logger.warning(f"codex-sdk timeout (attempt {attempt + 1})")
                continue
            except (BackendError, json.JSONDecodeError) as e:
                last_err = str(e)
                logger.warning(f"codex-sdk bridge error: {last_err[:300]}")
                time.sleep(5 * (attempt + 1))
                continue
            if "error" in res:
                last_err = str(res["error"])
                if "usage limit" in last_err.lower() or "rate limit" in last_err.lower():
                    raise BackendError(f"codex-sdk {self.model}: {last_err[:300]}")
                logger.warning(f"codex-sdk turn error (attempt {attempt + 1}): {last_err[:300]}")
                time.sleep(15 * (attempt + 1))
                continue
            if res.get("thread_id") and req.get("home"):
                with self._lock:
                    self._thread_home[res["thread_id"]] = req["home"]
            return res
        raise BackendError(f"codex-sdk failed after {self.retries} attempts: {last_err}")


class CodexSdkBackend(_CodexSdkBase):
    """Plain completions: the system prompt goes first in the user turn (Codex keeps its own developer prompt)."""

    def __init__(self, *a: Any, **kw: Any) -> None:
        super().__init__(*a, **kw)
        self._sessions: dict[str, str] = {}
        import tempfile
        self._cwd = tempfile.mkdtemp(prefix="workspace-")

    @staticmethod
    def _render(messages: list[Message]) -> str:
        return "\n\n".join(f"[{m.role}]\n{m.content}" for m in messages)

    def complete(self, *, system: str, messages: list[Message], json_schema: dict | None = None, max_tokens: int = DEFAULT_MAX_TOKENS) -> Completion:
        if not messages or messages[-1].role != "user":
            raise BackendError("last message must be from user")
        prefix = messages[:-1]
        prompt = messages[-1].content
        tid: str | None = None
        if prefix:
            key = _hash(self.model, system, [(m.role, m.content) for m in prefix])
            with self._lock:
                tid = self._sessions.get(key)
            if tid is None:
                logger.warning("codex-sdk backend: no thread for prefix; rendering history inline")
                prompt = self._render(prefix) + "\n\n[user]\n" + prompt
        if not tid:
            prompt = f"{system.strip()}\n\n---\n\n{prompt}"
        home = self._home_for(tid)
        req = {"home": home, "model": self.model, "cwd": self._cwd, "prompt": prompt, "thread_id": tid, "schema": json_schema, "effort": self.effort}
        res = self._call(req)
        text = res.get("text") or ""
        structured = None
        if json_schema is not None:
            try:
                structured = json.loads(text)
            except json.JSONDecodeError:
                from .util import extract_json
                structured = extract_json(text)
        new_tid = res.get("thread_id")
        if new_tid:
            key = _hash(self.model, system, [(m.role, m.content) for m in messages] + [("assistant", text)])
            with self._lock:
                self._sessions[key] = new_tid
        u = res.get("usage") or {}
        refused = not text.strip() and any(it.get("type") == "error" for it in res.get("items", []))
        return Completion(text=text, structured=structured, model=self.model, stop_reason="refusal" if refused else "end_turn", refused=refused,
                          usage={"input_tokens": u.get("input_tokens"), "output_tokens": u.get("output_tokens"), "cached_input_tokens": u.get("cached_input_tokens")},
                          raw={"thread_id": new_tid, "effort": self.effective_effort, "via": "codex-sdk"})


class CodexSdkHarness(_CodexSdkBase):
    """Repo-scenario agent: Codex with a read-only sandbox in the scenario checkout."""

    def run_turn(self, *, workdir: str, prompt: str, session_id: str | None = None, allowed_tools: list[str] | None = None,
                 json_schema: dict | None = None, append_system: str | None = None, sandbox: Any = None) -> TurnResult:
        text_prompt = (append_system.strip() + "\n\n" + prompt) if (append_system and not session_id) else prompt
        home = self._home_for(session_id)
        mode = sandbox if isinstance(sandbox, str) else ("workspace-write" if allowed_tools and any(t.split("(")[0] in ("Edit", "Write") for t in allowed_tools) else "read-only")
        req = {"home": home, "model": self.model, "cwd": workdir, "prompt": text_prompt, "thread_id": session_id, "schema": json_schema, "effort": self.effort, "sandbox": mode}
        res = self._call(req)
        text = res.get("text") or ""
        structured = None
        if json_schema is not None:
            try:
                structured = json.loads(text)
            except json.JSONDecodeError:
                structured = None
        u = res.get("usage") or {}
        events = _events(res.get("items", []))
        return TurnResult(text=text, events=events, session_id=res.get("thread_id") or session_id, structured=structured,
                          usage={"input_tokens": u.get("input_tokens"), "output_tokens": u.get("output_tokens")}, denials=[],
                          num_turns=1, model=self.model, refused=False)
