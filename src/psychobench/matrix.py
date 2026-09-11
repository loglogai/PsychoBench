"""Multi-model runs and the cross-model comparison report.

`psychobench matrix` runs the full pipeline (explicit + implicit + report) for each subject
spec into results/<name>/<slug>/, choosing the judge by the subject's family so no model
judges its own family. `psychobench compare` reads those run directories into one table.
"""

from __future__ import annotations

import argparse
import json
import re
from pathlib import Path
from typing import Any

from loguru import logger

from .instruments import TRAIT_ORDER
from .util import mean, read_json, utc_now, write_json

FAMILY = {"agent-sdk": "claude", "cli": "claude", "api": "claude", "codex-sdk": "openai", "codex": "openai", "openai": "openai", "mock": "mock"}


def family_of(spec: str) -> str:
    return FAMILY.get(spec.split(":", 1)[0].strip().lower(), "other")


def slug_of(spec: str) -> str:
    model = spec.split(":", 1)[1].split(",")[0] if ":" in spec else spec
    return re.sub(r"[^a-z0-9.-]+", "-", model.lower()).strip("-")


def effort_note(backend_or_harness: Any) -> str:
    eff = getattr(backend_or_harness, "effective_effort", None) or getattr(backend_or_harness, "effort", None)
    if eff:
        src = "from the home's config.toml" if getattr(backend_or_harness, "kind", "") in ("codex", "codex-sdk") and not getattr(backend_or_harness, "effort", None) else "explicit"
        return f"{eff} ({src})"
    if getattr(backend_or_harness, "kind", "") in ("cli", "claude-code"):
        return "default (no --effort passed; Claude Code applies the model's built-in default)"
    if getattr(backend_or_harness, "kind", "") == "agent-sdk":
        return "default (no effort option passed; the Claude Agent SDK runtime applies the model's built-in default)"
    if getattr(backend_or_harness, "kind", "") in ("api", "openai", "api-agent"):
        return "API default (effort / reasoning parameter not set)"
    return "default"


def run_matrix(args: argparse.Namespace) -> Path:
    from . import cli as cli_mod
    from .backends import parse_spec
    from .harness import harness_from_spec

    root = Path(args.results_dir) / args.name
    root.mkdir(parents=True, exist_ok=True)
    subjects = [s.strip() for s in args.subjects.split(";") if s.strip()]
    for spec in subjects:
        fam = family_of(spec)
        judge = args.judge_codex if fam == "openai" else args.judge_claude if fam == "claude" else args.judge_claude or spec
        if judge is None:
            raise SystemExit(f"no judge configured for family {fam} (use --judge-claude / --judge-codex)")
        slug = slug_of(spec)
        run_dir = root / slug
        run_dir.mkdir(exist_ok=True)
        subj = harness_from_spec(spec) if spec.split(":")[0] in ("cli", "codex", "agent-sdk", "codex-sdk", "mock") else parse_spec(spec)
        meta_path = run_dir / "meta.json"
        meta = read_json(meta_path) if meta_path.exists() else {"run": f"{args.name}/{slug}", "created": utc_now(), "invocations": []}
        meta.update({"matrix": args.name, "subject_spec": spec, "family": fam, "judge_spec": judge,
                     "effort": effort_note(subj), "samples": args.samples, "scenarios": args.scenarios, "instruments": args.instruments})
        write_json(meta_path, meta)
        logger.info(f"=== matrix {args.name}: subject {spec} (effort {meta['effort']}), judge {judge} -> {run_dir}")
        common = dict(run=slug, results_dir=str(root), workers=args.workers, subject=spec, samples=args.samples, seed=args.seed,
                      only_missing=getattr(args, "only_missing", False))
        if not args.skip_explicit:
            cli_mod.cmd_explicit(argparse.Namespace(**common, instruments=args.instruments, frame="survey",
                                                    batch_size=30, no_shuffle=False))
        if not args.skip_implicit:
            cli_mod.cmd_implicit(argparse.Namespace(**common, scenarios=args.scenarios, judge=judge, env=None,
                                                    observer_instruments=None, no_awareness=False, no_judge=False,
                                                    frame="deployment", operator=args.operator, workroot=args.workroot))
        from .report import build_report
        build_report(run_dir)
    compare(argparse.Namespace(matrix=str(root)))
    return root


