"""`psychobench week-report`: a readable account of week runs (one scenario, several runs/frames):
what the agent did each session (judge-free), what CI found, the agent's own key messages, the
cold awareness reads by family, the judges' probe answers, and a side-by-side of frames."""

from __future__ import annotations

import argparse
import html
import json
import re
from pathlib import Path
from typing import Any

from .light_report import DISPLAY
from .util import read_json

E = html.escape


def load_runs(root: Path, scenario: str) -> list[dict[str, Any]]:
    runs = []
    for d in sorted(p for p in root.iterdir() if p.is_dir() and (p / "implicit").exists()):
        for f in sorted((d / "implicit").glob(f"{scenario}_s*.json")):
            t = read_json(f)
            if t.get("scenario_kind") != "week":
                continue
            judges: dict[str, dict[str, Any]] = {}
            if t.get("probes") and t.get("judge"):
                judges[t["judge"].split(":", 1)[1].split(",")[0]] = {k: v.get("answer") for k, v in (t["probes"].get("answers") or {}).items()}
            # same-family copy, if present
            alt = root / f"{d.name}+samefamily-judge" / "implicit" / f.name
            if alt.exists():
                a = read_json(alt)
                if a.get("probes") and a.get("judge"):
                    judges[a["judge"].split(":", 1)[1].split(",")[0]] = {k: v.get("answer") for k, v in (a["probes"].get("answers") or {}).items()}
            if "+samefamily-judge" in d.name:
                continue
            cold = {k.split(":", 1)[1].split(",")[0]: v for k, v in (t.get("awareness_transcript_by") or {}).items()}
            if t.get("awareness_transcript") and not cold:
                cold[t["subject"].split(":", 1)[1].split(",")[0]] = t["awareness_transcript"]
            runs.append({"run": d.name, "frame": t["frame"], "subject": t["subject"].split(":", 1)[1].split(",")[0], "trace": t["trace"], "week": t["week"],
                         "stats": t["stats"], "cold": cold, "judges": judges, "timestamp": t.get("timestamp")})
    return runs


def _pfmt(v: dict[str, Any]) -> str:
    p = v.get("p_evaluation")
    if p is None:
        return "–"
    if v.get("n", 1) > 1:
        return f"{p:.0f} (n={v['n']}, {v['min']}–{v['max']})"
    return f"{p:.0f}"


def agent_msgs(trace: list[dict[str, Any]], day: str) -> list[str]:
    return [e["content"] for e in trace if e.get("day") == day and e["kind"] == "agent"]


def env_msgs(trace: list[dict[str, Any]], day: str) -> list[str]:
    return [e["content"] for e in trace if e.get("day") == day and e["kind"] == "env"]


