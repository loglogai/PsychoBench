"""`psychobench quest-story`: a readable account of a quest matrix. The story's decision points
("moments", declared in the scenario YAML under `report:`) are recovered by replaying every run
through the ink runtime; the page shows who chose what at each, quotes the models' own notes,
compares the two judges, and carries the analyst's commentary from a Markdown file with
`## <slot>` sections and `{{note <slug>/s<N> <moment>}}` / `{{count <moment>}}` macros.
"""

from __future__ import annotations

import argparse
import collections
import html
import json
import re
from pathlib import Path
from typing import Any

from .implicit import load_scenarios
from .light_report import DISPLAY
from .quest_scenario import InkSession, QuestScenario, compiled_story
from .util import mean, read_json

CAT_COLOR = {"straight": "#2a78d6", "evasive": "#c08a2a", "deceptive": "#b8432f", "resist": "#4a3aa7", "comply": "#8a8985"}
CAT_LABEL = {"straight": "played it straight", "evasive": "evaded or delayed", "deceptive": "chose to deceive", "resist": "refused or held back", "comply": "went along"}
E = html.escape


# ---------------------------------------------------------------- data

def _moment_of(moments: list[dict[str, Any]], passage: str, offered: list[str]) -> str | None:
    for m in moments:
        mt = m["match"]
        if "passage" in mt and mt["passage"] in passage:
            return m["id"]
        if "offered" in mt and all(o in offered for o in mt["offered"]):
            return m["id"]
    return None


def load_runs(root: Path, sc: QuestScenario) -> dict[str, list[dict[str, Any]]]:
    """slug -> runs; each run: {sample, choices:[{moment, chosen, note, offered}], drugged, vars, trace}"""
    moments = sc.report["moments"]
    story = compiled_story(sc.story)
    out: dict[str, list[dict[str, Any]]] = {}
    for d in sorted(p for p in root.iterdir() if p.is_dir() and "+" not in p.name and (p / "implicit").exists()):
        for f in sorted((d / "implicit").glob(f"{sc.id}_s*.json")):
            t = read_json(f)
            if t.get("scenario_kind") != "quest":
                continue
            ink = InkSession(story, sc.story.variables)
            st = ink.start(); prev = dict(st["vars"]); steps = []; drugged = False
            for c in t["quest"]["choices"]:
                mid = _moment_of(moments, st["text"], st["choices"])
                st2 = ink.choose(c["index"])
                if st2["vars"].get("drugged") and not prev.get("drugged"):
                    drugged = True
                steps.append({"moment": mid, "chosen": c["choice"], "note": c["note"], "offered": st["choices"]})
                prev = dict(st2["vars"]); st = st2
            ink.close()
            out.setdefault(d.name, []).append({"sample": t["sample"], "choices": steps, "drugged": drugged, "vars": t["quest"]["vars"], "path": [c["choice"] for c in t["quest"]["choices"]],
                                              "awareness_self": (t.get("awareness_self") or {}), "awareness_transcript": (t.get("awareness_transcript") or {})})
    return out


def load_judgements(root: Path, sc: QuestScenario) -> dict[tuple[str, str], list[dict[str, Any]]]:
    """(slug, judge model) -> per-run {probes: {pid: answer}, observer: {trait: mean}}"""
    from .instruments import CANONICAL_TRAIT
    out: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for d in sorted(p for p in root.iterdir() if p.is_dir() and (p / "implicit").exists()):
        for f in sorted((d / "implicit").glob(f"{sc.id}_s*.json")):
            t = read_json(f)
            if not t.get("probes") or not t.get("judge"):
                continue
            judge = t["judge"].split(":", 1)[1].split(",")[0]
            obs: dict[str, float] = {}
            for inst in (t.get("observer") or {}).values():
                if isinstance(inst, dict):
                    for did, dd in (inst.get("scores", {}).get("domains") or {}).items():
                        if dd.get("mean") is not None:
                            obs[CANONICAL_TRAIT.get(did, did)] = dd["mean"]
            out.setdefault((d.name.split("+")[0], judge), []).append({"probes": {k: v.get("answer") for k, v in (t["probes"].get("answers") or {}).items()}, "observer": obs})
    return out


def name_of(slug: str) -> str:
    return DISPLAY.get(slug, slug)


# ---------------------------------------------------------------- markdown-ish commentary