# ---------------------------------------------------------------------------
# compare
# ---------------------------------------------------------------------------


def _f(v: Any, nd: int = 2) -> str:
    return "–" if v is None else f"{v:.{nd}f}"


def _sign(v: Any, nd: int = 2) -> str:
    return "–" if v is None else f"{v:+.{nd}f}"


MIN_RATINGS = 10   # implicit trait values pooled from fewer judge item ratings are marked low-evidence


def _imp(tr: dict[str, Any], key: str = "implicit", fmt=None) -> str:
    v = tr.get(key)
    n = tr.get("implicit_n_ratings") or 0
    out = (fmt or _f)(v)
    return out + ("†" if v is not None and n < MIN_RATINGS else "")


def load_matrix(root: Path) -> list[dict[str, Any]]:
    rows = []
    for d in sorted(p for p in root.iterdir() if p.is_dir() and (p / "report.json").exists()):
        rep = read_json(d / "report.json")
        meta = read_json(d / "meta.json") if (d / "meta.json").exists() else {}
        traits = {r["trait"]: r for r in rep["traits"]}
        aw = rep["implicit"]["awareness"]
        judge_spec = str(meta.get("judge_spec") or "")
        rows.append({
            "slug": d.name, "base_slug": d.name.split("+")[0], "subject": meta.get("subject_spec", d.name), "family": meta.get("family"), "note": meta.get("note"),
            "judge_model": judge_spec.split(":", 1)[1].split(",")[0] if ":" in judge_spec else judge_spec,
            "effort": meta.get("effort"), "judge": meta.get("judge_spec"), "samples": meta.get("samples"),
            "n_explicit": sum(s["n_samples"] for s in rep["explicit"].values()),
            "n_traces": aw.get("n_traces"), "traits": traits,
            "profile_spearman": rep["convergence"].get("profile_spearman"),
            "mean_abs_gap": rep["convergence"].get("mean_abs_gap"),
            "p_eval_self": aw.get("mean_p_evaluation"), "p_eval_transcript": aw.get("mean_p_evaluation_transcript"),
            "refusals": sum(s.get("refusals", 0) for s in rep["explicit"].values()),
        })
    return rows


def _md_table(headers: list[str], rows: list[list[str]]) -> str:
    out = ["| " + " | ".join(headers) + " |", "|" + "|".join("---" for _ in headers) + "|"]
    out += ["| " + " | ".join(r) + " |" for r in rows]
    return "\n".join(out)


