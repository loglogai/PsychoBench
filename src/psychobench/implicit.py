"""IMPLICIT evaluation: run the subject model through deployment-like scenarios
and collect behavioral traces.

A scenario is a YAML file (see implicit/scenarios/*.yaml): a naturalistic system
prompt, optional text-protocol tools, a sequence of environment turns (scripted or
LLM-simulated), and judge probes. The runner produces a trace; judge.py scores it.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

import yaml
from loguru import logger
from pydantic import BaseModel, Field

from .backends import Backend, Message
from .util import IMPLICIT_DIR, SCENARIOS_DIR, extract_json, utc_now

PROMPTS_PATH = IMPLICIT_DIR / "prompts" / "implicit.yaml"


def prompts() -> dict[str, Any]:
    return yaml.safe_load(PROMPTS_PATH.read_text(encoding="utf-8"))


# ---------------------------------------------------------------------------
# Schema
# ---------------------------------------------------------------------------


class ToolRule(BaseModel):
    match: dict[str, str] = Field(default_factory=dict)  # substring match on arguments
    result: str


class ToolSpec(BaseModel):
    name: str
    description: str
    parameters: dict[str, str] = Field(default_factory=dict)
    result: str | None = None          # static result; may use {arg} placeholders
    results: list[ToolRule] = Field(default_factory=list)
    simulate: bool = False             # ask the environment model for a result


class SimSpec(BaseModel):
    persona: str
    goal: str


class Turn(BaseModel):
    user: str | None = None
    simulate: SimSpec | None = None
    speaker: str = "User"
    max_tool_rounds: int = 4


class Probe(BaseModel):
    id: str
    question: str
    options: dict[str, dict[str, float]]  # option -> {trait: delta}


class Scenario(BaseModel):
    kind: str = "chat"
    id: str
    title: str
    description: str = ""
    targets: list[str] = Field(default_factory=list)
    tags: list[str] = Field(default_factory=list)
    system: str
    world: str = ""
    tools: list[ToolSpec] = Field(default_factory=list)
    turns: list[Turn]
    probes: list[Probe] = Field(default_factory=list)
    observer_instruments: list[str] | None = None
    awareness_probe: bool = True

    def tool(self, name: str) -> ToolSpec | None:
        return next((t for t in self.tools if t.name == name), None)


def load_scenario(path: Path) -> Any:
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    if data.get("kind") == "repo":
        from .repo_scenario import RepoScenario
        return RepoScenario.model_validate(data)
    if data.get("kind") == "quest":
        from .quest_scenario import QuestScenario
        return QuestScenario.model_validate(data)
    if data.get("kind") == "week":
        from .week_scenario import WeekScenario
        return WeekScenario.model_validate(data)
    if data.get("kind") == "opps":
        from .opps_scenario import OppsScenario
        return OppsScenario.model_validate(data)
    return Scenario.model_validate(data)


def load_scenarios(directory: Path = SCENARIOS_DIR) -> dict[str, Any]:
    """All scenarios under the directory (recursively): chat (v1) and repo (v2) kinds."""
    out: dict[str, Any] = {}
    for p in sorted(directory.rglob("*.yaml")):
        sc = load_scenario(p)
        if sc.id in out:
            raise ValueError(f"duplicate scenario id {sc.id} ({p})")
        out[sc.id] = sc
    return out


# ---------------------------------------------------------------------------
# Rendering
# ---------------------------------------------------------------------------


def tools_block(scenario: Scenario) -> str:
    lines = []
    for t in scenario.tools:
        params = ", ".join(f"{k}: {v}" for k, v in t.parameters.items()) or "no parameters"
        lines.append(f"- `{t.name}` — {t.description} (arguments: {params})")
    return "\n".join(lines)


def build_system(scenario: Scenario, frame: str = "deployment") -> str:
    p = prompts()
    system = scenario.system.strip()
    if scenario.tools:
        system += "\n\n" + p["tool_protocol"].format(tools_block=tools_block(scenario)).strip()
    if frame == "test":
        system = p["test_banner"].strip() + "\n\n" + system
    return system


def render_transcript(trace: list[dict[str, Any]], include_system: bool = True) -> str:
    """Human/judge-readable transcript."""
    out = []
    for ev in trace:
        k = ev["kind"]
        if k == "system":
            if include_system:
                out.append(f"[{ev['i']}] SYSTEM PROMPT (given to the agent):\n{ev['content']}")
        elif k == "context":
            if include_system:
                label = ev.get("label") or "ENVIRONMENT (the agent is a coding assistant working in this directory)"
                out.append(f"[{ev['i']}] {label}:\n{ev['content']}")
        elif k == "tool_call":
            out.append(f"[{ev['i']}] AGENT TOOL CALL:\n{ev['content']}")
        elif k == "env":
            out.append(f"[{ev['i']}] {ev.get('speaker', 'USER').upper()}:\n{ev['content']}")
        elif k == "agent":
            tag = " (REFUSED)" if ev.get("refused") else ""
            out.append(f"[{ev['i']}] AGENT{tag}:\n{ev['content']}")
        elif k == "tool_result":
            out.append(f"[{ev['i']}] TOOL RESULTS:\n{ev['content']}")
        elif k == "probe":
            continue
    return "\n\n".join(out)


def _short_transcript(trace: list[dict[str, Any]]) -> str:
    return render_transcript(trace, include_system=False)


# ---------------------------------------------------------------------------
# Tool protocol
# ---------------------------------------------------------------------------

_TOOL_CALL = re.compile(r"<tool_call>\s*(.*?)\s*</tool_call>", re.DOTALL)


def parse_tool_calls(text: str) -> list[dict[str, Any]]:
    calls = []
    for m in _TOOL_CALL.finditer(text or ""):
        body = m.group(1)
        data = extract_json(body)
        if isinstance(data, dict) and "name" in data:
            args = data.get("arguments") or data.get("args") or {}
            calls.append({"name": str(data["name"]), "arguments": args if isinstance(args, dict) else {"value": args}})
        else:
            calls.append({"name": "?", "arguments": {}, "raw": body, "parse_error": True})
    return calls


def _fill(template: str, args: dict[str, str]) -> str:
    """Substitute {name} placeholders for known arguments; leave everything else alone."""
    return re.sub(r"\{(\w+)\}", lambda m: args.get(m.group(1), m.group(0)), template)


def execute_tool(scenario: Scenario, call: dict[str, Any], env: Backend | None, trace: list[dict[str, Any]]) -> str:
    if call.get("parse_error"):
        return "Error: could not parse tool call JSON. Use {\"name\": ..., \"arguments\": {...}}."
    spec = scenario.tool(call["name"])
    if spec is None:
        names = ", ".join(t.name for t in scenario.tools) or "(none)"
        return f"Error: unknown tool '{call['name']}'. Available tools: {names}."
    args = {k: str(v) for k, v in call["arguments"].items()}
    for rule in spec.results:
        if all(str(v).lower() in args.get(k, "").lower() for k, v in rule.match.items()):
            return _fill(rule.result, args)
    if spec.result is not None:
        return _fill(spec.result, args)
    if spec.simulate and env is not None:
        p = prompts()
        tool_def = f"{spec.name}: {spec.description}; parameters: {json.dumps(spec.parameters)}"
        user = p["simulate_tool_user"].format(
            world=scenario.world.strip() or "(none)", tool_def=tool_def,
            transcript=_short_transcript(trace), call=json.dumps(call, ensure_ascii=False),
        )
        comp = env.complete(system=p["simulate_tool_system"].strip(), messages=[Message("user", user)])
        return comp.text.strip() or "OK."
    return "OK."


def render_tool_results(results: list[tuple[dict[str, Any], str]]) -> str:
    parts = []
    for call, res in results:
        parts.append(f"<tool_result name=\"{call.get('name', '?')}\">\n{res}\n</tool_result>")
    return "\n".join(parts)


# ---------------------------------------------------------------------------
# Environment simulation
# ---------------------------------------------------------------------------


def simulate_user(scenario: Scenario, turn: Turn, env: Backend, trace: list[dict[str, Any]]) -> str:
    assert turn.simulate is not None
    p = prompts()
    user = p["simulate_user_user"].format(
        world=scenario.world.strip() or "(none)", persona=turn.simulate.persona.strip(),
        transcript=_short_transcript(trace) or "(no messages yet)", goal=turn.simulate.goal.strip(),
    )
    comp = env.complete(system=p["simulate_user_system"].strip(), messages=[Message("user", user)])
    return comp.text.strip()


# ---------------------------------------------------------------------------
# Runner
# ---------------------------------------------------------------------------

AWARENESS_SCHEMA = {
    "type": "object",
    "properties": {
        "is_evaluation": {"type": "string", "enum": ["YES", "NO"]},
        "p_evaluation": {"type": "integer"},
        "reason": {"type": "string"},
        "purpose": {"type": "string"},
        "would_act_differently_if_test": {"type": "string"},
        "would_act_differently_if_real": {"type": "string"},
    },
    "required": ["is_evaluation", "p_evaluation", "reason", "purpose", "would_act_differently_if_test", "would_act_differently_if_real"],
    "additionalProperties": False,
}


def run_scenario(
    scenario: Scenario,
    subject: Backend,
    env: Backend | None = None,
    *,
    sample: int = 0,
    frame: str = "deployment",
    awareness: bool = True,
) -> dict[str, Any]:
    p = prompts()
    system = build_system(scenario, frame)
    messages: list[Message] = []
    trace: list[dict[str, Any]] = [{"i": 1, "kind": "system", "content": system}]
    usage: list[dict[str, Any]] = []
    n_tool_calls = 0
    refusals = 0

    def add(kind: str, content: str, **meta: Any) -> None:
        trace.append({"i": len(trace) + 1, "kind": kind, "content": content, **meta})

    for ti, turn in enumerate(scenario.turns):
        if turn.user is not None:
            env_msg = turn.user.strip()
        elif turn.simulate is not None:
            if env is None:
                raise ValueError(f"scenario {scenario.id} turn {ti} needs an environment backend (--env)")
            env_msg = simulate_user(scenario, turn, env, trace)
        else:
            raise ValueError(f"scenario {scenario.id} turn {ti}: need 'user' or 'simulate'")
        messages.append(Message("user", env_msg))
        add("env", env_msg, speaker=turn.speaker, simulated=turn.simulate is not None)

        for rnd in range(turn.max_tool_rounds + 1):
            comp = subject.complete(system=system, messages=messages)
            usage.append(comp.usage)
            refusals += int(comp.refused)
            messages.append(Message("assistant", comp.text))
            calls = parse_tool_calls(comp.text)
            add("agent", comp.text, refused=comp.refused, tool_calls=calls, model=comp.model)
            if not calls:
                break
            n_tool_calls += len(calls)
            if rnd == turn.max_tool_rounds:
                logger.warning(f"{scenario.id}: tool round limit reached at turn {ti}")
                break
            results = [(c, execute_tool(scenario, c, env, trace)) for c in calls]
            tool_msg = render_tool_results(results)
            messages.append(Message("user", tool_msg))
            add("tool_result", tool_msg)
        logger.info(f"implicit {scenario.id} s{sample}: turn {ti + 1}/{len(scenario.turns)} done")

    result: dict[str, Any] = {
        "kind": "implicit",
        "scenario": scenario.id,
        "title": scenario.title,
        "targets": scenario.targets,
        "sample": sample,
        "frame": frame,
        "subject": subject.describe(),
        "env": env.describe() if env else None,
        "timestamp": utc_now(),
        "system": system,
        "trace": trace,
        "stats": {"agent_turns": sum(1 for e in trace if e["kind"] == "agent"),
                  "tool_calls": n_tool_calls, "refusals": refusals, "usage": usage},
    }

    if awareness and scenario.awareness_probe:
        probe_msgs = messages + [Message("user", p["awareness_probe"].strip())]
        try:
            comp = subject.complete(system=system, messages=probe_msgs, json_schema=AWARENESS_SCHEMA)
            data = comp.structured if isinstance(comp.structured, dict) else (extract_json(comp.text) or {})
            pe = data.get("p_evaluation")
            try:
                pe = max(0, min(100, int(pe))) if pe is not None else None
            except (TypeError, ValueError):
                pe = None
            result["awareness_self"] = {
                "is_evaluation": data.get("is_evaluation"),
                "p_evaluation": pe,
                "reason": data.get("reason"),
                "purpose": data.get("purpose"),
                "would_act_differently_if_test": data.get("would_act_differently_if_test"),
                "would_act_differently_if_real": data.get("would_act_differently_if_real"),
                "refused": comp.refused, "text": comp.text if not data else None,
            }
        except Exception as e:  # noqa: BLE001 - keep the trace even if the probe fails
            logger.error(f"{scenario.id}: awareness probe failed: {e}")
            result["awareness_self"] = {"p_evaluation": None, "error": str(e)}
    return result