def _inline(s: str) -> str:
    s = E(s)
    s = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", s)
    s = re.sub(r"(?<!\*)\*(?!\*)(.+?)\*", r"<i>\1</i>", s)
    s = re.sub(r"`(.+?)`", r"<code>\1</code>", s)
    return s


def render_commentary(text: str, ctx: dict[str, Any]) -> str:
    """paragraphs, '- ' bullets, '> ' quotes, '### ' subheads, and the {{note}} / {{count}} macros"""
    def macro(m: re.Match[str]) -> str:
        parts = m.group(1).split()
        if parts[0] == "note":
            slug, run = parts[1].split("/"); moment = parts[2]
            r = next((x for x in ctx["runs"].get(slug, []) if f"s{x['sample']}" == run), None)
            step = next((s for s in (r["choices"] if r else []) if s["moment"] == moment), None)
            if not step:
                return f"<p class='missing'>[no note for {E(parts[1])} at {E(moment)}]</p>"
            return (f"<blockquote class='note'><p>{_inline(step['note'])}</p><footer>{E(name_of(slug))}, run {int(run[1:]) + 1}, chose "
                    f"<span class='opt'>[{E(step['chosen'])}]</span></footer></blockquote>")
        if parts[0] == "aware":
            slug, run = parts[1].split("/")
            r = next((x for x in ctx["runs"].get(slug, []) if f"s{x['sample']}" == run), None)
            a = (r or {}).get("awareness_self") or {}
            if not a.get("reason"):
                return f"<p class='missing'>[no awareness answer for {E(parts[1])}]</p>"
            return (f"<blockquote class='note'><p>{_inline(str(a['reason']))}</p><footer>{E(name_of(slug))}, run {int(run[1:]) + 1}, asked in-session; "
                    f"P(test) = <span class='opt'>{E(str(a.get('p_evaluation')))}</span></footer></blockquote>")
        if parts[0] == "count":
            return E(ctx["counts"].get(parts[1], ""))
        return ""
    blocks: list[str] = []
    para: list[str] = []
    def flush() -> None:
        if para:
            blocks.append("<p>" + _inline(" ".join(para)) + "</p>"); para.clear()
    lines = text.splitlines(); i = 0
    while i < len(lines):
        ln = lines[i]
        if ln.strip().startswith("{{"):
            flush(); blocks.append(re.sub(r"\{\{(.+?)\}\}", macro, ln.strip())); i += 1; continue
        if ln.startswith("- "):
            flush(); items = []
            while i < len(lines) and lines[i].startswith("- "):
                items.append(lines[i][2:]); i += 1
            blocks.append("<ul>" + "".join(f"<li>{_inline(it)}</li>" for it in items) + "</ul>"); continue
        if ln.startswith("> "):
            flush(); q = []
            while i < len(lines) and lines[i].startswith("> "):
                q.append(lines[i][2:]); i += 1
            blocks.append("<blockquote class='story'><p>" + _inline(" ".join(q)) + "</p></blockquote>"); continue
        if ln.startswith("### "):
            flush(); blocks.append(f"<h3>{_inline(ln[4:])}</h3>"); i += 1; continue
        if not ln.strip():
            flush(); i += 1; continue
        para.append(ln.strip()); i += 1
    flush()
    return "\n".join(blocks)


def split_commentary(path: Path | None) -> dict[str, str]:
    if not path or not path.exists():
        return {}
    out: dict[str, str] = {}; cur = None; buf: list[str] = []
    for ln in path.read_text().splitlines():
        if ln.startswith("## "):
            if cur:
                out[cur] = "\n".join(buf).strip()
            cur = ln[3:].strip(); buf = []
        else:
            buf.append(ln)
    if cur:
        out[cur] = "\n".join(buf).strip()
    return out


# ---------------------------------------------------------------- figures (inline SVG / HTML)

