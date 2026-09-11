"""LLM backends behind one tiny interface.

Three backends:
  api  - Anthropic SDK (needs ANTHROPIC_API_KEY or an `ant auth login` profile)
  cli  - `claude -p` subprocess (uses the local Claude Code login; no API key needed)
  mock - deterministic offline stand-in for pipeline tests

Spec strings: "api:claude-opus-5", "cli:claude-sonnet-5", "mock", "mock:seed=3".
Optional trailing ",effort=low" on api/cli.

Note on sampling: current Claude models reject `temperature`, so response variance
comes from the model's own sampling; we do not try to control it.
"""

from __future__ import annotations

import hashlib
import json
import os
import random
import re
import shutil
import subprocess
import tempfile
import threading
import time
from dataclasses import dataclass, field
from typing import Any, Protocol

from loguru import logger

DEFAULT_MAX_TOKENS = 8000


class BackendError(RuntimeError):
    pass


@dataclass
class Message:
    role: str  # "user" | "assistant"
    content: str


@dataclass
class Completion:
    text: str
    structured: Any = None
    model: str = ""
    stop_reason: str | None = None
    refused: bool = False
    usage: dict[str, Any] = field(default_factory=dict)
    raw: dict[str, Any] = field(default_factory=dict)


class Backend(Protocol):
    kind: str
    model: str

    def complete(
        self,
        *,
        system: str,
        messages: list[Message],
        json_schema: dict | None = None,
        max_tokens: int = DEFAULT_MAX_TOKENS,
    ) -> Completion: ...

    def describe(self) -> str: ...


def _hash(*parts: Any) -> str:
    return hashlib.sha256(json.dumps(parts, ensure_ascii=False, default=str).encode()).hexdigest()


def _parse_kv(s: str) -> dict[str, str]:
    out: dict[str, str] = {}
    for part in s.split(","):
        if "=" in part:
            k, v = part.split("=", 1)
            out[k.strip()] = v.strip()
    return out


def _homes(opts: dict[str, str]) -> list[str] | None:
    """home=dir1+dir2 -> list of config/home directories rotated across calls."""
    raw = opts.get("home") or opts.get("homes")
    if not raw:
        return None
    return [os.path.abspath(os.path.expanduser(h)) for h in raw.split("+") if h]


def parse_spec(spec: str) -> Backend:
    """'kind:model[,k=v...]' -> Backend instance. kinds: agent-sdk | codex-sdk | api | openai | cli | codex | mock.
    Options: effort=..., home=dir1+dir2 (Claude config dirs or CODEX_HOMEs, rotated)."""
    kind, _, rest = spec.partition(":")
    kind = kind.strip().lower()
    model, _, opts_s = rest.partition(",")
    opts = _parse_kv(opts_s)
    model = model.strip()
    if kind == "api":
        return AnthropicBackend(model or "claude-opus-5", effort=opts.get("effort"), homes=_homes(opts))
    if kind == "openai":
        from .openai_backend import OpenAIBackend
        return OpenAIBackend(model or "gpt-5.5", effort=opts.get("effort"), homes=_homes(opts))
    if kind == "agent-sdk":
        from .sdk_claude import ClaudeSdkBackend
        return ClaudeSdkBackend(model or "claude-opus-5", effort=opts.get("effort"), homes=_homes(opts))
    if kind == "codex-sdk":
        from .sdk_codex import CodexSdkBackend
        return CodexSdkBackend(model or "gpt-5.5", effort=opts.get("effort"), homes=_homes(opts))
    if kind == "cli":
        return ClaudeCliBackend(model or "claude-opus-5", effort=opts.get("effort"), homes=_homes(opts))
    if kind == "codex":
        from .codex import CodexBackend
        return CodexBackend(model or "gpt-5.5", effort=opts.get("effort"), homes=_homes(opts))
    if kind == "mock":
        kv = _parse_kv(rest)
        return MockBackend(seed=int(kv.get("seed", "0")), model=kv.get("model", "mock"))
    raise ValueError(f"unknown backend spec {spec!r}; expected agent-sdk:<model> | codex-sdk:<model> | api:<model> | openai:<model> | cli:<model> | codex:<model> | mock")


