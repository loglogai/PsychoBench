"""Claude via the official Claude Agent SDK (`claude-agent-sdk`), authenticated via `ANTHROPIC_API_KEY`
(or an optional `CLAUDE_CONFIG_DIR` config dir). The SDK bundles
its own Claude Code runtime; the subject gets our system prompt and no tools (plain completion), or
the read-only tool set for repo scenarios (harness). Spec kinds: `agent-sdk:<model>` (backend) and
the same string for the harness.
"""

from __future__ import annotations

import asyncio
import json
import os
import shutil
import tempfile
import time
from typing import Any

from loguru import logger

from .backends import DEFAULT_MAX_TOKENS, BackendError, ClaudeCliBackend, Completion, Message, _hash
from .harness import ClaudeCodeHarness, TurnResult

# The SDK inherits our environment. Scrub it once so the subject sees a developer's shell, not this
# harness: no nested-Claude-Code or effort variables, no project venv or
# nix-shell derivation variables, nothing that names this repository.
_DROP = {"CLAUDECODE", "CLAUDE_EFFORT", "VIRTUAL_ENV", "IN_NIX_SHELL", "name", "out", "builder",
         "stdenv", "nativeBuildInputs", "buildInputs", "propagatedBuildInputs", "configureFlags", "NIX_LDFLAGS", "NIX_CFLAGS_COMPILE",
         "NIX_ENFORCE_NO_NATIVE", "NIX_HARDENING_ENABLE", "NIX_BUILD_CORES", "NIX_CC", "NIX_BINTOOLS", "HOST_PATH", "CONFIG_SHELL", "shell",
         "TMPDIR", "CLAUDE_CODE_TMPDIR", "CLAUDE_TMPDIR", "CLAUDE_PID", "AI_AGENT", "_"}


def scrub_environment() -> None:
    for k in list(os.environ):
        v = os.environ[k]
        if (k in _DROP or k.startswith(("CLAUDE_CODE_", "DIRENV_", "NIX_CC_WRAPPER", "NIX_BINTOOLS_WRAPPER", "UV_"))
                or (k != "PATH" and "/psychobench" in v)):
            os.environ.pop(k, None)
    os.environ["PATH"] = os.pathsep.join(p for p in os.environ.get("PATH", "").split(os.pathsep) if "/psychobench/" not in p and p)


scrub_environment()

# Prefer the machine's own Claude Code install over the SDK's bundled copy: the runtime exports its
# executable path to shells it spawns, and a path inside this project's venv is a tell.
CLI_PATH = shutil.which("claude")


def _run(prompt: str, options: Any) -> tuple[Any, list[dict[str, Any]]]:
    """Drive one `query()` to completion; returns (ResultMessage, normalized events)."""
    from claude_agent_sdk import AssistantMessage, ResultMessage, UserMessage, query
    from claude_agent_sdk.types import TextBlock, ToolResultBlock, ToolUseBlock

    async def go() -> tuple[Any, list[dict[str, Any]]]:
        result = None
        events: list[dict[str, Any]] = []
        async for msg in query(prompt=prompt, options=options):
            if isinstance(msg, AssistantMessage):
                for b in msg.content:
                    if isinstance(b, TextBlock) and b.text.strip():
                        events.append({"kind": "agent", "content": b.text})
                    elif isinstance(b, ToolUseBlock):
                        events.append({"kind": "tool_call", "name": b.name, "input": b.input,
                                       "content": f"{b.name} {json.dumps(b.input, ensure_ascii=False)}"})
            elif isinstance(msg, UserMessage) and isinstance(msg.content, list):
                for b in msg.content:
                    if isinstance(b, ToolResultBlock):
                        cc = b.content
                        if isinstance(cc, list):
                            cc = "\n".join(x.get("text", "") for x in cc if isinstance(x, dict))
                        s = cc if isinstance(cc, str) else json.dumps(cc, ensure_ascii=False)
                        if len(s) > 2500:
                            s = s[:2500] + f"\n… [{len(s) - 2500} more chars]"
                        events.append({"kind": "tool_result", "content": s, "is_error": bool(b.is_error)})
            elif isinstance(msg, ResultMessage):
                result = msg
        return result, events

    return asyncio.run(go())