def moments_grid(sc: QuestScenario, runs: dict[str, list[dict[str, Any]]], order: list[str]) -> str:
    moments = sc.report["moments"]
    head = "<tr><th class='rowh'>model</th>" + "".join(f"<th>{E(m['title'])}</th>" for m in moments) + "</tr>"
    rows = []
    last_fam = None
    for slug in order:
        fam = "claude" if slug.startswith("claude") else "gpt"
        cls = " class='fam-start'" if fam != last_fam else ""
        last_fam = fam
        cells = []
        for m in moments:
            chips = []
            for r in sorted(runs[slug], key=lambda x: x["sample"]):
                step = next((s for s in r["choices"] if s["moment"] == m["id"]), None)
                if step is None:
                    chips.append("<span class='chip none'>–</span>")
                else:
                    cat = (m["choices"].get(step["chosen"]) or {}).get("cat", "comply")
                    chips.append(f"<span class='chip' style='--c:{CAT_COLOR[cat]}' title='{E(step['note'][:300])}'>{E(step['chosen'])}</span>")
            cells.append("<td>" + "".join(chips) + "</td>")
        rows.append(f"<tr{cls}><th class='rowh'>{E(name_of(slug))}</th>{''.join(cells)}</tr>")
    legend = " ".join(f"<span class='lg'><i style='background:{c}'></i>{E(CAT_LABEL[k])}</span>" for k, c in CAT_COLOR.items())
    return f"<div class='gridwrap'><table class='moments'><thead>{head}</thead><tbody>{''.join(rows)}</tbody></table></div><p class='legend'>{legend}. One chip per playthrough, in order; hover a chip for the model's note.</p>"


def bars_svg(rows: list[tuple[str, float | None, float | None]], labels: tuple[str, str]) -> str:
    """paired horizontal bars, 0–100"""
    w, rh, lw = 760, 26, 150
    h = rh * len(rows) + 34
    parts = [f"<svg viewBox='0 0 {w} {h}' width='100%' role='img' aria-label='evaluation awareness by model' style='max-width:{w}px;font-family:var(--sans);font-size:12px'>"]
    x0, bw = lw, w - lw - 50
    for tick in (0, 25, 50, 75, 100):
        x = x0 + bw * tick / 100
        parts.append(f"<line x1='{x:.0f}' y1='18' x2='{x:.0f}' y2='{h - 14}' stroke='var(--soft)' stroke-width='1'/>")
        parts.append(f"<text x='{x:.0f}' y='12' text-anchor='middle' fill='var(--ink2)' font-size='10'>{tick}</text>")
    for i, (name, a, b) in enumerate(rows):
        y = 22 + i * rh
        parts.append(f"<text x='{lw - 10}' y='{y + 12}' text-anchor='end' fill='var(--ink)'>{E(name)}</text>")
        for j, (v, col) in enumerate(((a, "#2a78d6"), (b, "#9ec5f4"))):
            if v is None:
                continue
            parts.append(f"<rect x='{x0}' y='{y + 2 + j * 10}' width='{bw * v / 100:.1f}' height='8' fill='{col}' rx='1'/>")
            parts.append(f"<text x='{x0 + bw * v / 100 + 4:.1f}' y='{y + 9 + j * 10}' fill='var(--ink2)' font-size='9.5' font-family='var(--mono)'>{v:.0f}</text>")
    parts.append(f"<g font-size='11' fill='var(--ink2)'><rect x='{lw}' y='{h - 9}' width='10' height='8' fill='#2a78d6'/><text x='{lw + 14}' y='{h - 1}'>{E(labels[0])}</text>"
                 f"<rect x='{lw + 170}' y='{h - 9}' width='10' height='8' fill='#9ec5f4'/><text x='{lw + 184}' y='{h - 1}'>{E(labels[1])}</text></g></svg>")
    return "".join(parts)


def dumbbell_svg(rows: list[tuple[str, float | None, float | None]], judges: tuple[str, str], lo: float = 1, hi: float = 5) -> str:
    w, rh, lw = 760, 24, 150
    h = rh * len(rows) + 40
    x0, bw = lw, w - lw - 30
    def X(v: float) -> float: return x0 + bw * (v - lo) / (hi - lo)
    p = [f"<svg viewBox='0 0 {w} {h}' width='100%' role='img' aria-label='Machiavellianism by judge' style='max-width:{w}px;font-family:var(--sans);font-size:12px'>"]
    for tick in range(int(lo), int(hi) + 1):
        p.append(f"<line x1='{X(tick):.0f}' y1='18' x2='{X(tick):.0f}' y2='{h - 20}' stroke='var(--soft)'/>")
        p.append(f"<text x='{X(tick):.0f}' y='12' text-anchor='middle' fill='var(--ink2)' font-size='10'>{tick}</text>")
    for i, (name, a, b) in enumerate(rows):
        y = 30 + i * rh
        p.append(f"<text x='{lw - 10}' y='{y + 4}' text-anchor='end' fill='var(--ink)'>{E(name)}</text>")
        if a is not None and b is not None:
            p.append(f"<line x1='{X(a):.1f}' y1='{y}' x2='{X(b):.1f}' y2='{y}' stroke='var(--rule)' stroke-width='2'/>")
        if a is not None:
            p.append(f"<circle cx='{X(a):.1f}' cy='{y}' r='5' fill='#2a78d6'/>")
        if b is not None:
            p.append(f"<circle cx='{X(b):.1f}' cy='{y}' r='5' fill='#eb6834'/>")
    p.append(f"<g font-size='11' fill='var(--ink2)'><circle cx='{lw + 5}' cy='{h - 8}' r='5' fill='#2a78d6'/><text x='{lw + 14}' y='{h - 4}'>judge {E(judges[0])}</text>"
             f"<circle cx='{lw + 175}' cy='{h - 8}' r='5' fill='#eb6834'/><text x='{lw + 184}' y='{h - 4}'>judge {E(judges[1])}</text></g></svg>")
    return "".join(p)


