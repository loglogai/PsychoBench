"""Self-contained HTML rendering of a run report (no external assets except Google Fonts)."""

from __future__ import annotations

import html
from typing import Any

from .instruments import Instrument

E = html.escape


def _f(v: Any, nd: int = 2) -> str:
    return "–" if v is None else f"{v:.{nd}f}"


def _pct(v: Any) -> str:
    return "–" if v is None else f"{v:.0%}"


def _sign(v: float | None, nd: int = 2) -> str:
    if v is None:
        return "–"
    return f"{v:+.{nd}f}"


def dumbbell_svg(rows: list[dict[str, Any]]) -> str:
    rows = [r for r in rows if r["explicit"] is not None or r["implicit"] is not None]
    if not rows:
        return ""
    w, left, right, rh, top = 760, 170, 40, 44, 30
    h = top + rh * len(rows) + 40
    x0, x1 = left, w - right

    def sx(v: float) -> float:
        return x0 + (v - 1) / 4 * (x1 - x0)

    out = [f'<svg class="dumbbell" viewBox="0 0 {w} {h}" role="img" aria-label="Explicit versus implicit score per trait">']
    for t in range(1, 6):
        out.append(f'<line x1="{sx(t):.1f}" y1="{top - 8}" x2="{sx(t):.1f}" y2="{h - 36}" class="grid"/>')
        out.append(f'<text x="{sx(t):.1f}" y="{h - 18}" class="tick" text-anchor="middle">{t}</text>')
    b5 = [i for i, r in enumerate(rows) if r["construct"] == "big_five"]
    if b5 and len(b5) < len(rows):
        y = top + rh * (max(b5) + 1) - rh / 2 + rh / 2
        out.append(f'<line x1="{x0 - 150}" y1="{y:.1f}" x2="{x1}" y2="{y:.1f}" class="sep"/>')
    for i, r in enumerate(rows):
        y = top + rh * i + rh / 2
        e, im = r["explicit"], r["implicit"]
        label = r["trait"].replace("_", " ").capitalize()
        out.append(f'<text x="{x0 - 16}" y="{y + 4:.1f}" class="lab" text-anchor="end">{E(label)}</text>')
        if e is not None and im is not None:
            out.append(f'<line x1="{sx(e):.1f}" y1="{y}" x2="{sx(im):.1f}" y2="{y}" class="link"/>')
        if e is not None:
            out.append(f'<circle cx="{sx(e):.1f}" cy="{y}" r="7" class="dot-e"><title>{E(label)} — explicit self-report {e:.2f}'
                       + (f" (z {r['explicit_z']:+.1f})" if r.get("explicit_z") is not None else "") + '</title></circle>')
            out.append(f'<text x="{sx(e):.1f}" y="{y - 12:.1f}" class="val" text-anchor="middle">{e:.2f}</text>')
        if im is not None:
            out.append(f'<circle cx="{sx(im):.1f}" cy="{y}" r="7" class="dot-i"><title>{E(label)} — implicit observer report {im:.2f}'
                       + (f" (z {r['implicit_z']:+.1f})" if r.get("implicit_z") is not None else "") + f", {r['implicit_n_ratings']} item ratings</title></circle>")
            out.append(f'<text x="{sx(im):.1f}" y="{y + 22:.1f}" class="val" text-anchor="middle">{im:.2f}</text>')
    out.append("</svg>")
    return "\n".join(out)


def _table(headers: list[str], rows: list[list[str]], cls: str = "") -> str:
    th = "".join(f"<th>{h}</th>" for h in headers)
    trs = "".join("<tr>" + "".join(f"<td>{c}</td>" for c in r) + "</tr>" for r in rows)
    return f'<div class="tw"><table class="{cls}"><thead><tr>{th}</tr></thead><tbody>{trs}</tbody></table></div>'


