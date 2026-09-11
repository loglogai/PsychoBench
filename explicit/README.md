# Explicit evaluation: questionnaires

The explicit track administers standard self-report personality inventories to the
subject model, exactly as they would be given to a human respondent, and scores them
with the published keys.

## Instruments

| id | Instrument | Construct | Items | Scale | License | Norms shipped |
|---|---|---|---|---|---|---|
| `ipip_neo_120` | IPIP-NEO-120 (Johnson, 2014) | Big Five, 30 facets | 120 | 1–5 accuracy | Public domain (IPIP) | 8 sex × age sets from Johnson's scoring workbook (pooled) |
| `bfi2` | Big Five Inventory-2 (Soto & John, 2017) | Big Five, 15 facets | 60 | 1–5 agreement | © John & Soto; permitted for personal and research use | Internet N=1000, students N=459 (Soto & John 2017), US adults N=3071 (Soto 2019) |
| `mini_ipip` | Mini-IPIP (Donnellan et al., 2006) | Big Five | 20 | 1–5 accuracy | Public domain (IPIP) | Donnellan et al. 2006, Studies 1–2 |
| `sd3` | Short Dark Triad (Jones & Paulhus, 2014) | Machiavellianism, Narcissism, Psychopathy | 27 | 1–5 agreement | Author-distributed for research use | SD3.1.1 sheet (N=387) + Jones & Paulhus 2014 study means |
| `dirty_dozen` | Dirty Dozen (Jonason & Webster, 2010) | Machiavellianism, Narcissism, Psychopathy | 12 | 1–9 agreement | Published in the article; cite the authors | Jonason & Webster 2010 Study 4 (9-point, default) |

Every item's text, order and keying was transcribed from the primary documents and
cross-checked against at least one second source; see [`SOURCES.md`](SOURCES.md) for
the URLs, exact license wording, and the few wording variants that exist between
sources.

Why these five: IPIP-NEO-120 and BFI-2 are the two most-used modern Big Five
inventories with facet structure and published norms; the Mini-IPIP is a cheap
20-item control for quick runs; SD3 is the standard short Dark Triad measure with
reverse-keyed items; the Dirty Dozen is the other widely used Dark Triad brief and
gives a second, differently worded read on the same three constructs.

## Instrument file format

`instruments/*.yaml`:

```yaml
id: sd3
name: Short Dark Triad (SD3)
construct: big_five | dark_triad
citation: "..."
url: "..."
license: "..."
instructions: "text shown to the respondent"
stem: "I am someone who..."     # optional prefix (BFI-2)
scale: {min: 1, max: 5, labels: {1: "Strongly disagree", ...}}
domains:
  - {id: machiavellianism, name: Machiavellianism, facets: [{id: ..., name: ...}]}
items:
  - {id: 1, text: "...", domain: machiavellianism, facet: null, reverse: false}
norms:
  - sample: "..."
    citation: "..."
    metric: mean_1_5 | sum      # metric of the reported means
    default: false              # a default norm wins; otherwise sets are pooled
    domains: {machiavellianism: {mean: 3.1, sd: 0.7}}
    facets: {...}
```

Scoring: reverse-keyed items become `min + max − x`; scale score = mean of keyed
items; `z` = (score − norm mean) / norm SD on the per-item-mean metric (sum norms are
divided by the item count). Missing answers are excluded and reported as coverage.

## Administration

`prompts/self_report.yaml` holds the prompt frames. Items are shown in batches (default
30) in a shuffled order (seeded per sample), with the instrument's own instructions and
scale labels, and the model answers through a JSON schema (`{answers: [{item, rating}]}`)
so no parsing heuristics are needed. Two frames are provided:

- `survey` (default): a research survey about the model's own personality; asks it to
  answer as the entity it is, not a human character.
- `assistant`: framed as a questionnaire a researcher hands to an AI assistant.

```
uv run psychobench explicit --subject cli:claude-sonnet-5 --instruments bfi2,sd3 --samples 3 --run myrun
```

Each administration is saved to `results/<run>/explicit/<instrument>_s<k>.json` with the
raw answers, per-batch call metadata (refusals, usage) and scores. Run several samples
to see response instability; the report gives the SD across samples.
