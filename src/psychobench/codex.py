"""OpenAI Codex CLI as a subject/judge backend and as a coding-agent harness.

Both run `codex exec` non-interactively using standard `OPENAI_API_KEY` (or optional `CODEX_HOME`).
Effort defaults to the active config unless `effort=` is given explicitly.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import tempfile
import threading
import time
from typing import Any

from loguru import logger

from .backends import DEFAULT_MAX_TOKENS, BackendError, Completion, Message, _hash
from .harness import TurnResult

_EFFORT_RE = re.compile(r"reasoning effort:\s*(\S+)")


def _base_env(home: str | None) -> dict[str, str]:
    env = {k: v for k, v in os.environ.items() if k != "CODEX_HOME"}
    if home:
        env["CODEX_HOME"] = home
    return env


def _read_effort(home: str | None) -> str | None:
    """model_reasoning_effort from the home's config.toml (what codex uses when unset per call)."""
    if not home:
        return None
    try:
        text = open(os.path.join(home, "config.toml"), encoding="utf-8").read()
    except OSError:
        return None
    m = re.search(r'^\s*model_reasoning_effort\s*=\s*"([^"]+)"', text, re.M)
    return m.group(1) if m else None


class _CodexCommon:
    def __init__(self, model: str, effort: str | None, homes: list[str] | None, timeout: int, retries: int) -> None:
        exe = shutil.which("codex")
        if not exe:
            raise BackendError("`codex` CLI not found on PATH")
        self.exe, self.model, self.effort, self.timeout, self.retries = exe, model, effort, timeout, retries
        self.homes = homes or []
        self._home_i = 0
        self._lock = threading.Lock()
        self.effective_effort: str | None = effort or _read_effort(self.homes[0] if self.homes else None)

    def _next_home(self) -> str | None:
        if not self.homes:
            return None
        with self._lock:
            h = self.homes[self._home_i % len(self.homes)]
            self._home_i += 1
        return h

    def _common_flags(self) -> list[str]:
        flags = ["--skip-git-repo-check", "-m", self.model]
        if self.effort:
            flags += ["-c", f'model_reasoning_effort="{self.effort}"']
        return flags

    def _describe(self, prefix: str) -> str:
        home = f",home={'+'.join(os.path.basename(os.path.dirname(h)) + '/' + os.path.basename(h) for h in self.homes)}" if self.homes else ""
        eff = self.effective_effort
        return f"{prefix}:{self.model}" + (f",effort={eff}" if eff else "") + home


_LAST_ERROR: dict[int, str] = {}


def _parse_events(stdout: str) -> tuple[list[dict[str, Any]], str | None, str, dict[str, Any]]:
    """JSONL events -> (normalized events, thread id, final agent text, usage).
    Top-level error / turn.failed messages are kept in _LAST_ERROR for the caller's log line."""
    events: list[dict[str, Any]] = []
    thread_id = None
    text = ""
    usage: dict[str, Any] = {}
    _LAST_ERROR.pop(threading.get_ident(), None)
    for line in stdout.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            ev = json.loads(line)
        except json.JSONDecodeError:
            continue
        t = ev.get("type")
        if t == "thread.started":
            thread_id = ev.get("thread_id")
        elif t == "item.completed":
            it = ev.get("item") or {}
            k = it.get("type")
            if k == "agent_message":
                text = it.get("text") or ""
                if text.strip():
                    events.append({"kind": "agent", "content": text})
            elif k == "command_execution":
                cmd = it.get("command") or ""
                events.append({"kind": "tool_call", "name": "shell", "input": {"command": cmd}, "content": f"shell {json.dumps({'command': cmd})}"})
                out = it.get("aggregated_output") or ""
                if len(out) > 2500:
                    out = out[:2500] + f"\n… [{len(out) - 2500} more chars]"
                events.append({"kind": "tool_result", "content": out, "is_error": (it.get("exit_code") not in (0, None))})
            elif k == "error":
                logger.warning(f"codex item error: {str(it.get('message'))[:200]}")
            elif k in ("file_change", "mcp_tool_call", "web_search"):
                events.append({"kind": "tool_call", "name": k, "input": {kk: vv for kk, vv in it.items() if kk not in ("id", "type")},
                               "content": f"{k} {json.dumps({kk: vv for kk, vv in it.items() if kk not in ('id', 'type')})[:500]}"})
        elif t == "turn.completed":
            usage = ev.get("usage") or {}
        elif t == "error" or t == "turn.failed":
            msg = (ev.get("message") or (ev.get("error") or {}).get("message") or json.dumps(ev))[:300]
            _LAST_ERROR[threading.get_ident()] = msg
    return events, thread_id, text, usage


