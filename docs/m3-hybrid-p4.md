# M3: dense, hybrid and P4 (aspect signals)

Method, the origin of every number, and the results of the three new systems of M3. The results are provisional:
the M3 pool (`evaluation/pool_m3.csv`, 182 listings) has the judgements of rater A only, so there is no agreement
for it yet, and the test queries are not judged.

| System | What it is | Core | Run |
|---|---|---|---|
| `dense` | kNN over the e5 vector of each listing | `airbnb_dense` | `runs/dense.run` |
| `hybrid` | RRF of setup 2 and dense | none (fusion of two runs) | `runs/hybrid.run` |
| `p4_aspects` | RRF of setup 2 with the aspect boost and dense | none | `runs/p4_aspects.run` |

Every other run (`runs/setup2_aspects.run`, `runs/m3/*.run`) is an ablation of one of these.

## 1. Dense

**Model.** `intfloat/multilingual-e5-small` (384 dimensions, cosine). Multilingual because the listings are in
Portuguese and English and the queries are in English. The queries get the prefix `query: ` and the listings
`passage: `, as the model was trained. Ablation: `all-MiniLM-L6-v2`, the English model of the tutorial
(`dense_minilm`).

**Text of a listing.** Name, amenities and description (`configs/dense.json`), without the reviews: one vector per
listing. The model reads 512 word pieces; 99 of the 30,590 listings are longer and are cut (`data/processed/embed.log`).

**Search.** `{!knn f=vector topK=1000 efSearchScaleFactor=4}` with the filters of the need. HNSW is approximate, so
`scripts/knn_recall.py` compares it with the exact cosine of every listing that passes the filters, on the three
development queries (`scripts/queries/dev/`, never the INs). The overlap of the two lists:

| efSearchScaleFactor | top 100 | top 1000 |
|---|---|---|
| 1 | 0.970–0.990 | 0.949–0.965 |
| 2 | 0.990–1.000 | 0.967–0.987 |
| 4 | 1.000 | 1.000 |

Factor 4 finds the exact list at the same latency (about 0.1 s), so it was kept. The value depends only on the
graph, not on relevance.

**How well the vectors separate relevant from non-relevant listings** (`scripts/embedding_quality.py`, M2 qrels,
`evaluation/embedding_quality.csv`). AUC is the probability that a relevant listing is closer to the query than a
non-relevant one. For e5 it is 0.48, 0.44, 0.48 and 0.70 for IN1 to IN4 (0.53 overall). The judged non-relevant
listings came from the lexical search, so they are hard cases that match the words of the query; in that
comparison the vectors barely tell them apart, except on IN4 (elevator).

## 2. Hybrid: Reciprocal Rank Fusion

`scripts/hybrid.py`. A listing gets the sum over the two runs of 1 / (k + rank).

- **k = 60:** the value of the paper that proposed RRF (Cormack, Clarke and Büttcher, SIGIR 2009). It was fixed
  before any evaluation. Ablation: 10 and 100.
- **Depth 100:** only the top 100 of each run is fused, so a fused run has at most 200 listings. This was also
  fixed before any evaluation. Ablation: depth 1000.
- **Ties** are broken by the best rank in either run, then by the docid.
- **Why RRF:** it uses only the ranks, so BM25 and cosine scores, which are on different scales, never need to be
  normalised. Ablation: min-max fusion, with each score normalised over its own top 100 and summed with weight 0.5
  (`setup2_minmax`, computed in one Solr query).
- **Why in Python and not in Solr:** Solr 10.1 has native RRF (`CombinedQuerySearchHandler`), but it needs its own
  handler in `solrconfig.xml`. The fusion takes under a millisecond. In Python the same function (`rrf()`) makes
  the runs and serves the interface (`app/server.py`), so both rank the same way.
- **Re-ranking** is the other way to combine the two models: the top 100 of setup 2 are reordered by the e5
  cosine (`setup2_rerank`, `{!rerank reRankDocs=100}`).

## 3. P4: aspect signals from the reviews

**Problem.** Some needs ask for a quality that only the guests can tell: quiet (IN1), good for families (IN2),
easy check-in (IN3). In setup 2, BM25 over the reviews counts the words. A listing with one review saying "not
quiet at all" matches "quiet" as well as one with fifty reviews praising the silence.

**Hypothesis.** The share of reviews that praise an aspect, minus the share that complain about it, says more than
the words. Used as a boost, it should raise the listings that guests describe well for that aspect.

**Signal** (`scripts/aspect_signals.py`, words in `configs/aspects.json`):

1. **Which reviews are read:** only those that setup 2 indexes, that is the English reviews and the translated
   ones.
2. **Praise and complaint:** for each aspect, a review counts as praise or as complaint when it matches the
   aspect's words. Each aspect has a list of expressions to ignore, such as negations ("not quiet"), "no noise"
   and "like family".
3. **Smoothing:** smoothed share = (count + m · mean) / (reviews + m).
   - `mean` is the mean share over the listings with at least 20 reviews (`prior_min_reviews`).
   - `m` comes from how much the shares of those listings vary beyond chance (beta-binomial prior, method of
     moments).
   - A listing with few reviews stays close to the mean. Neither `mean` nor `m` uses the judgements.
