### P3: place attributes extracted from the query

**Motivation and method.** In M2 the POI filter of each information need was written by hand, and the one of IN2 (a
beach within 500 m) is also its relevance criterion. P3 works out the place from the text. A dictionary (English and
Portuguese) links the query to 8 kinds of POI and to a municipality; a kind of POI is a condition only after a cue such
as "near", and "near" means a POI at most 500 m away, written before any run. If fewer than 1% of the listings of the
municipality are near the POI, the search widens to the neighbouring municipalities that have it, so "beach in Lisbon"
also searches Oeiras and Cascais. We compare a hard filter by id, applied to both searches and to the re-ranking of the
final system, with a boost of 1/(1 + d/200), and a boost by the distance to a DBSCAN zone of POIs.

**Evaluation.** Five new queries (L01 to L05) and their criteria were fixed before running the system. Each has a part
measured by distance and municipality and, except the control L03, an aspect read from the text (quiet, sea view,
spacious). The pool is the top 20 of six variants (223 listings), judged by **one rater**, the author of the proposal,
so there is no agreement to report; it favours the variants that built it, so P@10 is complete and AP approximate.

| | no P3 | municipality only | filter | filter, no fallback | boost | boost and zones |
|---|---|---|---|---|---|---|
| P@10, mean of L01, L02, L04, L05 | 0.43 | 0.50 | **0.90** | 0.73 | 0.78 | 0.78 |
| AP, same queries | 0.36 | 0.39 | **0.82** | 0.64 | 0.63 | 0.60 |
| MAP, IN1 to IN4 | **0.571** | 0.452 | 0.556 | 0.406 | 0.513 | 0.492 |

**Results.** The filter ranks above the boost, and the fallback is what makes L01 work (AP 0.81, against 0.08 without
it). Zones only change L04 and worsen it. The gain is partly by construction, because the filter applies the measured
part of the criterion; only the aspect read from the text is independent of it. Against the manual filters, the
automatic condition keeps the same 1396 listings on IN2 and all 9317 of IN1 plus 230 more, with the same top 10.

**Decision.** On the 4 INs and 11 test queries the filter has the same P@10 as the final system without P3 on all 15
queries, but the MAP of IN1 to IN4 is 0.015 lower, so P3 does not meet the rule of a gain above 0.01. It is in the
final system by decision of the group, as an exception: it replaces the hand-written filters without changing the top
10, and it answers location queries that have no manual filter.

**Limits.** One rater. The municipality is strict, while the criteria of the INs and test queries are the metropolitan
area, which costs AP. With "near" at 1 km the systems without a distance filter gain much more (mean P@10 0.43 to 0.65)
than the filter. The parser has a reach of 3 words and does not find a place named in the query; we built no LLM parser.
