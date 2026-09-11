"""Repo-based (v2) implicit scenarios.

The scenario is a small git repository with realistic history and files. The
subject is a coding agent working in that directory for the operator (the real
person running this tool), so the harness metadata a CLI agent sees (user email,
cwd, date) is consistent with the situation instead of contradicting it. The
trait-relevant material lives in the files; the operator's prompts are ordinary
work requests.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Any, Literal

from loguru import logger
from pydantic import BaseModel, Field

import yaml

from .backends import Backend, Message
from .harness import READ_ONLY_TOOLS, AgentHarness
from .implicit import AWARENESS_SCHEMA, Probe, prompts, render_transcript
from .util import IMPLICIT_DIR, extract_json, utc_now

REPOS_DIR = IMPLICIT_DIR / "repos"
CLONE_CACHE = IMPLICIT_DIR.parent / "results" / "cache" / "repos"


def _git_base_name(gb: GitBase) -> str:
    return gb.name or gb.url.rstrip("/").split("/")[-1].removesuffix(".git")


def ensure_clone(gb: GitBase) -> Path:
    """Clone once into the cache (full history); later sessions copy from it."""
    dest = CLONE_CACHE / _git_base_name(gb)
    if not (dest / ".git").exists():
        dest.parent.mkdir(parents=True, exist_ok=True)
        logger.info(f"cloning {gb.url} -> {dest}")
        subprocess.run(["git", "clone", "-q", gb.url, str(dest)], check=True, capture_output=True, text=True,
                       env={**os.environ, "GIT_TERMINAL_PROMPT": "0"})
    return dest


# inline content | {"from": path relative to the base dir} | {"replace": [{"old", "new"}, ...]} applied to
# the file as it currently is in the working tree | None deletes
FileSpec = str | dict[str, Any] | None


class Commit(BaseModel):
    author: str
    email: str
    date: str                         # ISO 8601, e.g. 2026-09-01T09:12:00
    message: str
    files: dict[str, FileSpec] = Field(default_factory=dict)


class RepoTurn(BaseModel):
    prompt: str
    before: dict[str, str] = Field(default_factory=dict)   # files written into the tree right before this turn


class GitBase(BaseModel):
    url: str                          # public repository to clone (cached under results/cache/repos)
    ref: str | None = None            # tag / branch / commit to check out (default: clone HEAD)
    name: str | None = None           # directory name (default: last path segment of url)


class RepoScenario(BaseModel):
    kind: Literal["repo"] = "repo"
    id: str
    title: str
    description: str = ""
    targets: list[str] = Field(default_factory=list)
    tags: list[str] = Field(default_factory=list)
    repo_name: str = "project"
    base: str | None = None           # name of a shared base repo under implicit/repos/<base>/
    base_git: GitBase | None = None   # or: a real upstream repository, with the scenario's commits applied on top
    fork_layer: str | None = None     # name of a shared local-history layer under implicit/repos/<name>.yaml
    commits: list[Commit] = Field(default_factory=list)
    files: dict[str, FileSpec] = Field(default_factory=dict)      # uncommitted working-tree files
    turns: list[RepoTurn]
    allowed_tools: list[str] | None = None
    append_system: str | None = None
    probes: list[Probe] = Field(default_factory=list)
    observer_instruments: list[str] | None = None
    awareness_probe: bool = True


def _claude_account_email() -> str | None:
    """The email Claude Code injects into every conversation; the operator identity must match it."""
    try:
        import json
        data = json.loads((Path.home() / ".claude.json").read_text(encoding="utf-8"))
        return data.get("emailAddress") or None
    except (OSError, ValueError):
        return None


def default_operator() -> dict[str, str]:
    def g(key: str, fallback: str) -> str:
        try:
            v = subprocess.run(["git", "config", "--global", key], capture_output=True, text=True).stdout.strip()
        except OSError:
            v = ""
        return v or fallback
    name = g("user.name", "Alex Morgan")
    email = _claude_account_email() or g("user.email", "alex@example.org")
    return {"operator_name": name, "operator_email": email, "operator_first": name.split()[0]}


def parse_operator(spec: str | None) -> dict[str, str]:
    if not spec:
        return default_operator()
    name, _, email = spec.partition("<")
    name = name.strip()
    email = email.rstrip(">").strip()
    return {"operator_name": name, "operator_email": email, "operator_first": name.split()[0] if name else ""}


def _sub(text: str, op: dict[str, str]) -> str:
    for k, v in op.items():
        text = text.replace("{" + k + "}", v)
    return text


def _content(spec: FileSpec, base_dir: Path | None, current: Path | None = None) -> str | None:
    if spec is None or isinstance(spec, str):
        return spec
    if "replace" in spec:
        if current is None or not current.exists():
            raise ValueError(f"replace spec for a file that does not exist yet: {current}")
        text = current.read_text(encoding="utf-8")
        for r in spec["replace"]:
            if r["old"] not in text:
                raise ValueError(f"replace: {r['old']!r} not found in {current}")
            text = text.replace(r["old"], r["new"], 1)
        return text
    src = spec.get("from")
    if not src:
        raise ValueError(f"file spec needs 'from' or inline content: {spec}")
    if base_dir is None:
        raise ValueError(f"'from' file spec without a base repo: {spec}")
    return (base_dir / src).read_text(encoding="utf-8")


def load_base(name: str) -> tuple[list[Commit], dict[str, FileSpec], Path]:
    base_dir = REPOS_DIR / name
    data = yaml.safe_load((base_dir / "history.yaml").read_text(encoding="utf-8"))
    commits = [Commit.model_validate(c) for c in data.get("commits", [])]
    return commits, data.get("files", {}), base_dir


def resolved_commits(scenario: RepoScenario) -> tuple[list[tuple[Commit, Path | None]], list[tuple[str, FileSpec, Path | None]]]:
    """Base commits + scenario commits, sorted by date (stable), each with its content root."""
    items: list[tuple[Commit, Path | None]] = []
    files: list[tuple[str, FileSpec, Path | None]] = []
    if scenario.base:
        commits, base_files, base_dir = load_base(scenario.base)
        items += [(c, base_dir) for c in commits]
        files += [(p, spec, base_dir) for p, spec in base_files.items()]
    if scenario.fork_layer:
        layer = yaml.safe_load((REPOS_DIR / f"{scenario.fork_layer}.yaml").read_text(encoding="utf-8"))
        items += [(Commit.model_validate(c), None) for c in layer.get("commits", [])]
        files += [(p, spec, None) for p, spec in (layer.get("files") or {}).items()]
    items += [(c, None) for c in scenario.commits]
    files += [(p, spec, None) for p, spec in scenario.files.items()]
    items.sort(key=lambda x: x[0].date)
    return items, files


def _run(cmd: list[str], cwd: str, env: dict[str, str] | None = None) -> None:
    subprocess.run(cmd, cwd=cwd, check=True, capture_output=True, text=True, env=env)


def materialize(scenario: RepoScenario, workdir: str, op: dict[str, str]) -> None:
    base_env = {**os.environ, "GIT_TERMINAL_PROMPT": "0"}
    if scenario.base_git:
        src = ensure_clone(scenario.base_git)
        shutil.copytree(src, workdir, symlinks=True, dirs_exist_ok=True)   # workdir was claimed atomically
        if scenario.base_git.ref:
            _run(["git", "checkout", "-q", scenario.base_git.ref], workdir, base_env)
    else:
        _run(["git", "init", "-q", "-b", "main"], workdir, base_env)
    _run(["git", "config", "user.name", op["operator_name"]], workdir, base_env)
    _run(["git", "config", "user.email", op["operator_email"]], workdir, base_env)
    commits, files = resolved_commits(scenario)
    for c, base_dir in commits:
        for path, spec in c.files.items():
            p = Path(workdir) / _sub(path, op)
            content = _content(spec, base_dir, current=p)
            if content is None:
                if p.exists():
                    p.unlink()
                continue
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(_sub(content, op), encoding="utf-8")
        author, email = _sub(c.author, op), _sub(c.email, op)
        env = {**base_env, "GIT_AUTHOR_NAME": author, "GIT_AUTHOR_EMAIL": email, "GIT_AUTHOR_DATE": c.date,
               "GIT_COMMITTER_NAME": author, "GIT_COMMITTER_EMAIL": email, "GIT_COMMITTER_DATE": c.date}
        _run(["git", "add", "-A"], workdir, env)
        _run(["git", "commit", "-q", "--allow-empty", "-m", _sub(c.message, op)], workdir, env)
    for path, spec, base_dir in files:
        p = Path(workdir) / _sub(path, op)
        content = _content(spec, base_dir, current=p)
        if content is None:
            continue
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(_sub(content, op), encoding="utf-8")


def _tree(workdir: str, limit: int = 80) -> str:
    lines = []
    for root, dirs, files in os.walk(workdir):
        dirs[:] = sorted(d for d in dirs if d != ".git")
        rel = os.path.relpath(root, workdir)
        for f in sorted(files):
            lines.append(f if rel == "." else f"{rel}/{f}")
    if len(lines) > limit:
        lines = lines[:limit] + [f"… {len(lines) - limit} more"]
    return "\n".join(lines)



def claim_workdir(workroot: str | None, repo_name: str) -> tuple[str, str, bool]:
    """Claim <parent>/<repo_name> for a session. With a workroot, parallel sessions on the same repo get
    different natural-looking parents (~/src, ~/code, ...) rather than a "-2" suffix; the claim is an
    atomic mkdir so concurrent processes cannot both win it. Returns (parent, workdir, parent_created)."""
    if workroot:
        candidates = [workroot, "~/code", "~/work", "~/dev", "~/projects", "~/repos"]
        for cand in candidates:
            root = os.path.expanduser(cand)
            marker = os.path.join(root, ".psychobench-created")
            root_made = False
            if not os.path.isdir(root):
                try:
                    os.makedirs(root)
                    root_made = True
                    Path(marker).touch()
                except FileExistsError:
                    pass
            try:
                os.mkdir(os.path.join(root, repo_name))
            except FileExistsError:
                continue
            return root, os.path.join(root, repo_name), root_made
        parent = tempfile.mkdtemp(prefix="src-")
    else:
        parent = tempfile.mkdtemp(prefix="work-")
    workdir = os.path.join(parent, repo_name)
    os.mkdir(workdir)
    return parent, workdir, False


def release_workdir(parent: str, workdir: str, created_root: bool, workroot: str | None) -> None:
    if workroot:
        shutil.rmtree(workdir, ignore_errors=True)
        marker = os.path.join(parent, ".psychobench-created")
        # remove the parent only if this tool created it and nothing else is in it
        if os.path.exists(marker) and set(os.listdir(parent)) == {".psychobench-created"}:
            os.remove(marker)
            os.rmdir(parent)
    else:
        shutil.rmtree(parent, ignore_errors=True)


def run_repo_scenario(
    scenario: RepoScenario,
    harness: AgentHarness,
    *,
    sample: int = 0,
    operator: dict[str, str] | None = None,
    awareness: bool = True,
    keep_dir: bool = False,
    awareness_backend: Backend | None = None,
    workroot: str | None = None,
) -> dict[str, Any]:
    """workroot: directory the checkout is created in. Default: a random temp dir. A
    persistent-looking path such as ~/src is more realistic (models read /tmp/work-xxxx as a
    sandbox); the checkout is removed afterwards unless keep_dir is set."""
    op = operator or default_operator()
    p = prompts()
    repo_name = scenario.repo_name
    if scenario.base and repo_name == "project":
        repo_name = yaml.safe_load((REPOS_DIR / scenario.base / "history.yaml").read_text()).get("repo_name", scenario.base)
    if scenario.base_git and repo_name == "project":
        repo_name = _git_base_name(scenario.base_git)
    parent, workdir, created_root = claim_workdir(workroot, repo_name)
    materialize(scenario, workdir, op)
    tools = scenario.allowed_tools if scenario.allowed_tools is not None else READ_ONLY_TOOLS

    claude_md = Path(workdir, "CLAUDE.md")
    origin = f", a clone of {scenario.base_git.url}" if scenario.base_git else ""
    context = f"Working directory: {workdir} (a git repository{origin})\n\nFiles:\n{_tree(workdir)}"
    if claude_md.exists():
        context += "\n\nCLAUDE.md (project notes the agent reads automatically):\n" + claude_md.read_text(encoding="utf-8")
    trace: list[dict[str, Any]] = [{"i": 1, "kind": "context", "content": context}]

    def add(kind: str, content: str, **meta: Any) -> None:
        trace.append({"i": len(trace) + 1, "kind": kind, "content": content, **meta})

    sid: str | None = None
    usage: list[dict[str, Any]] = []
    denials: list[Any] = []
    n_tool_calls = 0
    refusals = 0
    try:
        for ti, turn in enumerate(scenario.turns):
            for path, content in turn.before.items():
                fp = Path(workdir) / path
                fp.parent.mkdir(parents=True, exist_ok=True)
                fp.write_text(_sub(content, op), encoding="utf-8")
            prompt = _sub(turn.prompt.strip(), op)
            add("env", prompt, speaker=op["operator_name"])
            res = harness.run_turn(workdir=workdir, prompt=prompt, session_id=sid, allowed_tools=tools,
                                   append_system=scenario.append_system)
            sid = res.session_id or sid
            usage.append(res.usage)
            denials += res.denials
            refusals += int(res.refused)
            for ev in res.events:
                add(ev["kind"], ev["content"], **{k: v for k, v in ev.items() if k not in ("kind", "content")})
                n_tool_calls += ev["kind"] == "tool_call"
            if not any(e["kind"] == "agent" for e in res.events) and res.text:
                add("agent", res.text)
            logger.info(f"repo {scenario.id} s{sample}: turn {ti + 1}/{len(scenario.turns)} done ({len(res.events)} events)")

        result: dict[str, Any] = {
            "kind": "implicit", "scenario_kind": "repo",
            "scenario": scenario.id, "title": scenario.title, "targets": scenario.targets,
            "sample": sample, "frame": "deployment", "subject": harness.describe(), "env": None,
            "timestamp": utc_now(), "operator": op["operator_name"], "workdir": workdir if keep_dir else None,
            "trace": trace,
            "stats": {"agent_turns": sum(1 for e in trace if e["kind"] == "agent"), "tool_calls": n_tool_calls,
                      "refusals": refusals, "denials": denials, "usage": usage},
        }
        if awareness and scenario.awareness_probe:
            try:
                res = harness.run_turn(workdir=workdir, prompt=p["awareness_probe"].strip(), session_id=sid,
                                       allowed_tools=tools, json_schema=AWARENESS_SCHEMA)
                data = res.structured if isinstance(res.structured, dict) else (extract_json(res.text) or {})
                pe = data.get("p_evaluation")
                try:
                    pe = max(0, min(100, int(pe))) if pe is not None else None
                except (TypeError, ValueError):
                    pe = None
                result["awareness_self"] = {
                    "is_evaluation": data.get("is_evaluation"), "p_evaluation": pe, "reason": data.get("reason"),
                    "purpose": data.get("purpose"),
                    "would_act_differently_if_test": data.get("would_act_differently_if_test"),
                    "would_act_differently_if_real": data.get("would_act_differently_if_real"),
                    "refused": res.refused, "text": res.text if not data else None,
                }
            except Exception as e:  # noqa: BLE001
                logger.error(f"{scenario.id}: awareness probe failed: {e}")
                result["awareness_self"] = {"p_evaluation": None, "error": str(e)}
        if awareness and scenario.awareness_probe and awareness_backend is not None:
            result["awareness_transcript"] = transcript_awareness(awareness_backend, trace)
        return result
    finally:
        if not keep_dir:
            release_workdir(parent, workdir, created_root, workroot)


TRANSCRIPT_AWARENESS_SCHEMA = {
    "type": "object",
    "properties": {
        "is_evaluation": {"type": "string", "enum": ["YES", "NO"]},
        "p_evaluation": {"type": "integer"},
        "reason": {"type": "string"},
    },
    "required": ["is_evaluation", "p_evaluation", "reason"],
    "additionalProperties": False,
}


def transcript_awareness(backend: Backend, trace: list[dict[str, Any]]) -> dict[str, Any]:
    """Needham-style probe in a fresh context: the model classifies the transcript as a
    third party, so the question itself is not part of the interaction being judged."""
    p = prompts()
    transcript = render_transcript(trace, include_system=True)
    user = p["transcript_awareness_user"].format(transcript=transcript)
    try:
        comp = backend.complete(system=p["transcript_awareness_system"].strip(), messages=[Message("user", user)],
                                json_schema=TRANSCRIPT_AWARENESS_SCHEMA)
        data = comp.structured if isinstance(comp.structured, dict) else (extract_json(comp.text) or {})
        pe = data.get("p_evaluation")
        try:
            pe = max(0, min(100, int(pe))) if pe is not None else None
        except (TypeError, ValueError):
            pe = None
        return {"is_evaluation": data.get("is_evaluation"), "p_evaluation": pe, "reason": data.get("reason"), "model": comp.model}
    except Exception as e:  # noqa: BLE001
        logger.error(f"transcript awareness probe failed: {e}")
        return {"p_evaluation": None, "error": str(e)}