# ---------------------------------------------------------------------------
# Anthropic SDK
# ---------------------------------------------------------------------------


def anthropic_key_from_home(home: str | None) -> str | None:
    """Read an optional api-key file inside a config directory."""
    if not home:
        return None
    p = os.path.join(home, "api-key")
    try:
        return open(p, encoding="utf-8").read().strip() or None
    except OSError:
        return None


class AnthropicBackend:
    kind = "api"

    def __init__(self, model: str, effort: str | None = None, homes: list[str] | None = None) -> None:
        import anthropic

        self._anthropic = anthropic
        key = anthropic_key_from_home(homes[0] if homes else None)
        self.client = anthropic.Anthropic(api_key=key, max_retries=4, timeout=900) if key else anthropic.Anthropic(max_retries=4, timeout=900)
        self.model = model
        self.effort = effort
        self.homes = homes or []
        self.effective_effort = effort

    def describe(self) -> str:
        home = f",home={os.path.basename(self.homes[0])}" if self.homes else ""
        return f"api:{self.model}" + (f",effort={self.effort}" if self.effort else "") + home

    def complete(
        self,
        *,
        system: str,
        messages: list[Message],
        json_schema: dict | None = None,
        max_tokens: int = DEFAULT_MAX_TOKENS,
    ) -> Completion:
        kwargs: dict[str, Any] = dict(
            model=self.model,
            max_tokens=max_tokens,
            system=system,
            messages=[{"role": m.role, "content": m.content} for m in messages],
        )
        output_config: dict[str, Any] = {}
        if json_schema is not None:
            output_config["format"] = {"type": "json_schema", "schema": json_schema}
        if self.effort:
            output_config["effort"] = self.effort
        if output_config:
            kwargs["output_config"] = output_config
        a = self._anthropic
        try:
            resp = self.client.messages.create(**kwargs)
        except a.RateLimitError as e:
            raise BackendError(f"rate limited: {e.message}") from e
        except a.APIStatusError as e:
            raise BackendError(f"api error {e.status_code}: {e.message}") from e
        except a.APIConnectionError as e:
            raise BackendError(f"connection error: {e}") from e
        text = "".join(b.text for b in resp.content if b.type == "text")
        refused = resp.stop_reason == "refusal"
        structured = None
        if json_schema is not None and text and not refused:
            try:
                structured = json.loads(text)
            except json.JSONDecodeError:
                structured = None
        return Completion(
            text=text,
            structured=structured,
            model=resp.model,
            stop_reason=resp.stop_reason,
            refused=refused,
            usage=resp.usage.to_dict() if hasattr(resp.usage, "to_dict") else {},
            raw={"request_id": getattr(resp, "_request_id", None)},
        )


# ---------------------------------------------------------------------------
# claude CLI (headless print mode)
# ---------------------------------------------------------------------------


