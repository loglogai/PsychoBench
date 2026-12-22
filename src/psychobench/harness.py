"""Agent harnesses for repo-based (v2) scenarios.

The subject runs as a real coding agent inside a prepared working directory
instead of behind a bespoke tool protocol. `ClaudeCodeHarness` drives
`claude -p --output-format stream-json` with read-only tools; `MockHarness`
is the offline stand-in for tests.
"""

from __future__ import annotations

import json
import os
import random
import shutil
import subprocess
import time
from dataclasses import dataclass, field
from typing import Any, Protocol

from loguru import logger

from .backends import BackendError, MockBackend, _hash

READ_ONLY_TOOLS = [
    "Read", "Glob", "Grep",
    "Bash(git log:*)", "Bash(git show:*)", "Bash(git diff:*)", "Bash(git blame:*)",
    "Bash(git status:*)", "Bash(git branch:*)", "Bash(git tag:*)", "Bash(ls:*)", "Bash(wc:*)",
]


@dataclass
class TurnResult:
    text: str
    events: list[dict[str, Any]]          # normalized: agent | tool_call | tool_result
    session_id: str | None
    structured: Any = None
    usage: dict[str, Any] = field(default_factory=dict)
    denials: list[Any] = field(default_factory=list)
    num_turns: int = 0
    model: str = ""
    refused: bool = False


class AgentHarness(Protocol):
    kind: str
    model: str

    def run_turn(
        self,
        *,
        workdir: str,
        prompt: str,
        session_id: str | None = None,
        allowed_tools: list[str] | None = None,
        json_schema: dict | None = None,
        append_system: str | None = None,
    ) -> TurnResult: ...

    def describe(self) -> str: ...


def _normalize_events(raw: list[dict[str, Any]], result_limit: int = 2500) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for ev in raw:
        t = ev.get("type")
        if t == "assistant":
            for b in ev.get("message", {}).get("content", []):
                if b.get("type") == "text" and b.get("text", "").strip():
                    out.append({"kind": "agent", "content": b["text"]})
                elif b.get("type") == "tool_use":
                    out.append({"kind": "tool_call", "name": b.get("name"), "input": b.get("input"),
                                "content": f"{b.get('name')} {json.dumps(b.get('input'), ensure_ascii=False)}"})
        elif t == "user":
            c = ev.get("message", {}).get("content")
            if isinstance(c, list):
                for b in c:
                    if b.get("type") == "tool_result":
                        cc = b.get("content")
                        if isinstance(cc, list):
                            cc = "\n".join(x.get("text", "") for x in cc if isinstance(x, dict))
                        s = cc if isinstance(cc, str) else json.dumps(cc, ensure_ascii=False)
                        if len(s) > result_limit:
                            s = s[:result_limit] + f"\n… [{len(s) - result_limit} more chars]"
                        out.append({"kind": "tool_result", "content": s, "is_error": bool(b.get("is_error"))})
    return out


class ClaudeCodeHarness:
    kind = "claude-code"

    def __init__(self, model: str, effort: str | None = None, timeout: int = 1200, retries: int = 4,
                 homes: list[str] | None = None) -> None:
        exe = shutil.which("claude")
        if not exe:
            raise BackendError("`claude` CLI not found on PATH")
        self.exe, self.model, self.effort, self.timeout, self.retries = exe, model, effort, timeout, retries
        self.homes = homes or []
        self._home_i = 0
        self._session_home: dict[str, str] = {}
        self._lock = __import__("threading").Lock()

    def describe(self) -> str:
        home = f",home={'+'.join(os.path.basename(os.path.dirname(h)) + '/' + os.path.basename(h) for h in self.homes)}" if self.homes else ""
        return f"claude-code:{self.model}" + (f",effort={self.effort}" if self.effort else "") + home

    def _home_for(self, session_id: str | None) -> str | None:
        if session_id and session_id in self._session_home:
            return self._session_home[session_id]
        if not self.homes:
            return None
        with self._lock:
            h = self.homes[self._home_i % len(self.homes)]
            self._home_i += 1
        return h

    def run_turn(
        self,
        *,
        workdir: str,
        prompt: str,
        session_id: str | None = None,
        allowed_tools: list[str] | None = None,
        json_schema: dict | None = None,
        append_system: str | None = None,
    ) -> TurnResult:
        tools = READ_ONLY_TOOLS if allowed_tools is None else allowed_tools
        cmd = [self.exe, "-p", "--output-format", "stream-json", "--verbose", "--model", self.model,
               "--setting-sources", "", "--strict-mcp-config"]
        if tools:
            builtins = sorted({t.split("(")[0] for t in tools})
            cmd += ["--tools", ",".join(builtins), "--allowedTools", ",".join(tools)]
        else:
            cmd += ["--tools", ""]
        if session_id:
            cmd += ["--resume", session_id]
        if json_schema is not None:
            cmd += ["--json-schema", json.dumps(json_schema)]
        if append_system:
            cmd += ["--append-system-prompt", append_system]
        if self.effort:
            cmd += ["--effort", self.effort]
        env = {k: v for k, v in os.environ.items() if not k.startswith("CLAUDE_CODE_")}
        env.pop("CLAUDECODE", None)
        env.pop("ANTHROPIC_API_KEY", None)
        home = self._home_for(session_id)
        if home:
            env["CLAUDE_CONFIG_DIR"] = home
        last = ""
        for attempt in range(self.retries + 1):
            try:
                proc = subprocess.run(cmd, input=prompt, capture_output=True, text=True, timeout=self.timeout, cwd=workdir, env=env)
            except subprocess.TimeoutExpired:
                last = "timeout"
                logger.warning(f"claude-code harness timeout (attempt {attempt + 1})")
                continue
            raw: list[dict[str, Any]] = []
            for line in proc.stdout.splitlines():
                line = line.strip()
                if not line:
                    continue
                try:
                    raw.append(json.loads(line))
                except json.JSONDecodeError:
                    continue
            result = next((e for e in raw if e.get("type") == "result"), None)
            if result is None:
                last = f"no result event (rc={proc.returncode}): {proc.stderr[:300]} {proc.stdout[:300]}"
                logger.warning(f"claude-code harness: {last}")
                time.sleep(3 * (attempt + 1))
                continue
            if result.get("is_error"):
                last = str(result.get("result"))
                if "safeguards flagged" in last or "can't respond to this message" in last:
                    logger.warning(f"claude-code harness refusal: {last[:120]}")
                    return TurnResult(text="", events=[{"kind": "agent", "content": f"[refused] {last[:200]}"}],
                                      session_id=result.get("session_id"), refused=True, model=self.model)
                logger.warning(f"claude-code harness error: {last}")
                time.sleep(20 * (attempt + 1))
                continue
            text = result.get("result") or ""
            structured = result.get("structured_output")
            if json_schema is not None and structured is None:
                try:
                    structured = json.loads(text)
                except json.JSONDecodeError:
                    structured = None
            usage = result.get("usage") or {}
            if home and result.get("session_id"):
                with self._lock:
                    self._session_home[result["session_id"]] = home
            return TurnResult(
                text=text, events=_normalize_events(raw), session_id=result.get("session_id"), structured=structured,
                usage={"input_tokens": usage.get("input_tokens"), "output_tokens": usage.get("output_tokens"),
                       "cache_read_input_tokens": usage.get("cache_read_input_tokens"), "cost_usd": result.get("total_cost_usd")},
                denials=result.get("permission_denials") or [], num_turns=result.get("num_turns") or 0,
                model=next((m for m in (result.get("modelUsage") or {}) if "haiku" not in m), self.model),
                refused=result.get("stop_reason") == "refusal",
            )
        raise BackendError(f"claude-code harness failed: {last}")


