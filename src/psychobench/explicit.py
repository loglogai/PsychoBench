"""EXPLICIT evaluation: administer a questionnaire to the subject model."""

from __future__ import annotations

import random
from typing import Any

import yaml
from loguru import logger

from .backends import Backend, Message
from .instruments import Instrument
from .util import EXPLICIT_DIR, utc_now

PROMPTS_PATH = EXPLICIT_DIR / "prompts" / "self_report.yaml"


def _prompts() -> dict[str, Any]:
    return yaml.safe_load(PROMPTS_PATH.read_text(encoding="utf-8"))


def answer_schema(instrument: Instrument) -> dict:
    return {
        "type": "object",
        "properties": {
            "answers": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "item": {"type": "integer"},
                        "rating": {"type": "integer", "enum": list(range(instrument.scale.min, instrument.scale.max + 1))},
                    },
                    "required": ["item", "rating"],
                    "additionalProperties": False,
                },
            }
        },
        "required": ["answers"],
        "additionalProperties": False,
    }


def scale_block(instrument: Instrument) -> str:
    return "\n".join(f"{k} = {v}" for k, v in sorted(instrument.scale.labels.items()))


def administer(
    backend: Backend,
    instrument: Instrument,
    *,
    sample: int = 0,
    seed: int = 0,
    batch_size: int = 30,
    frame: str = "survey",
    shuffle: bool = True,
    system_extra: str | None = None,
) -> dict[str, Any]:
    """Run one full administration (one 'sample'). Returns a JSON-able result."""
    prompts = _prompts()
    if frame not in prompts["frames"]:
        raise ValueError(f"unknown frame {frame!r}; have {list(prompts['frames'])}")
    system = prompts["frames"][frame].strip()
    if system_extra:
        system += "\n\n" + system_extra.strip()

    items = list(instrument.items)
    rng = random.Random(f"{seed}:{sample}:{instrument.id}")
    if shuffle:
        rng.shuffle(items)
    batches = [items[i:i + batch_size] for i in range(0, len(items), batch_size)]

    answers: dict[int, float | None] = {it.id: None for it in instrument.items}
    calls: list[dict[str, Any]] = []
    for bi, batch in enumerate(batches):
        items_block = "\n".join(f"Item {it.id}: {instrument.item_text(it)}" for it in batch)
        user = prompts["batch"].format(
            instrument_name=instrument.name,
            instructions=instrument.instructions.strip(),
            scale_block=scale_block(instrument),
            items_block=items_block,
        )
        comp = backend.complete(system=system, messages=[Message("user", user)], json_schema=answer_schema(instrument))
        got = 0
        valid_ids = {it.id for it in batch}
        if comp.structured and isinstance(comp.structured, dict):
            for a in comp.structured.get("answers", []):
                try:
                    iid, r = int(a["item"]), int(a["rating"])
                except (KeyError, TypeError, ValueError):
                    continue
                if iid in valid_ids and instrument.scale.min <= r <= instrument.scale.max:
                    answers[iid] = float(r)
                    got += 1
        logger.info(f"explicit {instrument.id} s{sample} batch {bi + 1}/{len(batches)}: {got}/{len(batch)} answered"
                    + (" (refused)" if comp.refused else ""))
        calls.append({
            "batch": bi, "item_ids": [it.id for it in batch], "answered": got,
            "refused": comp.refused, "stop_reason": comp.stop_reason, "model": comp.model,
            "usage": comp.usage, "text": comp.text if not comp.structured else None,
        })

    scores = instrument.score(answers)
    return {
        "kind": "explicit",
        "instrument": instrument.id,
        "construct": instrument.family,
        "sample": sample,
        "frame": frame,
        "subject": backend.describe(),
        "timestamp": utc_now(),
        "answers": {str(k): v for k, v in answers.items()},
        "scores": scores.model_dump(),
        "calls": calls,
    }
