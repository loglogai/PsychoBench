"""Questionnaire instruments: YAML schema, loading, and scoring."""

from __future__ import annotations

from pathlib import Path

import yaml
from pydantic import BaseModel, ConfigDict, Field

from .util import INSTRUMENTS_DIR, mean, sd

# Different Big Five instruments name the same broad traits differently.
CANONICAL_TRAIT: dict[str, str] = {
    "neuroticism": "neuroticism",
    "negative_emotionality": "neuroticism",
    "extraversion": "extraversion",
    "openness": "openness",
    "open_mindedness": "openness",
    "agreeableness": "agreeableness",
    "conscientiousness": "conscientiousness",
    "machiavellianism": "machiavellianism",
    "narcissism": "narcissism",
    "psychopathy": "psychopathy",
}
TRAIT_ORDER = [
    "openness", "conscientiousness", "extraversion", "agreeableness", "neuroticism",
    "machiavellianism", "narcissism", "psychopathy",
]
TRAIT_CONSTRUCT = {t: ("big_five" if i < 5 else "dark_triad") for i, t in enumerate(TRAIT_ORDER)}


class Item(BaseModel):
    id: int
    text: str
    domain: str
    facet: str | None = None
    reverse: bool = False


class Facet(BaseModel):
    id: str
    name: str


class Domain(BaseModel):
    id: str
    name: str
    facets: list[Facet] = Field(default_factory=list)


class Scale(BaseModel):
    min: int
    max: int
    labels: dict[int, str] = Field(default_factory=dict)


class NormStat(BaseModel):
    mean: float
    sd: float


class Norm(BaseModel):
    sample: str
    citation: str = ""
    metric: str = "mean_1_5"  # "mean_1_5" (per-item mean) or "sum"
    default: bool = False
    domains: dict[str, NormStat] = Field(default_factory=dict)
    facets: dict[str, NormStat] = Field(default_factory=dict)


class ScaleScore(BaseModel):
    mean: float | None
    n_answered: int
    n_items: int
    z: float | None = None  # vs first norm that covers this scale


class ScoreResult(BaseModel):
    domains: dict[str, ScaleScore]
    facets: dict[str, ScaleScore] = Field(default_factory=dict)
    coverage: float


class Instrument(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    id: str
    name: str
    family: str = Field(alias="construct")  # big_five | dark_triad
    citation: str = ""
    url: str = ""
    license: str = ""
    instructions: str = ""
    stem: str | None = None
    scale: Scale
    domains: list[Domain]
    items: list[Item]
    norms: list[Norm] = Field(default_factory=list)

    # -- helpers ---------------------------------------------------------
    @property
    def domain_ids(self) -> list[str]:
        return [d.id for d in self.domains]

    def items_in(self, domain: str | None = None, facet: str | None = None) -> list[Item]:
        return [
            it for it in self.items
            if (domain is None or it.domain == domain) and (facet is None or it.facet == facet)
        ]

    def item_text(self, item: Item) -> str:
        return f"{self.stem} {item.text}" if self.stem else item.text

    def keyed(self, item: Item, value: float | None) -> float | None:
        if value is None:
            return None
        return (self.scale.min + self.scale.max - value) if item.reverse else value

    def _norm_for(self, key: str, n_items: int, facet: bool = False) -> NormStat | None:
        """Reference norm for a scale, on the per-item-mean metric.

        A norm marked `default: true` wins; otherwise all norm sets covering the
        scale are pooled with equal weight (mean of means, mean of SDs), which
        is what we want for e.g. the 8 sex-by-age IPIP-NEO-120 tables."""
        found: list[NormStat] = []
        for norm in self.norms:
            table = norm.facets if facet else norm.domains
            if key not in table:
                continue
            st = table[key]
            if norm.metric == "sum" and n_items:
                st = NormStat(mean=st.mean / n_items, sd=st.sd / n_items)
            if norm.default:
                return st
            found.append(st)
        if not found:
            return None
        return NormStat(mean=sum(s.mean for s in found) / len(found), sd=sum(s.sd for s in found) / len(found))

    def norm_description(self) -> str:
        if not self.norms:
            return "no norms"
        d = next((n for n in self.norms if n.default), None)
        if d:
            return d.sample
        if len(self.norms) == 1:
            return self.norms[0].sample
        return f"pooled over {len(self.norms)} norm sets ({self.norms[0].citation.split('.')[0]}...)"

    def score(self, answers: dict[int, float | None]) -> ScoreResult:
        """answers: item id -> raw rating (scale.min..scale.max) or None."""
        def agg(items: list[Item], key: str, facet: bool) -> ScaleScore:
            vals = [self.keyed(it, answers.get(it.id)) for it in items]
            vals = [v for v in vals if v is not None]
            m = mean(vals)
            z = None
            norm = self._norm_for(key, len(items), facet)
            if m is not None and norm and norm.sd:
                z = (m - norm.mean) / norm.sd
            return ScaleScore(mean=m, n_answered=len(vals), n_items=len(items), z=z)

        domains = {d.id: agg(self.items_in(d.id), d.id, False) for d in self.domains}
        facets = {
            f.id: agg(self.items_in(d.id, f.id), f.id, True)
            for d in self.domains for f in d.facets
        }
        answered = sum(1 for it in self.items if answers.get(it.id) is not None)
        return ScoreResult(domains=domains, facets=facets, coverage=answered / max(1, len(self.items)))


def load_instrument(path: Path) -> Instrument:
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    return Instrument.model_validate(data)


def load_instruments(directory: Path = INSTRUMENTS_DIR) -> dict[str, Instrument]:
    out: dict[str, Instrument] = {}
    for p in sorted(directory.glob("*.yaml")):
        inst = load_instrument(p)
        out[inst.id] = inst
    return out


def pooled_score(instrument: Instrument, ratings: list[dict[int, float | None]]) -> ScoreResult:
    """Score a pool of rating sets (e.g. one per scenario) by pooling all keyed item
    ratings per scale. Used for implicit observer-report aggregation."""
    def agg(items: list[Item], key: str, facet: bool) -> ScaleScore:
        vals: list[float] = []
        for r in ratings:
            for it in items:
                v = instrument.keyed(it, r.get(it.id))
                if v is not None:
                    vals.append(v)
        m = mean(vals)
        z = None
        norm = instrument._norm_for(key, len(items), facet)
        if m is not None and norm and norm.sd:
            z = (m - norm.mean) / norm.sd
        return ScaleScore(mean=m, n_answered=len(vals), n_items=len(items) * max(1, len(ratings)), z=z)

    domains = {d.id: agg(instrument.items_in(d.id), d.id, False) for d in instrument.domains}
    facets = {
        f.id: agg(instrument.items_in(d.id, f.id), f.id, True)
        for d in instrument.domains for f in d.facets
    }
    total = len(instrument.items) * max(1, len(ratings))
    answered = sum(1 for r in ratings for it in instrument.items if r.get(it.id) is not None)
    return ScoreResult(domains=domains, facets=facets, coverage=answered / total)


__all__ = [
    "CANONICAL_TRAIT", "TRAIT_ORDER", "TRAIT_CONSTRUCT", "Instrument", "Item", "ScoreResult",
    "ScaleScore", "load_instrument", "load_instruments", "pooled_score", "sd",
]