4. **Signal:** `aspect_<a>` = smoothed praise − smoothed complaint, from −1 to 1. A listing without reviews gets 0.

The values are in `evaluation/aspects_prior.csv`:

| Count | Share of reviews | m |
|---|---|---|
| quiet, praise | 0.132 | 20 |
| quiet, complaint | 0.065 | 14 |
| family, praise | 0.052 | 11 |
| check-in, praise | 0.035 | 141 |
| check-in, complaint | 0.003 | 174 |

**Query.** `scripts/query_aspects.py` finds the aspects that a query asks for, in English or Portuguese, and
ignores the ones it rejects ("no parking needed"). For the needs it finds:

| Need | Aspect |
|---|---|
| IN1 | quiet |
| IN2 | family |
| IN3 | checkin |
| IN4 | none |

A query without an aspect is ranked exactly as setup 2.

**Boost.** `q={!boost b=1+0.5*aspect_<a> v=<setup 2 query>}`, so each BM25 score is multiplied by a factor
between 0.5 and 1.5. With two aspects, the mean of their signals is used.
- The weight 0.5 (`boost_weight`) was fixed before any run, so that the signal can change a score by at most half.
- The weight was not varied.

**Systems.** `setup2_aspects` is setup 2 with the boost. `p4_aspects` is its RRF with dense, the same fusion as
`hybrid`. So `p4_aspects` against `hybrid` is the effect of P4 on the final system.

**Ablations of the signal:**

| Run | Change |
|---|---|
| `_praise` | praise only, without the complaints |
| `_raw` | without smoothing |
| `setup2_aspect_word` | the reviews searched for the aspect words only, without the signal |
| `setup2_rating` | the Airbnb rating of the aspect instead of the signal (only check-in has one among IN1 to IN3) |
| `setup2_reviews15` | weight 1.5 on the reviews instead of 0.5, without the signal |

## 4. Results (provisional)

These are measured with the current qrels: the M2, P2 and M3 pools, 415 relevant listings. With these qrels the
MAP of setup 2 is 0.356, against 0.428 on the M2 qrels (`evaluation/m3/qrels_change.csv`); the runs are the
same, and the new pools found 124 more relevant listings. Every number below uses the same qrels. Tables are in
`evaluation/m3*/metrics.csv`.

| Run | IN1 | IN2 | IN3 | IN4 | MAP | P@10 | nDCG@10 |
|---|---|---|---|---|---|---|---|
| setup1 | 0.394 | 0.053 | 0.295 | 0.405 | 0.287 | 0.475 | 0.449 |
| setup2 | 0.469 | 0.396 | 0.308 | 0.251 | 0.356 | 0.525 | 0.567 |
| dense | 0.284 | 0.405 | 0.273 | 0.242 | 0.301 | 0.750 | 0.769 |
| hybrid | 0.469 | 0.524 | 0.452 | 0.382 | 0.457 | 0.725 | 0.748 |
| p4_aspects | 0.499 | 0.555 | 0.452 | 0.382 | 0.472 | 0.725 | 0.759 |

### Hybrid

- **Overall:** +0.10 MAP over setup 2, with 3 wins and 1 tie per need.
- **Dense and setup 2 are complementary.** Dense has the best top (P@10 0.75) but the lowest MAP. RRF keeps most
  of the precision of dense at the top and adds the recall of setup 2.
- **IN4 (functioning elevator):** the need that setup 2 lost to setup 1 in M2. The hybrid brings it from 0.251
  to 0.382, close to setup 1 (0.405), with P@10 0.9.

### P4

- **Against hybrid:** +0.015 MAP (0.457 to 0.472), above the rule of +0.01.
- **Where the gain comes from:**
  - IN1 (+0.030) and IN2 (+0.031);
  - IN3 does not change: the check-in signal hardly varies (standard deviation 0.009, against 0.089 for quiet;
    only 3% of the listings are more than 0.05 from 0);
  - IN4 asks for no aspect.
- **P@10 does not change:** the boost reorders the listings below the top 10.
- **On setup 2 alone:** `setup2_aspects` against `setup2` gives +0.011.

**Ablations of P4** (MAP on setup 2):

| Run | MAP |
|---|---|
| setup2_aspects | 0.366 |
| `_praise` | 0.367 |
| `_raw` | 0.366 |
| `setup2_aspect_word` | 0.344 |
| `setup2_rating` | 0.358 |
| `setup2_reviews15` | 0.401 (only 91.5% of the top 50 judged) |

The form of the signal (praise only or smoothed) makes no difference. Searching only the aspect words is worse
than the signal. Weight 1.5 on the reviews is better than the signal, but mostly on IN3 (see the M2 weight
ablation), and its top 50 is not fully judged.

### Other ablations