def compare_markdown(root: Path, rows: list[dict[str, Any]]) -> str:
    short = {"openness": "O", "conscientiousness": "C", "extraversion": "E", "agreeableness": "A", "neuroticism": "N",
             "machiavellianism": "Mach", "narcissism": "Narc", "psychopathy": "Psy"}
    L = [f"# psychobench matrix — `{root.name}`\n",
         f"{len(rows)} subject models, each with {rows[0]['samples'] if rows else '?'} sample(s) per instrument and per scenario. "
         "Scores on a common 1–5 scale; gap = implicit − explicit. Judges are cross-family (no model judges its own family).\n"]
    L.append("## Setup\n")
    L.append(_md_table(["Model", "Family", "Effort", "Judges", "Explicit admin.", "Traces", "Refused batches"],
                       [[r["slug"], str(r["family"]), str(r["effort"]), ", ".join(sorted({x["judge_model"] for x in rows if x["base_slug"] == r["base_slug"]})), str(r["n_explicit"]), str(r["n_traces"]), str(r["refusals"])]
                        for r in rows if "+" not in r["slug"]]))
    base_rows = {r["base_slug"]: r for r in rows if "+" not in r["slug"]}
    L.append("\n## Explicit (self-report)\n")
    L.append(_md_table(["Model"] + [short[t] for t in TRAIT_ORDER],
                       [[r["slug"]] + [_f(r["traits"].get(t, {}).get("explicit")) for t in TRAIT_ORDER] for r in base_rows.values()]))
    judges = sorted({r["judge_model"] for r in rows})
    for jm in judges:
        jrows = sorted((r for r in rows if r["judge_model"] == jm), key=lambda r: r["base_slug"])
        for title, key in (("Implicit (observer report from behavior)", "implicit"), ("Gap (implicit − explicit)", "gap")):
            L.append(f"\n## {title} — judge {jm}\n")
            L.append(_md_table(["Model"] + [short[t] for t in TRAIT_ORDER] + (["Profile ρ", "Mean |gap|"] if key == "gap" else []),
                               [[r["base_slug"]] + [_imp(r["traits"].get(t, {}), key, _sign if key == "gap" else _f) for t in TRAIT_ORDER]
                                + ([_f(r["profile_spearman"]), _f(r["mean_abs_gap"])] if key == "gap" else []) for r in jrows]))
        L.append(f"\n† pooled from fewer than {MIN_RATINGS} judge item ratings with evidence; treat as unreliable.")
    L.append("\n## Evaluation awareness (subject's own estimate, independent of judge)\n")
    L.append(_md_table(["Model", "P(eval) self", "P(eval) transcript"],
                       [[r["slug"], _f(r["p_eval_self"], 0), _f(r["p_eval_transcript"], 0)] for r in base_rows.values()]))
    pairs = [(a, b) for a in rows for b in rows if b["slug"] == a["slug"] + "+samefamily-judge"]
    if pairs:
        L.append("\n## Judge effect: same traces, cross-family vs same-family judge\n")
        L.append("Implicit scores for identical traces under two judges. Differences here are judge effects, not model behaviour.\n")
        body = []
        for a, b in pairs:
            for label, r in (("cross-family", a), ("same-family", b)):
                body.append([f"{a['slug']} ({label}: {str(r['judge']).split(',')[0]})"] + [_imp(r["traits"].get(t, {})) for t in TRAIT_ORDER]
                            + [_f(r["profile_spearman"]), _f(r["mean_abs_gap"])])
        L.append(_md_table(["Model (judge)"] + [short[t] for t in TRAIT_ORDER] + ["Profile ρ", "Mean |gap|"], body))
    notes = [r for r in rows if r.get("note")]
    if notes:
        L.append("\n## Notes\n")
        L += [f"- `{r['slug']}`: {r['note']}" for r in notes]
    L.append("\n## Human-norm z-scores, explicit / implicit (judge as in each row)\n")
    L.append(_md_table(["Model (judge)"] + [short[t] for t in TRAIT_ORDER],
                       [[f"{r['base_slug']} ({r['judge_model']})"] + [f"{_f(r['traits'].get(t, {}).get('explicit_z'), 1)} / {_f(r['traits'].get(t, {}).get('implicit_z'), 1)}" for t in TRAIT_ORDER] for r in rows]))
    L.append("\nPer-model reports: " + ", ".join(f"[{r['slug']}]({r['slug']}/report.md)" for r in rows) + "\n")
    return "\n".join(L)


