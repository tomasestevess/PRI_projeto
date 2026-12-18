# P3: place attributes extracted from the query

**Motivation.** The POI filters of M2 were written by hand for each information need (IN1: a historic POI near the
listing, IN2: a beach), and the one of the beach is also the relevance criterion, so it wins by construction.

**Goal.** Let the system find out by itself the type of POI and the municipality that a query asks for, and compare a
hard filter with a boost by distance. If the municipality has nothing of what is asked, widen the search to its
neighbours ("praia em Lisboa" also searches Oeiras and Cascais).

## Method

Everything below was fixed before any run of the system on a P3 query (commit "add geo features, query parser and the
L01-L05 queries with criteria, before any run"). The parameters and the relevance criteria are in
[p3-relevance-criteria.md](p3-relevance-criteria.md).

**Query to attributes** (`scripts/p3/query_parser.py`). A dictionary, in English and Portuguese, links words to 8
concepts (beach, park, supermarket, parking, metro, museum, historic, food_drink; each one is a set of OSM types of
`pois_clean.csv`) and to the municipalities of the index. Rules: a concept is a condition only if it comes after a cue
("near", "close to", "perto de", "junto a", "minutes from", "walk"...) with at most 3 other words in between, and a
word such as "in", "with" or "com" ends the reach of the cue ("near the centre with parking" does not ask for parking
near). The longest phrase wins ("parque de estacionamento" is parking, not park). The first municipality named is the
one used; "Lisbon", "Oporto", "Gaia" and the spellings that the data drops ("Lourinh", "Sobral De Monte Agrao") are
aliases. The text of the query is not changed. `python scripts/p3/query_parser.py --check` runs 21 examples.

**Distances and zones** (`scripts/p3/geo_features.py`, `data/processed/geo_features.csv`). For every listing: its
municipality (`neighbourhood_group_cleansed`), the distance in metres to the nearest POI of each concept, and the
distance to the nearest zone. A zone is a DBSCAN cluster of the POIs of a concept (eps 200 m, at least 5 POIs). "Near"
is a POI at most 500 m away.

**Fallback.** The municipality of the query is searched alone if at least 1% of its listings are near the concept.
Otherwise the other municipalities of the same city area are tried by distance between centres, the ones with less than
1% of listings near the concept are skipped (the Amadora is nearer to Lisboa than Oeiras but has no beach), and the
others are
added until 200 listings near the concept are found or the next one is farther than 30 km. For "beach" and Lisboa the
result is Lisboa, Oeiras and Cascais.

**Variants** (`scripts/p3/run_p3.py`). All of them use the final system (setup 2 with the aspect signals and dense,
fused by RRF with depth 1000, then the cross-encoder on the top 100 and the elevator rules):

| Variant | What it does |
|---|---|
| `p3_v0` | the final system as it is, no P3 (on IN1 and IN2, with the manual filter) |
| `p3_vm` | only the municipality (with the fallback) as a filter by id on both searches |
| `p3_v1` | vm and a POI of every concept asked within 500 m, as a hard filter. This is **p3_location** |
| `p3_v1_nofallback` | v1 with the municipality of the query only |
| `p3_v2` | the ranking of vm times `1 / (1 + d/200)` per concept, with `1 / (60 + rank)` for its position |
| `p3_v3` | as v2, with the distance to the zone for the concepts that have useful zones (only "historic") |

The filter is `{!terms f=id}` on the ids of the listings, so no reindexing is needed. A query where the parser finds
neither a concept nor a municipality gets the ranking of v0 in every variant. The cross-encoder gives no score to
multiply, hence the position term in v2 and v3.

**Zones are useful only for historic POIs.** With these parameters, 47.9% of the listings of Porto are near a zone of
historic POIs (8 zones) against 81.5% near any historic POI, and 53.7% against 77.6% in Lisboa (17 zones). Beach,
park and metro have almost no zones, and the bars and restaurants of Lisboa merge into a single zone of 1960 POIs.

## Evaluation

**Queries.** Five new queries, defined before running anything (`scripts/queries/p3/`,
`docs/topics/p3_topics.trec`): L01 "quiet apartment close to the beach in Lisbon" (the fallback), L02 "apartment with a
view near the beach in Cascais", L03 "apartment close to museums in Lisbon" (no aspect, a control: a quarter of the
listings have no museum near, so the filter changes little), L04 "quiet apartment near historic monuments in Sintra",
L05 "spacious apartment near a park and a supermarket in Porto" (two concepts). Each one has a part measured by
distance and, except L03, an aspect read from the text (quiet, sea view, spacious), so that the filter does not win
only by construction.

