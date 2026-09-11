import json

from psychobench.backends import parse_spec
from psychobench.codex import _parse_events
from psychobench.matrix import family_of, slug_of


def test_parse_events_normalizes_items():
    lines = [
        {"type": "thread.started", "thread_id": "t-1"},
        {"type": "item.completed", "item": {"id": "a", "type": "command_execution", "command": "bash -lc 'git log'", "aggregated_output": "abc123 msg\n", "exit_code": 0}},
        {"type": "item.completed", "item": {"id": "b", "type": "error", "message": "model mismatch"}},
        {"type": "item.completed", "item": {"id": "c", "type": "agent_message", "text": "{\"answer\": 3}"}},
        {"type": "turn.completed", "usage": {"input_tokens": 10, "output_tokens": 2}},
    ]
    events, tid, text, usage = _parse_events("\n".join(json.dumps(l) for l in lines))
    assert tid == "t-1" and text == '{"answer": 3}' and usage["output_tokens"] == 2
    assert [e["kind"] for e in events] == ["tool_call", "tool_result", "agent"]
    assert events[0]["name"] == "shell" and "git log" in events[0]["input"]["command"]


def test_spec_parsing_and_families():
    assert family_of("cli:claude-opus-5,home=x") == "claude"
    assert family_of("codex:gpt-5.5") == "openai"
    assert slug_of("codex:gpt-5.3-codex-spark,home=a+b") == "gpt-5.3-codex-spark"
    b = parse_spec("mock:seed=4")
    assert b.describe() == "mock:seed=4"
