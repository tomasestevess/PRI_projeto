# PRI - Project

Search system for short-term rentals (Airbnb) in Porto and Lisbon.
It combines the Inside Airbnb listings and reviews with OpenStreetMap points of interest and Wikipedia articles about those places.

## Group

| Name           | Number | Email |
|----------------|--------|-------|
| Gonçalo Ferros | 202207592 | up202207592@up.pt |
| Inês Oliveira | 202305418 | up202305418@up.pt |
| Joana Carvalhal | 202306568 | up202306568@up.pt |
| Tomás Esteves | 202205045 | up202205045@up.pt |

## Setup
Requires make, bash, curl, Docker and python 3.12+. On Windows, install make with `winget install ezwinports.make` and run it from Git Bash.

```
python -m venv .venv
.venv/bin/python -m pip install -r scripts/requirements.txt   # Windows: .venv/Scripts/python
make            # collect, process and analyze
```

**make collect**: downloads the raw data into data/raw/. It takes about 20 minutes, almost all of it fetching Wikipedia. If it is interrupted, run it again and it resumes.

**make process**: cleans the raw data and builds the document collection in data/processed/ (see [Processed data](#processed-data)).

**make translate**: translates the reviews in French, Spanish, Portuguese, German, Italian and Dutch to English, locally on the CPU. It takes about 10 hours. If it is interrupted, run it again and it resumes. The Solr indexing skips reviews that have no translation yet.

**make solr-up**: starts Solr in Docker and waits until the `airbnb` core answers. The admin interface is at http://localhost:8983. **make solr-down** stops it and keeps the index.

**make index**: starts Solr if needed, defines the schema of every setup (see [Solr setups](#solr-setups)) and reindexes everything in each. Setups 2 and dense need the listing vectors and setup 2 the aspect signals; both are computed first if they are missing:

- the vectors (`scripts/get_embeddings.py`) of each listing from its name, amenities and description: `intfloat/multilingual-e5-small` (multilingual, 512 word pieces, with the `query: `/`passage: ` prefixes) for dense and the hybrids, in `data/processed/listing_vectors_e5.npz`, and `all-MiniLM-L6-v2` (tutorial 7) for the ablation of the model, in `data/processed/listing_vectors_minilm.npz`. It takes about an hour on the CPU; if it is interrupted, run it again and it resumes.
- the aspect signals of P4 (`scripts/aspect_signals.py`, `data/processed/aspects.csv`): in the reviews that setup 2 indexes, the smoothed share of those that praise each aspect of `configs/aspects.json` minus the share of those that complain about it, from -1 to 1, 0 without reviews.

For a quick test: `make index ARGS="--limit 500"`. `make index ARGS="--schema-only"` only defines the schemas, without reindexing. The schema applied is also written to `configs/schema_<setup>.json`, in the Solr Schema API format (`add-field-type`, `add-field`), so it can be applied by hand: `curl -X POST -H 'Content-type:application/json' --data-binary @configs/schema_setup2.json http://localhost:8983/solr/<core>/schema`.

**make app**: starts Solr if needed and the search interface at http://127.0.0.1:5000 (see [Search interface](#search-interface)). Run `make index` first; another port: `make app ARGS="--port 5001"`.

**P1 negation experiment**: setup 2 indexes elevator amenity and polarity signals (with newest-review precedence), and `scripts/p1/p1_experiment.py` writes baseline, amenity, rules, and optional cross-encoder TREC runs. Reindex setup 2 after changing the scoring or schema. The commands (`make p1-test`, `make p1`, `make p1-xenc`, `make p1-evaluate`), optional model dependency, independent top-50 audit and evaluation steps are in [docs/p1-negation.md](docs/p1-negation.md); the evaluation methodology and results are in [docs/p1-evaluation.md](docs/p1-evaluation.md).

### P2: synonyms and Wikipedia in English

`p2_synonyms` (`configs/p2_synonyms.json`, core `airbnb_p2`) is setup 2 plus English synonyms applied to the query ("lift" also finds "elevator") and the Wikipedia articles translated from Portuguese to English, indexed in `wikipedia_text_en` next to the Portuguese `wikipedia_text`. Method and results: [docs/p2-synonyms-wiki.md](docs/p2-synonyms-wiki.md).

```
make translate-wikipedia   # data/processed/wikipedia_en.jsonl, same models as the reviews (~15 min, resumes)
make index-p2              # reindexes only airbnb_p2 (needs reviews_en.jsonl, like setup 2)
make p2                    # MAP and P@50 per need: synonyms on/off x wiki pt/en/both (evaluation/p2/ablation.csv)
make pool                  # the new top-50 listings not judged yet go to the M3 pool (evaluation/pool_m3.csv)
make judge RATER=A         # each rater with their own letter
make qrels && make p2      # evaluate again on the merged qrels
```

To run the complete exploratory analysis and regenerate the CSV tables and PDF figures:

```
make analyze
```

The two analysis notebooks are executed with `jupyter nbconvert`; the `Makefile` uses
the `.venv` Python automatically when that environment exists.

### Evaluation

The evaluation targets work on one query set, chosen with `SET`: `SET=in` (the default) for the in-scope needs IN1–IN4, `SET=test` for the test queries of M3, `SET=p3` for the location queries of P3 (below). The test queries (11 queries that are not INs: `scripts/queries/test/`, `docs/topics/test_topics.trec`, criteria in `docs/test-relevance-criteria.md`) are only used to see whether the M3 gains generalise. They have their own runs (`runs/test/`), pool, judgements, qrels and metrics (`evaluation/test/`), are judged on the top 10 (P@10) and are never used to choose a setting. The order is the same for both:

```
make runs                 # or: make runs SET=test
make pool
make judge RATER=A
make qrels
make agreement
make evaluate
```

**make runs**: starts Solr if needed, validates the topics and query files, runs every query and validates the run files. The run files are in TREC format, one line per result (`qid Q0 docid rank score runid`), with up to 1000 results per query. Run `make index` first. The generated files in `runs/` are local outputs and are ignored by Git. With `SET=in` it writes:

- `runs/setup1.run`, `runs/setup2.run` and `runs/dense.run`, from the queries `scripts/queries/inN.<setup>.json`;
- the ablation of the eDisMax `tie` from 0 to 1 on setups 1 and 2, with rankings and latency (`runs/tie/`, `evaluation/tie_ablation.csv`; with P@10, P@50 and MAP once `evaluation/qrels.txt` exists). Results and the choice of `tie` are in [docs/tie-ablation.md](docs/tie-ablation.md);
- the M3 variants computed in Solr (`scripts/m3_runs.py`): setup 2 with the aspect signals (`runs/setup2_aspects.run`, the lexical part of P4) and, in `runs/m3/`, its ablations (other forms of the signal, the aspect words alone, the Airbnb rating, weight 1.5 on the reviews), dense with MiniLM, re-ranking of the setup 2 top 100 by cosine and min-max fusion. It also checks that setup 2 and dense give the same results after the reindex and writes the latency of every variant to `evaluation/latency.csv`;
- the hybrids by RRF (`scripts/hybrid.py`, k = 60, depth 100): `runs/hybrid.run` (setup 2 + dense) and `runs/p4_aspects.run` (setup 2 with the aspect signals + dense), and the ablation of k and of the depth in `runs/m3/`;
- the final system, `runs/final.run`: setup 2 with the aspect signals and dense fused by RRF with depth 1000 (`runs/m3/p4_aspects_depth1000.run`), then re-ranked by `scripts/final_system.py`: the cross-encoder `cross-encoder/ms-marco-TinyBERT-L2-v2` (`XENC` in the `Makefile`) reorders the top 100 and, on a query that asks for an elevator, the P1 rules re-rank the whole list. Its ablations are in `runs/m3/` (`final_no_xenc`, `final_depth100`) and `runs/final_maxp.run` (one cross-encoder score per review, the best one kept). The cross-encoder needs `pip install -r scripts/requirements-p1.txt`;
- the final system with P3 (`runs/final_p3.run`, `scripts/p3/run_p3.py --final-run`): the same system, with both searches and the re-ranking limited to the listings that the text of the query allows (the municipality it names, widened to the neighbours that have the place, and the places it asks for within 500 m). With `SET=in` P3 takes the place of the manual POI filters of IN1 and IN2. It needs `python scripts/p3/geo_features.py` first. The decision and the results are in [docs/p3-location.md](docs/p3-location.md);
- the median latency of every system over 10 repetitions (`scripts/latency.py`, `evaluation/latency_m3.csv`).

With `SET=test` it writes only the systems compared on the test queries: setup 2, dense, hybrid, p4_aspects, final and final_p3 (`runs/test/`).

**make pool**: builds the pool to judge from the runs of `make runs` (`scripts/evaluation/make_pool.py`). With `SET=in`, `evaluation/pool_m3.csv`: the top 50 of every M3 system and variant that is not in the M2 pool yet. With `SET=test`, `evaluation/test/pool.csv`: the top 10 of each system. Each row shows the evidence a rater needs: the sentences of the description and the amenities with words of the query; the listing's number of reviews and its 3 reviews and 3 POIs with words of the query, best match first (Solr `[subquery]` on setup 2, with stop words and words such as "apartment" removed, any word enough, and only reviews that really contain one, so the evidence is not hidden by the setup's stricter minimum match); and, for IN1 and IN2, the POIs that meet the need's POI condition of the setup 2 query, nearest first; one relevance column per rater, `final` and `notes`. Which run added each listing is only in `<pool>_sources.csv`, so the raters stay blind.

The M2 pool, `evaluation/pool.csv`, is judged and closed, and `make pool` never writes it. It was built from the top 50 of setups 1 and 2 and of each tie variant, plus 10 listings per need chosen by tf-idf (topic against name and description) among the results ranked 51 to 200: `python scripts/evaluation/make_pool.py --extra-runs "runs/tie/*.run"`.

**make judge RATER=A**: judges the pool of the set in the terminal, one listing at a time, in a random order fixed per rater. It shows the criteria of the need and the evidence of the listing, never the setup or rank; `r`, `m` and `f <words>` fetch more reviews from Solr, `o` opens the listing page. Answers (1, 0, or ? saved as 0 with a note) go to `evaluation/judgements_<rater>.csv` (`evaluation/test/` with `SET=test`) after each one, so it can be stopped and resumed. The words of the query are highlighted in the reviews and POIs shown. `ARGS="--qids IN1"` limits it to some needs and `ARGS="--recheck"` goes again through the rater's own 0 answers. Every rater judges every listing and the script does not read the other raters' files (`--independent`), so the judgements are independent and the agreement can be measured. Do not open the other judgement files before you finish, and do not talk to the other raters about the listings (see [docs/relevance-criteria.md](docs/relevance-criteria.md)). To split the work instead, with one decision per listing, run `scripts/evaluation/judge.py` without `--independent`: listings already judged by another rater are skipped.

**make qrels** merges every rater's file into `evaluation/qrels.txt` (`evaluation/test/qrels.txt` with `SET=test`; TREC format, `qid 0 docid rel`) and says how many listings are still to judge per need. With `SET=in` it merges the M2, P2 and M3 pools, so every run is evaluated with the same qrels. A listing judged by one rater gets that rater's decision. A listing judged by several raters gets the majority decision. Every listing on which the raters did not all agree is listed in `conflicts.csv` (the answer of each rater, the decision kept and how it was reached). A tie (for example 2 against 2) is kept as 0, like a "?", until the raters agree on it and write the decision in `resolutions.csv` (columns `qid,docid,final,note`); a decision in that file overrules the majority. Run `make qrels` again after editing `resolutions.csv`.

**make agreement**: the agreement among all the raters per need and overall (`scripts/evaluation/agreement.py`, `agreement.csv`), on the pool of the set (`ARGS="--pool evaluation/pool.csv"` for the M2 pool). As every rater judges every listing, it is measured among all of them at once with Fleiss' kappa, which corrects the observed agreement for the agreement expected by chance. For each need, and for all the needs together (`ALL`), it gives the number of listings judged by every rater, the share of them on which every rater gave the same answer (`all_agree`), the mean share of pairs of raters that agree (`observed_agreement`) and Fleiss' kappa. It needs the judgements of at least two raters; a listing that any rater has not judged yet is left out. Kappa is `nan` when all the answers of a need are the same. `ARGS="--pairs"` also writes the percent agreement and Cohen's kappa of every pair of raters (`agreement_pairs.csv`), to see if one rater is far from the others.

**make evaluate**: evaluates the runs against the qrels with trec_eval, through pytrec_eval (`pip install pytrec_eval-terrier`; listings not in the qrels count as not relevant). The AUC is computed by the script, and every value is checked against an independent implementation. With `SET=in`:

- `evaluation/metrics.csv` and `evaluation/figures/` are the metrics of M2 (setups 1 and 2: P@50, AP, MAP, the 11-point interpolated precision-recall curve and its area, AUC). They are frozen with their qrels, `evaluation/qrels_m2.txt` (the M2 pool only), and are not rewritten: `python scripts/evaluation/evaluate.py --qrels evaluation/qrels_m2.txt` gives them again. `evaluation/m3/qrels_change.csv` has setups 1 and 2 on both qrels: with the P2 and M3 pools there are 483 relevant listings instead of 291, so the MAP of the same runs goes down (setup 2: 0.428 to 0.412, setup 1: 0.352 to 0.296) while P@k barely moves;
- the same metrics for M3, every run against setup 2 with wins, ties (|ΔAP| ≤ 0.01) and losses per need: the setups of the report (setup 1, setup 2, dense, hybrid, p4_aspects, final) in `evaluation/m3/`, the same cut to the first 200 listings of each run in `evaluation/m3_cut200/` (the RRF runs with depth 100 have at most 200), and the ablation runs in `evaluation/m3_p4/` (the aspect signal), `evaluation/m3_p4_alt/` (the aspect words, the rating, weight 1.5 on the reviews), `evaluation/m3_fusion/` (MiniLM, re-ranking, min-max) and `evaluation/m3_rrf/` (k and depth, against hybrid) and `evaluation/m3_final/` (the final system without the cross-encoder, with depth 100 and with one score per review, against final). The P1 variants are evaluated by `make p1-evaluate` (`evaluation/p1/`, `evaluation/m3_p1/`), and the P2 variants by `make p2` (`evaluation/p2/ablation.csv`) and against setup 2 and hybrid in `evaluation/m3_p2/` and `evaluation/m3_p2_hybrid/` (see [docs/p2-synonyms-wiki.md](docs/p2-synonyms-wiki.md)).

With `SET=test`: P@10 of every system and its wins, ties and losses per query against setup 2 (`evaluation/test/`). `scripts/evaluation/evaluate.py` takes any runs (`--runs`, `--baseline`, `--cut`, `--ks`, `--out`) and ranks each one by its rank column.

With `SET=p3` the five location queries of P3 (L01 to L05: `scripts/queries/p3/`, `docs/topics/p3_topics.trec`, criteria and parameters in [docs/p3-relevance-criteria.md](docs/p3-relevance-criteria.md)) are fixed before any run. P3 reads the POI type and the municipality out of the text of each query (`scripts/p3/query_parser.py`) and compares six systems built on the final system: `p3_v0` (no P3), `p3_vm` (only the municipality, widened to the neighbours that have what is asked), `p3_v1` (vm and a hard filter: a POI of the type within 500 m), `p3_v1_nofallback` (v1 without the widening), `p3_v2` (vm and a boost `1/(1+d/200)` by the distance) and `p3_v3` (as v2 with the distance to the zone, a DBSCAN cluster, for the historic POIs). Build the table of distances first, once: `python scripts/p3/geo_features.py` (`data/processed/geo_features.csv`, about 20 s). `make runs SET=p3` writes the runs and `conditions.json` (what P3 extracted from each query) in `runs/p3/`; `make pool SET=p3` builds `evaluation/p3/pool.csv` with the top 20 of the six runs and, for each listing, the municipality and the distance to the nearest POI of each type asked (`place_evidence`, the distance the criteria use); `evaluation/p3/pool_sources.csv` says which system brought each listing and must not be opened before judging; `make judge SET=p3 RATER=<letter>` and `make qrels SET=p3` as above; `make evaluate SET=p3` gives P@10, P@20 and AP of the six systems per query, against `p3_v0`. The pool of P3 is judged by raters A and B (B, the owner of the proposal); where they disagree, the decision of B is written in `evaluation/p3/resolutions.csv`. `make qrels SET=p3` also merges the listings that only the runs of `make p3-systems` bring (`evaluation/p3/pool_systems.csv`, judged by A). Its unit tests run without Solr: `make p3-test`.

## Search interface
A page with the results as cards and on a map (`app/static/`, plain HTML and JavaScript with Leaflet, no build step), served by a small Flask server (`app/server.py`) that queries Solr through `run()` of `scripts/solr/solr_query.py`. The page offers the setups of the report: setup 1 and setup 2 (M2), dense, hybrid, P4 aspetos (`p4_aspects`) the final system without P3 (`final_no_p3`, the same re-ranking as `runs/final.run`, through `rerank()` of `scripts/final_system.py`) and the final system (`final`), which is that one with P3: if the text of the query names a municipality or asks for something near a kind of place, both searches are limited to the listings that the text allows, as `runs/final_p3.run`, and the page says what it found in the text. P3 needs `python scripts/p3/geo_features.py` once; without it `final` runs without P3. The page shows the same systems as the evaluation: the buttons IN1 to IN4 fill the form with each information need and give the same rankings as the run of each system in `runs/` (on `final` the filter “Perto de” of IN1 and IN2 adds up to P3, so the top 10 is the same as in `runs/final_p3.run`, where P3 replaces the manual filter, and the rest can differ). When the query asks for an aspect, the page names it and shows the aspect signal of each listing; an open listing also lists its most similar listings by the dense vector. The map tiles and the listing photos need an internet connection.

- The final system loads the cross-encoder when the server starts, and is left out of the page if `sentence-transformers` is not installed. A new search with it takes 2 to 6 s, most of it reading the 1000 fused listings and the reviews of the first 100 from Solr; its ranking is kept, so the map and an open listing of the same search do not run the cross-encoder again.
- The final system also reads the location from the query text (P3): when the query asks for a POI near the listing ("near the beach") and the "near" filter is empty, only the listings of the municipality (and of its neighbours, if it has few near the POI) within 500 m of every POI type asked are kept, as `runs/p3_systems/*/final_filter.run`. The page says what was read and each card shows the nearest POI of each type and its distance. The "near" filter, when chosen, takes its place, and the setup 2 it is compared with does not use it.
- The first 20 results have a card and a pin with the price; the others, up to 1000, are small dots on the map. The server sends them in a second request, as they take longer.
- Each card shows the review and the POI that best match the query, through the same child queries that count for the score. Setup 1 has neither, so it shows the description.
- An open card lists the other reviews that match the query, best first, 20 more at a time with "Mostrar mais". Each review shows its score in the review query of the system (Inside Airbnb has no rating per review, only per listing).
- With a system other than setup 2, each card says how many places the listing moved in relation to setup 2, for the same query and filters. Setup 1 has no POIs and ignores the "near" filter, as in the evaluation.
- The "near" filter only offers POI types for which the index is reliable. It keeps the 5 nearest POIs of each category, which hides others: 97% or more of the listings with a POI of the types offered within 500 m are found, but only 58% for viewpoints or 81% for supermarkets.
- The names of the review authors are not shown, and the host's name is replaced by `[host]` in the texts. Names of other people that a review mentions, and names in the listing titles, are not detected.

## Structure
```
Makefile                        data pipeline and evaluation targets
docker-compose.yml              Solr container (make solr-up, make solr-down)
data_processing.py              cleans the raw data and builds the documents (make process)
scripts/
  data/                         data collection and translation
    osm_query.overpass.in       Overpass query, @BBOX@ is replaced by each city's bounding box
    fetch_wikipedia.py          fetches Wikipedia articles
    translate_reviews.py        translates the reviews to English (make translate)
  solr/                         Solr schema, indexing, querying and validation
    solr_analysis.py            Solr text analysis and synonyms
    solr_index.py               defines the Solr schema and indexes the documents (make index)
    solr_query.py               runs a query file on one or more setups
    check_queries.py            validates topics, query files and run files (make runs)
  evaluation/                   pooling, judging and evaluation
    make_pool.py                builds the evaluation pools (make pool)
    judge.py                    interactive relevance judgement of the pool (make judge)
    merge_judgements.py         merges the raters' judgements into the qrels (make qrels)
    agreement.py                agreement among the raters (make agreement)
    evaluate.py                 P@50, AP, MAP, nDCG and precision-recall curves (make evaluate)
    tie_ablation.py             ablation of the eDisMax tie (make runs)
    weight_ablation.py          ablation of the reviews/POIs query weights
  p1/                           P1 elevator negation experiment
    elevator_scoring.py         rule-based negation/resolution scores (recency-aware reviews)
    negation_audit.py           independent surface audit of negated mentions at top 50
    p1_experiment.py            amenity, rules and cross-encoder reranking variants
    p1_report.py                P1 ablation summary (IN4 AP, MAP, audit counts, latency)
    test_p1.py                  P1 unit tests (make p1-test)
  p3/                           P3 attributes extracted from the query: POI type and municipality
    geo_features.py             distance of each listing to each type of POI, POI zones (DBSCAN) and the fallback by municipality
    query_parser.py             dictionary parser (English and Portuguese) of the POI type and the municipality of a query
    location.py                 P3 plan of a query (municipalities, listings allowed) shared by run_p3.py and the page (app/server.py)
    run_p3.py                   final system with the P3 variants v0, vm, v1, v1_nofallback, v2 and v3 (make runs SET=p3), and final_p3 (make runs)
    make_pool_p3.py             P3 pool, with the municipality and the distance shown to the rater (make pool SET=p3)
    analysis.py                 P3 agreement with the manual filters (IN1, IN2) and the 1 km sensitivity (make p3-analysis)
    test_p3.py                  P3 unit tests (make p3-test)
  queries/                      query JSON files and reusable templates (INs, test and dev queries)
  aspect_signals.py             aspect signals of P4 from the reviews (make index)
  embedding_quality.py          angle between the query and the relevant and non-relevant listings
  get_embeddings.py             vectors of the listings, e5 and MiniLM (make index)
  hybrid.py                     hybrid runs by RRF: hybrid, p4_aspects and the ablation of k (make runs)
  final_system.py               re-ranking of the final system: cross-encoder and P1 rules (make runs)
  knn_recall.py                 HNSW search against the exact one, on the development queries
  latency.py                    median latency of the systems over 10 repetitions (make runs)
  m3_runs.py                    runs of the M3 variants computed in Solr and their latency (make runs)
  qrels_change.py               M2 setups on the M2 qrels and on the current ones (make evaluate)
  query_aspects.py              aspects that a query asks for (P4)
  synonyms_wiki_ablation.py     P2: synonyms and Wikipedia pt/en on p2_synonyms (make p2)
  translate_wikipedia.py        translates the Wikipedia articles to English (make translate-wikipedia)
  requirements.txt              Python dependencies for the main pipeline
  requirements-p1.txt           optional sentence-transformers dependency for cross-encoder variants
app/                            search interface: Flask server and static page (make app)
configs/                        one file per Solr setup (schema, analyzers, qf/pf) and the generated
                                Solr schema of each (schema_<setup>.json)
docs/query-format.md            query JSON format, common filters and block-join templates
docs/p1-negation.md             P1 indexing, reranking and evaluation workflow
docs/p1-evaluation.md           P1 evaluation methodology and results
docs/p2-synonyms-wiki.md        P2 (p2_synonyms) synonyms and English Wikipedia: method and results
docs/schema.md                  Solr schema and indexing decisions
docs/relevance-criteria.md      relevance criteria of each information need
docs/test-relevance-criteria.md relevance criteria of the test queries of M3
docs/p3-location.md             P3 (p3_location) place attributes extracted from the query: method, results and limits
docs/p3-relevance-criteria.md   relevance criteria and fixed parameters of the P3 location queries
docs/tie-ablation.md            ablation of the eDisMax tie
docs/m3-hybrid-p4.md            M3: dense, hybrid and P4, the origin of each number and the results
docs/report_solr_schema.md      report section: document model, schema, language analysis, setups
evaluation/                     pool, judgements of each rater, qrels, conflicts, agreement and metrics
data/raw/                       raw data
data/processed/                 processed data
```

## Data
The raw data is not tracked by git.

### Sources

- data/raw/airbnb_porto and airbnb_lisboa: Inside Airbnb (https://insideairbnb.com/get-the-data/)
- data/raw/osm: OpenStreetMap via the Overpass API
- data/raw/wikipedia: Wikipedia

### Files

**Inside Airbnb**
- listings.csv.gz: listings, 90 columns (description, neighbourhood, coordinates, price...). Porto ~15k, Lisbon ~25k.
- reviews.csv.gz: listing_id, id, date, reviewer_id, reviewer_name, comments. Porto ~1,1M, Lisbon ~1,9M
- neighbourhoods.geojson: neighbourhood boundaries (coordinates).

**OpenStreetMap**
- pois_porto.json and pois_lisboa.json: Overpass response.
Categories:
  - food and drink
  - tourism and heritage
  - transport (stations, metro, bus stops)
  - shops (supermarkets, bakeries, convenience)
  - leisure (parks, beaches)
  - public parking

**Wikipedia**
- articles.jsonl: one article per line with qid, lang, title, text (usually the article body), url,
  revid and pois.
- Fetched with the Wikidata API and the Wikipedia TextExtracts
  API.

### Processed data

Generated by `make process` in data/processed/:

- listings_clean.csv: active listings (at least one review in the 3 years before the snapshot `DATE`), HTML removed from the text, price as a number and amenities as a JSON list.
- reviews_clean.csv: reviews of those listings with at least 50 characters after removing HTML, with their language in `lang`.
- pois_clean.csv: named OSM POIs with category, type and the linked Wikipedia article.
- wikipedia_clean.jsonl: Wikipedia articles without the final sections (References, External links, See also, Bibliography).
- proximity.csv: listing_id, osm_id and distance_m for the POIs within 500 m of each listing (the 5 nearest per category, plus every POI with a Wikipedia article).
- documents.jsonl: one document per listing, with `reviews` and `pois` as nested (child) documents, in the Solr JSON format.
- reviews_en.jsonl: English translation of the non-English reviews, one `id` and `text` per review (generated by `make translate`).

## Solr setups

The documents are indexed in three comparable setups, each defined by one versioned file (schema, analyzers, `qf`/`pf`). `docker-compose.yml` creates one core for each, and one for `p2_synonyms` (`configs/p2_synonyms.json`, core `airbnb_p2`: setup 2 with the synonyms and the English Wikipedia of P2, indexed apart by `make index-p2`). The other systems of M3 have no core of their own: `hybrid` fuses the runs of setup 2 and dense by RRF, and the proposals are built on them (`p4_aspects`: the hybrid with the aspect signals of setup 2; `final`: `p4_aspects` with depth 1000, re-ranked by the cross-encoder and the P1 rules). Their variants for the ablation study are runs (`scripts/m3_runs.py`, `runs/m3/`), not setups.

| | `configs/setup1.json` | `configs/setup2.json` | `configs/dense.json` |
|---|---|---|---|
| Core | `airbnb_s1` | `airbnb_s2` | `airbnb_dense` |
| Documents | listings only | listings with nested reviews and POIs (block join); also the e5 vector and the aspect signals of each listing, used only by the M3 variants | listings with two dense vectors and nested POIs (for the filters) |
| Analysis | one simple analyzer | English for the description and the (translated) reviews, Portuguese for Wikipedia (no synonyms: left for M3) | `intfloat/multilingual-e5-small` (384 dimensions) on name, amenities and description (512 word pieces); `all-MiniLM-L6-v2` in `vector_minilm` for the ablation |
| Ranking | edismax on name, description, host_about | the same, plus review and POI evidence | `{!knn f=vector topK=1000}` by cosine (HNSW), filters applied before the search; `efSearchScaleFactor=4` gives the same top 1000 as an exact search on the development queries (`scripts/knn_recall.py`; the default misses up to 5%), in the same time |

```
make index                                       # every setup; ARGS="--limit N" for a sample
python scripts/solr/solr_index.py --setup configs/setup2.json --reset     # one setup
python scripts/solr/solr_query.py <query.json> --setup configs/setup1.json configs/setup2.json
python scripts/solr/solr_query.py <query.json> --setup configs/setup2.json --children 3   # also the 3 best matching reviews and POIs of each listing ([subquery])
```

The TREC topic and relevance formats are documented in [docs/topics/topics.trec](docs/topics/topics.trec) and [docs/relevance-criteria.md](docs/relevance-criteria.md). Query files in `scripts/queries/` use one JSON per topic and setup (`inN.setupM.json`); paired files share the same query text and result fields, while filters can differ because setup 1 has no nested reviews or POIs. The JSON format, common filters and reusable block-join templates are in [docs/query-format.md](docs/query-format.md).
The classification of the fields (searchable, filterable, display only), the language analysis justified with the EDA and a worked example are in [docs/report_solr_schema.md](docs/report_solr_schema.md); the field list of setup 2 is in [docs/schema.md](docs/schema.md).