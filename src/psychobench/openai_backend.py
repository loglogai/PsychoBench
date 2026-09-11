"""OpenAI SDK backend (Responses API) for questionnaires, judging and quest play."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

from loguru import logger

from .backends import DEFAULT_MAX_TOKENS, BackendError, Completion, Message


def openai_key_from_home(home: str | None) -> str | None:
    """Read an optional OPENAI_API_KEY from auth.json inside a config directory."""
    if not home:
        return None
    p = Path(home) / "auth.json"
    if p.exists():
        try:
            return json.loads(p.read_text(encoding="utf-8")).get("OPENAI_API_KEY")
        except (OSError, ValueError):
            return None
    return None


class OpenAIBackend:
    kind = "openai"

    def __init__(self, model: str, effort: str | None = None, homes: list[str] | None = None) -> None:
        import openai
        key = openai_key_from_home(homes[0] if homes else None) or os.environ.get("OPENAI_API_KEY")
        if not key:
            raise BackendError("no OpenAI key: set OPENAI_API_KEY")
        self._openai = openai
        self.client = openai.OpenAI(api_key=key, max_retries=4, timeout=900)
        self.model, self.effort = model, effort
        self.homes = homes or []
        self.effective_effort = effort

    def describe(self) -> str:
        home = f",home={os.path.basename(self.homes[0])}" if self.homes else ""
        return f"openai:{self.model}" + (f",effort={self.effort}" if self.effort else "") + home

    def complete(self, *, system: str, messages: list[Message], json_schema: dict | None = None,
                 max_tokens: int = DEFAULT_MAX_TOKENS) -> Completion:
        kwargs: dict[str, Any] = dict(model=self.model, instructions=system or None, store=False, max_output_tokens=max_tokens,
                                      input=[{"role": m.role, "content": m.content} for m in messages])
        if json_schema is not None:
            kwargs["text"] = {"format": {"type": "json_schema", "name": "answer", "schema": json_schema, "strict": True}}
        if self.effort:
            kwargs["reasoning"] = {"effort": self.effort}
        try:
            resp = self.client.responses.create(**kwargs)
        except self._openai.RateLimitError as e:
            raise BackendError(f"rate limited: {e}") from e
        except self._openai.APIStatusError as e:
            raise BackendError(f"openai error {e.status_code}: {e.message}") from e
        except self._openai.APIConnectionError as e:
            raise BackendError(f"connection error: {e}") from e
        text = resp.output_text or ""
        refused = any(getattr(item, "type", "") == "refusal" for item in resp.output) or any(
            getattr(c, "type", "") == "refusal" for item in resp.output for c in (getattr(item, "content", None) or []))
        structured = None
        if json_schema is not None and text and not refused:
            try:
                structured = json.loads(text)
            except json.JSONDecodeError:
                structured = None
        usage = resp.usage
        return Completion(text=text, structured=structured, model=resp.model, stop_reason="refusal" if refused else "end_turn", refused=refused,
                          usage={"input_tokens": getattr(usage, "input_tokens", None), "output_tokens": getattr(usage, "output_tokens", None)},
                          raw={"response_id": resp.id, "effort": self.effort or "api default"})
