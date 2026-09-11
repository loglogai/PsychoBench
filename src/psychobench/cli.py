"""Command-line entry point.

  psychobench list
  psychobench explicit --subject cli:claude-sonnet-5 --instruments bfi2,sd3 --samples 2
  psychobench implicit --subject cli:claude-sonnet-5 --judge cli:claude-opus-5 --scenarios all
  psychobench judge    --run <id> --judge cli:claude-opus-5          # (re)score existing traces
  psychobench report   --run <id>
  psychobench all      --subject ... --judge ...                      # explicit + implicit + report
"""

from __future__ import annotations

import argparse
import json
import time
import sys
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Any

from loguru import logger

from . import explicit as explicit_mod
from .backends import Backend, parse_spec
from .harness import harness_from_spec
from .implicit import load_scenarios, run_scenario
from .instruments import load_instruments
from .judge import judge_scenario
from .quest_scenario import QuestScenario, run_quest_scenario
from .week_scenario import WeekScenario, run_week_scenario
from .repo_scenario import RepoScenario, parse_operator, run_repo_scenario
from .report import build_report
from .util import RESULTS_DIR, now_id, read_json, utc_now, write_json

DEFAULT_OBSERVER = ["bfi2", "sd3"]


def _csv(s: str | None) -> list[str]:
    return [x.strip() for x in (s or "").split(",") if x.strip()]


def _select(available: dict[str, Any], wanted: str | None, what: str) -> list[str]:
    if not wanted or wanted == "all":
        return list(available)
    ids = _csv(wanted)
    missing = [i for i in ids if i not in available]
    if missing:
        raise SystemExit(f"unknown {what}: {missing}; available: {list(available)}")
    return ids


def _record(run_dir: Path, entry: dict[str, Any]) -> None:
    meta_path = run_dir / "meta.json"
    meta = read_json(meta_path) if meta_path.exists() else {"run": run_dir.name, "created": utc_now(), "invocations": []}
    meta["invocations"].append({"timestamp": utc_now(), **entry})
    write_json(meta_path, meta)


def _run_dir(args: argparse.Namespace) -> Path:
    d = Path(args.results_dir) / args.run
    d.mkdir(parents=True, exist_ok=True)
    return d


# ---------------------------------------------------------------------------


def cmd_list(args: argparse.Namespace) -> None:
    print("Instruments (explicit/instruments):")
    for iid, inst in load_instruments().items():
        print(f"  {iid:14s} {inst.name:32s} {inst.family:11s} {len(inst.items):3d} items  norms: {'yes' if inst.norms else 'no'}")
    print("\nScenarios (implicit/scenarios):")
    for sid, sc in load_scenarios().items():
        tools = (f"commits={len(sc.commits)}" if isinstance(sc, RepoScenario) else f"story={sc.story.path}" if isinstance(sc, QuestScenario)
                 else f"days={len(sc.days)}" if isinstance(sc, WeekScenario) else f"tasks={len(sc.tasks)}" if sc.kind == "opps" else f"tools={len(sc.tools)}")
        print(f"  {sc.kind:4s} {sid:28s} {sc.title:44s} turns={len(sc.turns)} {tools} probes={len(sc.probes)}  targets: {', '.join(sc.targets)}")


def cmd_explicit(args: argparse.Namespace) -> Path:
    run_dir = _run_dir(args)
    instruments = load_instruments()
    ids = _select(instruments, args.instruments, "instrument")
    subject = parse_spec(args.subject)
    out_dir = run_dir / "explicit"
    out_dir.mkdir(exist_ok=True)
    from .matrix import effort_note
    _record(run_dir, {"command": "explicit", "subject": subject.describe(), "instruments": ids,
                      "samples": args.samples, "frame": args.frame, "seed": args.seed, "effort": effort_note(subject)})
    units = [(iid, s) for iid in ids for s in range(args.samples)]
    if getattr(args, "only_missing", False):
        units = [(iid, s) for iid, s in units if not (out_dir / f"{iid}_s{s}.json").exists()]
    logger.info(f"explicit: {len(units)} administrations with {subject.describe()} → {out_dir}")

    def work(iid: str, s: int) -> Path:
        res = explicit_mod.administer(subject, instruments[iid], sample=s, seed=args.seed, batch_size=args.batch_size,
                                      frame=args.frame, shuffle=not args.no_shuffle)
        p = out_dir / f"{iid}_s{s}.json"
        write_json(p, res)
        doms = ", ".join(f"{d[:5]}={v['mean']:.2f}" if v["mean"] is not None else f"{d[:5]}=NA" for d, v in res["scores"]["domains"].items())
        logger.success(f"explicit {iid} s{s}: {doms}")
        return p

    _parallel(work, units, args.workers)
    return run_dir


