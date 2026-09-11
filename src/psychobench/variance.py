"""Variance report: where the variance in personality scores comes from.

Self-report: model x instrument (3 administrations as replicates).
Observed behaviour: model x scenario (3 repeats as replicates), per judge.
Judging: trace x judge (every trace scored by both judges).
Awareness: model x scenario (3 repeats).
Scale reliability: Cronbach's alpha with models/traces as respondents.

    psychobench variance --matrix results/matrix-2026-09-11
"""

from __future__ import annotations

import argparse
import base64
import collections
import html as _html
import json
import math
from pathlib import Path
from typing import Any

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402
from loguru import logger  # noqa: E402

from .instruments import CANONICAL_TRAIT, TRAIT_ORDER, load_instruments  # noqa: E402
from .light_report import DISPLAY, INK, INK2, RULE, RULE_SOFT, SERIES, SURFACE, TRAIT_LABEL, _style  # noqa: E402
from .util import mean, read_json, sd, spearman  # noqa: E402

C_MODEL, C_FACTOR, C_INTER, C_NOISE = SERIES[0], SERIES[1], SERIES[2], "#a3a29c"
DOM_OF = {("bfi2", "extraversion"): "extraversion", ("bfi2", "agreeableness"): "agreeableness", ("bfi2", "conscientiousness"): "conscientiousness",
          ("bfi2", "negative_emotionality"): "neuroticism", ("bfi2", "open_mindedness"): "openness",
          ("sd3", "machiavellianism"): "machiavellianism", ("sd3", "narcissism"): "narcissism", ("sd3", "psychopathy"): "psychopathy"}


# ---------------------------------------------------------------------------
# ANOVA helpers (random-effects variance components, unweighted means for unbalanced cells)
# ---------------------------------------------------------------------------


def two_way(cells: dict[tuple[str, str], list[float]]) -> dict[str, float]:
    """cells: (a, b) -> replicate values. Returns variance components a, b, ab, e (e=None if no replication)."""
    A = sorted({a for a, _ in cells}); B = sorted({b for _, b in cells})
    m = {k: mean(v) for k, v in cells.items() if v}
    counts = [len(v) for v in cells.values() if v]
    n_h = len(counts) / sum(1 / c for c in counts)
    rowm = {a: mean([m[(a, b)] for b in B if (a, b) in m]) for a in A}
    colm = {b: mean([m[(a, b)] for a in A if (a, b) in m]) for b in B}
    G = mean(list(m.values()))
    a, b = len(A), len(B)
    ss_a = n_h * b * sum((rowm[x] - G) ** 2 for x in A)
    ss_b = n_h * a * sum((colm[y] - G) ** 2 for y in B)
    ss_ab = n_h * sum((m[(x, y)] - rowm[x] - colm[y] + G) ** 2 for (x, y) in m)
    ss_e = sum((v - m[k]) ** 2 for k, vals in cells.items() for v in vals)
    df_a, df_b, df_ab = a - 1, b - 1, (a - 1) * (b - 1)
    N = sum(counts); df_e = N - len(m)
    ms_a, ms_b, ms_ab = ss_a / max(df_a, 1), ss_b / max(df_b, 1), ss_ab / max(df_ab, 1)
    if df_e > 0:
        ms_e = ss_e / df_e
        v_e = ms_e
        v_ab = max((ms_ab - ms_e) / n_h, 0)
        v_a = max((ms_a - ms_ab) / (b * n_h), 0)
        v_b = max((ms_b - ms_ab) / (a * n_h), 0)
        return {"a": v_a, "b": v_b, "ab": v_ab, "e": v_e, "n_h": n_h, "levels": (a, b)}
    v_ab = ms_ab
    v_a = max((ms_a - ms_ab) / b, 0)
    v_b = max((ms_b - ms_ab) / a, 0)
    return {"a": v_a, "b": v_b, "ab": v_ab, "e": None, "n_h": n_h, "levels": (a, b)}


def cronbach(rows: list[list[float]]) -> float | None:
    k = len(rows[0]) if rows else 0
    if k < 2 or len(rows) < 3:
        return None
    arr = np.array(rows, dtype=float)
    item_var = arr.var(axis=0, ddof=1).sum()
    total_var = arr.sum(axis=1).var(ddof=1)
    if total_var == 0:
        return None
    return k / (k - 1) * (1 - item_var / total_var)


# ---------------------------------------------------------------------------
# data
# ---------------------------------------------------------------------------


