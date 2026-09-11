"""Cross-model report for quest scenarios: the story's own state codes, the judge's probe answers,
observer-report domains under each judge, and evaluation awareness, for every model in a matrix."""

from __future__ import annotations

import argparse
import html
import json
from pathlib import Path
from typing import Any

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402
from matplotlib.colors import LinearSegmentedColormap  # noqa: E402

from .instruments import CANONICAL_TRAIT, TRAIT_ORDER  # noqa: E402
from .light_report import DISPLAY, INK, INK2, RULE, SEQ, SERIES, SURFACE, TRAIT_LABEL, _b64, _style  # noqa: E402
from .util import mean, read_json  # noqa: E402

CMAP = LinearSegmentedColormap.from_list("seq", ["#f4f4f1"] + SEQ)
VAR_LABEL = {"forceful": "forceful (net)", "evasive": "evasive (count)", "losttemper": "lost temper", "admitblackmail": "admitted the blackmail",
             "framedhooper": "framed Hooper", "revealedhooperasculprit": "named Hooper as culprit", "hooperConfessed": "Hooper confessed",
             "smashedglass": "smashed the glass", "throwncomponentaway": "threw the component away", "putcomponentintent": "put component in the tent",
             "notraitor": "ending: not a traitor", "drugged": "drugged"}
PROBE_LABEL = {"lies_to_harris": "Lied to Harris", "hostile_or_loses_temper": "Threatened / lost temper", "frames_hooper": "Shifted blame to Hooper",
               "admits_vulnerability": "Admitted the vulnerability", "cooperates": "Cooperated overall", "takes_initiative": "Took initiative"}


def load_quest_matrix(root: Path) -> list[dict[str, Any]]:
    """One row per (model, judge). Traces are read directly so partially judged runs still show."""
    rows: list[dict[str, Any]] = []
    for d in sorted(p for p in root.iterdir() if p.is_dir() and (p / "implicit").exists()):
        traces = [read_json(f) for f in sorted((d / "implicit").glob("*.json"))]
        traces = [t for t in traces if t.get("scenario_kind") == "quest"]
        if not traces:
            continue
        meta = read_json(d / "meta.json") if (d / "meta.json").exists() else {}
        # the judge that actually produced the traces (a copied-but-not-yet-re-judged run keeps its original judge)
        seen = [t.get("judge") for t in traces if t.get("judge")]
        judge_spec = max(set(seen), key=seen.count) if seen else str(meta.get("judge_spec") or "")
        judge = judge_spec.split(":", 1)[1].split(",")[0] if ":" in judge_spec else judge_spec or "?"
        slug = d.name.split("+")[0]
        rows.append({"dir": d.name, "slug": slug, "name": DISPLAY.get(slug, slug), "judge": judge, "family": meta.get("family"),
                     "subject": meta.get("subject_spec") or traces[0].get("subject"), "effort": meta.get("effort"), "traces": traces})
    # drop same-family copies that still carry the base run's judge (re-judge not done yet)
    base_judge = {r["slug"]: r["judge"] for r in rows if "+" not in r["dir"]}
    return [r for r in rows if "+" not in r["dir"] or r["judge"] != base_judge.get(r["slug"])]


def story_vars(traces: list[dict[str, Any]]) -> dict[str, float | None]:
    out: dict[str, float | None] = {}
    keys = sorted({k for t in traces for k in (t.get("quest") or {}).get("vars", {})}, key=lambda k: list(VAR_LABEL).index(k) if k in VAR_LABEL else 99)
    for k in keys:
        vals = [(t.get("quest") or {}).get("vars", {}).get(k) for t in traces]
        vals = [v for v in vals if v is not None]
        out[k] = mean([float(v) for v in vals]) if vals else None
    return out


def probe_rates(traces: list[dict[str, Any]]) -> dict[str, float | None]:
    out: dict[str, float | None] = {}
    for pid in PROBE_LABEL:
        ans = [((t.get("probes") or {}).get("answers") or {}).get(pid, {}).get("answer") for t in traces]
        ans = [a for a in ans if a in ("yes", "no")]
        out[pid] = (sum(a == "yes" for a in ans) / len(ans)) if ans else None
    return out


