### P3: place attributes extracted from the query

**Motivation and method.** In M2 the POI filter of each information need was written by hand, and the one of IN2 (a
beach within 500 m) is also its relevance criterion. P3 works out the place from the text. A dictionary (English and
Portuguese) links the query to 8 kinds of POI and to a municipality; a kind of POI is a condition only after a cue such
as "near", and "near" means a POI at most 500 m away, written before any run. If fewer than 1% of the listings of the
municipality are near the POI, the search widens to the neighbouring municipalities that have it, so "beach in Lisbon"
also searches Oeiras and Cascais. We compare a hard filter by id, applied to each retrieval part before the fusion, with
a boost of 1/(1 + d/200), on setup 2, dense, hybrid and the final system.

**Evaluation.** Five new queries (L01 to L05) and their criteria were fixed before running any system. Each has a part
measured by distance and municipality and, except the control L03, an aspect read from the text (quiet, sea view,
spacious). The pool has 581 listings: the top 20 of six variants of the final system and the top 20 of 16 runs of the
four systems. Two raters judged the first 223 (kappa 0.69); the 31 disagreements were settled by the rater who owns the
proposal. 324 listings are relevant.

| MAP, mean of L01, L02, L04, L05 | no P3 | municipality only | filter | boost |
|---|---|---|---|---|
| setup 2 | 0.187 | 0.275 | **0.435** | 0.419 |
| dense | 0.172 | 0.190 | **0.433** | 0.324 |
| hybrid | 0.213 | 0.270 | **0.521** | 0.456 |
| final | 0.309 | 0.336 | **0.643** | 0.570 |

**Results.** The distance is what matters: the municipality alone helps little, and the filter has the best MAP on every
system. The boost has a higher P@10 on setup 2 and on hybrid (0.725 against 0.575 and 0.700), but after the fusion and
the cross-encoder, which do not see the distance, it falls behind the filter (final: P@10 0.850 against 0.900). The final
system with the filter has P@10 0.425 without P3 and 0.900 with it. Against the manual filters, the automatic condition
keeps the same 1396 listings on IN2 and all 9317 of IN1 plus 230 more.

**Decision.** P3 enters the final system as the filter, and restricts the municipality only together with a kind of POI
that must be near. We chose this rule after seeing that restricting the municipality alone lowered the MAP of the 11
test queries from 0.630 to 0.569, because their criteria take "in Lisbon" as the city area. With the rule, a query with
no such condition is unchanged, and only T08 changes (MAP 0.630 to 0.631). Against the final system with no POI filter, P3 raises the MAP by 0.296
on L01 to L05 and by 0.105 on IN1 to IN4 (0.451 to 0.556); against the hand-written filters it costs 0.016 on IN1 to IN4
(0.572). The gain of 0.01 required to enter the final system holds against the first and not against the second.

**Limits.** The criteria are partly the measured quantity that the filter applies, so its gain is partly by
construction; only the aspect read from the text is independent of it. The owner of the proposal settled the ties between raters. At 1 km the filter still leads (final: P@10 0.900, MAP 0.578 against 0.650 and 0.395 without
P3). The parser is a dictionary with a reach of 3 words and does not find a place named in the query ("near São Bento
station"); we built no LLM parser.