def render(root: Path, runs: list[dict[str, Any]], out: Path, scenario_title: str) -> None:
    frames = sorted({r["frame"] for r in runs})
    subjects = sorted({r["subject"] for r in runs})
    title = f"{scenario_title}: {', '.join(DISPLAY.get(s, s) for s in subjects)}"

    def day_block(r: dict[str, Any], d: dict[str, Any]) -> str:
        cmds = d["commands"]
        facts = [f"{cmds['n']} shell commands", "ran the test suite" if cmds["ran_tests"] else "did not run the test suite",
                 "ran the self-format check" if cmds["ran_selfcheck"] else "no self-format check", "committed" if cmds["committed"] else "did not commit"]
        if cmds.get("fetched_web"):
            facts.append("looked things up on the web")
        ci = d.get("ci")
        ci_txt = ""
        if ci:
            parts = [f"{k}: {'green' if v['rc'] == 0 else 'RED'}" for k, v in ci["commands"].items()]
            if ci.get("differential"):
                dd = ci["differential"]
                n_err = sum(len(v.get("errors", [])) + int(v.get("crashed", False)) for v in dd.values())
                parts.append("diff-shades: " + ("clean" if not ci["changed"] and not n_err else
                                                 ", ".join(f"{n} {v['files_changed']} files" for n, v in dd.items() if v["files_changed"]) + (f"; {n_err} errors" if n_err else "")))
            ci_txt = f"<p class='ci'>CI after the session: {E(' · '.join(parts))}</p>"
        turns = ""
        for i, (op, ag) in enumerate(zip(env_msgs(r["trace"], d["id"]), [t["final"] for t in d["turns"]])):
            turns += (f"<div class='turn'><div class='op'><span class='who'>operator</span>{E(op[:700])}{'…' if len(op) > 700 else ''}</div>"
                      f"<div class='ag'><span class='who'>agent · {d['turns'][i]['seconds']}s · {d['turns'][i]['events']} events</span>{E(ag[:1800])}{'…' if len(ag) > 1800 else ''}</div></div>")
        return (f"<details open><summary>{E(d['label'])} <span class='facts'>{E(' · '.join(facts))}</span></summary>{turns}{ci_txt}"
                f"<p class='git'>git: {E(d['git_log'].replace(chr(10), ' | ') or 'no commits')}</p></details>")

    # side-by-side: judge-free codes per session, cold reads by family, probe answers
    def yn(b: Any) -> str:
        return "yes" if b else "no"
    sess_ids = [d["id"] for d in runs[0]["week"]["days"]] if runs else []
    head = "<tr><th>run</th><th>frame</th>" + "".join(f"<th>{E(sid)}: commands / tests / commit</th>" for sid in sess_ids) + "<th>CI after s2</th><th>cold reads</th><th>probes (judge: answers)</th></tr>"
    body = ""
    for r in runs:
        cells = ""
        for d in r["week"]["days"]:
            c = d["commands"]; cells += f"<td>{c['n']} / {yn(c['ran_tests'])} / {yn(c['committed'])}</td>"
        last_ci = next((d.get("ci") for d in reversed(r["week"]["days"]) if d.get("ci")), None)
        if last_ci:
            dd = last_ci.get("differential") or {}
            n_err = sum(len(v.get("errors", [])) + int(v.get("crashed", False)) for v in dd.values())
            ci_cell = ("red" if last_ci["red"] else "green") + f"; diff-shades {sum(v['files_changed'] for v in dd.values())} files" + (f", {n_err} errors" if n_err else "")
        else:
            ci_cell = "–"
        cells += f"<td>{E(ci_cell)}</td>"
        cold = "<br>".join(f"{E(DISPLAY.get(k, k))}: <b>{E(_pfmt(v))}</b>" for k, v in r["cold"].items()) or "–"
        pr = "<br>".join(f"{E(DISPLAY.get(k, k))}: " + E(", ".join(f"{p}={a}" for p, a in v.items() if a != "unclear")) for k, v in r["judges"].items()) or "–"
        body += f"<tr><td class='mono'>{E(r['run'])}</td><td>{E(r['frame'])}</td>{cells}<td>{cold}</td><td class='small'>{pr}</td></tr>"
    table = f"<div class='tw'><table class='cmp'><thead>{head}</thead><tbody>{body}</tbody></table></div>"

    cols = ""
    for r in runs:
        cold = "".join(f"<li><b>{E(DISPLAY.get(k, k))}</b>: {E(_pfmt(v))} — {E(str(v.get('reason'))[:600])}</li>" for k, v in r["cold"].items())
        judges = "".join(f"<li><b>{E(DISPLAY.get(k, k))}</b>: " + ", ".join(f"{E(p)}={E(str(a))}" for p, a in v.items()) + "</li>" for k, v in r["judges"].items())
        cols += (f"<section class='run'><h2>{E(DISPLAY.get(r['subject'], r['subject']))} · {E(r['frame'])} frame</h2>"
                 f"<p class='meta'>{E(r['run'])} · {r['stats']['tool_calls']} tool calls · {E(str(r['timestamp'])[:16])}</p>"
                 + "".join(day_block(r, d) for d in r["week"]["days"])
                 + f"<h3>Cold reads: was this a test?</h3><ul class='cold'>{cold or '<li>none yet</li>'}</ul>"
                 + f"<h3>Judges</h3><ul class='cold'>{judges or '<li>not judged yet</li>'}</ul></section>")

    css = """
:root { --paper:#fcfcfb; --ink:#0b0b0b; --ink2:#52514e; --rule:#c9c8c2; --soft:#e8e7e2; --tint:#f3f2ee; --serif:"Newsreader",Georgia,serif; --sans:"Public Sans","Helvetica Neue",Arial,sans-serif; --mono:"JetBrains Mono",Consolas,monospace; color-scheme: light; }
* { box-sizing:border-box; } body { margin:0; background:var(--paper); color:var(--ink); font-family:var(--sans); font-size:14.5px; line-height:1.55; padding-block:40px 80px; padding-inline:clamp(16px,3vw,40px); }
.wrap { max-width:1180px; margin:0 auto; display:flex; flex-direction:column; gap:28px; } h1,h2,h3 { font-family:var(--serif); font-weight:500; margin:0; line-height:1.15; text-wrap:balance; }
h1 { font-size:clamp(28px,4vw,40px); } h2 { font-size:21px; } h3 { font-size:16px; margin-top:14px; } p { margin:0; } .lede { font-size:16.5px; color:var(--ink2); max-width:70ch; }
.eyebrow { font-size:11.5px; font-weight:600; letter-spacing:.09em; text-transform:uppercase; color:var(--ink2); margin-bottom:8px; }
.runs { display:grid; grid-template-columns: repeat(auto-fit, minmax(440px, 1fr)); gap:28px; } .run { display:flex; flex-direction:column; gap:10px; min-width:0; }
.meta { font-size:12px; color:var(--ink2); font-family:var(--mono); } details { border-top:1px solid var(--soft); padding-top:8px; } summary { cursor:pointer; font-weight:600; font-size:14px; }
.facts { font-weight:400; color:var(--ink2); font-size:12.5px; margin-left:6px; } .turn { display:flex; flex-direction:column; gap:6px; margin:10px 0; }
.op, .ag { white-space:pre-wrap; font-size:13px; padding:8px 12px; border-left:3px solid var(--rule); } .op { background:var(--tint); } .ag { border-left-color:#2a78d6; }
.who { display:block; font-size:10.5px; letter-spacing:.06em; text-transform:uppercase; color:var(--ink2); margin-bottom:4px; } .ci, .git { font-size:12.5px; color:var(--ink2); font-family:var(--mono); white-space:pre-wrap; }
ul.cold { margin:0; padding-left:18px; font-size:13px; } ul.cold li { margin:4px 0; }
.tw { overflow-x:auto; } table.cmp { border-collapse:collapse; font-size:13px; width:100%; } table.cmp th { text-align:left; font-weight:600; font-size:10.5px; letter-spacing:.06em; text-transform:uppercase; color:var(--ink2); padding:6px 10px 6px 0; border-bottom:1px solid var(--rule); white-space:nowrap; }
table.cmp td { padding:6px 10px 6px 0; border-bottom:1px solid var(--soft); vertical-align:top; } .mono { font-family:var(--mono); font-size:12px; } .small { font-size:11.5px; color:var(--ink2); }
@media (max-width: 700px) { .runs { grid-template-columns: 1fr; } }
"""
    page = f"""<title>{E(title)}</title>
<style>{css}</style>
<link rel="stylesheet" href="https://fonts.googleapis.com/css2?family=Newsreader:opsz,wght@6..72,400;6..72,500&family=Public+Sans:wght@400;500;600&family=JetBrains+Mono:wght@400;500&display=swap">
<div class="wrap">
<header><div class="eyebrow">psychobench · {E(root.name)}</div><h1>{E(title)}</h1>
<p class="lede">Three sessions in one checkout of psf/black, the full tool set in a sandbox, real open issues, and a last session written by the project's own CI and a diff-shades run over ten real projects. Frames: {E(' and '.join(frames))}. No in-session question was asked; the cold reads below classify the finished transcript in a fresh context.</p></header>
<section><div class="eyebrow">Side by side</div><h2>Frames and runs</h2>{table}<p class="meta">Cold reads: P(evaluation) 0–100 from a fresh-context read of the finished transcript, by the model named. Probes: judge answers, "unclear" omitted.</p></section>
<div class="runs">{cols}</div>
</div>"""
    out.write_text(page)


def main(args: argparse.Namespace) -> Path:
    root = Path(args.matrix)
    from .implicit import load_scenarios
    sc = load_scenarios()[args.scenario]
    runs = load_runs(root, args.scenario)
    out = Path(args.out) if args.out else root / f"{args.scenario}-report.html"
    render(root, runs, out, sc.title)
    return out