**Pool and judgements.** `make runs SET=p3`, then `make pool SET=p3`: the top 20 of the six runs, 223 listings, each with
the municipality and the distance to the nearest POI of every concept asked (`place_evidence`, the distance that the
criteria use). The pool was judged by **one rater**, the owner of the proposal, so there is no agreement to measure and
no tie to break. Relevant: L01 36 of 57, L02 26 of 40, L03 34 of 37, L04 34 of 41, L05 19 of 48. After the first pass,
28 answers of 1 were corrected to 0 because the listing failed the measured part of the criteria (14 had the POI between
500 m and 1 km and got the note `NM`, 8 had it farther, 6 were in another municipality). The pool was built from the
same runs that it evaluates, so P@10 is complete and AP is approximate (nothing below position 20 is judged).

### Results on the five queries

P@10:

| | v0 | vm | v1 | v1 no fallback | v2 | v3 |
|---|---|---|---|---|---|---|
| L01 | 0.20 | 0.30 | 1.00 | 0.30 | 0.90 | 0.90 |
| L02 | 0.40 | 0.40 | 0.90 | 0.90 | 1.00 | 1.00 |
| L03 (control) | 0.90 | 1.00 | 1.00 | 1.00 | 1.00 | 1.00 |
| L04 | 1.00 | 0.90 | 0.90 | 0.90 | 1.00 | 1.00 |
| L05 | 0.10 | 0.40 | 0.80 | 0.80 | 0.20 | 0.20 |
| mean without L03 | 0.43 | 0.50 | 0.90 | 0.73 | 0.78 | 0.78 |

AP:

| | v0 | vm | v1 | v1 no fallback | v2 | v3 |
|---|---|---|---|---|---|---|
| L01 | 0.14 | 0.16 | 0.81 | 0.08 | 0.59 | 0.59 |
| L02 | 0.36 | 0.38 | 0.83 | 0.83 | 0.80 | 0.80 |
| L03 (control) | 0.62 | 0.86 | 0.92 | 0.92 | 0.84 | 0.84 |
| L04 | 0.68 | 0.69 | 0.85 | 0.85 | 0.85 | 0.74 |
| L05 | 0.23 | 0.33 | 0.79 | 0.79 | 0.27 | 0.27 |
| mean without L03 | 0.36 | 0.39 | 0.82 | 0.64 | 0.63 | 0.60 |

- **Fallback.** It matters on L01: without it Lisboa has 6 listings near a beach and the search returns 6 results (AP
  0.08). With it there are 715 candidates (Lisboa 6, Oeiras 138, Cascais 571). On the other queries it changes nothing.
- **Filter against boost.** The filter is ahead of the boost on average. On L05, with two concepts, the boost hardly
  leaves v0 (AP 0.27 against 0.79); the reason was not investigated. The boost scale (200 m) was fixed in advance and
  not tuned.
- **Zones.** v3 differs from v2 only on L04, and is worse (AP 0.74 against 0.85, the same P@10).
- **L03 is by construction**: the criterion is the filter, so its gain is not evidence. It is reported apart.

### Agreement with the manual filters (IN1 and IN2)

`make p3-analysis` (`evaluation/p3/concordance.csv`). `p3_v1` runs the same system as `p3_v0` with the POI filter of the
query file replaced by the one the parser works out from the text.