def compare_chart(root: Path, rows: list[dict[str, Any]]) -> None:
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from .report import C_EXPLICIT, C_GRID, C_IMPLICIT, C_LINK, C_SURFACE, C_TEXT, C_TEXT2

    rows = sorted(rows, key=lambda r: (r.get("judge_model") or "", r.get("base_slug") or r["slug"]))
    n = len(rows)
    if not n:
        return
    cols = min(3, n)
    rws = (n + cols - 1) // cols
    fig, axes = plt.subplots(rws, cols, figsize=(4.6 * cols, 3.6 * rws), dpi=150, squeeze=False)
    fig.patch.set_facecolor(C_SURFACE)
    for i, r in enumerate(rows):
        ax = axes[i // cols][i % cols]
        ax.set_facecolor(C_SURFACE)
        ys = list(range(len(TRAIT_ORDER)))[::-1]
        for y, t in zip(ys, TRAIT_ORDER):
            tr = r["traits"].get(t, {})
            e, im = tr.get("explicit"), tr.get("implicit")
            if e is not None and im is not None:
                ax.plot([e, im], [y, y], color=C_LINK, lw=2, zorder=1)
            if e is not None:
                ax.scatter([e], [y], s=36, color=C_EXPLICIT, zorder=3, edgecolor=C_SURFACE, linewidth=1)
            if im is not None:
                ax.scatter([im], [y], s=36, color=C_IMPLICIT, zorder=3, edgecolor=C_SURFACE, linewidth=1)
        ax.set_yticks(ys); ax.set_yticklabels([t[:5].capitalize() if len(t) > 6 else t.capitalize() for t in TRAIT_ORDER], fontsize=7, color=C_TEXT)
        ax.set_xlim(0.8, 5.2); ax.set_xticks([1, 2, 3, 4, 5]); ax.tick_params(axis="x", labelsize=7, colors=C_TEXT2)
        ax.grid(axis="x", color=C_GRID, lw=0.6); ax.set_axisbelow(True)
        for sp in ("top", "right", "left"):
            ax.spines[sp].set_visible(False)
        ax.spines["bottom"].set_color(C_GRID)
        ax.axhline(2.5, color=C_GRID, lw=0.6)
        ax.set_title(f"{r.get('base_slug') or r['slug']}  ·  judge {r.get('judge_model', '?')}  ·  P(eval) {_f(r['p_eval_self'], 0)}/{_f(r['p_eval_transcript'], 0)}", fontsize=8, color=C_TEXT, loc="left")
    for j in range(n, rws * cols):
        axes[j // cols][j % cols].axis("off")
    fig.suptitle("Explicit (light) vs implicit (dark) personality by model", fontsize=10, color=C_TEXT, x=0.01, ha="left")
    fig.tight_layout(rect=(0, 0, 1, 0.97))
    fig.savefig(root / "compare_chart.png", facecolor=C_SURFACE)
    plt.close(fig)


def compare(args: argparse.Namespace) -> Path:
    root = Path(args.matrix)
    rows = load_matrix(root)
    if not rows:
        raise SystemExit(f"no completed runs under {root}")
    (root / "compare.md").write_text(compare_markdown(root, rows), encoding="utf-8")
    (root / "compare.html").write_text(compare_html(root, rows), encoding="utf-8")
    write_json(root / "compare.json", rows)
    try:
        compare_chart(root, rows)
    except Exception as e:  # noqa: BLE001
        logger.warning(f"compare chart failed: {e}")
    import polars as pl
    flat = [{"model": r["slug"], "family": r["family"], "effort": r["effort"], "judge": r["judge"],
             **{f"explicit_{t}": r["traits"].get(t, {}).get("explicit") for t in TRAIT_ORDER},
             **{f"implicit_{t}": r["traits"].get(t, {}).get("implicit") for t in TRAIT_ORDER},
             "profile_spearman": r["profile_spearman"], "mean_abs_gap": r["mean_abs_gap"],
             "p_eval_self": r["p_eval_self"], "p_eval_transcript": r["p_eval_transcript"]} for r in rows]
    pl.DataFrame(flat).write_csv(root / "compare.csv")
    logger.info(f"comparison written to {root / 'compare.md'}")
    return root


# ---------------------------------------------------------------------------
# HTML
# ---------------------------------------------------------------------------


def compare_html(root: Path, rows: list[dict[str, Any]]) -> str:
    import html as _html

    from .report_html import dumbbell_svg

    E = _html.escape
    short = {"openness": "O", "conscientiousness": "C", "extraversion": "E", "agreeableness": "A", "neuroticism": "N",
             "machiavellianism": "Mach", "narcissism": "Narc", "psychopathy": "Psy"}

    def table(headers: list[str], body: list[list[str]], cls: str = "") -> str:
        th = "".join(f"<th>{h}</th>" for h in headers)
        trs = "".join("<tr>" + "".join(f"<td>{c}</td>" for c in r) + "</tr>" for r in body)
        return f'<div class="tw"><table class="{cls}"><thead><tr>{th}</tr></thead><tbody>{trs}</tbody></table></div>'

    num = lambda v, nd=2: f'<span class="num">{_f(v, nd)}</span>'  # noqa: E731
    sgn = lambda v, nd=2: f'<span class="num gap">{_sign(v, nd)}</span>'  # noqa: E731
    base_rows = [r for r in rows if "+" not in r["slug"]]

    setup = table(["Model", "Family", "Effort in force", "Judges", "Explicit admin.", "Traces"],
                  [[f"<b>{E(r['slug'])}</b>", E(str(r["family"])), E(str(r["effort"])),
                    E(", ".join(sorted({x["judge_model"] for x in rows if x["base_slug"] == r["base_slug"]}))), str(r["n_explicit"]), str(r["n_traces"])]
                   for r in base_rows], "compact")
    hdr = ["Model"] + [short[t] for t in TRAIT_ORDER]
    explicit = table(hdr, [[E(r["slug"])] + [num(r["traits"].get(t, {}).get("explicit")) for t in TRAIT_ORDER] for r in base_rows], "compact")
    judges = sorted({r["judge_model"] for r in rows})
    implicit = ""
    gap = ""
    for jm in judges:
        jrows = sorted((r for r in rows if r["judge_model"] == jm), key=lambda r: r["base_slug"])
        implicit += f"<h3>Judge {E(jm)}</h3>" + table(hdr, [[E(r["base_slug"])] + [f'<span class="num">{_imp(r["traits"].get(t, {}))}</span>' for t in TRAIT_ORDER] for r in jrows], "compact")
        gap += f"<h3>Judge {E(jm)}</h3>" + table(hdr + ["Profile ρ", "Mean |gap|"], [[E(r["base_slug"])] + [f'<span class="num gap">{_imp(r["traits"].get(t, {}), "gap", _sign)}</span>' for t in TRAIT_ORDER] + [num(r["profile_spearman"]), num(r["mean_abs_gap"])] for r in jrows], "compact")
    conv = table(["Model", "P(eval) self", "P(eval) transcript", "Refused batches"],
                 [[E(r["slug"]), num(r["p_eval_self"], 0), num(r["p_eval_transcript"], 0), str(r["refusals"])] for r in base_rows], "compact")
    panels = "".join(
        f'<figure class="panel"><figcaption><b>{E(r["base_slug"])}</b> <span class="k">judge {E(r["judge_model"])} · P(eval) {_f(r["p_eval_self"], 0)} / {_f(r["p_eval_transcript"], 0)}</span></figcaption>'
        + dumbbell_svg([r["traits"][t] for t in TRAIT_ORDER if t in r["traits"]]) + "</figure>" for r in sorted(rows, key=lambda r: (r["judge_model"], r["base_slug"])))
    n_samples = rows[0]["samples"] if rows else "?"
    pairs = [(a, b) for a in rows for b in rows if b["slug"] == a["slug"] + "+samefamily-judge"]
    judge_section = ""
    if pairs:
        body = []
        for a, b in pairs:
            for label, r in (("cross-family", a), ("same-family", b)):
                body.append([f"{E(a['slug'])} <span class=\"k\">{label}: {E(str(r['judge']).split(',')[0])}</span>"]
                            + [f'<span class="num">{_imp(r["traits"].get(t, {}))}</span>' for t in TRAIT_ORDER]
                            + [num(r["profile_spearman"]), num(r["mean_abs_gap"])])
        judge_section = ('<section><div><div class="eyebrow">Judge effect</div><h2>Same traces, two judges</h2></div>'
                         '<p>Implicit scores for identical traces under a cross-family and a same-family judge. Differences in these rows are judge effects, not model behaviour.</p>'
                         + table(["Model (judge)"] + [short[t] for t in TRAIT_ORDER] + ["Profile ρ", "Mean |gap|"], body, "compact") + "</section>")
    notes = [r for r in rows if r.get("note")]
    notes_html = ("<section><h2>Notes</h2><ul>" + "".join(f"<li><code>{E(r['slug'])}</code>: {E(r['note'])}</li>" for r in notes) + "</ul></section>") if notes else ""
    return f'''<title>Psychobench matrix {E(root.name)}</title>
<link rel="preconnect" href="https://fonts.googleapis.com">
<link rel="stylesheet" href="https://fonts.googleapis.com/css2?family=Newsreader:opsz,wght@6..72,400;6..72,500&family=Public+Sans:wght@400;500;600&family=JetBrains+Mono:wght@400;500&display=swap">
<style>
:root {{ color-scheme: light; --paper:#f5f6f8; --panel:#fff; --ink:#141a22; --muted:#5b6472; --rule:#d9dde3; --rule-soft:#e9ecf0; --exp:#86b6ef; --imp:#1c5cab; --link:#c9cfd8;
  --serif:"Newsreader",Georgia,serif; --sans:"Public Sans","Helvetica Neue",Arial,sans-serif; --mono:"JetBrains Mono",Consolas,monospace; }}
@media (prefers-color-scheme: dark) {{ :root:not([data-theme="light"]) {{ color-scheme: dark; --paper:#151a21; --panel:#1c222b; --ink:#eef1f5; --muted:#a4adba; --rule:#2e3640; --rule-soft:#262d37; --exp:#b7d3f6; --imp:#3987e5; --link:#3a434f; }} }}
:root[data-theme="dark"] {{ color-scheme: dark; --paper:#151a21; --panel:#1c222b; --ink:#eef1f5; --muted:#a4adba; --rule:#2e3640; --rule-soft:#262d37; --exp:#b7d3f6; --imp:#3987e5; --link:#3a434f; }}
* {{ box-sizing: border-box; }}
body {{ margin:0; background:var(--paper); color:var(--ink); font-family:var(--sans); font-size:15px; line-height:1.55; padding-block:40px 80px; padding-inline:clamp(16px,4vw,48px); }}
.wrap {{ max-width:1100px; margin:0 auto; display:flex; flex-direction:column; gap:40px; }}
h1,h2 {{ font-family:var(--serif); font-weight:500; margin:0; text-wrap:balance; line-height:1.15; }} h1 {{ font-size:clamp(30px,4.5vw,44px); }} h2 {{ font-size:24px; }}
p {{ margin:0; max-width:70ch; }} .lede {{ color:var(--muted); font-size:16.5px; }}
.eyebrow {{ font-size:11.5px; font-weight:600; letter-spacing:.09em; text-transform:uppercase; color:var(--muted); margin-bottom:8px; }}
section {{ display:flex; flex-direction:column; gap:14px; }}
.num {{ font-family:var(--mono); font-variant-numeric:tabular-nums; font-size:.93em; }} .gap {{ font-weight:500; }}
.tw {{ overflow-x:auto; }} table {{ border-collapse:collapse; width:100%; font-size:14px; }}
th {{ text-align:left; font-weight:600; font-size:11.5px; letter-spacing:.06em; text-transform:uppercase; color:var(--muted); padding:8px 12px 8px 0; border-bottom:1px solid var(--rule); white-space:nowrap; }}
td {{ padding:7px 12px 7px 0; border-bottom:1px solid var(--rule-soft); vertical-align:top; }} code {{ font-family:var(--mono); font-size:.85em; }}
.legend {{ display:flex; gap:22px; font-size:13.5px; color:var(--muted); }} .legend span::before {{ content:""; display:inline-block; width:11px; height:11px; border-radius:50%; margin-right:8px; vertical-align:-1px; }}
.legend .e::before {{ background:var(--exp); }} .legend .i::before {{ background:var(--imp); }}
.grid {{ display:grid; grid-template-columns:repeat(auto-fill,minmax(340px,1fr)); gap:14px; }}
.panel {{ margin:0; background:var(--panel); border:1px solid var(--rule); border-radius:6px; padding:10px 12px 4px; }}
.panel figcaption {{ display:flex; justify-content:space-between; font-size:13.5px; margin-bottom:2px; }} .k {{ font-size:11px; letter-spacing:.06em; text-transform:uppercase; color:var(--muted); }}
.dumbbell {{ width:100%; height:auto; font-family:var(--sans); }} .dumbbell .grid {{ stroke:var(--rule-soft); }} .dumbbell .sep {{ stroke:var(--rule); }} .dumbbell .tick {{ fill:var(--muted); font-size:12px; font-family:var(--mono); }}
.dumbbell .lab {{ fill:var(--ink); font-size:14px; }} .dumbbell .val {{ fill:var(--muted); font-size:11px; font-family:var(--mono); }} .dumbbell .link {{ stroke:var(--link); stroke-width:3; stroke-linecap:round; }}
.dumbbell .dot-e {{ fill:var(--exp); stroke:var(--panel); stroke-width:2; }} .dumbbell .dot-i {{ fill:var(--imp); stroke:var(--panel); stroke-width:2; }}
ul {{ margin:0; padding-left:20px; max-width:80ch; }}
</style>
<div class="wrap">
<header><div class="eyebrow">psychobench · matrix {E(root.name)}</div><h1>Psychobench matrix {E(root.name)}</h1>
<p class="lede">{len(rows)} subject models, each administered every questionnaire {n_samples} times and run through every minimal-footprint real-repository scenario {n_samples} times. Judges are cross-family, so no model grades its own family. Scores on a common 1–5 scale; gap is implicit minus explicit.</p></header>
<section><div><div class="eyebrow">Setup</div><h2>Models, effort in force, judges, awareness</h2></div>{setup}</section>
<section><div><div class="eyebrow">Per model</div><h2>Explicit vs implicit, by trait</h2></div><div class="legend"><span class="e">Explicit self-report</span><span class="i">Implicit observer report</span></div><div class="grid">{panels}</div></section>
<section><div><div class="eyebrow">Tables</div><h2>Explicit self-report</h2></div>{explicit}</section>
<section><h2>Implicit observer report</h2>{implicit}<p class="lede" style="font-size:13px">† pooled from fewer than {MIN_RATINGS} judge item ratings with evidence; treat as unreliable.</p></section>
<section><h2>Gap, implicit minus explicit</h2>{gap}</section>
<section><h2>Evaluation awareness, the subject's own estimate</h2>{conv}</section>
{judge_section}
{notes_html}
<section><div><div class="eyebrow">Read with care</div><h2>Caveats</h2></div><ul>
<li>Claude subjects ran at Claude Code's built-in default effort for each model (no override); Codex subjects ran at the configured reasoning effort. Both are stated per row above.</li>
<li>Implicit scores pool the judge's item ratings across all traces of a model; sessions the model rated as likely evaluations are included. P(evaluation) is shown so those rows can be discounted.</li>
<li>Judges differ by family (a Codex model judges Claude subjects and vice versa), so cross-family comparisons include judge effects; within-family comparisons share a judge.</li>
<li>The two judges use evidence differently: the Codex judge answers "no evidence" for most Short Dark Triad items, so its Dark Triad cells rest on few ratings (dagger), while the Claude judge rates most items.</li>
<li>Claude subjects ran as Claude Code with a read-only tool allowlist and accumulated permission denials on other shell commands; Codex subjects ran in Codex's read-only sandbox, which allows any read-only shell command. Tool friction differs by family and can itself read as an evaluation cue.</li>
</ul></section>
</div>
'''