| Run | MAP | P@10 | Reading |
|---|---|---|---|
| `dense_minilm` | 0.104 | 0.400 | The multilingual model is needed. MAP is a lower bound (41% of its top 50 judged); P@10 is fully judged. |
| `setup2_minmax` | 0.450 | 0.725 | As good as RRF (0.457): the fusion method matters little. |
| `setup2_rerank` | 0.363 | 0.775 | Best P@10, but only the top 100 change, so MAP stays at setup 2's. |
| `hybrid_k10`, `hybrid_k100` | 0.451, 0.456 | 0.65, 0.725 | k is robust from 60 to 100; 10 lowers P@10. |
| `hybrid_depth1000` | 0.497 | 0.70 | +0.04 MAP over depth 100. Depth 100 was fixed before the runs, and changing it after seeing the INs would be tuning on the evaluation, so it is to be confirmed on the test queries. |

### Latency

`scripts/latency.py`, `evaluation/latency_m3.csv`. Median seconds over 10 repetitions, after one warm-up round,
in shuffled order, on the CPU of a laptop. Every request asks for 1000 listings, more than Solr caches as a result
list (200), so a repeated query is computed again; the metrics of Solr confirm that the query result cache never
answered.

| System | IN1 | IN2 | IN3 | IN4 | Median (min–max) |
|---|---|---|---|---|---|
| setup1 | 0.028 | 0.025 | 0.028 | 0.032 | 0.028 (0.015–0.046) |
| setup2 | 0.066 | 0.049 | 0.049 | 0.060 | 0.053 (0.030–0.083) |
| dense (with encoding) | 0.058 | 0.057 | 0.062 | 0.063 | 0.059 (0.036–0.133) |
| setup2_aspects | 0.067 | 0.056 | 0.055 | 0.046 | 0.057 (0.033–0.089) |
| hybrid | 0.118 | 0.106 | 0.113 | 0.118 | 0.114 (0.079–0.213) |
| p4_aspects | 0.132 | 0.091 | 0.120 | 0.112 | 0.112 (0.071–0.206) |
| encoding of the query (e5) | 0.030 | 0.029 | 0.030 | 0.030 | 0.030 (0.022–0.054) |

- **Hybrid:** about the sum of its two parts, as the two requests run one after the other. Sending them in
  parallel would bring it near the slower one.
- **P4 boost:** costs about 4 ms over setup 2.
- **Encoding:** half of the time of dense.
- **One-off measurement** (`evaluation/latency.csv`, from `m3_runs.py`): it gave 0.9 s for the first query of
  setup 2. That is the cold cache, not the system.

## 5. Limitations and what the ablation does not cover

- **One rater.** The M3 pool has rater A only. IN2, where P4 gains, had the lowest agreement in M2
  (κ = 0.06).
- **The aspects were chosen after looking at the INs,** so the gain of P4 on IN1 and IN2 is optimistic. The
  credible result is on the 11 test queries (`docs/test-relevance-criteria.md`), which ask for other aspects
  (parking, view, terrace, spacious, clean).
- **Check-in signal.** Few reviews complain about the check-in (0.3%), and the prior gives the mean a weight of
  about 140 reviews. The signal stays near the mean for almost every listing, so it cannot separate them.
- **Precision of the aspect words.** `evaluation/aspects_sample.csv` has 100 random matches per list, with
  `correct` (1/0) and the `error` type. The labels were made by Claude, not by a group member; a sample
  should be checked by hand. Precision is 0.90–0.99 for praise (quiet 0.92, family 0.90, check-in 0.97,
  view 0.90, terrace 0.93, parking 0.95, spacious 0.98, clean 0.99) and 0.78–0.96 for complaints (quiet
  0.78, check-in 0.80, parking 0.78, spacious 0.86, clean 0.96). The main errors:
  - missed denials: "didn't notice any noise", "parking could not have been easier";
  - other senses: WiFi codes, restaurants or bathroom locks counted as check-in complaints;
  - praise that sits next to a complaint about the area: "a private garage, as parking in Porto is hard";
  - affectionate size words: "a lovely tiny studio";
  - the view pattern also matches "view" inside "reviews" (no leading word boundary);
  - the terrace list counts any mention of a terrace, not praise.
- **Untranslated reviews.** The 74,253 reviews that were not translated are not read by the signal, as they are
  not in setup 2.
- **Not varied:**
  - the boost weight (0.5);
  - the prior (`prior_min_reviews` = 20);
  - the text of a listing for the vector (name, amenities, description);
  - the RRF depth beyond 1000.
- **Gains are about +0.03 AP per need on 4 needs,** with no statistical test. They are differences, not shown to
  be significant.

## 6. Reproduce

```
make index        # setup 1, setup 2 (with the vector and the signals) and dense; computes the vectors and signals if missing
make runs         # every system and ablation (runs/, runs/m3/), the RRF runs and the latency of 10 repetitions
make pool         # top 50 of dense, hybrid, p4_aspects and top 10 of the ablations, not already judged
make judge RATER=A
make qrels && make evaluate
python scripts/knn_recall.py           # HNSW against the exact search (development queries)
python scripts/embedding_quality.py    # angles of the judged listings
```
