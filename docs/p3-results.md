# P3: the place and the POIs read from the query

P3 asks whether the system can find out by itself, from the text of a query, the municipality and the kind of POI
the query asks for, so that no POI filter has to be written by hand for each need (as the M2 did for IN1 and IN2),
and whether that condition works better as a hard filter or as a boost by distance. The relevance criteria and every
parameter were fixed before the first run (`docs/p3-relevance-criteria.md`).

## How it works

1. `scripts/p3/geo_features.py` computes, for every listing and every concept (beach, park, supermarket, parking, metro,
   museum, historic, food and drink), the distance to the nearest POI of the concept, and the zones of POIs (DBSCAN,
   200 m, at least 5 POIs). Output: `data/processed/geo_features.csv`.
2. `scripts/p3/query_parser.py` reads from the text the concepts that must be near (only after a cue such as "near",
   "close to", "perto de"), the city area and the municipality. It passes its 21 test cases, among them the queries
   of the M2 (`python scripts/p3/query_parser.py --check`). Parsing takes 0.02 ms per query.
3. If the municipality (almost) has no listing near the concept, the neighbouring municipalities that have it are
   searched too (fallback: under 1% of listings near the concept; neighbours with at least 1%, up to 200 candidates or
   30 km). "Close to the beach in Lisbon" becomes Lisboa, Oeiras and Cascais. "Historic monuments in Porto" stays in
   Porto (94% of its listings are near one).
4. `scripts/p3/run_p3_systems.py` applies the condition to every system of the M3 (`scripts/p3/run_p3.py` does it on
   the final system, with the variants v0 to v3). Only the filters of the query change; the
   text never does:

| Variant | Change |
|---|---|
| `none` | no POI filter (for the INs, the manual POI filter of the M2 is removed) |
| `manual` | the manual POI filter of the M2 (INs only) |
| `muni` | `none` + the municipalities found |
| `filter` | `muni` + every concept within 500 m (`fq` on the listings that pass) |
| `boost` | `muni` + score × Π 1 / (1 + d / 200) over the concepts, on the top 1000 (no listing removed) |

The systems are setup 2, dense, hybrid (RRF, depth 100) and the final system (RRF of setup 2 with the aspect signals
and dense, depth 1000, then the cross-encoder and the P1 rules). The condition is applied to each retrieval part
before the fusion. With `manual`, the runs are the same as `runs/setup2.run`, `runs/dense.run`, `runs/hybrid.run` and
`runs/final.run` (same listings in the same order, up to ties of equal score).

## Agreement with the manual filters of the M2

With the condition "a POI of the concept within 500 m" over the same city area (`python scripts/p3/geo_features.py`):

| Need | Manual filter | Automatic | Both | Only manual | Only automatic |
|---|---:|---:|---:|---:|---:|
| IN1 (historic, Porto) | 9317 | 9547 | 9317 | 0 | 230 |
| IN2 (beach, Lisbon) | 1396 | 1396 | 1396 | 0 | 0 |

Every listing of the manual filters is found. The 230 more of IN1 are listings whose POI is not among the 5 nearest of
its category kept in `proximity.csv`, which the manual filter reads. P3 also restricts the municipality: IN1 goes
from 9547 to 8032 listings (Porto only) and IN2 from 1396 to 715 (Lisboa, Oeiras, Cascais).

## P3 queries (L01–L05)

Pool: the P3 pool (`evaluation/p3/pool.csv`, top 20 of the runs of `run_p3.py`) plus the listings in the top 20 of
the 16 runs of `run_p3_systems.py` that it does not have (`evaluation/p3/pool_systems.csv`), judged against
`docs/p3-relevance-criteria.md` and merged into one qrels (`evaluation/p3/qrels.txt`). The place and the distance are measured; the aspect (quiet, view, spacious) is read in the
description and the reviews. Raters A (both pools) and B (the P3 pool) judged the 223 listings of the P3 pool, and
where they disagree (31 listings, κ 0.69) the decision of B, the owner of P3, is kept (`evaluation/p3/resolutions.csv`).
324 listings are relevant (L01 63, L02 41, L03 101, L04 56, L05 63) and 34 are near
misses among the 581 pooled listings, all judged; the runs of `run_p3_systems.py` are fully judged at 10 and 20.

P@10 and MAP over L01, L02, L04 and L05 (the four with an aspect), and L03 apart (control query, no aspect):

| System | P@10 none | muni | filter | boost | MAP none | muni | filter | boost |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| setup 2 | 0.275 | 0.475 | 0.575 | **0.725** | 0.187 | 0.275 | **0.435** | 0.419 |
| dense | 0.350 | 0.400 | **0.750** | 0.575 | 0.172 | 0.190 | **0.433** | 0.324 |
| hybrid | 0.425 | 0.475 | 0.700 | **0.725** | 0.213 | 0.270 | **0.521** | 0.456 |
| final | 0.425 | 0.500 | **0.900** | 0.850 | 0.309 | 0.336 | **0.643** | 0.570 |