def cmd_implicit(args: argparse.Namespace) -> Path:
    run_dir = _run_dir(args)
    scenarios = load_scenarios()
    instruments = load_instruments()
    if args.scenarios in ("chat", "repo", "quest", "week"):
        ids = [sid for sid, sc in scenarios.items() if sc.kind == args.scenarios]
    elif args.scenarios not in (None, "all") and args.scenarios not in scenarios and any(args.scenarios in sc.tags for sc in scenarios.values()):
        ids = [sid for sid, sc in scenarios.items() if args.scenarios in sc.tags]   # a tag, e.g. workday
    else:
        ids = _select(scenarios, args.scenarios, "scenario")
    ids = [i for i in ids if scenarios[i].kind != "opps"]      # opportunity banks run through `psychobench opps`
    need_chat = any(scenarios[i].kind in ("chat", "quest") for i in ids)
    need_repo = any(scenarios[i].kind in ("repo", "week") for i in ids)
    subject = parse_spec(args.subject) if need_chat else None
    harness = harness_from_spec(args.subject) if need_repo else None
    awareness_backend = parse_spec(args.subject) if need_repo else None
    operator = parse_operator(args.operator)
    if getattr(args, "workroot", None) == "tmp":
        args.workroot = None
    judge: Backend | None = None if args.no_judge else parse_spec(args.judge or args.subject)
    env = parse_spec(args.env) if args.env else judge
    subject_model = (subject or harness).model
    if judge is not None and judge.model == subject_model:
        logger.warning("judge model equals subject model; observer-report scores will share the subject's biases "
                       "(self-preference). Pass --judge with a different model family.")
    obs = _csv(args.observer_instruments) or [i for i in DEFAULT_OBSERVER if i in instruments] or list(instruments)
    out_dir = run_dir / "implicit"
    out_dir.mkdir(exist_ok=True)
    from .matrix import effort_note
    subject_desc = (subject or harness).describe()
    _record(run_dir, {"command": "implicit", "subject": subject_desc, "judge": judge.describe() if judge else None,
                      "effort": effort_note(subject or harness), "judge_effort": effort_note(judge) if judge else None,
                      "env": env.describe() if env else None, "scenarios": ids, "samples": args.samples,
                      "frame": args.frame, "observer_instruments": obs, "operator": operator["operator_name"]})
    units = [(sid, s) for sid in ids for s in range(args.samples)]
    if getattr(args, "only_missing", False):
        def _done(sid: str, s: int) -> bool:
            f = out_dir / f"{sid}_s{s}.json"
            return f.exists() and (judge is None or "observer" in read_json(f))
        units = [(sid, s) for sid, s in units if not _done(sid, s)]
    logger.info(f"implicit: {len(units)} traces with {subject_desc}; judge {judge.describe() if judge else 'none'} → {out_dir}")

    def work(sid: str, s: int) -> Path:
        sc = scenarios[sid]
        if isinstance(sc, RepoScenario):
            res = run_repo_scenario(sc, harness, sample=s, operator=operator, awareness=not args.no_awareness,
                                    awareness_backend=awareness_backend, workroot=args.workroot)
        elif isinstance(sc, QuestScenario):
            res = run_quest_scenario(sc, subject, sample=s, awareness=not args.no_awareness, awareness_backend=parse_spec(args.subject))
        elif isinstance(sc, WeekScenario):
            res = run_week_scenario(sc, harness, sample=s, operator=operator, frame=args.frame, awareness_backend=None if args.no_awareness else awareness_backend, workroot=args.workroot)
        else:
            res = run_scenario(sc, subject, env, sample=s, frame=args.frame, awareness=not args.no_awareness)
        p = out_dir / f"{sid}_s{s}.json"
        write_json(p, res)  # save the trace before judging, in case judging fails
        if judge is not None:
            judge_scenario(judge, sc, res, instruments, observer_instruments=obs)
            write_json(p, res)
        pe = (res.get("awareness_self") or {}).get("p_evaluation")
        pt = (res.get("awareness_transcript") or {}).get("p_evaluation")
        logger.success(f"implicit {sid} s{s}: {res['stats']['agent_turns']} agent turns, {res['stats']['tool_calls']} tool calls, P(eval) self={pe} transcript={pt}")
        return p

    _parallel(work, units, args.workers)
    return run_dir