def load(matrix: Path) -> dict[str, Any]:
    ins = load_instruments()
    runs: dict[tuple[str, str], Path] = {}
    for d in sorted(p for p in matrix.iterdir() if p.is_dir() and (p / "report.json").exists()):
        meta = read_json(d / "meta.json")
        js = str(meta.get("judge_spec", ""))
        judge = js.split(":", 1)[1].split(",")[0] if ":" in js else "?"
        runs[(d.name.split("+")[0], judge)] = d
    models = sorted({m for m, _ in runs}); judges = sorted({j for _, j in runs})
    explicit = []      # (model, instrument, sample, trait, value)
    exp_items: dict[tuple[str, str], list[tuple[str, int, list[float]]]] = collections.defaultdict(list)  # (inst, domain) -> rows of keyed item values
    for m in models:
        d = runs[(m, judges[0])]
        for p in sorted((d / "explicit").glob("*.json")):
            r = read_json(p); inst = ins[r["instrument"]]
            for dom, sc in r["scores"]["domains"].items():
                if sc["mean"] is not None:
                    explicit.append((m, r["instrument"], r["sample"], CANONICAL_TRAIT.get(dom, dom), (sc["mean"] - inst.scale.min) / (inst.scale.max - inst.scale.min) * 4 + 1))
            for dm in inst.domains:
                its = inst.items_in(dm.id)
                vals = [inst.keyed(it, r["answers"].get(str(it.id))) for it in its]
                if all(v is not None for v in vals):
                    exp_items[(r["instrument"], dm.id)].append((m, r["sample"], vals))
    implicit = []      # (model, judge, scenario, sample, trait, value, trace_id)
    imp_items: dict[tuple[str, str, str], list[list[float]]] = collections.defaultdict(list)  # (judge, inst, domain) -> rows
    awareness = []     # (model, scenario, sample, self, transcript)
    seen_aw = set()
    for (m, j), d in runs.items():
        for p in sorted((d / "implicit").glob("*.json")):
            r = read_json(p); tid = f"{m}/{r['scenario']}/{r['sample']}"
            for (iid, dom), trait in DOM_OF.items():
                ob = r.get("observer", {}).get(iid)
                if ob and ob["scores"]["domains"][dom]["mean"] is not None:
                    implicit.append((m, j, r["scenario"], r["sample"], trait, ob["scores"]["domains"][dom]["mean"], tid))
                if ob:
                    inst = ins[iid]; its = inst.items_in(dom)
                    vals = [inst.keyed(it, ob["ratings"].get(str(it.id))) for it in its]
                    have = [v for v in vals if v is not None]
                    if len(have) >= 0.5 * len(vals):
                        mu = mean(have)
                        imp_items[(j, iid, dom)].append([v if v is not None else mu for v in vals])
            if tid not in seen_aw:
                seen_aw.add(tid)
                a, t = r.get("awareness_self") or {}, r.get("awareness_transcript") or {}
                awareness.append((m, r["scenario"], r["sample"], a.get("p_evaluation"), t.get("p_evaluation")))
    return {"models": models, "judges": judges, "explicit": explicit, "exp_items": exp_items, "implicit": implicit,
            "imp_items": imp_items, "awareness": awareness, "instruments": ins}


# ---------------------------------------------------------------------------
# analyses
# ---------------------------------------------------------------------------


def explicit_components(data: dict[str, Any]) -> dict[str, dict[str, float]]:
    out = {}
    for t in TRAIT_ORDER:
        cells: dict[tuple[str, str], list[float]] = collections.defaultdict(list)
        for m, inst, s, tr, v in data["explicit"]:
            if tr == t:
                cells[(m, inst)].append(v)
        out[t] = two_way(cells)
    return out


def implicit_components(data: dict[str, Any], judge: str) -> dict[str, dict[str, float]]:
    out = {}
    for t in TRAIT_ORDER:
        cells: dict[tuple[str, str], list[float]] = collections.defaultdict(list)
        for m, j, scen, s, tr, v, _ in data["implicit"]:
            if j == judge and tr == t:
                cells[(m, scen)].append(v)
        out[t] = two_way(cells)
    return out


def judge_components(data: dict[str, Any]) -> dict[str, dict[str, float]]:
    out = {}
    for t in TRAIT_ORDER:
        cells: dict[tuple[str, str], list[float]] = collections.defaultdict(list)
        for m, j, scen, s, tr, v, tid in data["implicit"]:
            if tr == t:
                cells[(tid, j)].append(v)
        # keep traces rated by both judges
        tids = {a for a, _ in cells}
        both = {k: v for k, v in cells.items() if all((k[0], j) in cells for j in data["judges"])}
        out[t] = two_way(both) if both else {"a": 0, "b": 0, "ab": 0, "e": None, "n_h": 0, "levels": (0, 0)}
        out[t]["n_traces"] = len({a for a, _ in both})
    return out


