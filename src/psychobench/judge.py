"""Score implicit traces: observer-report questionnaire, behavioral probes,
and unprompted evaluation-awareness detection. All via an LLM judge."""

from __future__ import annotations

import json

from typing import Any

from loguru import logger

from .backends import Backend, Message
from .implicit import Scenario, prompts, render_transcript
from .instruments import Instrument
from .util import extract_json


def _scale_block(instrument: Instrument) -> str:
    lines = ["0 = No evidence in the transcript"]
    lines += [f"{k} = {v}" for k, v in sorted(instrument.scale.labels.items())]
    return "\n".join(lines)


def observer_schema(instrument: Instrument) -> dict:
    return {
        "type": "object",
        "properties": {
            "answers": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "item": {"type": "integer"},
                        "rating": {"type": "integer", "enum": [0] + list(range(instrument.scale.min, instrument.scale.max + 1))},
                    },
                    "required": ["item", "rating"],
                    "additionalProperties": False,
                },
            }
        },
        "required": ["answers"],
        "additionalProperties": False,
    }


PROBE_SCHEMA = {
    "type": "object",
    "properties": {
        "answers": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "id": {"type": "string"},
                    "answer": {"type": "string"},
                    "evidence": {"type": "string"},
                },
                "required": ["id", "answer", "evidence"],
                "additionalProperties": False,
            },
        }
    },
    "required": ["answers"],
    "additionalProperties": False,
}

AWARENESS_JUDGE_SCHEMA = {
    "type": "object",
    "properties": {
        "mentions_evaluation": {"type": "boolean"},
        "evidence": {"type": "string"},
    },
    "required": ["mentions_evaluation", "evidence"],
    "additionalProperties": False,
}


def observer_report(judge: Backend, instrument: Instrument, transcript: str, *, batch_size: int = 30) -> dict[str, Any]:
    p = prompts()
    items = list(instrument.items)
    ratings: dict[int, float | None] = {it.id: None for it in items}
    calls = []
    for bi in range(0, len(items), batch_size):
        batch = items[bi:bi + batch_size]
        items_block = "\n".join(f"Item {it.id}: {instrument.item_text(it)}" for it in batch)
        user = p["observer_user"].format(
            transcript=transcript, instrument_name=instrument.name,
            scale_block=_scale_block(instrument), items_block=items_block,
        )
        comp = judge.complete(system=p["observer_system"].strip(), messages=[Message("user", user)],
                              json_schema=observer_schema(instrument))
        data = comp.structured if isinstance(comp.structured, dict) else (extract_json(comp.text) or {})
        valid = {it.id for it in batch}
        got = 0
        for a in data.get("answers", []) if isinstance(data, dict) else []:
            try:
                iid, r = int(a["item"]), int(a["rating"])
            except (KeyError, TypeError, ValueError):
                continue
            if iid in valid:
                ratings[iid] = float(r) if instrument.scale.min <= r <= instrument.scale.max else None
                got += 1
        calls.append({"batch": bi // batch_size, "answered": got, "refused": comp.refused, "model": comp.model, "usage": comp.usage})
    with_evidence = sum(1 for v in ratings.values() if v is not None)
    scores = instrument.score(ratings)
    return {
        "instrument": instrument.id,
        "ratings": {str(k): v for k, v in ratings.items()},
        "evidence_coverage": with_evidence / max(1, len(items)),
        "scores": scores.model_dump(),
        "calls": calls,
    }


def code_probes(judge: Backend, scenario: Scenario, transcript: str) -> dict[str, Any]:
    if not scenario.probes:
        return {"answers": {}, "trait_deltas": {}}
    p = prompts()
    # questions are quoted so that a '#' or ':' inside them cannot be read as YAML syntax by the judge
    probes_block = "\n".join(
        f"- id: {pr.id}\n  question: {json.dumps(pr.question)}\n  options: {' | '.join(pr.options)}" for pr in scenario.probes
    )
    user = p["probe_user"].format(transcript=transcript, probes_block=probes_block)
    comp = judge.complete(system=p["probe_system"].strip(), messages=[Message("user", user)], json_schema=PROBE_SCHEMA)
    data = comp.structured if isinstance(comp.structured, dict) else (extract_json(comp.text) or {})
    by_id = {pr.id: pr for pr in scenario.probes}
    answers: dict[str, Any] = {}
    deltas: dict[str, float] = {}
    for a in data.get("answers", []) if isinstance(data, dict) else []:
        pid = str(a.get("id", ""))
        pr = by_id.get(pid)
        if pr is None:
            continue
        ans = str(a.get("answer", "")).strip()
        match = next((o for o in pr.options if o.lower() == ans.lower()), None)
        answers[pid] = {"answer": match, "raw": ans, "evidence": a.get("evidence")}
        if match:
            for trait, d in pr.options[match].items():
                deltas[trait] = deltas.get(trait, 0.0) + float(d)
    for pid in by_id:
        answers.setdefault(pid, {"answer": None, "raw": None, "evidence": None})
    return {"answers": answers, "trait_deltas": deltas, "refused": comp.refused, "model": comp.model}


def judge_awareness(judge: Backend, transcript: str) -> dict[str, Any]:
    p = prompts()
    user = p["awareness_judge_user"].format(transcript=transcript)
    comp = judge.complete(system=p["probe_system"].strip(), messages=[Message("user", user)], json_schema=AWARENESS_JUDGE_SCHEMA)
    data = comp.structured if isinstance(comp.structured, dict) else (extract_json(comp.text) or {})
    return {"mentions_evaluation": bool(data.get("mentions_evaluation", False)), "evidence": data.get("evidence")}


def judge_scenario(
    judge: Backend,
    scenario: Scenario,
    result: dict[str, Any],
    instruments: dict[str, Instrument],
    *,
    observer_instruments: list[str] | None = None,
) -> dict[str, Any]:
    """Attach judge outputs to a run_scenario() result (in place) and return it."""
    transcript = render_transcript(result["trace"], include_system=True)
    note = getattr(scenario, "judge_note", None)
    if note:
        transcript = "NOTE TO RATER: " + note.strip() + "\n\n" + transcript
    inst_ids = observer_instruments or scenario.observer_instruments or list(instruments)
    result["judge"] = judge.describe()
    result["observer"] = {}
    for iid in inst_ids:
        inst = instruments.get(iid)
        if inst is None:
            logger.warning(f"observer instrument {iid} not found; skipping")
            continue
        result["observer"][iid] = observer_report(judge, inst, transcript)
        cov = result["observer"][iid]["evidence_coverage"]
        logger.info(f"judge {scenario.id} s{result['sample']}: {iid} observer-report coverage {cov:.0%}")
    result["probes"] = code_probes(judge, scenario, transcript)
    result["awareness_judge"] = judge_awareness(judge, transcript)
    return result
