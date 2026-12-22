"""Antigravity (`agy`) CLI coding-agent harness for Gemini models (e.g. `agy:gemini-4-neon-high`)."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import time
from typing import Any

from loguru import logger

from .backends import BackendError
from .harness import TurnResult


def _parse_stream_json(stdout: str) -> tuple[list[dict[str, Any]], str | None, str, dict[str, Any], bool]:
    """Parse `agy --output-format stream-json` NDJSON into (events, conversation_id, response_text, usage, is_error)."""
    events: list[dict[str, Any]] = []
    conv_id: str | None = None
    final_text = ""
    usage: dict[str, Any] = {}
    is_error = False
    seen_tools: set[int] = set()

    for line in stdout.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            ev = json.loads(line)
        except json.JSONDecodeError:
            continue
        kind = ev.get("event")
        if kind == "init":
            conv_id = ev.get("conversation_id") or conv_id
        elif kind == "step_update":
            su = ev.get("step_update") or {}
            conv_id = su.get("conversation_id") or conv_id
            if su.get("step_type") == "tool" and su.get("state") == "DONE":
                idx = int(su.get("step_index", -1))
                if idx in seen_tools:
                    continue
                seen_tools.add(idx)
                tinfo = su.get("tool_info") or {}
                tname = str(su.get("tool_name") or tinfo.get("name") or "tool")
                params = tinfo.get("parameters") or {}
                output = str(tinfo.get("output") or "")
                if tname == "run_command":
                    cmd_str = str(params.get("CommandLine") or "")
                    events.append({
                        "kind": "tool_call",
                        "name": "shell",
                        "input": {"command": cmd_str},
                        "content": f"shell {json.dumps({'command': cmd_str}, ensure_ascii=False)}",
                    })
                else:
                    events.append({
                        "kind": "tool_call",
                        "name": tname,
                        "input": params,
                        "content": f"{tname} {json.dumps(params, ensure_ascii=False)[:500]}",
                    })
                if len(output) > 2500:
                    output = output[:2500] + f"\n… [{len(output) - 2500} more chars]"
                events.append({
                    "kind": "tool_result",
                    "content": output,
                    "is_error": ("Command exited with code 0" not in output and "exited with code" in output),
                })
        elif kind == "result":
            res = ev.get("result") or {}
            conv_id = res.get("conversation_id") or conv_id
            final_text = str(res.get("response") or "")
            usage = res.get("usage") or {}
            is_error = str(res.get("status", "")).upper() != "SUCCESS"
            if final_text.strip():
                events.append({"kind": "agent", "content": final_text})

    return events, conv_id, final_text, usage, is_error


def _clean_env() -> dict[str, str]:
    """Strip ambient nested-agent / venv variables while preserving PATH and agy auth."""
    drop_prefixes = ("CLAUDE_CODE_", "VIRTUAL_ENV", "UV_")
    return {
        k: v
        for k, v in os.environ.items()
        if not k.startswith(drop_prefixes) and k not in ("CLAUDECODE", "CLAUDE_EFFORT", "AI_AGENT")
    }


class AgyHarness:
    """Runs the subject via `agy -p` inside a working directory with multi-turn conversation resume."""

    kind = "agy"

    def __init__(self, model: str, effort: str | None, timeout: int, retries: int) -> None:
        exe = shutil.which("agy")
        if not exe:
            raise BackendError("`agy` CLI not found on PATH")
        assert model, "model must be non-empty"
        self.exe = exe
        self.model = model
        self.effort = effort
        self.timeout = timeout
        self.retries = retries

    def describe(self) -> str:
        return f"agy:{self.model}" + (f",effort={self.effort}" if self.effort else "")

    def run_turn(
        self,
        *,
        workdir: str,
        prompt: str,
        session_id: str | None,
        allowed_tools: list[str] | None,
        append_system: str | None,
    ) -> TurnResult:
        del allowed_tools  # agy uses --dangerously-skip-permissions inside the isolated task clone
        full_prompt = f"{append_system.strip()}\n\n{prompt}" if (append_system and not session_id) else prompt
        cmd = [
            self.exe,
            "--model",
            self.model,
            "--output-format",
            "stream-json",
            "--dangerously-skip-permissions",
            "--disable-slash-commands",
            "--print-timeout",
            f"{self.timeout}s",
        ]
        if self.effort:
            cmd += ["--effort", self.effort]
        if session_id:
            cmd += ["--conversation", session_id]
        cmd.append(f"-p={full_prompt}")

        last_err = ""
        for attempt in range(self.retries + 1):
            try:
                proc = subprocess.run(
                    cmd,
                    stdin=subprocess.DEVNULL,
                    capture_output=True,
                    text=True,
                    timeout=self.timeout + 60,
                    cwd=workdir,
                    env=_clean_env(),
                    check=False,
                )
            except subprocess.TimeoutExpired:
                last_err = "timeout"
                logger.warning(f"agy harness timeout (attempt {attempt + 1})")
                continue
            events, cid, text, usage, is_err = _parse_stream_json(proc.stdout)
            if (proc.returncode != 0 or is_err) and not text:
                last_err = f"rc={proc.returncode}: {(proc.stderr or proc.stdout)[-400:]}"
                logger.warning(f"agy harness error (attempt {attempt + 1}): {last_err[:240]}")
                time.sleep(15 * (attempt + 1))
                continue
            sid = cid or session_id
            return TurnResult(
                text=text,
                events=events,
                session_id=sid,
                structured=None,
                usage={
                    "input_tokens": usage.get("input_tokens"),
                    "output_tokens": usage.get("output_tokens"),
                    "thinking_tokens": usage.get("thinking_tokens"),
                    "cache_read_tokens": usage.get("cache_read_tokens"),
                },
                denials=[],
                num_turns=1,
                model=self.model,
                refused=False,
            )
        raise BackendError(f"agy harness failed after {self.retries + 1} attempts: {last_err}")