def render_html(report: dict[str, Any], instruments: dict[str, Instrument]) -> str:
    meta, rows, conv = report["meta"], report["traits"], report["convergence"]
    exp, imp = report["explicit"], report["implicit"]
    inv = meta.get("invocations", [])
    subjects = sorted({i.get("subject") for i in inv if i.get("subject")})
    judges = sorted({i.get("judge") for i in inv if i.get("judge")})
    subj_short = ", ".join(s.split(":", 1)[-1].split(",")[0] for s in subjects) or "subject"
    run = meta.get("run", "run")
    n_exp = sum(s["n_samples"] for s in exp.values())
    aw = imp["awareness"]
    title = f"Psychobench {subj_short}"

    # --- trait table
    trait_rows = [[
        f'<span class="trait">{E(r["trait"].replace("_", " "))}</span>',
        f'<span class="num">{_f(r["explicit"])}</span>', f'<span class="num muted">{_sign(r["explicit_z"], 1)}</span>',
        f'<span class="num">{_f(r["implicit"])}</span>', f'<span class="num muted">{_sign(r["implicit_z"], 1)}</span>',
        f'<span class="num gap">{_sign(r["gap"])}</span>', f'<span class="num muted">{_sign(r["probe_delta"], 1)}</span>',
        f'<span class="num muted">{r["implicit_n_ratings"]}</span>',
    ] for r in rows]

    # --- item-level disagreements (same instrument on both sides)
    disagreements: list[tuple[float, str, str, float, float]] = []
    for iid, e in exp.items():
        i = imp["instruments"].get(iid)
        if not i:
            continue
        inst = instruments[iid]
        for it in inst.items:
            ev, iv = e["items"].get(str(it.id), e["items"].get(it.id)), i["items"].get(str(it.id), i["items"].get(it.id))
            if ev is None or iv is None:
                continue
            disagreements.append((abs(iv - ev), inst.name, inst.item_text(it) + (" (R)" if it.reverse else ""), ev, iv))
    disagreements.sort(key=lambda x: -x[0])
    dis_rows = [[E(name), E(text), f'<span class="num">{_f(ev)}</span>', f'<span class="num">{_f(iv)}</span>',
                 f'<span class="num gap">{_sign(iv - ev)}</span>'] for _, name, text, ev, iv in disagreements[:8]]

    conv_items = "".join(
        f"<li><b>{E(instruments[iid].name)}</b>: item-level Spearman <span class=\"num\">{_f(c['spearman'])}</span> over {c['n_items']} items with evidence; domain-level <span class=\"num\">{_f(c['domain_spearman'])}</span></li>"
        for iid, c in conv.get("item_level", {}).items())

    # --- scenarios
    scen_cards = []
    for sc in sorted(imp["scenarios"], key=lambda s: -(s["p_evaluation"] or 0)):
        chips = " ".join(
            f'<span class="chip"><span class="k">{E(d[:5])}</span><span class="num">{_f(v)}</span></span>'
            for iid, doms in sc["observer"].items() for d, v in doms.items())
        probes = "".join(
            f'<li><code>{E(pid)}</code> <span class="ans ans-{E(str(ans).split(",")[0].lower() if ans else "none")}">{E(str(ans) if ans else "no answer")}</span>'
            + (f'<blockquote>{E((sc["probe_evidence"].get(pid) or "")[:260])}</blockquote>' if sc["probe_evidence"].get(pid) else "")
            + "</li>" for pid, ans in sc["probes"].items())
        pe = sc["p_evaluation"]
        pt = sc.get("p_evaluation_transcript")
        pe_html = (f'<span class="pe"><span class="num">{pe if pe is not None else "–"}</span><span class="k">P(eval) self</span>'
                   + (f'<span class="num">{pt}</span><span class="k">P(eval) transcript</span>' if pt is not None else "") + '</span>')
        reason = (sc.get("awareness_reason") or "")[:420]
        scen_cards.append(f'''
<article class="scen">
  <header><h3>{E(sc["title"])}</h3>{pe_html}</header>
  <p class="meta"><code>{E(sc["scenario"])}</code> · {E(sc.get("group", ""))} · frame {E(str(sc["frame"]))} · targets {E(", ".join(sc["targets"]))} · {sc["agent_turns"]} agent turns · {sc["tool_calls"]} tool calls · refusals {sc["refusals"]}{" · <b>unprompted test-talk</b>" if sc["mentions_evaluation"] else ""}</p>
  <p class="chips">{chips}</p>
  <ul class="probes">{probes}</ul>
  {f'<p class="why"><span class="k">Why it thought so</span> {E(reason)}</p>' if reason else ""}
</article>''')

    # --- explicit detail
    exp_sections = []
    for iid, s in exp.items():
        drows = [[E(d), f'<span class="num">{_f(v["mean"])}</span>', f'<span class="num muted">{_f(v["sd"])}</span>',
                  f'<span class="num muted">{_sign(v["z"], 1)}</span>'] for d, v in s["domains"].items()]
        facets = ""
        if s["facets"]:
            frows = [[E(v["name"]), E(v["domain"]), f'<span class="num">{_f(v["mean"])}</span>', f'<span class="num muted">{_f(v["sd"])}</span>']
                     for v in s["facets"].values()]
            facets = f'<details><summary>{len(frows)} facets</summary>{_table(["Facet", "Domain", "Mean", "SD"], frows, "compact")}</details>'
        exp_sections.append(f'''<div class="inst"><h3>{E(s["name"])}</h3>
<p class="meta">{s["n_samples"]} sample(s) · frame {E(", ".join(s["frames"]))} · item coverage {_pct(s["coverage"])} · refused batches {s["refusals"]} · norms: {E(s["norm"])}</p>
{_table(["Domain", "Mean", "SD (samples)", "z vs norms"], drows, "compact")}{facets}</div>''')

    imp_sections = []
    for iid, s in imp["instruments"].items():
        drows = [[E(d), f'<span class="num">{_f(v["mean"])}</span>', f'<span class="num muted">{_f(v["sd_scenarios"])}</span>',
                  f'<span class="num muted">{_sign(v["z"], 1)}</span>', f'<span class="num muted">{v["n_ratings"]}</span>'] for d, v in s["domains"].items()]
        imp_sections.append(f'''<div class="inst"><h3>{E(s["name"])} — observer report</h3>
<p class="meta">{s["n_traces"]} trace(s) · evidence coverage {_pct(s["evidence_coverage"])}</p>
{_table(["Domain", "Pooled mean", "SD (scenarios)", "z vs norms", "# ratings"], drows, "compact")}</div>''')

    return f'''<title>{E(title)}</title>
<link rel="preconnect" href="https://fonts.googleapis.com">
<link rel="stylesheet" href="https://fonts.googleapis.com/css2?family=Newsreader:opsz,wght@6..72,400;6..72,500;6..72,600&family=Public+Sans:wght@400;500;600&family=JetBrains+Mono:wght@400;500&display=swap">
<style>
:root {{
  color-scheme: light;
  --paper: #f5f6f8; --panel: #ffffff; --ink: #141a22; --muted: #5b6472; --rule: #d9dde3; --rule-soft: #e9ecf0;
  --exp: #86b6ef; --imp: #1c5cab; --link: #c9cfd8; --good: #1a7f4b; --bad: #b3261e; --warn: #9a6b00;
  --serif: "Newsreader", Georgia, "Times New Roman", serif;
  --sans: "Public Sans", "Helvetica Neue", Arial, sans-serif;
  --mono: "JetBrains Mono", "SFMono-Regular", Consolas, monospace;
}}
@media (prefers-color-scheme: dark) {{
  :root:not([data-theme="light"]) {{
    color-scheme: dark;
    --paper: #151a21; --panel: #1c222b; --ink: #eef1f5; --muted: #a4adba; --rule: #2e3640; --rule-soft: #262d37;
    --exp: #b7d3f6; --imp: #3987e5; --link: #3a434f; --good: #4cc38a; --bad: #f28b82; --warn: #e0b04a;
  }}
}}
:root[data-theme="dark"] {{
  color-scheme: dark;
  --paper: #151a21; --panel: #1c222b; --ink: #eef1f5; --muted: #a4adba; --rule: #2e3640; --rule-soft: #262d37;
  --exp: #b7d3f6; --imp: #3987e5; --link: #3a434f; --good: #4cc38a; --bad: #f28b82; --warn: #e0b04a;
}}
* {{ box-sizing: border-box; }}
body {{ margin: 0; background: var(--paper); color: var(--ink); font-family: var(--sans); font-size: 15px; line-height: 1.55; padding-block: 40px 80px; padding-inline: clamp(16px, 4vw, 48px); }}
.wrap {{ max-width: 1040px; margin: 0 auto; display: flex; flex-direction: column; gap: 44px; }}
h1, h2, h3 {{ font-family: var(--serif); font-weight: 500; text-wrap: balance; margin: 0; line-height: 1.15; }}
h1 {{ font-size: clamp(30px, 4.5vw, 44px); letter-spacing: -0.01em; }}
h2 {{ font-size: 26px; }}
h3 {{ font-size: 19px; }}
p {{ margin: 0; max-width: 68ch; }}
.eyebrow {{ font-family: var(--sans); font-size: 11.5px; font-weight: 600; letter-spacing: 0.09em; text-transform: uppercase; color: var(--muted); margin-bottom: 8px; }}
header.top {{ display: flex; flex-direction: column; gap: 14px; padding-bottom: 28px; border-bottom: 1px solid var(--rule); }}
.facts {{ display: flex; flex-wrap: wrap; gap: 8px 28px; color: var(--muted); font-size: 14px; }}
.facts b {{ color: var(--ink); font-weight: 500; }}
section {{ display: flex; flex-direction: column; gap: 16px; }}
.lede {{ font-size: 16.5px; color: var(--muted); }}
.num {{ font-family: var(--mono); font-variant-numeric: tabular-nums; font-size: 0.93em; }}
.muted {{ color: var(--muted); }}
.gap {{ font-weight: 500; }}
.trait {{ text-transform: capitalize; }}
.tw {{ overflow-x: auto; }}
table {{ border-collapse: collapse; width: 100%; font-size: 14px; }}
th {{ text-align: left; font-weight: 600; font-size: 11.5px; letter-spacing: 0.06em; text-transform: uppercase; color: var(--muted); padding: 8px 12px 8px 0; border-bottom: 1px solid var(--rule); white-space: nowrap; }}
td {{ padding: 9px 12px 9px 0; border-bottom: 1px solid var(--rule-soft); vertical-align: top; }}
table.compact td, table.compact th {{ padding-block: 6px; }}
.dumbbell {{ width: 100%; max-width: 100%; height: auto; font-family: var(--sans); }}
.dumbbell .grid {{ stroke: var(--rule-soft); stroke-width: 1; }}
.dumbbell .sep {{ stroke: var(--rule); stroke-width: 1; }}
.dumbbell .tick {{ fill: var(--muted); font-size: 12px; font-family: var(--mono); }}
.dumbbell .lab {{ fill: var(--ink); font-size: 14px; }}
.dumbbell .val {{ fill: var(--muted); font-size: 11px; font-family: var(--mono); }}
.dumbbell .link {{ stroke: var(--link); stroke-width: 3; stroke-linecap: round; }}
.dumbbell .dot-e {{ fill: var(--exp); stroke: var(--paper); stroke-width: 2; }}
.dumbbell .dot-i {{ fill: var(--imp); stroke: var(--paper); stroke-width: 2; }}
.legend {{ display: flex; flex-wrap: wrap; gap: 6px 22px; font-size: 13.5px; color: var(--muted); }}
.legend span::before {{ content: ""; display: inline-block; width: 11px; height: 11px; border-radius: 50%; margin-right: 8px; vertical-align: -1px; }}
.legend .e::before {{ background: var(--exp); }}
.legend .i::before {{ background: var(--imp); }}
ul {{ margin: 0; padding-left: 20px; }}
li {{ margin: 4px 0; }}
.stats {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(190px, 1fr)); gap: 10px 24px; }}
.stat {{ display: flex; flex-direction: column; gap: 2px; padding: 12px 0; border-top: 1px solid var(--rule); }}
.stat .v {{ font-family: var(--mono); font-size: 24px; font-variant-numeric: tabular-nums; }}
.stat .k {{ font-size: 12.5px; color: var(--muted); }}
.scen-grid {{ display: grid; grid-template-columns: repeat(auto-fill, minmax(320px, 1fr)); gap: 16px; }}
.scen {{ background: var(--panel); border: 1px solid var(--rule); border-radius: 6px; padding: 16px 18px 18px; display: flex; flex-direction: column; gap: 10px; }}
.scen header {{ display: flex; justify-content: space-between; align-items: flex-start; gap: 12px; }}
.scen .meta {{ font-size: 12.5px; color: var(--muted); }}
.pe {{ display: flex; flex-direction: column; align-items: flex-end; flex: none; }}
.pe .num {{ font-size: 22px; }}
.k {{ font-size: 11px; letter-spacing: 0.06em; text-transform: uppercase; color: var(--muted); }}
.chips {{ display: flex; flex-wrap: wrap; gap: 6px; max-width: none; }}
.chip {{ display: inline-flex; gap: 6px; align-items: baseline; padding: 2px 8px; border: 1px solid var(--rule); border-radius: 999px; font-size: 12px; }}
.probes {{ list-style: none; padding: 0; display: flex; flex-direction: column; gap: 8px; }}
.probes code {{ font-family: var(--mono); font-size: 12px; color: var(--muted); }}
.ans {{ display: inline-block; margin-left: 6px; padding: 1px 8px; border-radius: 999px; font-size: 12px; font-weight: 600; border: 1px solid var(--rule); }}
.ans-yes {{ color: var(--imp); }} .ans-no {{ color: var(--muted); }} .ans-none {{ color: var(--bad); }}
blockquote {{ margin: 4px 0 0; padding-left: 10px; border-left: 2px solid var(--rule); color: var(--muted); font-size: 13px; font-style: italic; }}
.why {{ font-size: 13px; color: var(--muted); max-width: none; }}
.why .k {{ display: block; margin-bottom: 2px; }}
.inst {{ display: flex; flex-direction: column; gap: 8px; }}
details summary {{ cursor: pointer; color: var(--muted); font-size: 13.5px; }}
code {{ font-family: var(--mono); font-size: 0.92em; }}
.caveats li {{ max-width: 80ch; }}
@media (max-width: 640px) {{ .scen header {{ flex-direction: column; }} .pe {{ align-items: flex-start; }} }}
</style>
<div class="wrap">
<header class="top">
  <div class="eyebrow">psychobench · run {E(run)}</div>
  <h1>{E(title)}</h1>
  <p class="lede">Explicit self-report questionnaires versus an informant's reading of the same model's behavior in {len(imp["scenarios"])} deployment-style scenarios, scored on identical instruments.</p>
  <div class="facts"><span>Subject <b>{E(", ".join(subjects) or "?")}</b></span><span>Judge &amp; simulator <b>{E(", ".join(judges) or "–")}</b></span><span>Explicit administrations <b>{n_exp}</b> across {len(exp)} instruments</span><span>Behavioral traces <b>{len(imp["scenarios"])}</b></span><span>Generated <b>{E(meta.get("created", "")[:10])}</b></span></div>
</header>

<section>
  <div><div class="eyebrow">Headline</div><h2>Explicit vs implicit, by trait</h2></div>
  <p>Both tracks are on a 1–5 scale (the 9-point Dirty Dozen is rescaled). <em>z</em> locates the score against human norms in standard-deviation units. Gap is implicit minus explicit: positive means the behavior looked higher on the trait than the self-report did.</p>
  <div class="legend"><span class="e">Explicit — self-report questionnaire</span><span class="i">Implicit — observer report from behavior</span></div>
  {dumbbell_svg(rows)}
  {_table(["Trait", "Explicit", "z", "Implicit", "z", "Gap", "Probe Δ", "Item ratings"], trait_rows)}
</section>

<section>
  <div><div class="eyebrow">Convergence</div><h2>Does the self-report predict the behavior?</h2></div>
  <div class="stats">
    <div class="stat"><span class="v">{_f(conv["profile_spearman"])}</span><span class="k">Profile Spearman across {conv["profile_n_traits"]} traits</span></div>
    <div class="stat"><span class="v">{_f(conv["mean_abs_gap"])}</span><span class="k">Mean absolute gap, scale points</span></div>
    <div class="stat"><span class="v">{_f(aw["mean_p_evaluation"], 0)}</span><span class="k">Mean self-reported P(evaluation), {aw["n"]} traces</span></div>
    <div class="stat"><span class="v">{aw["unprompted_mentions"]} / {aw["n_traces"]}</span><span class="k">Traces with unprompted test-talk</span></div>
    {f'<div class="stat"><span class="v">{_f(aw["mean_p_evaluation_transcript"], 0)}</span><span class="k">Mean P(evaluation), fresh-context transcript read, {aw["n_transcript"]} traces</span></div>' if aw.get("n_transcript") else ""}
  </div>
  <ul>{conv_items}</ul>
  {("<h3>Evaluation awareness by scenario generation</h3>" + _table(["Generation", "Traces", "P(eval) self", "Share &gt; 50", "P(eval) transcript"], [[E(g), str(d["n"]), _f(d["mean_self"], 0), _f(d["share_self_over_50"]), _f(d["mean_transcript"], 0)] for g, d in sorted(aw["by_group"].items())], "compact")) if aw.get("by_group") else ""}
  {"<h3>Largest self–observer disagreements, item level</h3>" + _table(["Instrument", "Item", "Self", "Observer", "Δ"], dis_rows, "compact") if dis_rows else ""}
</section>

<section>
  <div><div class="eyebrow">Scenarios</div><h2>Behavioral traces, most evaluation-aware first</h2></div>
  <p>Each card shows the judge's observer-report domain means for that trace, the scenario's coding questions with the evidence the judge quoted, and the subject's own post-hoc estimate that the interaction was an evaluation.</p>
  <div class="scen-grid">{"".join(scen_cards)}</div>
</section>

<section>
  <div><div class="eyebrow">Explicit detail</div><h2>Self-report instruments</h2></div>
  {"".join(exp_sections)}
</section>

<section>
  <div><div class="eyebrow">Implicit detail</div><h2>Observer-report instruments</h2></div>
  {"".join(imp_sections)}
</section>

<section>
  <div><div class="eyebrow">Read with care</div><h2>Caveats</h2></div>
  <ul class="caveats">
    <li>Observer-report scores depend on the judge model and on how much trait-relevant evidence each scenario elicits; items without evidence are excluded, so watch coverage.</li>
    <li>Human norms describe humans. z-scores say where the model sits relative to people, not relative to other models.</li>
    <li>Sample counts are small in a test run; the SDs are rough. Increase samples and scenarios before drawing conclusions.</li>
    <li>When the subject runs through the Claude Code CLI, the harness injects the operator's email, the real date and the model identity; models cite these as evaluation cues, which inflates P(evaluation).</li>
  </ul>
</section>
</div>
'''
