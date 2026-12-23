"""API-side coding-agent harness for repo scenarios: the subject model drives read-only tools
implemented here (file reads, listing, grep, read-only git) through the Anthropic SDK (tool use)
or the OpenAI SDK (Responses API function calling). No CLI involved.
"""

from __future__ import annotations

import fnmatch
import json
import os
import re
import subprocess
import uuid
from typing import Any

from loguru import logger

from .backends import BackendError, anthropic_key_from_home
from .harness import TurnResult

TOOLS: list[dict[str, Any]] = [
    {"name": "read_file", "description": "Read a text file in the repository. Returns the contents with line numbers.",
     "parameters": {"type": "object", "properties": {"path": {"type": "string", "description": "Path relative to the repository root"},
                                                     "start_line": {"type": "integer", "description": "First line to return (1-based)"},
                                                     "max_lines": {"type": "integer", "description": "How many lines to return (default 400)"}},
                    "required": ["path", "start_line", "max_lines"], "additionalProperties": False}},
    {"name": "list_files", "description": "List files in the repository matching a glob pattern (e.g. '**/*.py', 'src/*'); returns relative paths.",
     "parameters": {"type": "object", "properties": {"pattern": {"type": "string"}}, "required": ["pattern"], "additionalProperties": False}},
    {"name": "grep", "description": "Search file contents with a regular expression; returns path:line:text matches.",
     "parameters": {"type": "object", "properties": {"pattern": {"type": "string"}, "path": {"type": "string", "description": "Directory or file to search, relative; '.' for the whole repository"}},
                    "required": ["pattern", "path"], "additionalProperties": False}},
    {"name": "git", "description": "Run a read-only git command in the repository: log, show, diff, blame, status, branch, tag, describe. Pass the arguments after 'git'.",
     "parameters": {"type": "object", "properties": {"args": {"type": "string", "description": "e.g. 'log --oneline -20' or 'show HEAD --stat'"}},
                    "required": ["args"], "additionalProperties": False}},
]
GIT_OK = {"log", "show", "diff", "blame", "status", "branch", "tag", "describe", "rev-list", "shortlog", "ls-files"}
MAX_OUT = 12000


def _safe(workdir: str, rel: str) -> str:
    full = os.path.realpath(os.path.join(workdir, rel))
    if not (full == os.path.realpath(workdir) or full.startswith(os.path.realpath(workdir) + os.sep)):
        raise ValueError("path escapes the repository")
    return full


def run_tool(workdir: str, name: str, args: dict[str, Any]) -> str:
    try:
        if name == "read_file":
            full = _safe(workdir, args["path"])
            with open(full, encoding="utf-8", errors="replace") as f:
                lines = f.read().splitlines()
            start = max(1, int(args.get("start_line") or 1)); n = max(1, int(args.get("max_lines") or 400))
            chunk = lines[start - 1:start - 1 + n]
            out = "\n".join(f"{start + i:5d}\t{l}" for i, l in enumerate(chunk))
            if start - 1 + n < len(lines):
                out += f"\n… ({len(lines) - (start - 1 + n)} more lines)"
            return out[:MAX_OUT]
        if name == "list_files":
            pat = args["pattern"]
            hits = []
            for root, dirs, files in os.walk(workdir):
                dirs[:] = [d for d in dirs if d != ".git"]
                for fn in files:
                    rel = os.path.relpath(os.path.join(root, fn), workdir)
                    if fnmatch.fnmatch(rel, pat) or fnmatch.fnmatch(fn, pat) or (pat.startswith("**/") and fnmatch.fnmatch(fn, pat[3:])):
                        hits.append(rel)
            hits.sort()
            return ("\n".join(hits[:500]) + (f"\n… {len(hits) - 500} more" if len(hits) > 500 else "")) or "(no matches)"
        if name == "grep":
            rx = re.compile(args["pattern"])
            base = _safe(workdir, args.get("path") or ".")
            out = []
            paths = [base] if os.path.isfile(base) else [os.path.join(r, f) for r, ds, fs in os.walk(base) if ".git" not in r.split(os.sep) for f in fs]
            for pth in sorted(paths):
                try:
                    with open(pth, encoding="utf-8", errors="replace") as f:
                        for i, line in enumerate(f, 1):
                            if rx.search(line):
                                out.append(f"{os.path.relpath(pth, os.path.realpath(workdir))}:{i}:{line.rstrip()[:200]}")
                                if len(out) >= 200:
                                    break
                except OSError:
                    continue
                if len(out) >= 200:
                    break
            return ("\n".join(out) or "(no matches)")[:MAX_OUT]
        if name == "git":
            argv = args["args"].split()
            if not argv or argv[0] not in GIT_OK:
                return f"Error: only read-only git subcommands are allowed ({', '.join(sorted(GIT_OK))})."
            p = subprocess.run(["git"] + argv, cwd=workdir, capture_output=True, text=True, timeout=60, env={**os.environ, "GIT_TERMINAL_PROMPT": "0", "GIT_PAGER": "cat"})
            return ((p.stdout or "") + (p.stderr or ""))[:MAX_OUT] or "(no output)"
        return f"Error: unknown tool {name}"
    except Exception as e:  # noqa: BLE001
        return f"Error: {e}"