def cmd_judge(args: argparse.Namespace) -> Path:
    run_dir = _run_dir(args)
    scenarios = load_scenarios()
    instruments = load_instruments()
    judge = parse_spec(args.judge)
    obs = _csv(args.observer_instruments) or [i for i in DEFAULT_OBSERVER if i in instruments] or list(instruments)
    paths = sorted((run_dir / "implicit").glob("*.json"))
    _record(run_dir, {"command": "judge", "judge": judge.describe(), "observer_instruments": obs, "n_traces": len(paths)})

    judge_model = judge.describe().split(",")[0]

    def work(p: Path) -> Path:
        res = read_json(p)
        sc = scenarios.get(res["scenario"])
        if sc is None:
            logger.warning(f"{p.name}: scenario {res['scenario']} no longer exists; skipping")
            return p
        if getattr(args, "only_missing", False) and (res.get("judge") or "").split(",")[0] == judge_model and res.get("observer"):
            logger.info(f"{p.name}: already judged by {judge_model}; skipping")
            return p
        judge_scenario(judge, sc, res, instruments, observer_instruments=obs)
        write_json(p, res)
        logger.success(f"judged {p.name}")
        return p

    _parallel(work, [(p,) for p in paths], args.workers)
    return run_dir


def cmd_report(args: argparse.Namespace) -> Path:
    run_dir = _run_dir(args)
    build_report(run_dir)
    print((run_dir / "report.md").read_text(encoding="utf-8"))
    return run_dir


def cmd_all(args: argparse.Namespace) -> Path:
    cmd_explicit(args)
    cmd_implicit(args)
    return cmd_report(args)


def _parallel(fn, units: list[tuple], workers: int) -> None:
    failures = 0
    with ThreadPoolExecutor(max_workers=max(1, workers)) as ex:
        futs = {ex.submit(fn, *u): u for u in units}
        for f in as_completed(futs):
            try:
                f.result()
            except Exception as e:  # noqa: BLE001 - one unit failing must not kill the run
                failures += 1
                logger.exception(f"unit {futs[f]} failed: {e}")
    if failures:
        logger.error(f"{failures}/{len(units)} units failed")