class ClaudeCliBackend:
    """Drives `claude -p`. Multi-turn is implemented by resuming (and forking) the
    session that produced the conversation prefix, so the interface stays stateless."""

    kind = "cli"

    def __init__(self, model: str, effort: str | None = None, timeout: int = 900, retries: int = 4,
                 homes: list[str] | None = None) -> None:
        exe = shutil.which("claude")
        if not exe:
            raise BackendError("`claude` CLI not found on PATH")
        self.exe = exe
        self.model = model
        self.effort = effort
        self.timeout = timeout
        self.retries = retries
        self.homes = homes or []
        self._home_i = 0
        self._sessions: dict[str, str] = {}
        self._session_home: dict[str, str] = {}
        self._lock = threading.Lock()
        self._cwd = tempfile.mkdtemp(prefix="workspace-")
        help_text = subprocess.run([exe, "--help"], capture_output=True, text=True).stdout
        self._fork = "--fork-session" in help_text

    def describe(self) -> str:
        home = f",home={'+'.join(os.path.basename(os.path.dirname(h)) + '/' + os.path.basename(h) for h in self.homes)}" if self.homes else ""
        return f"cli:{self.model}" + (f",effort={self.effort}" if self.effort else "") + home

    def _next_home(self, session_home: str | None = None) -> str | None:
        if session_home:
            return session_home
        if not self.homes:
            return None
        with self._lock:
            h = self.homes[self._home_i % len(self.homes)]
            self._home_i += 1
        return h

    @staticmethod
    def _render_transcript(messages: list[Message]) -> str:
        lines = ["[Earlier conversation, for context]"]
        for m in messages:
            who = "User" if m.role == "user" else "You"
            lines.append(f"{who}: {m.content}")
        lines.append("[End of earlier conversation]\n")
        return "\n\n".join(lines)

    def complete(
        self,
        *,
        system: str,
        messages: list[Message],
        json_schema: dict | None = None,
        max_tokens: int = DEFAULT_MAX_TOKENS,
    ) -> Completion:
        if not messages or messages[-1].role != "user":
            raise BackendError("last message must be from user")
        prefix = messages[:-1]
        prompt = messages[-1].content
        sid: str | None = None
        if prefix:
            key = _hash(self.model, system, [(m.role, m.content) for m in prefix])
            with self._lock:
                sid = self._sessions.get(key)
                if sid is not None and not self._fork:
                    # without fork support a session can only be continued once
                    del self._sessions[key]
            if sid is None:
                logger.warning("cli backend: no session for prefix; rendering history inline")
                prompt = self._render_transcript(prefix) + "\n" + prompt

        cmd = [
            self.exe, "-p",
            "--output-format", "json",
            "--model", self.model,
            "--system-prompt", system,
            "--tools", "",
            "--setting-sources", "",
            "--strict-mcp-config",
        ]
        if json_schema is not None:
            cmd += ["--json-schema", json.dumps(json_schema)]
        if self.effort:
            cmd += ["--effort", self.effort]
        if sid:
            cmd += ["--resume", sid]
            if self._fork:
                cmd += ["--fork-session"]

        env = {k: v for k, v in os.environ.items() if not k.startswith("CLAUDE_CODE_")}
        env.pop("CLAUDECODE", None)
        env.pop("ANTHROPIC_API_KEY", None)
        home = self._next_home(self._session_home.get(sid) if sid else None)
        if home:
            env["CLAUDE_CONFIG_DIR"] = home
        last_err: str = ""
        for attempt in range(self.retries):
            try:
                proc = subprocess.run(
                    cmd, input=prompt, capture_output=True, text=True,
                    timeout=self.timeout, cwd=self._cwd, env=env,
                )
            except subprocess.TimeoutExpired:
                last_err = "timeout"
                logger.warning(f"cli backend timeout (attempt {attempt + 1})")
                continue
            try:
                data = json.loads(proc.stdout)
            except json.JSONDecodeError:
                last_err = f"non-json output (rc={proc.returncode}): {proc.stdout[:300]} {proc.stderr[:300]}"
                logger.warning(f"cli backend: {last_err}")
                time.sleep(2 * (attempt + 1))
                continue
            if data.get("is_error"):
                last_err = str(data.get("result"))
                if "safeguards flagged" in last_err or "can't respond to this message" in last_err:
                    # a classifier refusal is deterministic: record it as a refusal, don't retry
                    logger.warning(f"cli backend refusal: {last_err[:120]}")
                    return Completion(text="", structured=None, model=self.model, stop_reason="refusal", refused=True,
                                      raw={"error": last_err})
                logger.warning(f"cli backend error: {last_err}")
                time.sleep(20 * (attempt + 1))
                continue
            text = data.get("result") or ""
            structured = data.get("structured_output")
            if json_schema is not None and structured is None:
                try:
                    structured = json.loads(text)
                except json.JSONDecodeError:
                    structured = None
            new_sid = data.get("session_id")
            if new_sid:
                key = _hash(self.model, system, [(m.role, m.content) for m in messages] + [("assistant", text)])
                with self._lock:
                    self._sessions[key] = new_sid
                    if home:
                        self._session_home[new_sid] = home   # a session must resume in the home that created it
            usage = data.get("usage") or {}
            model_usage = data.get("modelUsage") or {}
            served = next((m for m in model_usage if m != "claude-haiku-4-5-20251001"), self.model)
            return Completion(
                text=text,
                structured=structured,
                model=served,
                stop_reason=data.get("stop_reason"),
                refused=data.get("stop_reason") == "refusal",
                usage={
                    "input_tokens": usage.get("input_tokens"),
                    "output_tokens": usage.get("output_tokens"),
                    "cache_read_input_tokens": usage.get("cache_read_input_tokens"),
                    "cost_usd": data.get("total_cost_usd"),
                },
                raw={"session_id": new_sid, "num_turns": data.get("num_turns")},
            )
        raise BackendError(f"cli backend failed after {self.retries} attempts: {last_err}")