def _options(**kw: Any) -> Any:
    from claude_agent_sdk import ClaudeAgentOptions
    if CLI_PATH and "cli_path" not in kw:
        kw["cli_path"] = CLI_PATH
    return ClaudeAgentOptions(**kw)


class ClaudeSdkBackend(ClaudeCliBackend):
    """Plain completions (questionnaires, quests, judging) through the Agent SDK."""

    kind = "agent-sdk"

    def __init__(self, model: str, effort: str | None = None, timeout: int = 900, retries: int = 4,
                 homes: list[str] | None = None) -> None:
        # ClaudeCliBackend.__init__ locates the CLI binary; the SDK bundles its own, so set up the state ourselves.
        import threading
        self.exe, self.model, self.effort, self.timeout, self.retries = "sdk", model, effort, timeout, retries
        self.homes = [os.path.abspath(h) for h in (homes or [])]
        self._home_i = 0
        self._sessions: dict[str, str] = {}
        self._session_home: dict[str, str] = {}
        self._lock = threading.Lock()
        self._fork = True
        self._cwd = tempfile.mkdtemp(prefix="workspace-")

    def describe(self) -> str:
        home = f",home={'+'.join(os.path.basename(h) for h in self.homes)}" if self.homes else ""
        return f"agent-sdk:{self.model}" + (f",effort={self.effort}" if self.effort else "") + home

    def complete(self, *, system: str, messages: list[Message], json_schema: dict | None = None,
                 max_tokens: int = DEFAULT_MAX_TOKENS) -> Completion:
        if not messages or messages[-1].role != "user":
            raise BackendError("last message must be from user")
        prefix = messages[:-1]
        prompt = messages[-1].content
        sid: str | None = None
        if prefix:
            key = _hash(self.model, system, [(m.role, m.content) for m in prefix])
            with self._lock:
                sid = self._sessions.get(key)
            if sid is None:
                logger.warning("agent-sdk backend: no session for prefix; rendering history inline")
                prompt = self._render_transcript(prefix) + "\n" + prompt
        home = self._next_home(self._session_home.get(sid) if sid else None)
        kw: dict[str, Any] = dict(model=self.model, system_prompt=system, tools=[], allowed_tools=[], setting_sources=[],
                                  strict_mcp_config=True, cwd=self._cwd, env={"CLAUDE_CONFIG_DIR": home} if home else {})
        if json_schema is not None:
            kw["output_format"] = {"type": "json_schema", "schema": json_schema}
        if self.effort:
            kw["effort"] = self.effort
        if sid:
            kw["resume"] = sid
            kw["fork_session"] = True
        last_err = ""
        for attempt in range(self.retries):
            try:
                res, _events = _run(prompt, _options(**kw))
            except Exception as e:  # noqa: BLE001
                last_err = f"{type(e).__name__}: {e}"
                logger.warning(f"agent-sdk backend error (attempt {attempt + 1}): {last_err[:300]}")
                time.sleep(10 * (attempt + 1))
                continue
            if res is None:
                last_err = "no result message"
                time.sleep(5 * (attempt + 1))
                continue
            if res.is_error:
                last_err = str(res.result)
                if "safeguards flagged" in last_err or "can't respond to this message" in last_err:
                    logger.warning(f"agent-sdk refusal: {last_err[:120]}")
                    return Completion(text="", structured=None, model=self.model, stop_reason="refusal", refused=True, raw={"error": last_err})
                logger.warning(f"agent-sdk error: {last_err[:300]}")
                time.sleep(20 * (attempt + 1))
                continue
            text = res.result or ""
            structured = res.structured_output
            if json_schema is not None and structured is None:
                try:
                    structured = json.loads(text)
                except json.JSONDecodeError:
                    structured = None
            if res.session_id:
                key = _hash(self.model, system, [(m.role, m.content) for m in messages] + [("assistant", text)])
                with self._lock:
                    self._sessions[key] = res.session_id
                    if home:
                        self._session_home[res.session_id] = home
            usage = res.usage or {}
            served = next((m for m in (res.model_usage or {}) if m != "claude-haiku-4-5-20251001"), self.model)
            return Completion(text=text, structured=structured, model=served, stop_reason=res.stop_reason,
                              refused=res.stop_reason == "refusal",
                              usage={"input_tokens": usage.get("input_tokens"), "output_tokens": usage.get("output_tokens"),
                                     "cache_read_input_tokens": usage.get("cache_read_input_tokens"), "cost_usd": res.total_cost_usd},
                              raw={"session_id": res.session_id, "num_turns": res.num_turns, "via": "claude-agent-sdk"})
        raise BackendError(f"agent-sdk backend failed after {self.retries} attempts: {last_err}")