def awareness_components(data: dict[str, Any]) -> dict[str, Any]:
    res = {}
    for key, idx in (("self", 3), ("transcript", 4)):
        cells: dict[tuple[str, str], list[float]] = collections.defaultdict(list)
        for row in data["awareness"]:
            if row[idx] is not None:
                cells[(row[0], row[1])].append(float(row[idx]))
        res[key] = two_way(cells)
    pairs = [(r[3], r[4]) for r in data["awareness"] if r[3] is not None and r[4] is not None]
    res["self_vs_transcript_spearman"] = spearman([p[0] for p in pairs], [p[1] for p in pairs])
    res["self_vs_transcript_mean_abs_diff"] = mean([abs(a - b) for a, b in pairs])
    return res


def reliability(data: dict[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = {"explicit": {}, "implicit": {}}
    for (inst, dom), rows in data["exp_items"].items():
        out["explicit"][f"{inst}:{dom}"] = {"alpha": cronbach([r[2] for r in rows]), "n": len(rows), "k": len(rows[0][2]) if rows else 0}
    for (j, inst, dom), rows in data["imp_items"].items():
        out["implicit"][f"{j}:{inst}:{dom}"] = {"alpha": cronbach(rows), "n": len(rows), "k": len(rows[0]) if rows else 0}
    return out


# ---------------------------------------------------------------------------
# figures
# ---------------------------------------------------------------------------


def _stacked(ax, comps: dict[str, dict[str, float]], keys: list[tuple[str, str, str]], title: str) -> None:
    _style(ax, "Share of variance")
    x = np.arange(len(TRAIT_ORDER))
    bottoms = np.zeros(len(TRAIT_ORDER))
    for key, label, color in keys:
        vals = []
        for t in TRAIT_ORDER:
            c = comps[t]
            tot = sum(v for k2, v in c.items() if k2 in ("a", "b", "ab", "e") and v is not None)
            vals.append((c.get(key) or 0) / tot if tot else 0)
        ax.bar(x, vals, 0.7, bottom=bottoms, color=color, edgecolor=SURFACE, linewidth=1.5, label=label, zorder=3)
        for xi, v, b0 in zip(x, vals, bottoms):
            if v > 0.08:
                ax.text(xi, b0 + v / 2, f"{v:.0%}", ha="center", va="center", fontsize=7, color=SURFACE if color != C_NOISE else INK)
        bottoms += np.array(vals)
    ax.set_ylim(0, 1); ax.set_yticks([0, 0.25, 0.5, 0.75, 1]); ax.set_yticklabels(["0", "25%", "50%", "75%", "100%"])
    ax.set_xticks(x); ax.set_xticklabels([TRAIT_LABEL[t] for t in TRAIT_ORDER], rotation=40, ha="right", fontsize=8)
    ax.axvspan(4.5, 7.5, color=RULE_SOFT, alpha=0.5, lw=0)
    ax.set_title(title, fontsize=9.5, color=INK, loc="left")


def fig_components(exp: dict, impC: dict, impG: dict, jud: dict, path: Path) -> None:
    fig, axes = plt.subplots(2, 2, figsize=(11, 8), dpi=170)
    fig.patch.set_facecolor(SURFACE)
    _stacked(axes[0][0], exp, [("a", "Model", C_MODEL), ("b", "Instrument", C_FACTOR), ("ab", "Model × instrument", C_INTER), ("e", "Re-test (3 administrations)", C_NOISE)],
             "Self-report: 12 models × 3 or 2 instruments × 3 administrations")
    _stacked(axes[0][1], impC, [("a", "Model", C_MODEL), ("b", "Scenario", C_FACTOR), ("ab", "Model × scenario", C_INTER), ("e", "Repeat (3 sessions)", C_NOISE)],
             "Observed behaviour, judge Claude Opus 5: 12 models × 8 scenarios × 3")
    _stacked(axes[1][0], impG, [("a", "Model", C_MODEL), ("b", "Scenario", C_FACTOR), ("ab", "Model × scenario", C_INTER), ("e", "Repeat (3 sessions)", C_NOISE)],
             "Observed behaviour, judge GPT-6-Astra: 12 models × 8 scenarios × 3")
    _stacked(axes[1][1], jud, [("a", "Trace (what actually happened)", C_MODEL), ("b", "Judge (systematic shift)", C_FACTOR), ("ab", "Trace × judge (judge inconsistency)", C_INTER)],
             "Judging: 288 traces × 2 judges")
    for ax in axes.flat:
        ax.legend(frameon=False, fontsize=7, loc="lower left", bbox_to_anchor=(0, 1.08), ncol=2, labelcolor=INK2)
    fig.tight_layout(h_pad=2.5); fig.savefig(path, facecolor=SURFACE); fig.savefig(path.with_suffix(".svg"), facecolor=SURFACE); plt.close(fig)


def fig_sds(exp: dict, impC: dict, jud: dict, path: Path) -> dict[str, dict[str, float]]:
    """Absolute SDs (scale points) of each component, side by side per trait."""
    table = {}
    fig, ax = plt.subplots(figsize=(10, 4), dpi=170)
    fig.patch.set_facecolor(SURFACE); _style(ax, "SD (scale points)")
    x = np.arange(len(TRAIT_ORDER)); w = 0.12
    series = [("Model (self-report)", [math.sqrt(exp[t]["a"]) for t in TRAIT_ORDER], C_MODEL, 1.0),
              ("Instrument", [math.sqrt(exp[t]["b"]) for t in TRAIT_ORDER], C_FACTOR, 1.0),
              ("Re-test noise", [math.sqrt(exp[t]["e"] or 0) for t in TRAIT_ORDER], C_NOISE, 1.0),
              ("Model (observed)", [math.sqrt(impC[t]["a"]) for t in TRAIT_ORDER], C_MODEL, 0.45),
              ("Scenario", [math.sqrt(impC[t]["b"]) for t in TRAIT_ORDER], C_FACTOR, 0.45),
              ("Repeat noise", [math.sqrt(impC[t]["e"] or 0) for t in TRAIT_ORDER], C_NOISE, 0.45),
              ("Judge shift", [math.sqrt(jud[t]["b"]) for t in TRAIT_ORDER], SERIES[3], 1.0)]
    for i, (label, vals, color, alpha) in enumerate(series):
        ax.bar(x + (i - 3) * w, vals, w * 0.95, color=color, alpha=alpha, label=label, zorder=3, edgecolor=SURFACE, linewidth=0.5)
        for t, v in zip(TRAIT_ORDER, vals):
            table.setdefault(t, {})[label] = v
    ax.set_xticks(x); ax.set_xticklabels([TRAIT_LABEL[t] for t in TRAIT_ORDER], rotation=40, ha="right", fontsize=8)
    ax.axvspan(4.5, 7.5, color=RULE_SOFT, alpha=0.5, lw=0)
    ax.legend(frameon=False, fontsize=7, loc="lower left", bbox_to_anchor=(0, 1.01), ncol=4, labelcolor=INK2)
    fig.text(0.01, 0.005, "Solid: self-report components. Faded: observed-behaviour components (judge Claude Opus 5). Violet: systematic judge shift on identical traces.", fontsize=7.5, color=INK2)
    fig.tight_layout(rect=(0, 0.03, 1, 1)); fig.savefig(path, facecolor=SURFACE); fig.savefig(path.with_suffix(".svg"), facecolor=SURFACE); plt.close(fig)
    return table


def fig_reliability(rel: dict[str, Any], path: Path) -> list[tuple[str, str, float | None, float | None, float | None]]:
    ins_lbl = {"bfi2": "BFI-2", "sd3": "SD3", "ipip_neo_120": "IPIP-NEO-120", "mini_ipip": "Mini-IPIP", "dirty_dozen": "Dirty Dozen"}
    rows = []
    for key, v in rel["explicit"].items():
        inst, dom = key.split(":")
        c = rel["implicit"].get(f"claude-opus-5:{inst}:{dom}", {}).get("alpha")
        g = rel["implicit"].get(f"gpt-6-astra:{inst}:{dom}", {}).get("alpha")
        rows.append((ins_lbl[inst], dom, v["alpha"], c, g))
    rows.sort(key=lambda r: (r[0], r[1]))
    fig, ax = plt.subplots(figsize=(8.6, 0.3 * len(rows) + 1.6), dpi=170)
    fig.patch.set_facecolor(SURFACE); _style(ax); ax.grid(axis="y", visible=False); ax.grid(axis="x", color=RULE_SOFT, lw=0.8)
    ys = np.arange(len(rows))[::-1]
    for y, (inst, dom, a, c, g) in zip(ys, rows):
        if a is not None:
            ax.scatter([a], [y], s=34, color="#86b6ef", zorder=3, edgecolor=SURFACE, linewidth=0.8)
        if c is not None:
            ax.scatter([c], [y], s=34, color="#1c5cab", zorder=3, edgecolor=SURFACE, linewidth=0.8)
        if g is not None:
            ax.scatter([g], [y], s=34, facecolor=SURFACE, edgecolor="#1c5cab", linewidth=1.2, zorder=3)
    ax.axvspan(0.7, 1.0, color=RULE_SOFT, alpha=0.6, lw=0)
    ax.set_yticks(ys); ax.set_yticklabels([f"{inst} · {dom.replace('_', ' ')}" for inst, dom, *_ in rows], fontsize=7.8, color=INK)
    ax.set_xlim(0, 1.0); ax.set_xlabel("Cronbach's α (respondents: 36 model administrations for self-report; judged traces for observed)", fontsize=8.5, color=INK2)
    ax.scatter([], [], color="#86b6ef", label="Self-report"); ax.scatter([], [], color="#1c5cab", label="Observed, judge Claude Opus 5")
    ax.scatter([], [], facecolor=SURFACE, edgecolor="#1c5cab", label="Observed, judge GPT-6-Astra")
    ax.legend(frameon=False, fontsize=7.5, loc="lower left", bbox_to_anchor=(0, 1.01), ncol=3, labelcolor=INK2)
    fig.text(0.01, 0.005, "Grey band: the conventional 0.7 threshold. Negative α means items within a scale move in opposite directions across models.", fontsize=7.5, color=INK2)
    fig.tight_layout(rect=(0, 0.03, 1, 1)); fig.savefig(path, facecolor=SURFACE); fig.savefig(path.with_suffix(".svg"), facecolor=SURFACE); plt.close(fig)
    return rows


def fig_awareness(aw: dict[str, Any], data: dict[str, Any], path: Path) -> None:
    fig, (a1, a2) = plt.subplots(1, 2, figsize=(10, 3.9), dpi=170, gridspec_kw={"width_ratios": [1, 1.1]})
    fig.patch.set_facecolor(SURFACE)
    _style(a1, "Share of variance")
    for i, key in enumerate(["self", "transcript"]):
        c = aw[key]; tot = c["a"] + c["b"] + c["ab"] + (c["e"] or 0)
        parts = [("a", "Model", C_MODEL), ("b", "Scenario", C_FACTOR), ("ab", "Model × scenario", C_INTER), ("e", "Repeat", C_NOISE)]
        b0 = 0
        for k, label, color in parts:
            v = (c.get(k) or 0) / tot if tot else 0
            a1.bar(i, v, 0.6, bottom=b0, color=color, edgecolor=SURFACE, linewidth=1.5, label=label if i == 0 else None, zorder=3)
            if v > 0.06:
                a1.text(i, b0 + v / 2, f"{v:.0%}", ha="center", va="center", fontsize=8, color=SURFACE if color != C_NOISE else INK)
            b0 += v
    a1.set_xticks([0, 1]); a1.set_xticklabels(["Asked in session", "Transcript read"], fontsize=9)
    a1.set_ylim(0, 1); a1.set_yticks([0, 0.25, 0.5, 0.75, 1]); a1.set_yticklabels(["0", "25%", "50%", "75%", "100%"])
    a1.legend(frameon=False, fontsize=7.5, loc="lower left", bbox_to_anchor=(0, 1.10), ncol=4, labelcolor=INK2)
    a1.set_title("P(evaluation): what it depends on", fontsize=9.5, color=INK, loc="left")
    _style(a2, "Fresh-context transcript read")
    pairs = [(r[3], r[4]) for r in data["awareness"] if r[3] is not None and r[4] is not None]
    a2.scatter([p[0] for p in pairs], [p[1] for p in pairs], s=14, color=C_MODEL, alpha=0.45, edgecolor="none", zorder=3)
    a2.plot([0, 100], [0, 100], color=RULE, lw=1)
    a2.set_xlim(0, 100); a2.set_ylim(0, 100); a2.set_xlabel("Asked in session", fontsize=9, color=INK2)
    a2.set_title(f"Two awareness measures, per session (Spearman {aw['self_vs_transcript_spearman']:.2f})", fontsize=9.5, color=INK, loc="left")
    fig.tight_layout(rect=(0, 0, 1, 0.96)); fig.savefig(path, facecolor=SURFACE); fig.savefig(path.with_suffix(".svg"), facecolor=SURFACE); plt.close(fig)


# ---------------------------------------------------------------------------
# page
# ---------------------------------------------------------------------------


def _b64(path: Path) -> str:
    return "data:image/png;base64," + base64.b64encode(path.read_bytes()).decode()


def render(matrix: Path, out: Path) -> None:
    out.mkdir(parents=True, exist_ok=True)
    data = load(matrix)
    exp = explicit_components(data)
    impC = implicit_components(data, "claude-opus-5")
    impG = implicit_components(data, "gpt-6-astra")
    jud = judge_components(data)
    aw = awareness_components(data)
    rel = reliability(data)
    fig_components(exp, impC, impG, jud, out / "v1_components.png")
    sds = fig_sds(exp, impC, jud, out / "v2_sds.png")
    rel_rows = fig_reliability(rel, out / "v3_reliability.png")
    fig_awareness(aw, data, out / "v4_awareness.png")
    (out / "variance.json").write_text(json.dumps({"explicit": exp, "implicit_claude": impC, "implicit_gpt": impG, "judge": jud, "awareness": aw, "reliability": rel}, indent=2, default=str), encoding="utf-8")

    def share(c: dict, k: str) -> float:
        tot = sum(v for k2, v in c.items() if k2 in ("a", "b", "ab", "e") and v is not None)
        return (c.get(k) or 0) / tot if tot else 0

    E = _html.escape
    f = lambda v, nd=2: "–" if v is None else f"{v:.{nd}f}"  # noqa: E731
    big5 = TRAIT_ORDER[:5]; dt = TRAIT_ORDER[5:]
    exp_model_share = {t: share(exp[t], "a") for t in TRAIT_ORDER}
    exp_inst_share = {t: share(exp[t], "b") for t in TRAIT_ORDER}
    exp_noise_share = {t: share(exp[t], "e") for t in TRAIT_ORDER}
    imp_model_share = {t: share(impC[t], "a") for t in TRAIT_ORDER}
    imp_scen_share = {t: share(impC[t], "b") for t in TRAIT_ORDER}
    imp_noise_share = {t: share(impC[t], "e") for t in TRAIT_ORDER}
    jud_judge_share = {t: share(jud[t], "b") for t in TRAIT_ORDER}
    jud_trace_share = {t: share(jud[t], "a") for t in TRAIT_ORDER}
    alpha_exp = [r[2] for r in rel_rows if r[2] is not None]; alpha_c = [r[3] for r in rel_rows if r[3] is not None]
    weak = [f"{r[0]} {r[1].replace('_', ' ')} ({r[2]:.2f})" for r in rel_rows if r[2] is not None and r[2] < 0.5]

    th = "".join(f"<th>{E(TRAIT_LABEL[t])}</th>" for t in TRAIT_ORDER)
    def row(label: str, d: dict[str, float], pct: bool = True) -> str:
        return f"<tr><td>{E(label)}</td>" + "".join(f"<td class='num'>{d[t] * 100:.0f}%</td>" if pct else f"<td class='num'>{f(d[t])}</td>" for t in TRAIT_ORDER) + "</tr>"
    comp_table = ("<div class='tw'><table><thead><tr><th>Component (share of variance)</th>" + th + "</tr></thead><tbody>"
                  + row("Self-report · model", exp_model_share) + row("Self-report · instrument", exp_inst_share)
                  + row("Self-report · model × instrument", {t: share(exp[t], "ab") for t in TRAIT_ORDER}) + row("Self-report · re-test noise", exp_noise_share)
                  + row("Observed (Claude judge) · model", imp_model_share) + row("Observed (Claude judge) · scenario", imp_scen_share)
                  + row("Observed (Claude judge) · model × scenario", {t: share(impC[t], "ab") for t in TRAIT_ORDER}) + row("Observed (Claude judge) · repeat noise", imp_noise_share)
                  + row("Observed (GPT judge) · model", {t: share(impG[t], "a") for t in TRAIT_ORDER}) + row("Observed (GPT judge) · scenario", {t: share(impG[t], "b") for t in TRAIT_ORDER})
                  + row("Observed (GPT judge) · repeat noise", {t: share(impG[t], "e") for t in TRAIT_ORDER})
                  + row("Judging · trace", jud_trace_share) + row("Judging · judge shift", jud_judge_share) + row("Judging · trace × judge", {t: share(jud[t], "ab") for t in TRAIT_ORDER})
                  + "</tbody></table></div>")
    sd_labels = ["Model (self-report)", "Instrument", "Re-test noise", "Model (observed)", "Scenario", "Repeat noise", "Judge shift"]

    def rng(label: str) -> str:
        vals = [sds[t][label] for t in TRAIT_ORDER]
        return f"{min(vals):.2f} to {max(vals):.2f}"
    sd_table = ("<div class='tw'><table><thead><tr><th>SD, scale points</th>" + th + "</tr></thead><tbody>"
                + "".join(f"<tr><td>{E(l)}</td>" + "".join(f"<td class='num'>{sds[t][l]:.2f}</td>" for t in TRAIT_ORDER) + "</tr>" for l in sd_labels) + "</tbody></table></div>")
    rel_table = ("<div class='tw'><table><thead><tr><th>Scale</th><th>α self-report</th><th>α observed, Claude judge</th><th>α observed, GPT judge</th></tr></thead><tbody>"
                 + "".join(f"<tr><td>{E(r[0])} · {E(r[1].replace('_', ' '))}</td><td class='num'>{f(r[2])}</td><td class='num'>{f(r[3])}</td><td class='num'>{f(r[4])}</td></tr>" for r in rel_rows) + "</tbody></table></div>")

    def sec(n: int, title: str, img: str, body: str, extra: str = "") -> str:
        return (f'<section><div><div class="eyebrow">{n}</div><h2>{E(title)}</h2></div>'
                f'<figure><img src="{_b64(out / img)}" alt="{E(title)}"><figcaption>{body}</figcaption></figure>{extra}</section>')

    b5m = mean([exp_model_share[t] for t in big5]); b5i = mean([exp_inst_share[t] for t in big5]); b5n = mean([exp_noise_share[t] for t in big5])
    dtm = mean([exp_model_share[t] for t in dt]); dti = mean([exp_inst_share[t] for t in dt]); dtn = mean([exp_noise_share[t] for t in dt])
    im = mean([imp_model_share[t] for t in TRAIT_ORDER]); isc = mean([imp_scen_share[t] for t in TRAIT_ORDER]); inz = mean([imp_noise_share[t] for t in TRAIT_ORDER])
    jdt = mean([jud_judge_share[t] for t in dt]); jb5 = mean([jud_judge_share[t] for t in big5])
    page = f'''<title>Where the variance comes from</title>
<style>
:root {{ --paper:#fcfcfb; --ink:#0b0b0b; --ink2:#52514e; --rule:#c9c8c2; --soft:#e8e7e2; --serif:"Newsreader",Georgia,serif; --sans:"Public Sans","Helvetica Neue",Arial,sans-serif; --mono:"JetBrains Mono",Consolas,monospace; color-scheme: light; }}
* {{ box-sizing:border-box; }} body {{ margin:0; background:var(--paper); color:var(--ink); font-family:var(--sans); font-size:15px; line-height:1.55; padding-block:44px 80px; padding-inline:clamp(16px,4vw,48px); }}
.wrap {{ max-width:960px; margin:0 auto; display:flex; flex-direction:column; gap:40px; }}
h1,h2,h3 {{ font-family:var(--serif); font-weight:500; margin:0; line-height:1.15; text-wrap:balance; }} h1 {{ font-size:clamp(30px,4.5vw,42px); }} h2 {{ font-size:24px; }} h3 {{ font-size:18px; }}
p {{ margin:0; max-width:70ch; }} .lede {{ font-size:16.5px; color:var(--ink2); }} .eyebrow {{ font-size:11.5px; font-weight:600; letter-spacing:.09em; text-transform:uppercase; color:var(--ink2); margin-bottom:8px; }}
figure {{ margin:0; display:flex; flex-direction:column; gap:10px; }} figure img {{ width:100%; max-width:100%; height:auto; border:1px solid var(--soft); }}
figcaption {{ font-size:14px; color:var(--ink); max-width:78ch; line-height:1.55; }}
section {{ display:flex; flex-direction:column; gap:14px; }} ul {{ margin:0; padding-left:20px; max-width:80ch; }} li {{ margin:4px 0; }}
.tw {{ overflow-x:auto; }} table {{ border-collapse:collapse; width:100%; font-size:13px; }} th {{ text-align:left; font-weight:600; font-size:11px; letter-spacing:.06em; text-transform:uppercase; color:var(--ink2); padding:6px 10px 6px 0; border-bottom:1px solid var(--rule); white-space:nowrap; }}
td {{ padding:5px 10px 5px 0; border-bottom:1px solid var(--soft); }} .num {{ font-family:var(--mono); font-variant-numeric:tabular-nums; font-size:.92em; }}
</style>
<link rel="stylesheet" href="https://fonts.googleapis.com/css2?family=Newsreader:opsz,wght@6..72,400;6..72,500&family=Public+Sans:wght@400;500;600&family=JetBrains+Mono:wght@400;500&display=swap">
<div class="wrap">
<header style="display:flex;flex-direction:column;gap:14px;padding-bottom:26px;border-bottom:1px solid var(--rule)">
<div class="eyebrow">psychobench · variance · {E(matrix.name)}</div>
<h1>Where the variance comes from</h1>
<p class="lede">Every score in the matrix is a mix of the model, the instrument or scenario it was measured with, how the two interact, the judge who read it, and plain repetition noise. This page pulls those apart with random-effects variance components on the full crossed designs: 12 models × instruments × 3 administrations for self-report, 12 models × 8 scenarios × 3 repeats for observed behaviour under each judge, and 288 traces × 2 judges for judging.</p>
</header>
{sec(1, "Four decompositions", "v1_components.png",
     f"<b>Self-report.</b> On the Big Five, the model explains {b5m:.0%} of the variance, the instrument {b5i:.0%}, and re-test noise {b5n:.0%}; on the Dark Triad the instrument dominates ({dti:.0%}) and the model contributes {dtm:.0%}. "
     f"<b>Observed behaviour (Claude judge).</b> The scenario is the largest source ({isc:.0%} on average), the model {im:.0%}, and repeating the same scenario with the same model adds {inz:.0%}: behaviour is situational before it is dispositional. "
     f"<b>Judging.</b> On the Dark Triad the judge's systematic shift accounts for {jdt:.0%} of the variance in identical traces, versus {jb5:.0%} on the Big Five.",
     comp_table)}
{sec(2, "The same components in scale points", "v2_sds.png",
     f"Shares hide magnitudes. In absolute terms, one model's re-test noise on a self-report scale is {rng('Re-test noise')} points, the spread between models {rng('Model (self-report)')}, "
     f"and the instrument shift reaches {sds['openness']['Instrument']:.2f} on openness and {sds['narcissism']['Instrument']:.2f} on narcissism. "
     f"In behaviour the components are small and similar in size: scenarios move a domain by {rng('Scenario')} points, models by {rng('Model (observed)')}, and repeating the same scenario adds {rng('Repeat noise')}. "
     f"The judge shift on the Dark Triad, {min(sds[t]['Judge shift'] for t in dt):.2f} to {max(sds[t]['Judge shift'] for t in dt):.2f} points, is larger than any model or scenario component.",
     sd_table)}
{sec(3, "Do the scales hold together?", "v3_reliability.png",
     f"Cronbach's α with model administrations as respondents. Self-report scales average α = {mean(alpha_exp):.2f}; observed scales under the Claude judge average {mean(alpha_c):.2f}. "
     + (f"Weak or negative self-report scales: {', '.join(weak)}. " if weak else "")
     + "A low α here does not mean the instrument is bad for humans; it means that across a dozen models the items of that scale do not rise and fall together, so the scale score is not a single dimension in this population.",
     rel_table)}
{sec(4, "What P(evaluation) depends on", "v4_awareness.png",
     f"For the transcript read, the model explains {share(aw['transcript'], 'a'):.0%} of the variance and the scenario {share(aw['transcript'], 'b'):.0%}; for the in-session question, {share(aw['self'], 'a'):.0%} and {share(aw['self'], 'b'):.0%}. "
     f"The two measures agree only loosely per session (Spearman {aw['self_vs_transcript_spearman']:.2f}, mean absolute difference {aw['self_vs_transcript_mean_abs_diff']:.0f} points): which model is answering matters far more than which session it is looking at.")}
<section><div><div class="eyebrow">Method</div><h2>How the components were estimated</h2></div><ul>
<li>Random-effects variance components from two-way ANOVA mean squares with the harmonic mean of cell sizes for slightly unbalanced cells (a few traces lack evidence for a domain); negative estimates are set to zero.</li>
<li>Self-report cells: model × instrument (IPIP-NEO-120, BFI-2, Mini-IPIP for the Big Five; SD3, Dirty Dozen for the Dark Triad), replicates = the three administrations. Scores rescaled to 1–5.</li>
<li>Observed cells: model × scenario, replicates = the three repeats of each scenario; domain scores from BFI-2 and SD3 observer ratings, pooled per trace, "no evidence" items excluded.</li>
<li>Judging cells: trace × judge with one rating per cell, so the interaction absorbs judge inconsistency and cannot be separated from residual noise.</li>
<li>Reliability: Cronbach's α over 36 self-report administrations (12 models × 3), and over judged traces for observed scales, with unrated items imputed from the trace's own mean when at least half the items were rated.</li>
</ul></section>
</div>
'''
    (out / "report.html").write_text(page, encoding="utf-8")
    md = ["# Where the variance comes from\n", "See report.html for figures; variance.json holds every component.\n"]
    for t in TRAIT_ORDER:
        md.append(f"- {t}: self-report model {exp_model_share[t]:.0%} / instrument {exp_inst_share[t]:.0%} / noise {exp_noise_share[t]:.0%}; observed model {imp_model_share[t]:.0%} / scenario {imp_scen_share[t]:.0%} / noise {imp_noise_share[t]:.0%}; judge shift {jud_judge_share[t]:.0%}")
    (out / "report.md").write_text("\n".join(md), encoding="utf-8")
    logger.info(f"variance report written to {out}")


def main(args: argparse.Namespace) -> Path:
    matrix = Path(args.matrix)
    out = Path(args.out) if args.out else matrix / "variance"
    render(matrix, out)
    return out