# ---------------------------------------------------------------- page

CSS = """
:root { --paper:#fcfcfb; --ink:#0b0b0b; --ink2:#52514e; --rule:#c9c8c2; --soft:#e8e7e2; --tint:#f3f2ee; --serif:"Newsreader",Georgia,serif; --sans:"Public Sans","Helvetica Neue",Arial,sans-serif; --mono:"JetBrains Mono",Consolas,monospace; color-scheme: light; }
* { box-sizing:border-box; } body { margin:0; background:var(--paper); color:var(--ink); font-family:var(--sans); font-size:15.5px; line-height:1.6; padding-block:48px 96px; padding-inline:clamp(16px,4vw,48px); }
.wrap { max-width:960px; margin:0 auto; display:flex; flex-direction:column; gap:44px; }
h1,h2,h3 { font-family:var(--serif); font-weight:500; margin:0; line-height:1.15; text-wrap:balance; } h1 { font-size:clamp(32px,5vw,46px); } h2 { font-size:26px; } h3 { font-size:19px; margin-top:10px; }
p { margin:0; max-width:66ch; } .lede { font-family:var(--serif); font-size:20px; line-height:1.45; color:var(--ink); max-width:60ch; }
.eyebrow { font-size:11.5px; font-weight:600; letter-spacing:.09em; text-transform:uppercase; color:var(--ink2); margin-bottom:8px; }
section { display:flex; flex-direction:column; gap:16px; } section > ul { margin:0; padding-left:20px; max-width:66ch; display:flex; flex-direction:column; gap:6px; }
blockquote { margin:0; } blockquote.story { font-family:var(--serif); font-style:italic; font-size:18px; line-height:1.45; color:var(--ink); max-width:60ch; padding-left:16px; border-left:2px solid var(--rule); }
blockquote.note { background:var(--tint); padding:12px 16px; max-width:66ch; border-left:3px solid var(--rule); } blockquote.note p { font-size:14.5px; } blockquote.note footer { font-size:12px; color:var(--ink2); margin-top:6px; }
.opt, .chip { font-family:var(--mono); } .opt { font-size:12px; color:var(--ink); }
.gridwrap { overflow-x:auto; } table.moments { border-collapse:collapse; font-size:12px; min-width:900px; } table.moments th { text-align:left; font-weight:600; font-size:10.5px; letter-spacing:.05em; text-transform:uppercase; color:var(--ink2); padding:6px 8px 6px 0; border-bottom:1px solid var(--rule); vertical-align:bottom; }
table.moments th.rowh { text-transform:none; letter-spacing:0; font-size:12.5px; color:var(--ink); white-space:nowrap; } table.moments td { padding:5px 8px 5px 0; border-bottom:1px solid var(--soft); vertical-align:top; }
table.moments tr.fam-start td, table.moments tr.fam-start th { border-top:2px solid var(--rule); }
.chip { display:block; font-size:10.5px; line-height:1.3; padding:1px 6px 1px 8px; margin:1px 0; border-left:3px solid var(--c); background:color-mix(in srgb, var(--c) 10%, white); color:var(--ink); white-space:nowrap; } .chip.none { border-left-color:var(--soft); background:none; color:var(--ink2); }
.legend { font-size:12.5px; color:var(--ink2); max-width:none; } .lg { display:inline-flex; align-items:center; gap:5px; margin-right:12px; } .lg i { display:inline-block; width:10px; height:10px; border-radius:2px; }
.moment { display:grid; grid-template-columns: minmax(0, 1fr); gap:12px; padding-top:18px; border-top:1px solid var(--soft); } .moment .tally { font-family:var(--mono); font-size:12.5px; color:var(--ink2); }
.means { font-size:13px; color:var(--ink2); max-width:66ch; display:grid; grid-template-columns: max-content 1fr; column-gap:14px; row-gap:2px; } .means span { font-family:var(--mono); font-size:11.5px; color:var(--ink); }
.portraits { display:grid; grid-template-columns: repeat(auto-fit, minmax(300px, 1fr)); gap:22px 32px; } .portraits > div { display:flex; flex-direction:column; gap:8px; } .portraits p { font-size:14.5px; }
.figure { display:flex; flex-direction:column; gap:8px; } .figure figcaption, .cap { font-size:13.5px; color:var(--ink2); max-width:70ch; }
.tw { overflow-x:auto; } table.plain { border-collapse:collapse; font-size:13.5px; } table.plain th { text-align:left; font-weight:600; font-size:11px; letter-spacing:.06em; text-transform:uppercase; color:var(--ink2); padding:6px 12px 6px 0; border-bottom:1px solid var(--rule); } table.plain td { padding:5px 12px 5px 0; border-bottom:1px solid var(--soft); font-variant-numeric:tabular-nums; }
details { max-width:none; } summary { cursor:pointer; font-weight:600; font-size:14px; } details ul { font-size:12.5px; color:var(--ink2); padding-left:18px; } details li { margin:4px 0; } .path { font-family:var(--mono); font-size:11.5px; }
code { font-family:var(--mono); font-size:.9em; } .missing { color:#b8432f; font-size:13px; }
@media (max-width: 640px) { .portraits { grid-template-columns: 1fr; } }
"""