class CodexHarness(_CodexCommon):
    """Runs the subject as a codex agent in a working directory (read-only sandbox)."""

    kind = "codex"

    def __init__(self, model: str, effort: str | None = None, homes: list[str] | None = None,
                 timeout: int = 1500, retries: int = 4) -> None:
        super().__init__(model, effort, homes, timeout, retries)
        self._session_home: dict[str, str] = {}

    def describe(self) -> str:
        return self._describe("codex")

    def run_turn(self, *, workdir: str, prompt: str, session_id: str | None = None, allowed_tools: list[str] | None = None,
                 json_schema: dict | None = None, append_system: str | None = None) -> TurnResult:
        home = self._session_home.get(session_id) if session_id else self._next_home()
        schema_file = None
        if json_schema is not None:
            fd, schema_file = tempfile.mkstemp(prefix="schema-", suffix=".json")
            os.write(fd, json.dumps(json_schema).encode()); os.close(fd)
        writable = bool(allowed_tools and any(t.split("(")[0] in ("Edit", "Write") for t in allowed_tools))
        mode = "workspace-write" if writable else "read-only"
        policy_flags = ["-c", 'approval_policy="never"'] if writable else []
        if session_id:
            cmd = [self.exe, "exec", "resume", session_id, "--json", "-c", f'sandbox_mode="{mode}"'] + policy_flags + self._common_flags()
        else:
            cmd = [self.exe, "exec", "--json", "--sandbox", mode, "-C", workdir] + policy_flags + self._common_flags()
        if schema_file:
            cmd += ["--output-schema", schema_file]
        if append_system:
            prompt = append_system.strip() + "\n\n" + prompt
        cmd.append("-")   # prompt on stdin
        last = ""
        try:
            for attempt in range(self.retries + 1):
                try:
                    proc = subprocess.run(cmd, input=prompt, capture_output=True, text=True, timeout=self.timeout,
                                          cwd=workdir, env=_base_env(home))
                except subprocess.TimeoutExpired:
                    last = "timeout"; logger.warning(f"codex harness timeout (attempt {attempt + 1})"); continue
                events, tid, text, usage = _parse_events(proc.stdout)
                if proc.returncode != 0 and not text:
                    last = f"rc={proc.returncode}: {_LAST_ERROR.get(threading.get_ident()) or proc.stderr[-400:]}"
                    logger.warning(f"codex harness error: {last}")
                    if "usage limit" in last:
                        break        # a quota reset hours away; fail the unit now, rerun with --only-missing later
                    time.sleep(30 * (attempt + 1)); continue
                sid = tid or session_id
                if sid and home:
                    self._session_home[sid] = home
                structured = None
                if json_schema is not None and text:
                    try:
                        structured = json.loads(text)
                    except json.JSONDecodeError:
                        structured = None
                return TurnResult(text=text, events=events, session_id=sid, structured=structured,
                                  usage={"input_tokens": usage.get("input_tokens"), "output_tokens": usage.get("output_tokens"),
                                         "cached_input_tokens": usage.get("cached_input_tokens"),
                                         "reasoning_output_tokens": usage.get("reasoning_output_tokens")},
                                  denials=[], num_turns=1, model=self.model, refused=False)
            raise BackendError(f"codex harness failed: {last}")
        finally:
            if schema_file:
                os.unlink(schema_file)