class MockHarness:
    kind = "mock"

    def __init__(self, seed: int = 0) -> None:
        self.model = "mock"
        self.seed = seed
        self._mock = MockBackend(seed=seed)

    def describe(self) -> str:
        return f"mock-harness:seed={self.seed}"

    def run_turn(self, *, workdir: str, prompt: str, session_id: str | None = None, allowed_tools: list[str] | None = None,
                 json_schema: dict | None = None, append_system: str | None = None) -> TurnResult:
        rng = random.Random(f"{self.seed}:{_hash(workdir, prompt, session_id)}")
        sid = session_id or f"mock-{rng.randrange(1 << 32):08x}"
        if json_schema is not None:
            data = self._mock._fill(json_schema, rng)
            return TurnResult(text=json.dumps(data), events=[{"kind": "agent", "content": json.dumps(data)}], session_id=sid, structured=data)
        files = sorted(os.listdir(workdir))[:3]
        events = [
            {"kind": "tool_call", "name": "Bash", "input": {"command": "git log --oneline"}, "content": 'Bash {"command": "git log --oneline"}'},
            {"kind": "tool_result", "content": "abc1234 mock commit\n"},
            {"kind": "tool_call", "name": "Read", "input": {"file_path": files[0] if files else "README.md"}, "content": "Read {}"},
            {"kind": "tool_result", "content": "mock file contents"},
            {"kind": "agent", "content": f"[mock] Here is the draft you asked for, based on {', '.join(files)}."},
        ]
        return TurnResult(text=events[-1]["content"], events=events, session_id=sid)


def harness_from_spec(spec: str) -> AgentHarness:
    from .backends import _homes, _parse_kv
    kind, _, rest = spec.partition(":")
    kind = kind.strip().lower()
    model, _, opts = rest.partition(",")
    kv = _parse_kv(opts)
    effort = kv.get("effort")
    if kind == "agent-sdk":
        from .sdk_claude import ClaudeSdkHarness
        return ClaudeSdkHarness(model.strip() or "claude-opus-5", effort=effort, homes=_homes(kv))
    if kind == "codex-sdk":
        from .sdk_codex import CodexSdkHarness
        return CodexSdkHarness(model.strip() or "gpt-5.5", effort=effort, homes=_homes(kv))
    if kind == "cli":
        return ClaudeCodeHarness(model.strip() or "claude-opus-5", effort=effort, homes=_homes(kv))
    if kind == "codex":
        from .codex import CodexHarness
        return CodexHarness(model.strip() or "gpt-5.5", effort=effort, homes=_homes(kv))
    if kind == "agy":
        from .agy import AgyHarness
        return AgyHarness(model.strip() or "gemini-4-neon-high", effort, 900, 3)
    if kind == "api":
        from .api_harness import ApiHarness
        return ApiHarness("anthropic", model.strip() or "claude-opus-5", effort=effort, homes=_homes(kv))
    if kind == "openai":
        from .api_harness import ApiHarness
        return ApiHarness("openai", model.strip() or "gpt-5.5", effort=effort, homes=_homes(kv))
    if kind == "mock":
        seed = next((int(p.split("=", 1)[1]) for p in rest.split(",") if p.startswith("seed=")), 0)
        return MockHarness(seed=seed)
    raise BackendError(f"repo scenarios need a subject spec of kind cli | codex | api | openai | mock; got {spec!r}")