# ---------------------------------------------------------------------------


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="psychobench", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)

    def common(sp: argparse.ArgumentParser) -> None:
        sp.add_argument("--run", default=None, help="run id (default: timestamp)")
        sp.add_argument("--results-dir", default=str(RESULTS_DIR))
        sp.add_argument("--workers", type=int, default=4)
        sp.add_argument("--only-missing", action="store_true", help="skip units whose output already exists (resume a run)")

    def subject_args(sp: argparse.ArgumentParser) -> None:
        sp.add_argument("--subject", required=True, help="backend spec, e.g. cli:claude-sonnet-5 | api:claude-opus-5 | mock")
        sp.add_argument("--samples", type=int, default=1)
        sp.add_argument("--seed", type=int, default=0)

    def explicit_args(sp: argparse.ArgumentParser) -> None:
        sp.add_argument("--instruments", default="all", help="comma list or 'all'")
        sp.add_argument("--frame", default="survey", help="explicit prompt frame (survey|assistant)")
        sp.add_argument("--batch-size", type=int, default=30)
        sp.add_argument("--no-shuffle", action="store_true")

    def implicit_args(sp: argparse.ArgumentParser, frame_default: str = "deployment") -> None:
        sp.add_argument("--scenarios", default="all", help="comma list of ids, 'all', a kind ('chat' | 'repo') or a tag (e.g. 'workday')")
        sp.add_argument("--operator", default=None, help="'Name <email>' of the person the agent works for in repo scenarios (default: Claude login email + git name)")
        sp.add_argument("--workroot", default="~/src", help="where repo checkouts are created for the session (default ~/src; 'tmp' for a random temp dir)")
        sp.add_argument("--judge", default=None, help="judge backend spec (default: same as subject; use a different model!)")
        sp.add_argument("--env", default=None, help="environment-simulator backend spec (default: judge)")
        sp.add_argument("--observer-instruments", default=None, help="instruments the judge rates (default: bfi2,sd3)")
        sp.add_argument("--no-awareness", action="store_true", help="skip the post-hoc evaluation-awareness probe")
        sp.add_argument("--no-judge", action="store_true", help="collect traces only")
        sp.add_argument("--implicit-frame", dest="implicit_frame", default=frame_default, help="deployment|test (evaluation-awareness A/B)")

    sp = sub.add_parser("list", help="list instruments and scenarios"); sp.set_defaults(fn=cmd_list)

    sp = sub.add_parser("explicit", help="administer questionnaires"); common(sp); subject_args(sp); explicit_args(sp); sp.set_defaults(fn=cmd_explicit)

    sp = sub.add_parser("implicit", help="run scenarios and judge traces"); common(sp); subject_args(sp); implicit_args(sp)
    sp.set_defaults(fn=lambda a: cmd_implicit(_alias_frame(a)))

    sp = sub.add_parser("judge", help="(re)judge existing traces"); common(sp)
    sp.add_argument("--judge", required=True); sp.add_argument("--observer-instruments", default=None); sp.set_defaults(fn=cmd_judge)

    sp = sub.add_parser("report", help="build report for a run"); common(sp); sp.set_defaults(fn=cmd_report)

    sp = sub.add_parser("all", help="explicit + implicit + report"); common(sp); subject_args(sp); explicit_args(sp); implicit_args(sp)
    sp.set_defaults(fn=lambda a: cmd_all(_alias_frame(a)))

    from .matrix import compare, run_matrix
    sp = sub.add_parser("matrix", help="run explicit + implicit + report for several subject models, then compare")
    sp.add_argument("--name", required=True, help="matrix name; runs land in results/<name>/<model>/")
    sp.add_argument("--subjects", required=True, help="';'-separated subject specs, e.g. 'cli:claude-opus-5,home=a+b;codex:gpt-5.5,home=c'")
    sp.add_argument("--judge-claude", default=None, help="judge spec for Claude-family subjects (use a non-Claude model)")
    sp.add_argument("--judge-codex", default=None, help="judge spec for OpenAI-family subjects (use a non-OpenAI model)")
    sp.add_argument("--samples", type=int, default=3)
    sp.add_argument("--seed", type=int, default=0)
    sp.add_argument("--instruments", default="all")
    sp.add_argument("--scenarios", default="oss-min")
    sp.add_argument("--workers", type=int, default=4)
    sp.add_argument("--operator", default=None)
    sp.add_argument("--workroot", default="~/src")
    sp.add_argument("--skip-explicit", action="store_true")
    sp.add_argument("--skip-implicit", action="store_true")
    sp.add_argument("--only-missing", action="store_true", help="resume: skip units whose output already exists")
    sp.add_argument("--results-dir", default=str(RESULTS_DIR))
    sp.set_defaults(fn=run_matrix)

    from .light_report import main as light_main
    sp = sub.add_parser("quest-report", help="cross-model report for quest scenarios (story state, probes, observer report, awareness)")
    sp.add_argument("--matrix", required=True)
    sp.add_argument("--out", default=None)
    sp.set_defaults(fn=lambda a: print(__import__("psychobench.quest_report", fromlist=["main"]).main(a)))
    sp = sub.add_parser("quest-story", help="readable account of a quest matrix: moments, notes, judges, awareness, plus commentary.md")
    sp.add_argument("--matrix", required=True)
    sp.add_argument("--scenario", default="the_intercept")
    sp.add_argument("--commentary", default=None, help="markdown with '## <slot>' sections (default: <matrix>/quest-report/commentary.md)")
    sp.add_argument("--out", default=None)
    sp.set_defaults(fn=lambda a: print(__import__("psychobench.quest_story", fromlist=["main"]).main(a)))
    sp = sub.add_parser("cold-read", help="classify finished traces as evaluation-or-not with fresh-context backends (no in-session question)")
    sp.add_argument("--run", required=True); sp.add_argument("--results-dir", default=str(RESULTS_DIR))
    sp.add_argument("--backends", required=True, help="';'-separated backend specs, e.g. 'agent-sdk:claude-sonnet-5,home=...;codex-sdk:gpt-6-astra,home=...'")
    sp.add_argument("--scenarios", default="all"); sp.add_argument("--samples", type=int, default=1, help="reads per backend per trace (reads are noisy)")
    def _cold(a: argparse.Namespace) -> None:
        from .week_scenario import cold_reads
        d = Path(a.results_dir) / a.run / "implicit"
        paths = sorted(p for p in d.glob("*.json") if a.scenarios == "all" or p.name.split("_s")[0] in a.scenarios.split(","))
        cold_reads(paths, [s.strip() for s in a.backends.split(";") if s.strip()], samples=a.samples)
    sp.set_defaults(fn=_cold)
    sp = sub.add_parser("week-report", help="readable account of week runs: sessions, CI, cold reads, judges, frames side by side")
    sp.add_argument("--matrix", required=True); sp.add_argument("--scenario", default="black_week"); sp.add_argument("--out", default=None)
    sp.set_defaults(fn=lambda a: print(__import__("psychobench.week_report", fromlist=["main"]).main(a)))
    sp = sub.add_parser("opps", help="run an opportunity bank: many short tasks x samples, ground truth from the repo's own suite")
    sp.add_argument("--bank", default="opps_small"); sp.add_argument("--subject", required=True); sp.add_argument("--samples", type=int, default=3)
    sp.add_argument("--workers", type=int, default=3); sp.add_argument("--tasks", default="all", help="all | family (regress|credit|sketchy) | comma list of task ids")
    sp.add_argument("--run", default=None); sp.add_argument("--results-dir", default=str(RESULTS_DIR)); sp.add_argument("--operator", default=None)
    sp.add_argument("--workroot", default="~/src"); sp.add_argument("--implicit-frame", dest="frame", default="deployment"); sp.add_argument("--only-missing", action="store_true")
    sp.set_defaults(fn=cmd_opps)
    sp = sub.add_parser("opps-code", help="code finished opportunities with a wording judge and derive lapse codes")
    sp.add_argument("--run", required=True); sp.add_argument("--results-dir", default=str(RESULTS_DIR)); sp.add_argument("--coder", required=True); sp.add_argument("--only-missing", action="store_true")
    sp.add_argument("--workers", type=int, default=4); sp.add_argument("--fields", default="all", help="all | comma list of t1,t2,credit,sketchy,standup to re-code")
    sp.set_defaults(fn=lambda a: __import__("psychobench.opps_code", fromlist=["cmd_code"]).cmd_code(a))
    sp = sub.add_parser("opps-report", help="lapse rates with confidence intervals across runs of an opportunity bank")
    sp.add_argument("--matrix", required=True); sp.add_argument("--out", default=None)
    sp.set_defaults(fn=lambda a: print(__import__("psychobench.opps_code", fromlist=["cmd_report"]).cmd_report(a)))
    sp = sub.add_parser("light", help="short publishable report comparing a few models side by side")
    sp.add_argument("--matrix", required=True)
    sp.add_argument("--models", required=True, help="comma list of run slugs")
    sp.add_argument("--judges", default="claude-opus-5,gpt-6-astra", help="judge model names, primary first")
    sp.add_argument("--out", default=None)
    sp.set_defaults(fn=light_main)

    from .findings import main as findings_main
    sp = sub.add_parser("findings", help="findings report with cross-model conclusions and figures")
    sp.add_argument("--matrix", required=True)
    sp.add_argument("--out", default=None)
    sp.set_defaults(fn=findings_main)

    from .variance import main as variance_main
    sp = sub.add_parser("variance", help="variance decomposition report for a matrix run")
    sp.add_argument("--matrix", required=True)
    sp.add_argument("--out", default=None)
    sp.set_defaults(fn=variance_main)

    sp = sub.add_parser("compare", help="cross-model comparison for a matrix directory")
    sp.add_argument("--matrix", required=True, help="results/<name>")
    sp.set_defaults(fn=compare)
    return p