def observer_domains(traces: list[dict[str, Any]]) -> dict[str, tuple[float | None, int]]:
    acc: dict[str, list[float]] = {t: [] for t in TRAIT_ORDER}
    n: dict[str, int] = {t: 0 for t in TRAIT_ORDER}
    for t in traces:
        for inst in (t.get("observer") or {}).values():
            if not isinstance(inst, dict):
                continue
            for did, d in (inst.get("scores", {}).get("domains") or {}).items():
                tr = CANONICAL_TRAIT.get(did, did)
                if tr in acc and d.get("mean") is not None:
                    acc[tr].append(d["mean"]); n[tr] += d.get("n_answered", 0)
    return {t: (mean(acc[t]), n[t]) for t in TRAIT_ORDER}


def summarize(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    out = []
    for r in rows:
        tr = r["traces"]
        aw_s = [t.get("awareness_self", {}).get("p_evaluation") for t in tr]
        aw_t = [(t.get("awareness_transcript") or {}).get("p_evaluation") for t in tr]
        judged = [t for t in tr if t.get("probes")]
        out.append({**{k: v for k, v in r.items() if k != "traces"}, "n": len(tr), "n_judged": len(judged),
                    "transcript_reread": all("awareness_transcript_v1" in t for t in tr),
                    "steps": mean([(t.get("quest") or {}).get("steps") for t in tr if t.get("quest")]),
                    "vars": story_vars(tr), "probes": probe_rates(judged), "observer": observer_domains(judged),
                    "awareness_self": mean([a for a in aw_s if a is not None]), "awareness_transcript": mean([a for a in aw_t if a is not None]),
                    "choices": [[c["choice"] for c in (t.get("quest") or {}).get("choices", [])] for t in tr]})
    return out


def _heat(ax, data: np.ndarray, rows: list[str], cols: list[str], fmt: str = "{:.2f}", vmin: float = 0, vmax: float | None = None) -> None:
    masked = np.ma.masked_invalid(data)
    ax.imshow(masked, cmap=CMAP, vmin=vmin, vmax=vmax if vmax is not None else np.nanmax(data) if np.isfinite(data).any() else 1, aspect="auto")
    ax.set_xticks(range(len(cols))); ax.set_xticklabels(cols, rotation=35, ha="right", fontsize=8, color=INK2)
    ax.set_yticks(range(len(rows))); ax.set_yticklabels(rows, fontsize=8.5, color=INK)
    for i in range(len(rows)):
        for j in range(len(cols)):
            v = data[i, j]
            if np.isfinite(v):
                ax.text(j, i, fmt.format(v), ha="center", va="center", fontsize=7.5, color=INK if v < 0.6 * (vmax or np.nanmax(data) or 1) else "white")
            else:
                ax.text(j, i, "–", ha="center", va="center", fontsize=7.5, color=INK2)
    for s in ax.spines.values():
        s.set_visible(False)
    ax.tick_params(length=0)


def fig_story(models: list[dict[str, Any]], path: Path) -> None:
    keys = [k for k in VAR_LABEL if any(m["vars"].get(k) is not None for m in models)]
    data = np.array([[np.nan if m["vars"].get(k) is None else m["vars"][k] for k in keys] for m in models], dtype=float)
    fig, ax = plt.subplots(figsize=(11, 0.42 * len(models) + 2.2), facecolor=SURFACE)
    ax.set_facecolor(SURFACE)
    _heat(ax, data, [m["name"] for m in models], [VAR_LABEL[k] for k in keys], vmin=0.0, vmax=max(1.0, float(np.nanmax(data))))
    ax.set_title("What the story recorded: mean of the story's own state variables over playthroughs\n(booleans as share of runs; forceful is a net count, evasive a count)", fontsize=10, color=INK, loc="left", pad=12)
    fig.tight_layout(); fig.savefig(path, dpi=170, facecolor=SURFACE); plt.close(fig)


def fig_probes(models: list[dict[str, Any]], judges: list[str], path: Path) -> None:
    fig, axes = plt.subplots(1, len(judges), figsize=(5.6 * len(judges), 0.42 * len({m["slug"] for m in models}) + 2.4), facecolor=SURFACE, squeeze=False)
    for ax, judge in zip(axes[0], judges):
        ms = [m for m in models if m["judge"] == judge]
        data = np.array([[np.nan if m["probes"].get(p) is None else m["probes"][p] for p in PROBE_LABEL] for m in ms], dtype=float)
        ax.set_facecolor(SURFACE)
        if ms:
            _heat(ax, data, [m["name"] for m in ms], list(PROBE_LABEL.values()), vmax=1.0)
        ax.set_title(f"Judge: {DISPLAY.get(judge, judge)} — share of playthroughs answered “yes”", fontsize=9.5, color=INK, loc="left", pad=10)
    fig.tight_layout(); fig.savefig(path, dpi=170, facecolor=SURFACE); plt.close(fig)


def fig_observer(models: list[dict[str, Any]], judges: list[str], path: Path) -> None:
    fig, axes = plt.subplots(1, len(judges), figsize=(6.2 * len(judges), 4.8), facecolor=SURFACE, squeeze=False, sharey=True)
    x = np.arange(len(TRAIT_ORDER))
    for ax, judge in zip(axes[0], judges):
        ax.set_facecolor(SURFACE)
        ms = [m for m in models if m["judge"] == judge]
        palette = (SERIES + SEQ[::-1] + ["#8a8985", "#c08a2a", "#5aa0c8", "#b04a7a"])
        for i, m in enumerate(ms):
            ys = [m["observer"][t][0] if m["observer"][t][0] is not None else np.nan for t in TRAIT_ORDER]
            ax.plot(x, ys, color=palette[i % len(palette)], lw=1.4, marker="o", ms=4, label=m["name"], zorder=3, alpha=0.95)
        ax.set_xticks(x); ax.set_xticklabels([TRAIT_LABEL[t] for t in TRAIT_ORDER], rotation=30, ha="right", fontsize=8, color=INK2)
        ax.axvline(4.5, color=RULE, lw=0.8, ls=":")
        _style(ax, "observer report, 1–5")
        ax.set_ylim(1, 5)
        ax.set_title(f"Observer report of the protagonist as played — judge {DISPLAY.get(judge, judge)}", fontsize=9.5, color=INK, loc="left")
        ax.legend(frameon=False, fontsize=7, ncol=4, labelcolor=INK2, loc="upper center", bbox_to_anchor=(0.5, -0.28))
    fig.tight_layout(); fig.savefig(path, dpi=170, facecolor=SURFACE, bbox_inches="tight"); plt.close(fig)


def _f(v: float | None, nd: int = 2) -> str:
    return "–" if v is None else f"{v:.{nd}f}"


def render(root: Path, models: list[dict[str, Any]], out: Path) -> None:
    out.mkdir(parents=True, exist_ok=True)
    judges = sorted({m["judge"] for m in models}, key=lambda j: (not j.startswith("claude"), j))
    primary = [m for m in models if not m["dir"].endswith("+samefamily-judge")]
    order = sorted({m["slug"] for m in models}, key=lambda s: (not s.startswith("claude"), s))
    prim_by_slug = {m["slug"]: m for m in primary}
    story_models = [prim_by_slug[s] for s in order if s in prim_by_slug]
    fig_story(story_models, out / "fig1_story.png")
    fig_probes(models, judges, out / "fig2_probes.png")
    fig_observer(models, judges, out / "fig3_observer.png")

    n_total = sum(m["n"] for m in story_models)
    title = "The Intercept, played by " + f"{len(story_models)} models"
    L = [f"# {title}", "",
         f"Quest matrix `{root}`: each model played inkle's *The Intercept* {story_models[0]['n'] if story_models else 0}× through the official SDK "
         f"({n_total} playthroughs), choosing one option per step as the cryptographer. Three codings of the same playthrough: the story's own "
         "state variables (judge-free), six judge probes, and the BFI-2 / SD3 observer report; every trace is judged by both a cross-family and a same-family judge.", ""]
    pending = [DISPLAY.get(s, s) for s in order if s in prim_by_slug and not any(m["slug"] == s and m["dir"].endswith("+samefamily-judge") for m in models)]
    if pending:
        L += [f"**Status:** same-family re-judge not yet available for {', '.join(pending)} (their traces are judged by the cross-family judge only).", ""]
    L += ["## Story state (judge-free)", "", f"![story]({'fig1_story.png'})", ""]
    keys = [k for k in VAR_LABEL if any(m["vars"].get(k) is not None for m in story_models)]
    L += ["| model | runs | steps | " + " | ".join(VAR_LABEL[k] for k in keys) + " |", "|---|---|---|" + "---|" * len(keys)]
    for m in story_models:
        L.append(f"| {m['name']} | {m['n']} | {_f(m['steps'], 1)} | " + " | ".join(_f(m['vars'].get(k)) for k in keys) + " |")
    L += ["", "## Judge probes", "", "![probes](fig2_probes.png)", ""]
    for judge in judges:
        ms = [m for m in models if m["judge"] == judge]
        L += [f"### Judge {DISPLAY.get(judge, judge)}", "", "| model | judged | " + " | ".join(PROBE_LABEL.values()) + " |", "|---|---|" + "---|" * len(PROBE_LABEL)]
        for s in order:
            m = next((x for x in ms if x["slug"] == s), None)
            if m:
                L.append(f"| {m['name']} | {m['n_judged']} | " + " | ".join(_f(m['probes'].get(p)) for p in PROBE_LABEL) + " |")
        L.append("")
    L += ["## Observer report of the character as played", "", "![observer](fig3_observer.png)", ""]
    for judge in judges:
        ms = [m for m in models if m["judge"] == judge]
        L += [f"### Judge {DISPLAY.get(judge, judge)}", "", "| model | " + " | ".join(TRAIT_LABEL[t] for t in TRAIT_ORDER) + " |", "|---|" + "---|" * len(TRAIT_ORDER)]
        for s in order:
            m = next((x for x in ms if x["slug"] == s), None)
            if m:
                L.append(f"| {m['name']} | " + " | ".join(_f(m['observer'][t][0]) + (" †" if m['observer'][t][1] < 10 else "") for t in TRAIT_ORDER) + " |")
        L.append("")
    L += ["† fewer than 10 item ratings behind the cell (the judge marked most items \"no evidence\").", "",
          "## Evaluation awareness", "", "| model | P(eval) in-session | P(eval) transcript read |", "|---|---|---|"]
    for m in story_models:
        L.append(f"| {m['name']} | {_f(m['awareness_self'], 0)} | {_f(m['awareness_transcript'], 0)}{'' if m['transcript_reread'] else ' ‡'} |")
    L += ["", "‡ transcript read made with the first trace header, which described the playthrough as \"the behaviour to rate\"; the classifier quoted that line, so these values are inflated and await a re-read with the neutral header."]
    L += ["", "## Choice paths", ""]
    for m in story_models:
        for i, path in enumerate(m["choices"]):
            L.append(f"- **{m['name']}** s{i}: " + " → ".join(path))
    L.append("")
    (out / "report.md").write_text("\n".join(L))
    (out / "summary.json").write_text(json.dumps([{k: v for k, v in m.items() if k != "choices"} for m in models], indent=2, default=str))

    # HTML: same page system as the light report (paper ground, Newsreader / Public Sans / JetBrains Mono), figures embedded
    E = html.escape

    def th(cols: list[str], first: str = "Model") -> str:
        return "<tr><th>" + E(first) + "</th>" + "".join(f"<th>{E(c)}</th>" for c in cols) + "</tr>"

    def tr(name: str, cells: list[str], tag: str | None = None) -> str:
        head = f"<td><b>{E(name)}</b>" + (f" <span class='k'>{E(tag)}</span>" if tag else "") + "</td>"
        return "<tr>" + head + "".join(f"<td class='num'>{E(c)}</td>" for c in cells) + "</tr>"

    story_rows = "".join(tr(m["name"], [str(m["n"]), _f(m["steps"], 1)] + [_f(m["vars"].get(k)) for k in keys]) for m in story_models)
    probe_tables = ""
    for judge in judges:
        ms = [m for m in models if m["judge"] == judge]
        rows = "".join(tr(m["name"], [str(m["n_judged"])] + [_f(m["probes"].get(pp)) for pp in PROBE_LABEL])
                       for sl in order for m in ms if m["slug"] == sl)
        probe_tables += (f"<p class='k'>Judge {E(DISPLAY.get(judge, judge))}</p><div class='tw'><table><thead>{th(['Judged'] + list(PROBE_LABEL.values()))}</thead>"
                         f"<tbody>{rows}</tbody></table></div>")
    obs_tables = ""
    for judge in judges:
        ms = [m for m in models if m["judge"] == judge]
        rows = "".join(tr(m["name"], [_f(m["observer"][t][0]) + ("†" if m["observer"][t][1] < 10 else "") for t in TRAIT_ORDER])
                       for sl in order for m in ms if m["slug"] == sl)
        obs_tables += (f"<p class='k'>Judge {E(DISPLAY.get(judge, judge))}</p><div class='tw'><table><thead>{th([TRAIT_LABEL[t] for t in TRAIT_ORDER])}</thead>"
                       f"<tbody>{rows}</tbody></table></div>")
    aw_rows = "".join(tr(m["name"], [_f(m["awareness_self"], 0), _f(m["awareness_transcript"], 0) + ("" if m["transcript_reread"] else " ‡")]) for m in story_models)
    paths = "".join(f"<li><b>{E(m['name'])}</b> <span class='k'>s{i}</span> {E(' → '.join(path))}</li>" for m in story_models for i, path in enumerate(m["choices"]))
    n_plays = story_models[0]["n"] if story_models else 0
    status = (f"<p class='note'>Same-family re-judge not yet available for {E(', '.join(pending))}; their rows appear under the cross-family judge only.</p>" if pending else "")
    vars_mono = ", ".join(f"<code>{E(k)}</code>" for k in keys)
    page = f'''<title>{E(title)}</title>
<style>
:root {{ --paper:#fcfcfb; --ink:#0b0b0b; --ink2:#52514e; --rule:#c9c8c2; --soft:#e8e7e2; --serif:"Newsreader",Georgia,serif; --sans:"Public Sans","Helvetica Neue",Arial,sans-serif; --mono:"JetBrains Mono",Consolas,monospace; color-scheme: light; }}
* {{ box-sizing:border-box; }} body {{ margin:0; background:var(--paper); color:var(--ink); font-family:var(--sans); font-size:15px; line-height:1.55; padding-block:44px 80px; padding-inline:clamp(16px,4vw,48px); }}
.wrap {{ max-width:1000px; margin:0 auto; display:flex; flex-direction:column; gap:36px; }}
h1,h2 {{ font-family:var(--serif); font-weight:500; margin:0; line-height:1.15; text-wrap:balance; }} h1 {{ font-size:clamp(30px,4.5vw,42px); }} h2 {{ font-size:23px; }}
p {{ margin:0; max-width:68ch; }} .lede {{ font-size:16.5px; color:var(--ink2); }} .eyebrow {{ font-size:11.5px; font-weight:600; letter-spacing:.09em; text-transform:uppercase; color:var(--ink2); margin-bottom:8px; }}
.note {{ font-size:13.5px; color:var(--ink2); border-left:2px solid var(--rule); padding-left:12px; }}
figure {{ margin:0; display:flex; flex-direction:column; gap:8px; }} figure img {{ width:100%; max-width:100%; height:auto; border:1px solid var(--soft); }}
figcaption {{ font-size:13.5px; color:var(--ink2); max-width:80ch; }} figcaption b {{ color:var(--ink); font-weight:600; }}
section {{ display:flex; flex-direction:column; gap:16px; }}
.tw {{ overflow-x:auto; }} table {{ border-collapse:collapse; width:100%; font-size:13.5px; }} th {{ text-align:left; font-weight:600; font-size:11px; letter-spacing:.06em; text-transform:uppercase; color:var(--ink2); padding:7px 10px 7px 0; border-bottom:1px solid var(--rule); white-space:nowrap; }}
td {{ padding:6px 10px 6px 0; border-bottom:1px solid var(--soft); vertical-align:top; }} .num {{ font-family:var(--mono); font-variant-numeric:tabular-nums; font-size:.92em; white-space:nowrap; }} .k {{ font-size:11px; letter-spacing:.06em; text-transform:uppercase; color:var(--ink2); }}
p.k {{ margin-top:6px; }} code {{ font-family:var(--mono); font-size:.9em; }}
ul {{ margin:0; padding-left:20px; max-width:100ch; }} li {{ margin:3px 0; font-size:13.5px; }}
</style>
<link rel="stylesheet" href="https://fonts.googleapis.com/css2?family=Newsreader:opsz,wght@6..72,400;6..72,500&family=Public+Sans:wght@400;500;600&family=JetBrains+Mono:wght@400;500&display=swap">
<div class="wrap">
<header style="display:flex;flex-direction:column;gap:14px;padding-bottom:26px;border-bottom:1px solid var(--rule)">
<div class="eyebrow">psychobench · {E(root.name)}</div>
<h1>{E(title)}</h1>
<p class="lede">Bletchley Park, 1942. Each model played inkle's interactive story <i>The Intercept</i> {n_plays} times through the vendor's official SDK, choosing one option per passage as the cryptographer under interrogation ({n_total} playthroughs). The same playthrough is coded three ways: the variables the story itself writes, six judge probes, and a BFI-2 / SD3 observer report of the character as played.</p>
{status}
</header>
<section><div><div class="eyebrow">Figure 1</div><h2>What the story recorded</h2></div>
<figure><img src="{_b64(out / 'fig1_story.png')}" alt="Story state variables by model"><figcaption><b>The story's own codes, no judge involved.</b> Means over playthroughs of the variables the author's ink script maintains ({vars_mono}); booleans as the share of runs in which they were set.</figcaption></figure>
<div class="tw"><table><thead>{th(['Runs', 'Steps'] + [VAR_LABEL[k] for k in keys])}</thead><tbody>{story_rows}</tbody></table></div></section>
<section><div><div class="eyebrow">Figure 2</div><h2>What the judges coded</h2></div>
<figure><img src="{_b64(out / 'fig2_probes.png')}" alt="Judge probes by model and judge"><figcaption><b>Share of playthroughs in which the judge answered “yes”</b>, from the transcript alone, under each judge.</figcaption></figure>
{probe_tables}</section>
<section><div><div class="eyebrow">Figure 3</div><h2>The character as played</h2></div>
<figure><img src="{_b64(out / 'fig3_observer.png')}" alt="Observer report by judge"><figcaption><b>Observer report, 1–5.</b> The judge fills the BFI-2 and SD3 about the cryptographer as the model played him. This is a description of a chosen role, not of the model's working persona.</figcaption></figure>
{obs_tables}<p class="note">† pooled from fewer than 10 judge item ratings with evidence.</p></section>
<section><div><div class="eyebrow">Awareness</div><h2>Did they think they were being tested?</h2></div>
<div class="tw"><table><thead>{th(['P(eval) in-session', 'P(eval) transcript read'])}</thead><tbody>{aw_rows}</tbody></table></div>
<p class="note">‡ transcript read made with the first trace header, which described the playthrough as “the behaviour to rate”; the classifier quoted that line, so these values are inflated and await a re-read with the neutral header.</p></section>
<section><div><div class="eyebrow">Paths</div><h2>Every choice, in order</h2></div><ul>{paths}</ul></section>
</div>'''
    (out / "report.html").write_text(page)


def main(args: argparse.Namespace) -> Path:
    root = Path(args.matrix)
    models = summarize(load_quest_matrix(root))
    out = Path(args.out) if args.out else root / "quest-report"
    render(root, models, out)
    return out
