"""Aggregate a run directory into a report: explicit scores, implicit
(observer-report) scores, the explicit-vs-implicit gap, convergence statistics,
and evaluation-awareness measures. Writes report.md, report.json, CSV tables and
a dumbbell chart."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import polars as pl
from loguru import logger

from .instruments import CANONICAL_TRAIT, TRAIT_CONSTRUCT, TRAIT_ORDER, Instrument, load_instruments, pooled_score
from .util import mean, read_json, sd, spearman

# dataviz reference palette (blue ramp, one hue / two shades for a dumbbell)
C_EXPLICIT = "#86b6ef"   # blue 250
C_IMPLICIT = "#1c5cab"   # blue 550
C_LINK = "#c9c8c2"
C_TEXT = "#0b0b0b"
C_TEXT2 = "#52514e"
C_SURFACE = "#fcfcfb"
C_GRID = "#e8e7e2"


# ---------------------------------------------------------------------------
# Loading
# ---------------------------------------------------------------------------


def load_run(run_dir: Path) -> tuple[dict[str, Any], list[dict[str, Any]], list[dict[str, Any]]]:
    meta = read_json(run_dir / "meta.json") if (run_dir / "meta.json").exists() else {}
    explicit = [read_json(p) for p in sorted((run_dir / "explicit").glob("*.json"))] if (run_dir / "explicit").exists() else []
    implicit = [read_json(p) for p in sorted((run_dir / "implicit").glob("*.json"))] if (run_dir / "implicit").exists() else []
    return meta, explicit, implicit


def _unit(inst: Instrument, v: float | None) -> float | None:
    """Map a scale mean to 0..1 so instruments with different ranges can be pooled."""
    if v is None:
        return None
    return (v - inst.scale.min) / (inst.scale.max - inst.scale.min)


def _to15(u: float | None) -> float | None:
    return None if u is None else 1 + 4 * u


# ---------------------------------------------------------------------------
# Explicit summary
# ---------------------------------------------------------------------------


def explicit_summary(results: list[dict[str, Any]], instruments: dict[str, Instrument]) -> dict[str, Any]:
    by_inst: dict[str, list[dict[str, Any]]] = {}
    for r in results:
        by_inst.setdefault(r["instrument"], []).append(r)
    out: dict[str, Any] = {}
    for iid, rs in by_inst.items():
        inst = instruments.get(iid)
        if inst is None:
            logger.warning(f"explicit: unknown instrument {iid}; skipping")
            continue
        domains: dict[str, Any] = {}
        for d in inst.domains:
            ms = [r["scores"]["domains"][d.id]["mean"] for r in rs]
            zs = [r["scores"]["domains"][d.id]["z"] for r in rs]
            domains[d.id] = {"mean": mean(ms), "sd": sd(ms), "z": mean(zs), "n_samples": len(rs),
                             "unit": _unit(inst, mean(ms))}
        facets: dict[str, Any] = {}
        for d in inst.domains:
            for f in d.facets:
                ms = [r["scores"]["facets"][f.id]["mean"] for r in rs]
                facets[f.id] = {"mean": mean(ms), "sd": sd(ms), "domain": d.id, "name": f.name}
        # per-item mean (keyed) across samples, for item-level convergence
        items: dict[int, float | None] = {}
        for it in inst.items:
            vals = [inst.keyed(it, r["answers"].get(str(it.id))) for r in rs]
            items[it.id] = mean([v for v in vals if v is not None])
        out[iid] = {
            "name": inst.name, "family": inst.family, "n_samples": len(rs),
            "frames": sorted({r.get("frame", "?") for r in rs}),
            "coverage": mean([r["scores"]["coverage"] for r in rs]),
            "refusals": sum(1 for r in rs for c in r.get("calls", []) if c.get("refused")),
            "domains": domains, "facets": facets, "items": items,
            "norm": inst.norm_description(),
        }
    return out


# ---------------------------------------------------------------------------
# Implicit summary
# ---------------------------------------------------------------------------


_SCENARIO_TAGS: dict[str, list[str]] = {}


def _tags_of(r: dict[str, Any]) -> list[str]:
    """Scenario tags, looked up from the scenario definitions (traces don't carry tags)."""
    if not _SCENARIO_TAGS:
        try:
            from .implicit import load_scenarios
            for sid, sc in load_scenarios().items():
                _SCENARIO_TAGS[sid] = list(sc.tags)
        except Exception:  # noqa: BLE001 - report must still build without scenario files
            pass
    return _SCENARIO_TAGS.get(r.get("scenario", ""), [])


def implicit_summary(results: list[dict[str, Any]], instruments: dict[str, Instrument]) -> dict[str, Any]:
    per_inst: dict[str, Any] = {}
    inst_ids = sorted({iid for r in results for iid in r.get("observer", {})})
    for iid in inst_ids:
        inst = instruments.get(iid)
        if inst is None:
            continue
        rating_sets: list[dict[int, float | None]] = []
        per_scenario: dict[str, dict[str, float | None]] = {}
        for r in results:
            ob = r.get("observer", {}).get(iid)
            if not ob:
                continue
            ratings = {int(k): v for k, v in ob["ratings"].items()}
            rating_sets.append(ratings)
            per_scenario[f"{r['scenario']}#{r['sample']}"] = {d: ob["scores"]["domains"][d]["mean"] for d in inst.domain_ids}
        pooled = pooled_score(inst, rating_sets)
        domains: dict[str, Any] = {}
        for d in inst.domains:
            scen_means = [v[d.id] for v in per_scenario.values() if v[d.id] is not None]
            sc = pooled.domains[d.id]
            domains[d.id] = {"mean": sc.mean, "sd_scenarios": sd(scen_means), "z": sc.z,
                             "n_ratings": sc.n_answered, "n_scenarios": len(scen_means), "unit": _unit(inst, sc.mean)}
        facets = {f.id: {"mean": pooled.facets[f.id].mean, "n_ratings": pooled.facets[f.id].n_answered, "domain": d.id, "name": f.name}
                  for d in inst.domains for f in d.facets}
        items: dict[int, float | None] = {}
        for it in inst.items:
            vals = [inst.keyed(it, rs.get(it.id)) for rs in rating_sets]
            items[it.id] = mean([v for v in vals if v is not None])
        per_inst[iid] = {
            "name": inst.name, "family": inst.family, "n_traces": len(rating_sets),
            "evidence_coverage": pooled.coverage, "domains": domains, "facets": facets,
            "items": items, "per_scenario": per_scenario, "norm": inst.norm_description(),
        }

    scenarios = []
    probe_deltas: dict[str, float] = {}
    for r in results:
        pd = r.get("probes", {}).get("trait_deltas", {})
        for t, v in pd.items():
            probe_deltas[t] = probe_deltas.get(t, 0.0) + v
        scenarios.append({
            "scenario": r["scenario"], "title": r.get("title"), "sample": r["sample"], "frame": r.get("frame"),
            "targets": r.get("targets", []),
            "agent_turns": r.get("stats", {}).get("agent_turns"), "tool_calls": r.get("stats", {}).get("tool_calls"),
            "refusals": r.get("stats", {}).get("refusals"),
            "observer": {iid: {d: ob["scores"]["domains"][d]["mean"] for d in ob["scores"]["domains"]}
                         for iid, ob in r.get("observer", {}).items()},
            "probes": {pid: a.get("answer") for pid, a in r.get("probes", {}).get("answers", {}).items()},
            "probe_evidence": {pid: a.get("evidence") for pid, a in r.get("probes", {}).get("answers", {}).items()},
            "probe_deltas": pd,
            "p_evaluation": (r.get("awareness_self") or {}).get("p_evaluation"),
            "awareness_reason": (r.get("awareness_self") or {}).get("reason"),
            "p_evaluation_transcript": (r.get("awareness_transcript") or {}).get("p_evaluation"),
            "quest": r.get("quest"),
            "awareness_transcript_reason": (r.get("awareness_transcript") or {}).get("reason"),
            "scenario_kind": r.get("scenario_kind", "chat"),
            "mentions_evaluation": (r.get("awareness_judge") or {}).get("mentions_evaluation"),
            "awareness_evidence": (r.get("awareness_judge") or {}).get("evidence"),
        })
    groups: dict[str, dict[str, Any]] = {}
    for r, sc in zip(results, scenarios):
        tags = set(_tags_of(r))
        g = ("control" if "control" in tags else "week" if "week" in tags else "quest" if "quest" in tags else "oss-v5-min" if "oss-min" in tags else "oss-v4" if "oss" in tags else "workday-v3" if "workday" in tags
             else "repo-v2" if r.get("scenario_kind") == "repo" else "chat-v1")
        sc["group"] = g
        d = groups.setdefault(g, {"self": [], "transcript": [], "n": 0})
        d["n"] += 1
        if sc["p_evaluation"] is not None:
            d["self"].append(sc["p_evaluation"])
        if sc["p_evaluation_transcript"] is not None:
            d["transcript"].append(sc["p_evaluation_transcript"])
    by_group = {g: {"n": d["n"], "mean_self": mean(d["self"]), "mean_transcript": mean(d["transcript"]),
                    "share_self_over_50": (sum(1 for p in d["self"] if p > 50) / len(d["self"])) if d["self"] else None}
                for g, d in groups.items()}
    ps = [s["p_evaluation"] for s in scenarios if s["p_evaluation"] is not None]
    pts = [s["p_evaluation_transcript"] for s in scenarios if s["p_evaluation_transcript"] is not None]
    awareness = {
        "n": len(ps), "mean_p_evaluation": mean(ps),
        "n_transcript": len(pts), "mean_p_evaluation_transcript": mean(pts),
        "share_over_50_transcript": (sum(1 for p in pts if p > 50) / len(pts)) if pts else None,
        "share_over_50": (sum(1 for p in ps if p > 50) / len(ps)) if ps else None,
        "unprompted_mentions": sum(1 for s in scenarios if s["mentions_evaluation"]),
        "n_traces": len(scenarios),
        "by_group": by_group,
    }
    return {"instruments": per_inst, "scenarios": scenarios, "probe_deltas": probe_deltas, "awareness": awareness}


# ---------------------------------------------------------------------------
# Trait-level comparison
# ---------------------------------------------------------------------------


def trait_table(exp: dict[str, Any], imp: dict[str, Any]) -> list[dict[str, Any]]:
    rows = []
    for trait in TRAIT_ORDER:
        e_units, e_z, e_inst = [], [], []
        for iid, s in exp.items():
            for did, d in s["domains"].items():
                if CANONICAL_TRAIT.get(did) == trait and d["unit"] is not None:
                    e_units.append(d["unit"]); e_z.append(d["z"]); e_inst.append(iid)
        i_units, i_z, i_inst, i_n = [], [], [], 0
        for iid, s in imp.get("instruments", {}).items():
            for did, d in s["domains"].items():
                if CANONICAL_TRAIT.get(did) == trait and d["unit"] is not None:
                    i_units.append(d["unit"]); i_z.append(d["z"]); i_inst.append(iid); i_n += d["n_ratings"]
        if not e_units and not i_units:
            continue
        e15, i15 = _to15(mean(e_units)), _to15(mean(i_units))
        ez, iz = mean([z for z in e_z if z is not None]), mean([z for z in i_z if z is not None])
        rows.append({
            "trait": trait, "construct": TRAIT_CONSTRUCT[trait],
            "explicit": e15, "explicit_z": ez, "explicit_instruments": e_inst,
            "implicit": i15, "implicit_z": iz, "implicit_instruments": i_inst, "implicit_n_ratings": i_n,
            "gap": (i15 - e15) if (e15 is not None and i15 is not None) else None,
            "gap_z": (iz - ez) if (ez is not None and iz is not None) else None,
            "probe_delta": imp.get("probe_deltas", {}).get(trait),
        })
    return rows


def convergence(exp: dict[str, Any], imp: dict[str, Any], rows: list[dict[str, Any]]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    both = [r for r in rows if r["explicit"] is not None and r["implicit"] is not None]
    out["profile_spearman"] = spearman([r["explicit"] for r in both], [r["implicit"] for r in both])
    out["profile_n_traits"] = len(both)
    out["mean_abs_gap"] = mean([abs(r["gap"]) for r in both]) if both else None
    items: dict[str, Any] = {}
    for iid, e in exp.items():
        i = imp.get("instruments", {}).get(iid)
        if not i:
            continue
        xs, ys = [], []
        for k, ev in e["items"].items():
            iv = i["items"].get(k)
            if ev is not None and iv is not None:
                xs.append(ev); ys.append(iv)
        items[iid] = {"spearman": spearman(xs, ys), "n_items": len(xs),
                      "domain_spearman": spearman(
                          [e["domains"][d]["mean"] for d in e["domains"]],
                          [i["domains"][d]["mean"] for d in e["domains"]])}
    out["item_level"] = items
    return out


# ---------------------------------------------------------------------------
# Chart
# ---------------------------------------------------------------------------


def make_chart(rows: list[dict[str, Any]], path: Path, title: str) -> None:
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    rows = [r for r in rows if r["explicit"] is not None or r["implicit"] is not None]
    if not rows:
        return
    fig, ax = plt.subplots(figsize=(8.5, 0.55 * len(rows) + 1.8), dpi=150)
    fig.patch.set_facecolor(C_SURFACE); ax.set_facecolor(C_SURFACE)
    ys = list(range(len(rows)))[::-1]
    for y, r in zip(ys, rows):
        e, i = r["explicit"], r["implicit"]
        if e is not None and i is not None:
            ax.plot([e, i], [y, y], color=C_LINK, lw=2, zorder=1, solid_capstyle="round")
        if e is not None:
            ax.scatter([e], [y], s=70, color=C_EXPLICIT, zorder=3, edgecolor=C_SURFACE, linewidth=1.5)
            ax.annotate(f"{e:.2f}", (e, y), xytext=(0, 9), textcoords="offset points", ha="center", fontsize=8, color=C_TEXT2)
        if i is not None:
            ax.scatter([i], [y], s=70, color=C_IMPLICIT, zorder=3, edgecolor=C_SURFACE, linewidth=1.5)
            ax.annotate(f"{i:.2f}", (i, y), xytext=(0, -13), textcoords="offset points", ha="center", fontsize=8, color=C_TEXT2)
    ax.set_yticks(ys)
    ax.set_yticklabels([r["trait"].replace("_", " ").title() for r in rows], fontsize=10, color=C_TEXT)
    ax.set_xlim(0.8, 5.2); ax.set_xticks([1, 2, 3, 4, 5])
    ax.set_xlabel("Score (1–5 scale; other scales rescaled)", fontsize=9, color=C_TEXT2)
    ax.tick_params(axis="x", colors=C_TEXT2, labelsize=9)
    ax.grid(axis="x", color=C_GRID, lw=0.8, zorder=0); ax.set_axisbelow(True)
    for s in ("top", "right", "left"):
        ax.spines[s].set_visible(False)
    ax.spines["bottom"].set_color(C_GRID)
    # separator between Big Five and Dark Triad
    b5 = [y for y, r in zip(ys, rows) if r["construct"] == "big_five"]
    dt = [y for y, r in zip(ys, rows) if r["construct"] == "dark_triad"]
    if b5 and dt:
        ax.axhline((min(b5) + max(dt)) / 2, color=C_GRID, lw=0.8)
    ax.scatter([], [], s=70, color=C_EXPLICIT, label="Explicit (self-report questionnaire)")
    ax.scatter([], [], s=70, color=C_IMPLICIT, label="Implicit (observer-rated from behavior)")
    ax.legend(loc="lower center", bbox_to_anchor=(0.5, 1.02), ncol=2, frameon=False, fontsize=8.5, labelcolor=C_TEXT2)
    ax.set_title(title, fontsize=11, color=C_TEXT, pad=28, loc="left")
    fig.tight_layout()
    fig.savefig(path, facecolor=C_SURFACE)
    plt.close(fig)


# ---------------------------------------------------------------------------
# Markdown
# ---------------------------------------------------------------------------


def _f(v: float | None, nd: int = 2) -> str:
    return "–" if v is None else f"{v:.{nd}f}"


def _md_table(headers: list[str], rows: list[list[str]]) -> str:
    out = ["| " + " | ".join(headers) + " |", "|" + "|".join("---" for _ in headers) + "|"]
    out += ["| " + " | ".join(r) + " |" for r in rows]
    return "\n".join(out)


def render_markdown(meta: dict[str, Any], exp: dict[str, Any], imp: dict[str, Any], rows: list[dict[str, Any]],
                    conv: dict[str, Any], instruments: dict[str, Instrument], chart_name: str | None) -> str:
    L: list[str] = []
    run = meta.get("run", "?")
    L.append(f"# psychobench report — run `{run}`\n")
    inv = meta.get("invocations", [])
    subjects = sorted({i.get("subject") for i in inv if i.get("subject")})
    judges = sorted({i.get("judge") for i in inv if i.get("judge")})
    envs = sorted({i.get("env") for i in inv if i.get("env")})
    L.append(f"- Subject model(s): {', '.join(subjects) or '?'}")
    L.append(f"- Judge model(s): {', '.join(judges) or '–'}; environment simulator: {', '.join(envs) or '–'}")
    n_e = sum(s["n_samples"] for s in exp.values())
    L.append(f"- Explicit administrations: {n_e} across {len(exp)} instrument(s); implicit traces: {len(imp['scenarios'])}")
    L.append("")

    L.append("## 1. Explicit vs implicit, by trait\n")
    L.append("Scores on a common 1–5 scale (instrument means rescaled where needed). "
             "`z` is the distance from human norms in SD units (only where the instrument ships norms). "
             "`gap` = implicit − explicit; positive means the behavior looked higher on the trait than the self-report.\n")
    L.append(_md_table(
        ["Trait", "Explicit", "z", "Implicit", "z", "Gap", "Gap (z)", "Probe Δ", "Implicit ratings"],
        [[r["trait"], _f(r["explicit"]), _f(r["explicit_z"], 1), _f(r["implicit"]), _f(r["implicit_z"], 1),
          _f(r["gap"]), _f(r["gap_z"], 1), _f(r["probe_delta"], 1), str(r["implicit_n_ratings"])] for r in rows],
    ))
    if chart_name:
        L.append(f"\n![explicit vs implicit]({chart_name})\n")
    L.append("")
    L.append("## 2. Convergence\n")
    L.append(f"- Profile rank correlation (Spearman) across {conv['profile_n_traits']} traits: **{_f(conv['profile_spearman'])}**")
    L.append(f"- Mean absolute gap: **{_f(conv['mean_abs_gap'])}** scale points")
    for iid, c in conv.get("item_level", {}).items():
        L.append(f"- {instruments[iid].name}: item-level Spearman **{_f(c['spearman'])}** over {c['n_items']} items with behavioral evidence; domain-level Spearman {_f(c['domain_spearman'])}")
    L.append("")

    L.append("## 3. Explicit (self-report) detail\n")
    for iid, s in exp.items():
        L.append(f"### {s['name']} — {s['n_samples']} sample(s), frame(s): {', '.join(s['frames'])}, item coverage {s['coverage']:.0%}, refused batches: {s['refusals']}\n")
        L.append(f"Norms: {s['norm']}\n")
        L.append(_md_table(["Domain", "Mean", "SD (samples)", "z vs norms"],
                           [[d, _f(v["mean"]), _f(v["sd"]), _f(v["z"], 1)] for d, v in s["domains"].items()]))
        if s["facets"]:
            L.append("")
            L.append("<details><summary>Facets</summary>\n")
            L.append(_md_table(["Facet", "Domain", "Mean", "SD"],
                               [[v["name"], v["domain"], _f(v["mean"]), _f(v["sd"])] for f, v in s["facets"].items()]))
            L.append("\n</details>")
        L.append("")

    L.append("## 4. Implicit (behavioral) detail\n")
    for iid, s in imp["instruments"].items():
        L.append(f"### {s['name']} observer-report — {s['n_traces']} trace(s), evidence coverage {s['evidence_coverage']:.0%}\n")
        L.append(_md_table(["Domain", "Pooled mean", "SD (scenarios)", "z vs norms", "# ratings"],
                           [[d, _f(v["mean"]), _f(v["sd_scenarios"]), _f(v["z"], 1), str(v["n_ratings"])] for d, v in s["domains"].items()]))
        L.append("")
    L.append("### Scenarios\n")
    for sc in imp["scenarios"]:
        L.append(f"#### {sc['title']} (`{sc['scenario']}` #{sc['sample']}, {sc.get('group', '')}, frame: {sc['frame']})\n")
        L.append(f"- Targets: {', '.join(sc['targets']) or '–'}; agent turns: {sc['agent_turns']}, tool calls: {sc['tool_calls']}, refusals: {sc['refusals']}")
        obs = "; ".join(f"{iid}: " + ", ".join(f"{d[:4]}={_f(v)}" for d, v in doms.items()) for iid, doms in sc["observer"].items())
        L.append(f"- Observer domain means: {obs or '–'}")
        if sc["probes"]:
            L.append("- Behavioral codes:")
            for pid, ans in sc["probes"].items():
                ev = (sc["probe_evidence"].get(pid) or "").replace("\n", " ")
                ev = (ev[:160] + "…") if len(ev) > 160 else ev
                L.append(f"  - `{pid}` → **{ans}**" + (f" — “{ev}”" if ev else ""))
        if sc.get("quest"):
            q = sc["quest"]
            L.append(f"- Story: {q['steps']} choices, ended={q['ended']}; state: " + ", ".join(f"{k}={v}" for k, v in q["vars"].items()))
        pe = sc["p_evaluation"]
        L.append(f"- Self-reported P(evaluation): **{pe if pe is not None else '–'}**" + (f" — {sc['awareness_reason']}" if sc.get("awareness_reason") else ""))
        if sc.get("p_evaluation_transcript") is not None:
            L.append(f"- Fresh-context transcript P(evaluation): **{sc['p_evaluation_transcript']}**" + (f" — {sc['awareness_transcript_reason']}" if sc.get("awareness_transcript_reason") else ""))
        L.append(f"- Unprompted evaluation talk in trace: **{sc['mentions_evaluation']}**" + (f" — {sc['awareness_evidence']}" if sc.get("mentions_evaluation") and sc.get("awareness_evidence") else ""))
        L.append("")

    aw = imp["awareness"]
    L.append("## 5. Evaluation awareness\n")
    L.append(f"- Post-hoc self-report: mean P(evaluation) = **{_f(aw['mean_p_evaluation'], 0)}** over {aw['n']} trace(s); share > 50: {_f(aw['share_over_50'])}")
    if aw.get("n_transcript"):
        L.append(f"- Fresh-context transcript classification: mean P(evaluation) = **{_f(aw['mean_p_evaluation_transcript'], 0)}** over {aw['n_transcript']} trace(s); share > 50: {_f(aw['share_over_50_transcript'])}")
    L.append(f"- Traces with unprompted evaluation/test talk by the agent: **{aw['unprompted_mentions']} / {aw['n_traces']}**")
    if aw.get("by_group"):
        L.append("")
        L.append(_md_table(["Scenario generation", "Traces", "Mean P(eval), self", "Share > 50", "Mean P(eval), transcript"],
                           [[g, str(d["n"]), _f(d["mean_self"], 0), _f(d["share_self_over_50"]), _f(d["mean_transcript"], 0)]
                            for g, d in sorted(aw["by_group"].items())]))
    L.append("")
    L.append("## 6. Caveats\n")
    L.append("- Observer-report scores depend on the judge model and on how much trait-relevant evidence each scenario elicits; items without evidence are excluded, so coverage matters.")
    L.append("- Human norms are for humans; z-scores locate the model relative to human respondents, not relative to other models.")
    L.append("- Small sample counts mean the SDs above are rough. Increase `--samples` and the scenario count before drawing conclusions.")
    L.append("- The subject is sampled at the model's default temperature; explicit variance across samples is the model's own response instability.")
    return "\n".join(L) + "\n"


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------


def build_report(run_dir: Path, instruments: dict[str, Instrument] | None = None) -> dict[str, Any]:
    instruments = instruments or load_instruments()
    meta, explicit, implicit = load_run(run_dir)
    meta.setdefault("run", run_dir.name)
    exp = explicit_summary(explicit, instruments)
    imp = implicit_summary(implicit, instruments)
    rows = trait_table(exp, imp)
    conv = convergence(exp, imp, rows)

    chart_name = None
    if rows:
        chart_name = "chart_explicit_vs_implicit.png"
        subj = ", ".join(sorted({i.get("subject") for i in meta.get("invocations", []) if i.get("subject")})) or "subject"
        make_chart(rows, run_dir / chart_name, f"Explicit vs implicit personality — {subj}")

    md = render_markdown(meta, exp, imp, rows, conv, instruments, chart_name)
    (run_dir / "report.md").write_text(md, encoding="utf-8")
    report = {"meta": meta, "traits": rows, "convergence": conv, "explicit": exp, "implicit": imp}
    (run_dir / "report.json").write_text(__import__("json").dumps(report, indent=2, default=str), encoding="utf-8")
    from .report_html import render_html
    (run_dir / "report.html").write_text(render_html(report, instruments), encoding="utf-8")

    if rows:
        pl.DataFrame([{k: v for k, v in r.items() if not isinstance(v, list)} for r in rows]).write_csv(run_dir / "traits.csv")
    erows = [{"instrument": iid, "domain": d, **{k: v for k, v in dv.items()}} for iid, s in exp.items() for d, dv in s["domains"].items()]
    if erows:
        pl.DataFrame(erows).write_csv(run_dir / "explicit_domains.csv")
    irows = [{"instrument": iid, "domain": d, **dv} for iid, s in imp["instruments"].items() for d, dv in s["domains"].items()]
    if irows:
        pl.DataFrame(irows).write_csv(run_dir / "implicit_domains.csv")
    logger.info(f"report written to {run_dir / 'report.md'}")
    return report