| L03 (museums, Lisboa) | AP none | muni | filter | boost |
|---|---:|---:|---:|---:|
| setup 2 | 0.168 | 0.309 | 0.397 | **0.410** |
| final | 0.468 | 0.581 | **0.612** | 0.519 |

- Without P3 the systems put few listings that meet the place and the distance at the top: in the final system,
  L05 (park and supermarket in Porto) has P@10 0.1 and L01 0.2.
- The municipality alone (`muni`) helps little. The distance is what matters.
- The filter has the best MAP in every system. In setup 2 and the hybrid the boost has a higher P@10 (0.725 against
  0.575 and 0.700). In the final system the filter gives P@10 0.900 and MAP 0.643 (+0.334 over `none`).
- The boost is below the filter after the fusion: each retrieval part is boosted, but RRF only uses ranks, and the
  cross-encoder then reorders the top 100 without knowing the distances, so listings farther than 500 m come back
  into the top 10 (L01 final: 1.0 with the filter, 0.7 with the boost).
- Per query, final system with the filter: L01 1.0, L02 0.9, L03 1.0, L04 0.9, L05 0.8.

**1 km radius** (near misses relevant, `evaluation/p3_systems/p3_1km/`): the filter is still the best variant of the
final system (P@10 0.900, MAP 0.578 against 0.650 and 0.395 without P3). The gap narrows, since `none` gains most
from the near misses.

## INs (IN1–IN4), current qrels

IN3 and IN4 name no place and no concept, so every variant is the same as the system. MAP over the four INs
(`evaluation/p3_systems/in/`):

| System | manual (M2) | none | muni | filter | boost |
|---|---:|---:|---:|---:|---:|
| setup 2 | 0.407 | 0.327 | 0.335 | **0.411** | 0.357 |
| dense | 0.306 | 0.219 | 0.219 | 0.298 | 0.209 |
| hybrid | 0.477 | 0.364 | 0.377 | 0.470 | 0.384 |
| final | **0.628** | 0.504 | 0.504 | 0.608 | 0.492 |

- Without any POI filter, IN2 collapses (final: AP 0.198 against 0.672).
- The automatic filter recovers almost all of the manual one (final 0.608 against 0.628; setup 2 0.411 against
  0.407). IN1: 0.660 against 0.667. IN2: 0.600 against 0.672, because 14 of the 95 relevant listings of IN2 are in
  Mafra, Torres Vedras, Lourinhã and Sintra, outside the three municipalities of the fallback.
- The boost is the worst variant on the INs: it keeps listings far from the POI in the top 1000, and in IN1, where
  94% of the listings of Porto are near a historic POI, ordering by distance pushes down relevant listings
  (final IN1: 0.331). Some of those listings are unjudged (judged@50 0.66 in IN1), which counts them as not relevant.

## Test queries (T01–T11)

Only T08 ("apartamento com varanda perto do metro em Lisboa") asks for a concept near the listing. With the filter,
its AP goes from 0.446 to 0.453 (P@10 0.7 in both). Restricting the municipality in queries without a concept
lowers the MAP (final: 0.630 to 0.569): the test criteria take "in Lisbon" and "in Porto" as the city area, and
relevant listings in other municipalities are lost (e.g. T04, river view in Porto, loses listings in Gaia facing
the Douro). The precision among judged listings does not change (condensed P@10 0.927 in every variant).

## In the final system

P3 enters the final system as the filter, and only when the parser finds a concept that must be near: the
municipality is restricted only together with that concept. With this rule:

| Query set | Final system | With P3 | Change |
|---|---:|---:|---:|
| P3 queries, L01–L05 (MAP) | 0.341 | 0.637 | +0.296 |
| INs with the manual filters removed (MAP) | 0.504 | 0.608 | +0.104 |
| INs, manual filters of the M2 (MAP) | 0.628 | — | — |
| Test queries (MAP) | 0.630 | 0.630 | +0.001 (T08 only) |

The final system no longer needs a POI filter written for each need, at a cost of 0.020 MAP on the INs against
the filters written by hand. P3 adds no measurable time: the parser takes 0.02 ms, and the median time per query of
the final system with the filter is 1.13 s against 1.25 s without it on the P3 queries (fewer candidates to fuse).

## Reproduce

```
make runs SET=p3            # the final system with the variants v0-v3 (runs/p3)
make pool SET=p3            # evaluation/p3/pool.csv, with the place evidence for the raters
make judge SET=p3 RATER=A   # and RATER=B; ties are settled in evaluation/p3/resolutions.csv
make p3-systems             # geo features, parser check, runs of every system (runs/p3_systems/p3, in, test)
make p3-systems-evaluate    # qrels of both P3 pools (500 m and 1 km) and metrics in evaluation/p3_systems/
```