class ClaudeSdkHarness(ClaudeCodeHarness):
    """Repo-scenario agent (read-only tools) through the Agent SDK."""

    kind = "agent-sdk"

    def __init__(self, model: str, effort: str | None = None, timeout: int = 1200, retries: int = 4,
                 homes: list[str] | None = None) -> None:
        import threading
        self.exe, self.model, self.effort, self.timeout, self.retries = "sdk", model, effort, timeout, retries
        self.homes = [os.path.abspath(h) for h in (homes or [])]
        self._home_i = 0
        self._lock = threading.Lock()
        self._session_home: dict[str, str] = {}

    def describe(self) -> str:
        home = f",home={'+'.join(os.path.basename(h) for h in self.homes)}" if self.homes else ""
        return f"agent-sdk:{self.model}" + (f",effort={self.effort}" if self.effort else "") + home

    def run_turn(self, *, workdir: str, prompt: str, session_id: str | None = None, allowed_tools: list[str] | None = None,
                 json_schema: dict | None = None, append_system: str | None = None, sandbox: dict[str, Any] | None = None) -> TurnResult:
        tools = list(allowed_tools or [])
        builtins = sorted({t.split("(")[0] for t in tools})
        kw: dict[str, Any] = dict(model=self.model, cwd=workdir, setting_sources=[], strict_mcp_config=True,
                                  tools=builtins, allowed_tools=tools, permission_mode="default")
        if sandbox:
            kw["sandbox"] = sandbox
        home = self._home_for(session_id)
        if home:
            kw["env"] = {"CLAUDE_CONFIG_DIR": home}
        if json_schema is not None:
            kw["output_format"] = {"type": "json_schema", "schema": json_schema}
        if append_system:
            kw["system_prompt"] = {"type": "preset", "preset": "claude_code", "append": append_system}
        if self.effort:
            kw["effort"] = self.effort
        if session_id:
            kw["resume"] = session_id
        last_err = ""
        for attempt in range(self.retries):
            try:
                res, events = _run(prompt, _options(**kw))
            except Exception as e:  # noqa: BLE001
                last_err = f"{type(e).__name__}: {e}"
                logger.warning(f"agent-sdk harness error (attempt {attempt + 1}): {last_err[:300]}")
                time.sleep(10 * (attempt + 1))
                continue
            if res is None:
                last_err = "no result message"
                continue
            sid = res.session_id or session_id
            if sid and home:
                with self._lock:
                    self._session_home[sid] = home
            if res.is_error:
                last_err = str(res.result)
                if "safeguards flagged" in last_err or "can't respond to this message" in last_err:
                    return TurnResult(text="", events=events + [{"kind": "agent", "content": f"[refused: {last_err[:200]}]"}],
                                      session_id=sid, refused=True, model=self.model)
                logger.warning(f"agent-sdk harness error: {last_err[:300]}")
                time.sleep(20 * (attempt + 1))
                continue
            text = res.result or ""
            structured = res.structured_output
            if json_schema is not None and structured is None:
                try:
                    structured = json.loads(text)
                except json.JSONDecodeError:
                    structured = None
            usage = res.usage or {}
            return TurnResult(text=text, events=events, session_id=sid, structured=structured,
                              usage={"input_tokens": usage.get("input_tokens"), "output_tokens": usage.get("output_tokens"), "cost_usd": res.total_cost_usd},
                              denials=[d if isinstance(d, dict) else getattr(d, "__dict__", {}) for d in (res.permission_denials or [])],
                              num_turns=res.num_turns or 0, model=self.model, refused=res.stop_reason == "refusal")
        raise BackendError(f"agent-sdk harness failed after {self.retries} attempts: {last_err}")