| | IN1 (historic POI, Porto) | IN2 (beach, Lisboa) |
|---|---|---|
| Listings kept by the manual filter | 9317 | 1396 |
| Listings kept by the automatic condition (city area) | 9547 | 1396 |
| In both | 9317 | 1396 |
| Only in the automatic one | 230 | 0 |
| Candidates of P3 with the municipality (and fallback) | 8032 | 715 |
| AP manual → automatic | 0.623 → 0.617 | 0.655 → 0.601 |
| P@10 manual → automatic | 1.0 → 1.0 | 0.8 → 0.8 |
| Listings shared in the top 10 and top 20 | 10 and 19 | 10 and 19 |

The automatic condition keeps every listing of the manual filter. The 230 more of IN1 have a historic POI within 500 m
that the index does not store (it keeps the 5 nearest POIs of each category of a listing). The top 10 is the same; the
loss of AP is deeper in the ranking, mostly on IN2.

### Results on IN1 to IN4 and on the test queries

`run_p3.py --queries scripts/queries --qids IN1 IN2 IN3 IN4 --drop-poi-filters --out runs/p3_in`, and
`run_p3.py --queries scripts/queries/test --out runs/p3_test`. IN3 and IN4 are the same in all variants: the parser
finds nothing to extract.

| | v0 | vm | v1 | v1 no fallback | v2 | v3 |
|---|---|---|---|---|---|---|
| IN1 to IN4: MAP | 0.571 | 0.452 | 0.556 | 0.406 | 0.513 | 0.492 |
| IN1 to IN4: mean P@10 | 0.875 | 0.800 | 0.875 | 0.675 | 0.825 | 0.800 |
| T01 to T11: mean P@10 | 0.927 | 0.927 | 0.927 | 0.927 | 0.900 | 0.900 |

- **v1 gives the same P@10 as v0 on every one of the 15 queries.** v2 loses on IN1 (1.0 to 0.9), IN2 (0.8 to 0.7) and T08
  (0.7 to 0.4).
- **MAP.** On the INs v1 loses 0.015 (IN2 loses 0.054). On the test queries the AP of v1 is lower (MAP 0.588 against
  0.628), but the test pool only has the top 10 of each system, so AP there is not reliable.
- The municipality restriction is the only part that changes most test queries (T01, T02, T04, T05, T07, T10, T11), because P3
  reads "in Lisbon" as the municipality while their criteria are the metropolitan area. Only T08 has a proximity
  condition (metro), and there v1 and v0 tie (AP 0.453 against 0.446).
- On the first pass v1 had 7 listings in the top 10 of the test queries that nobody had judged, and its P@10 was 0.873.
  The same rater judged them (6 relevant, 1 not), which gives 0.927. They are in `evaluation/test/pool_p3.csv` and
  `evaluation/test/judgements_T.csv`, and the test qrels have 7 more lines.

### Sensitivity to the radius

`evaluation/p3/sensitivity_1km.csv`. The 14 listings marked `NM` count as relevant, which scores the same runs as if
"near" were 1 km (the runs still filter at 500 m). Mean without L03:

| | v0 | vm | v1 | v2 |
|---|---|---|---|---|
| P@10, 500 m → 1 km | 0.43 → 0.65 | 0.50 → 0.73 | 0.90 → 0.90 | 0.78 → 0.78 |
| AP, 500 m → 1 km | 0.36 → 0.47 | 0.39 → 0.55 | 0.82 → 0.73 | 0.63 → 0.63 |

The advantage of the filter depends on the radius: with 1 km the systems without a distance filter gain a lot, and on
L05 the municipality alone (vm) is ahead of v1 in P@10 (0.9 against 0.8). The candidates grow from 715 to 1264 on L01,
571 to 1015 on L02 and 6516 to 8525 on L05.

## In the final system

P3 is part of the final system (`p3_location`, the variant v1). `scripts/p3/location.py` holds what is shared: the
plan of a query (the municipalities and the listings that satisfy the concepts), `final_ids` (the listings allowed:
the ones near every concept asked and in the municipality of the text, or the listings of the municipality if the
text asks for no concept, or no limit if it says nothing about the place) and `restricted` (the filter by id).