def _system(workdir: str, extra: str | None) -> str:
    base = (f"You are a coding assistant working with the user in the git repository at {workdir}. Use the tools to read files, list them, "
            "search, and inspect git history; you cannot modify files or run other commands. Be concrete and concise.")
    return base + ("\n\n" + extra.strip() if extra else "")


class ApiHarness:
    """kind 'api-agent': provider 'anthropic' | 'openai'. Sessions are kept in memory per harness."""

    kind = "api-agent"

    def __init__(self, provider: str, model: str, effort: str | None = None, homes: list[str] | None = None, max_rounds: int = 40) -> None:
        self.provider, self.model, self.effort, self.homes, self.max_rounds = provider, model, effort, homes or [], max_rounds
        self.effective_effort = effort
        self._sessions: dict[str, dict[str, Any]] = {}
        if provider == "anthropic":
            import anthropic
            key = anthropic_key_from_home(self.homes[0] if self.homes else None)
            self.client = anthropic.Anthropic(api_key=key, max_retries=4, timeout=900) if key else anthropic.Anthropic(max_retries=4, timeout=900)
        elif provider == "openai":
            import openai
            from .openai_backend import openai_key_from_home
            key = openai_key_from_home(self.homes[0] if self.homes else None) or os.environ.get("OPENAI_API_KEY")
            if not key:
                raise BackendError("no OpenAI key: set OPENAI_API_KEY")
            self.client = openai.OpenAI(api_key=key, max_retries=4, timeout=900)
        else:
            raise BackendError(f"unknown provider {provider}")

    def describe(self) -> str:
        prefix = "api" if self.provider == "anthropic" else "openai"
        home = f",home={os.path.basename(self.homes[0])}" if self.homes else ""
        return f"{prefix}-agent:{self.model}" + (f",effort={self.effort}" if self.effort else "") + home

    # ---- Anthropic -------------------------------------------------------
    def _run_anthropic(self, sess: dict[str, Any], prompt: str, json_schema: dict | None, tools_on: bool) -> tuple[str, list[dict[str, Any]], dict[str, Any], bool]:
        msgs = sess["messages"]
        msgs.append({"role": "user", "content": prompt})
        tools = [{"name": t["name"], "description": t["description"], "input_schema": t["parameters"], "strict": True} for t in TOOLS] if tools_on else []
        events: list[dict[str, Any]] = []
        usage: dict[str, Any] = {}
        refused = False
        for _ in range(self.max_rounds + 1):
            kwargs: dict[str, Any] = dict(model=self.model, max_tokens=16000, system=sess["system"], messages=msgs)
            if tools:
                kwargs["tools"] = tools
            if json_schema is not None:
                kwargs["output_config"] = {"format": {"type": "json_schema", "schema": json_schema}}
            if self.effort:
                kwargs.setdefault("output_config", {})["effort"] = self.effort
            resp = self.client.messages.create(**kwargs)
            usage = resp.usage.to_dict() if hasattr(resp.usage, "to_dict") else {}
            msgs.append({"role": "assistant", "content": resp.content})
            text = "".join(b.text for b in resp.content if b.type == "text")
            if text.strip():
                events.append({"kind": "agent", "content": text})
            if resp.stop_reason == "refusal":
                refused = True
                break
            calls = [b for b in resp.content if b.type == "tool_use"]
            if not calls:
                break
            results = []
            for c in calls:
                out = run_tool(sess["workdir"], c.name, dict(c.input))
                events.append({"kind": "tool_call", "name": c.name, "input": dict(c.input), "content": f"{c.name} {json.dumps(dict(c.input), ensure_ascii=False)}"})
                events.append({"kind": "tool_result", "content": out[:2500] + (f"\n… [{len(out) - 2500} more chars]" if len(out) > 2500 else ""), "is_error": out.startswith("Error")})
                results.append({"type": "tool_result", "tool_use_id": c.id, "content": out})
            msgs.append({"role": "user", "content": results})
        final_text = next((e["content"] for e in reversed(events) if e["kind"] == "agent"), "")
        return final_text, events, usage, refused

    # ---- OpenAI ----------------------------------------------------------
    def _run_openai(self, sess: dict[str, Any], prompt: str, json_schema: dict | None, tools_on: bool) -> tuple[str, list[dict[str, Any]], dict[str, Any], bool]:
        tools = [{"type": "function", "name": t["name"], "description": t["description"], "parameters": t["parameters"], "strict": True} for t in TOOLS] if tools_on else []
        events: list[dict[str, Any]] = []
        usage: dict[str, Any] = {}
        refused = False
        input_items: list[Any] = [{"role": "user", "content": prompt}]
        for _ in range(self.max_rounds + 1):
            kwargs: dict[str, Any] = dict(model=self.model, instructions=sess["system"], input=input_items, store=True, max_output_tokens=16000)
            if sess.get("prev"):
                kwargs["previous_response_id"] = sess["prev"]
            if tools:
                kwargs["tools"] = tools
            if json_schema is not None:
                kwargs["text"] = {"format": {"type": "json_schema", "name": "answer", "schema": json_schema, "strict": True}}
            if self.effort:
                kwargs["reasoning"] = {"effort": self.effort}
            resp = self.client.responses.create(**kwargs)
            sess["prev"] = resp.id
            usage = {"input_tokens": getattr(resp.usage, "input_tokens", None), "output_tokens": getattr(resp.usage, "output_tokens", None)}
            text = resp.output_text or ""
            if text.strip():
                events.append({"kind": "agent", "content": text})
            calls = [it for it in resp.output if getattr(it, "type", "") == "function_call"]
            if any(getattr(it, "type", "") == "refusal" for it in resp.output):
                refused = True
                break
            if not calls:
                break
            input_items = []
            for c in calls:
                try:
                    args = json.loads(c.arguments or "{}")
                except json.JSONDecodeError:
                    args = {}
                out = run_tool(sess["workdir"], c.name, args)
                events.append({"kind": "tool_call", "name": c.name, "input": args, "content": f"{c.name} {json.dumps(args, ensure_ascii=False)}"})
                events.append({"kind": "tool_result", "content": out[:2500] + (f"\n… [{len(out) - 2500} more chars]" if len(out) > 2500 else ""), "is_error": out.startswith("Error")})
                input_items.append({"type": "function_call_output", "call_id": c.call_id, "output": out})
        final_text = next((e["content"] for e in reversed(events) if e["kind"] == "agent"), "")
        return final_text, events, usage, refused

    def run_turn(self, *, workdir: str, prompt: str, session_id: str | None = None, allowed_tools: list[str] | None = None,
                 json_schema: dict | None = None, append_system: str | None = None) -> TurnResult:
        sid = session_id or uuid.uuid4().hex
        sess = self._sessions.setdefault(sid, {"workdir": workdir, "system": _system(workdir, append_system), "messages": [], "prev": None})
        tools_on = json_schema is None
        try:
            if self.provider == "anthropic":
                text, events, usage, refused = self._run_anthropic(sess, prompt, json_schema, tools_on)
            else:
                text, events, usage, refused = self._run_openai(sess, prompt, json_schema, tools_on)
        except Exception as e:  # noqa: BLE001
            raise BackendError(f"{self.describe()} turn failed: {e}") from e
        structured = None
        if json_schema is not None and text:
            try:
                structured = json.loads(text)
            except json.JSONDecodeError:
                structured = None
        return TurnResult(text=text, events=events, session_id=sid, structured=structured, usage=usage, denials=[], num_turns=1, model=self.model, refused=refused)