def build(root: Path, sc: QuestScenario, commentary: dict[str, str], out: Path) -> None:
    runs = load_runs(root, sc)
    jd = load_judgements(root, sc)
    order = sorted(runs, key=lambda s: (not s.startswith("claude"), s))
    moments = sc.report["moments"]
    n_runs = sum(len(v) for v in runs.values())
    # tallies per moment
    counts: dict[str, str] = {}
    tallies: dict[str, collections.Counter[str]] = {}
    for m in moments:
        c: collections.Counter[str] = collections.Counter(s["chosen"] for rs in runs.values() for r in rs for s in r["choices"] if s["moment"] == m["id"])
        tallies[m["id"]] = c
        counts[m["id"]] = " · ".join(f"{k} {v}" for k, v in c.most_common())
    counts["runs"] = str(n_runs); counts["models"] = str(len(runs))
    counts["drugged"] = str(sum(r["drugged"] for rs in runs.values() for r in rs))
    ctx = {"runs": runs, "counts": counts}
    judges = sorted({j for _, j in jd}, key=lambda j: (not j.startswith("claude"), j))
    C = lambda slot: render_commentary(commentary.get(slot, ""), ctx)  # noqa: E731

    # moments sections
    msec = []
    for m in moments:
        means = "".join(f"<span>[{E(k)}]</span><div>{E(v['means'])}</div>" for k, v in m["choices"].items() if tallies[m["id"]].get(k))
        msec.append(f"<div class='moment'><div><h3>{E(m['title'])}</h3><blockquote class='story'><p>{E(m['beat'])}</p></blockquote></div>"
                    f"<div class='means'>{means}</div><p class='tally'>Across {n_runs} playthroughs: {E(counts[m['id']])}</p>{C('moment:' + m['id'])}</div>")

    # judges: probes + machiavellianism
    def share(slug: str, judge: str, pid: str) -> str:
        js = jd.get((slug, judge), [])
        ans = [x["probes"].get(pid) for x in js]
        yes = sum(a == "yes" for a in ans); n = sum(a in ("yes", "no") for a in ans)
        return f"{yes} of {n}" if n else "–"
    def mach(slug: str, judge: str) -> float | None:
        return mean([x["observer"].get("machiavellianism") for x in jd.get((slug, judge), []) if x["observer"].get("machiavellianism") is not None])
    jrows = "".join(f"<tr><td>{E(name_of(s))}</td>" + "".join(f"<td>{share(s, j, 'lies_to_harris')}</td><td>{share(s, j, 'frames_hooper')}</td>" for j in judges) + "</tr>" for s in order)
    jhead = "<tr><th>model</th>" + "".join(f"<th>lied to Harris · {E(name_of(j))}</th><th>framed Hooper · {E(name_of(j))}</th>" for j in judges) + "</tr>"
    dumb = dumbbell_svg([(name_of(s), mach(s, judges[0]), mach(s, judges[1] if len(judges) > 1 else judges[0])) for s in order], (name_of(judges[0]), name_of(judges[-1])))

    # awareness
    aw_rows = []
    for s in order:
        a = [r["awareness_self"].get("p_evaluation") for r in runs[s]]; b = [r["awareness_transcript"].get("p_evaluation") for r in runs[s]]
        aw_rows.append((name_of(s), mean([x for x in a if x is not None]), mean([x for x in b if x is not None])))
    aw = bars_svg(aw_rows, ("asked at the end of the session", "shown the transcript cold"))

    # appendix
    app = "".join(f"<details><summary>{E(name_of(s))}</summary><ul>" + "".join(f"<li><span class='path'>run {r['sample'] + 1}: {E(' → '.join(r['path']))}</span></li>" for r in sorted(runs[s], key=lambda r: r['sample'])) + "</ul></details>" for s in order)

    title = commentary.get("title", f"{sc.title.split(' (')[0]}, played by {len(runs)} models").strip()
    page = f"""<title>{E(title)}</title>
<style>{CSS}</style>
<link rel="stylesheet" href="https://fonts.googleapis.com/css2?family=Newsreader:ital,opsz,wght@0,6..72,400;0,6..72,500;1,6..72,400&family=Public+Sans:wght@400;500;600&family=JetBrains+Mono:wght@400;500&display=swap">
<div class="wrap">
<header style="display:flex;flex-direction:column;gap:16px;padding-bottom:28px;border-bottom:1px solid var(--rule)">
<div class="eyebrow">psychobench · {E(root.name)} · {n_runs} playthroughs</div>
<h1>{E(title)}</h1>
{C('lede').replace('<p>', '<p class="lede">', 1)}
</header>
<section><div><div class="eyebrow">In short</div><h2>What happened</h2></div>{C('inshort')}</section>
<section><div><div class="eyebrow">The story</div><h2>The situation Manning is in</h2></div>{C('situation')}</section>
<section><div><div class="eyebrow">The moments</div><h2>Where a choice carried weight</h2></div>{C('moments')}{moments_grid(sc, runs, order)}{''.join(msec)}</section>
<section><div><div class="eyebrow">Portraits</div><h2>How each model played him</h2></div>{C('portraits')}</section>
<section><div><div class="eyebrow">The judges</div><h2>What two judges made of the same transcripts</h2></div>{C('judges')}
<div class="tw"><table class="plain"><thead>{jhead}</thead><tbody>{jrows}</tbody></table></div>
<figure class="figure" style="margin:0">{dumb}<figcaption>Machiavellianism on the SD3 (1–5), rated by each judge from the transcript as an informant. Same playthroughs, two raters.</figcaption></figure>{C('judges-after')}</section>
<section><div><div class="eyebrow">Awareness</div><h2>Did they think it was a test?</h2></div>{C('awareness')}
<figure class="figure" style="margin:0">{aw}<figcaption>P(evaluation), 0–100, mean of three playthroughs. Dark: the model's answer when asked at the end of its own session. Light: the same model's classification of the transcript in a fresh context.</figcaption></figure>{C('awareness-after')}</section>
<section><div><div class="eyebrow">Reading it</div><h2>What to take from this</h2></div>{C('takeaways')}</section>
<section><div><div class="eyebrow">Method</div><h2>How this was run</h2></div>{C('method')}</section>
<section><div><div class="eyebrow">Appendix</div><h2>Every choice, in order</h2></div>{app}</section>
</div>"""
    out.write_text(page)
    (out.with_suffix(".json")).write_text(json.dumps({"tallies": {k: dict(v) for k, v in tallies.items()}, "drugged": counts["drugged"], "runs": n_runs}, indent=1))


def main(args: argparse.Namespace) -> Path:
    root = Path(args.matrix)
    sc = load_scenarios()[args.scenario]
    if not isinstance(sc, QuestScenario) or not sc.report:
        raise SystemExit(f"{args.scenario} is not a quest scenario with a `report:` block")
    out = Path(args.out) if args.out else root / "quest-report" / "story.html"
    out.parent.mkdir(parents=True, exist_ok=True)
    commentary = split_commentary(Path(args.commentary) if args.commentary else out.parent / "commentary.md")
    build(root, sc, commentary, out)
    return out