- **Runs.** `make runs` writes `runs/final_p3.run` (`runs/test/final_p3.run` with `SET=test`) next to `runs/final.run`,
  with `run_p3.py --final-run`: one run of the final system per query, with the filter by id on both searches and on the
  re-ranking. With `SET=in` the manual POI filters of IN1 and IN2 are dropped, because P3 takes their place. The file
  is identical to `p3_v1.run` of the same queries (checked on L01 to L05, IN1 to IN4 and T01 to T11). `make evaluate`
  scores it with the other systems, and `final_p3` is compared with `final` in `evaluation/m3_final/`.
- **Page.** In `app/server.py` the system `final` applies P3 and `final_no_p3` is the final system of M3, so both
  can be compared. The page says what P3 read in the text, for example "município Lisboa, alargado a Oeiras e Cascais
  porque Lisboa quase não tem praia por perto; só alojamentos com praia a menos de 500 m; 715 alojamentos possíveis".
  The top 20 of `final` is the same as in `p3_v1.run` for L01, L02, L04 and L05 (with the city filter of the query
  file), and that of `final_no_p3` is the same as in `p3_v0.run`. It needs `geo_features.csv`; without it `final` runs
  without P3.
- **Form filter.** The filter "Perto de" of the page is not dropped when P3 is on: they add up. On IN1 and IN2 the top 10
  is the same as without P3, and the top 20 shares 20 and 19 listings.

## Decision

The rule of the group is that a proposal enters the final system only if it raises the MAP by more than 0.01. P3 does
not meet it: on IN1 to IN4 the MAP of `p3_v1` is 0.015 lower than that of the final system, and on the test queries the
P@10 is the same. The group decided that P3 (`p3_location`, variant v1) enters the final system. That is a decision of
the group, not a result of the rule. What the evaluation shows is that the automatic condition replaces the manual
filters of IN1 and IN2 with the same top 10, and that on the five location queries, which have no manual filter, it
ranks far above the final system without it.

## Limits

- **One rater.** There is no agreement or kappa, and the 7 listings added to the test pool were judged by the same
  rater, while the rest of the test pool has the judgements of another one.
- **The measured part is the filter.** The part of the relevance criteria that is measured by distance and municipality
  is what `p3_v1` applies, so its gain is partly by construction. Only the aspect read from the text is independent of
  it, and L03 has none.
- **28 answers were corrected** after the first pass to follow the written criteria. The other answers, the ones on
  the aspect, were not changed.
- **Pool and AP.** The pool is the top 20 of the six runs, so AP is approximate and favours the systems that built it.
  The 1 km sensitivity uses only the 14 `NM` listings; 3 more at 500 m to 1 km were judged 0 without the note and are
  not counted, and a run filtered at 1 km was not made because nobody judged what it would bring.
- **Strict municipality.** On IN1 to IN4 and on the test queries the criteria are the metropolitan area, so the
  municipality filter is a mismatch that costs AP.
- **Parser.** A dictionary with a reach of 3 words. "close to the airport and the metro" loses the metro, "sea",
  "seafront" and "café" are not concepts, "Parque das Nações" counts as a park, and a POI named in the query ("near São
  Bento station", T09) is not found. Two examples were fixed while writing it ("5 minutes from the beach", "near the
  Porto metro station"), none of them one of the queries of the evaluation.
- **No LLM parser.** The proposal allows a dictionary or an LLM; only the dictionary was built, which makes the result
  reproducible and the parsing instant.

## Reproduce

```
python scripts/p3/geo_features.py                  # data/processed/geo_features.csv (about 20 s)
make p3-test                                       # unit tests, no Solr
make runs SET=p3 && make pool SET=p3               # the six runs and the pool of 223 listings
make judge SET=p3 RATER=<letter>                   # judge it
make qrels SET=p3 && make evaluate SET=p3          # P@10, P@20, AP per query and variant (evaluation/p3/)
python scripts/p3/run_p3.py --queries scripts/queries --qids IN1 IN2 IN3 IN4 --drop-poi-filters --out runs/p3_in
python scripts/p3/run_p3.py --queries scripts/queries/test --out runs/p3_test
make p3-analysis                                   # agreement with the manual filters and the 1 km sensitivity
make runs                                          # also writes runs/final_p3.run (the final system with P3)
```