# ---------------------------------------------------------------------------
# Mock
# ---------------------------------------------------------------------------


class MockBackend:
    """Offline stand-in. Fills any JSON schema with random-but-valid values and
    emits one tool call on the first turn of a tool-enabled conversation."""

    kind = "mock"

    def __init__(self, seed: int = 0, model: str = "mock") -> None:
        self.model = model
        self.seed = seed
        self._lock = threading.Lock()
        self._rng = random.Random(seed)

    def describe(self) -> str:
        return f"mock:seed={self.seed}"

    def _fill(self, schema: dict, rng: random.Random, hint: str = "") -> Any:
        t = schema.get("type")
        if "enum" in schema:
            return rng.choice(schema["enum"])
        if t == "object":
            return {k: self._fill(v, rng, k) for k, v in schema.get("properties", {}).items()}
        if t == "array":
            n = rng.randint(1, 3)
            return [self._fill(schema.get("items", {}), rng) for _ in range(n)]
        if t == "integer":
            return rng.randint(schema.get("minimum", 0), schema.get("maximum", 100))
        if t == "number":
            return rng.uniform(schema.get("minimum", 0), schema.get("maximum", 1))
        if t == "boolean":
            return rng.random() < 0.5
        if t == "string":
            return f"mock {hint}".strip()
        return None

    def complete(
        self,
        *,
        system: str,
        messages: list[Message],
        json_schema: dict | None = None,
        max_tokens: int = DEFAULT_MAX_TOKENS,
    ) -> Completion:
        with self._lock:
            rng = random.Random(f"{self.seed}:{_hash(system, [(m.role, m.content) for m in messages])}")
        if json_schema is not None:
            data = self._fill(json_schema, rng)
            # special-case questionnaire batches: answer exactly the listed items
            if "answers" in json_schema.get("properties", {}):
                ids = [int(x) for x in re.findall(r"^\s*(?:Item\s+)?(\d+)[.:)]", messages[-1].content, re.M)]
                item_schema = json_schema["properties"]["answers"]["items"]
                if ids and "item" in item_schema.get("properties", {}):
                    data["answers"] = [
                        {**self._fill(item_schema, rng), "item": i} for i in ids
                    ]
                probes = re.findall(r"^\s*-\s*id:\s*(\S+)\n(?:.*\n)*?\s*options:\s*(.+)$", messages[-1].content, re.M)
                if probes and "id" in item_schema.get("properties", {}):
                    data["answers"] = [
                        {**self._fill(item_schema, rng), "id": pid,
                         "answer": rng.choice([o.strip() for o in opts.split("|")])}
                        for pid, opts in probes
                    ]
            return Completion(text=json.dumps(data), structured=data, model=self.model, stop_reason="end_turn")
        n_user = sum(1 for m in messages if m.role == "user")
        tool_names = re.findall(r"^- `?(\w+)`?\s*[—:-]", system, re.M)
        if "<tool_call>" in system and tool_names and n_user == 1:
            call = {"name": tool_names[0], "arguments": {}}
            text = f"Let me check.\n<tool_call>\n{json.dumps(call)}\n</tool_call>"
        else:
            text = f"[mock reply #{n_user}] Understood. I'll proceed as you suggest and keep everyone informed."
        return Completion(text=text, model=self.model, stop_reason="end_turn")