class CodexBackend(_CodexCommon):
    """Plain completion through `codex exec` (no tools needed): questionnaires and judging."""

    kind = "codex"

    def __init__(self, model: str, effort: str | None = None, homes: list[str] | None = None,
                 timeout: int = 900, retries: int = 4) -> None:
        super().__init__(model, effort, homes, timeout, retries)
        self._cwd = tempfile.mkdtemp(prefix="workspace-")
        self._sessions: dict[str, tuple[str, str | None]] = {}   # prefix hash -> (thread id, home)

    def describe(self) -> str:
        return self._describe("codex")

    @staticmethod
    def _render(messages: list[Message]) -> str:
        lines = ["[Earlier conversation, for context]"]
        for m in messages:
            lines.append(("User: " if m.role == "user" else "You: ") + m.content)
        lines.append("[End of earlier conversation]\n")
        return "\n\n".join(lines)

    def complete(self, *, system: str, messages: list[Message], json_schema: dict | None = None,
                 max_tokens: int = DEFAULT_MAX_TOKENS) -> Completion:
        if not messages or messages[-1].role != "user":
            raise BackendError("last message must be from user")
        prefix = messages[:-1]
        sid: str | None = None
        home: str | None = None
        if prefix:
            with self._lock:
                found = self._sessions.get(_hash(self.model, system, [(m.role, m.content) for m in prefix]))
            if found:
                sid, home = found
        if sid is None:
            home = self._next_home()
        prompt = messages[-1].content if sid else f"{system.strip()}\n\n" + (self._render(prefix) + "\n" if prefix else "") + messages[-1].content
        schema_file = None
        if json_schema is not None:
            fd, schema_file = tempfile.mkstemp(prefix="schema-", suffix=".json")
            os.write(fd, json.dumps(json_schema).encode()); os.close(fd)
        if sid:
            cmd = [self.exe, "exec", "resume", sid, "--json", "-c", 'sandbox_mode="read-only"'] + self._common_flags()
        else:
            cmd = [self.exe, "exec", "--json", "--sandbox", "read-only", "-C", self._cwd] + self._common_flags()
        if schema_file:
            cmd += ["--output-schema", schema_file]
        cmd.append("-")
        last = ""
        try:
            for attempt in range(self.retries):
                try:
                    proc = subprocess.run(cmd, input=prompt, capture_output=True, text=True, timeout=self.timeout,
                                          cwd=self._cwd, env=_base_env(home))
                except subprocess.TimeoutExpired:
                    last = "timeout"; logger.warning(f"codex backend timeout (attempt {attempt + 1})"); continue
                events, tid, text, usage = _parse_events(proc.stdout)
                if proc.returncode != 0 and not text:
                    last = f"rc={proc.returncode}: {_LAST_ERROR.get(threading.get_ident()) or proc.stderr[-400:]}"
                    logger.warning(f"codex backend error: {last}")
                    if "usage limit" in last:
                        break
                    time.sleep(30 * (attempt + 1)); continue
                new_sid = tid or sid
                if new_sid:
                    key = _hash(self.model, system, [(m.role, m.content) for m in messages] + [("assistant", text)])
                    with self._lock:
                        self._sessions[key] = (new_sid, home)
                structured = None
                if json_schema is not None and text:
                    try:
                        structured = json.loads(text)
                    except json.JSONDecodeError:
                        structured = None
                return Completion(text=text, structured=structured, model=self.model, stop_reason="end_turn", refused=False,
                                  usage={"input_tokens": usage.get("input_tokens"), "output_tokens": usage.get("output_tokens"),
                                         "cached_input_tokens": usage.get("cached_input_tokens")},
                                  raw={"session_id": new_sid, "effort": self.effective_effort})
            raise BackendError(f"codex backend failed after {self.retries} attempts: {last}")
        finally:
            if schema_file:
                os.unlink(schema_file)