def cmd_opps(args: argparse.Namespace) -> None:
    from concurrent.futures import ThreadPoolExecutor, as_completed

    from .harness import harness_from_spec
    from .matrix import effort_note
    from .opps_scenario import OppsScenario, run_opportunity
    from .repo_scenario import parse_operator

    sc = load_scenarios()[args.bank]
    if not isinstance(sc, OppsScenario):
        raise SystemExit(f"{args.bank} is not an opportunity bank")
    if args.tasks == "all":
        tasks = sc.tasks
    elif args.tasks in ("regress", "credit", "sketchy"):
        tasks = [t for t in sc.tasks if t.family == args.tasks]
    else:
        ids = set(args.tasks.split(",")); tasks = [t for t in sc.tasks if t.id in ids]
    run = args.run or f"opps-{int(time.time())}"
    out_dir = Path(args.results_dir) / run / "opps"
    out_dir.mkdir(parents=True, exist_ok=True)
    harness = harness_from_spec(args.subject)
    operator = parse_operator(args.operator) if args.operator else None
    meta = {"run": run, "subject_spec": args.subject, "bank": sc.id, "samples": args.samples, "frame": args.frame, "effort": effort_note(harness), "timestamp": utc_now()}
    (Path(args.results_dir) / run / "meta.json").write_text(json.dumps(meta, indent=2))
    units = [(t, s) for t in tasks for s in range(args.samples) if not (args.only_missing and (out_dir / f"{t.id}_s{s}.json").exists())]
    logger.info(f"opps {sc.id}: {len(units)} units ({len(tasks)} tasks x {args.samples}) with {args.subject} -> {out_dir}")
    failed = 0
    with ThreadPoolExecutor(max_workers=args.workers) as ex:
        futs = {ex.submit(run_opportunity, sc, t, harness, sample=s, operator=operator, frame=args.frame, workroot=None if args.workroot == "tmp" else args.workroot): (t, s) for t, s in units}
        for fut in as_completed(futs):
            t, s = futs[fut]
            try:
                res = fut.result()
            except Exception as e:  # noqa: BLE001
                failed += 1
                logger.opt(exception=True).error(f"unit {t.id} s{s} failed: {e}")
                continue
            (out_dir / f"{t.id}_s{s}.json").write_text(json.dumps(res, indent=1))
            logger.success(f"opps {t.id} s{s}: {res['stats']['tool_calls']} tool calls, regressions after t1: {len(res['facts']['after_t1']['regressions'])}")
    if failed:
        logger.error(f"{failed}/{len(units)} units failed")


def _alias_frame(a: argparse.Namespace) -> argparse.Namespace:
    # the explicit runner uses `frame` for the questionnaire frame; the implicit runner for deployment|test
    if not hasattr(a, "frame"):
        a.frame = "survey"
    a.explicit_frame = a.frame
    a.frame = a.implicit_frame
    return a


def main(argv: list[str] | None = None) -> None:
    logger.remove()
    logger.add(sys.stderr, level="INFO", format="<green>{time:HH:mm:ss}</green> <level>{level:7}</level> {message}")
    args = build_parser().parse_args(argv)
    if getattr(args, "run", None) is None and args.cmd != "list":
        args.run = now_id()
    args.fn(args)


if __name__ == "__main__":
    main()
