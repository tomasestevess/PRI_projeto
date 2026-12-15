# The recipes need a POSIX shell. On Windows make falls back to cmd.exe unless SHELL is the full path of one, and
# the bash found on the PATH may be the WSL stub, so use the one that comes with Git for Windows (8.3 name: no spaces).
# With this, `make` works the same from PowerShell, cmd and Git Bash.
ifeq ($(OS),Windows_NT)
SHELL := $(firstword $(wildcard C:/PROGRA~1/Git/usr/bin/bash.exe C:/PROGRA~1/Git/bin/bash.exe) bash)
# mkdir, rm, sed, grep, curl... live next to bash and are not on the PATH of a bash started by make
export PATH := C:/PROGRA~1/Git/usr/bin;$(PATH)
else
SHELL := bash
endif
.SHELLFLAGS := -eu -o pipefail -c
# A target whose recipe fails is deleted, so a half-written file is not taken as done
.DELETE_ON_ERROR:

RAW      := data/raw
UA       := FEUP-PRI-student-project/0.1
DATE     := 2026-06-23
PYTHON   := $(or $(wildcard .venv/bin/python .venv/Scripts/python.exe),$(shell python3 --version >/dev/null 2>&1 && echo python3 || echo python))
CITIES   := porto lisboa
AIRBNB_porto  := portugal/norte/porto
AIRBNB_lisboa := portugal/lisbon/lisbon
BBOX_porto    := 40.76,-8.79,41.46,-8.10
BBOX_lisboa   := 38.67,-9.5,39.31,-8.85
QUERY_IDS     := 1 2 3 4

AIRBNB := https://data.insideairbnb.com
FILES  := $(foreach c,$(CITIES),$(addprefix $(RAW)/airbnb_$(c)/,listings.csv.gz reviews.csv.gz neighbourhoods.geojson) $(RAW)/osm/pois_$(c).json) $(RAW)/wikipedia/articles.jsonl

# The all target helps automate the whole process: by running `make` from the command line, you can do everything in one go
# You can define further targets that only execute smaller subsets of your data pipeline according to your needs
# clean is left out so existing downloads are kept; run `make clean all` for a fresh start
all: collect process analyze

# Removes the downloads, the processed data and the generated figures and tables (the notebooks recreate the folders)
clean:
	rm -rf data analysis/figures analysis/tables

.PHONY: all clean collect process translate analyze solr-up solr-down schema index check-queries check-runs run-queries tie-ablation pool judge qrels agreement evaluate embed signals m3-runs hybrid pool-m3 evaluate-m3 test-runs pool-test qrels-test agreement-test evaluate-test app adhoc
# Downloads raw data to data/raw/. Files that already exist are skipped, so reruns resume.
collect: $(FILES)

# Downloads go to .part first so interrupted ones are not mistaken for complete files
$(RAW)/airbnb_%/listings.csv.gz:
	mkdir -p $(@D)
	curl -fL --retry 3 --retry-delay 10 -A "$(UA)" -o $@.part $(AIRBNB)/$(AIRBNB_$*)/$(DATE)/data/$(@F)
	mv $@.part $@

$(RAW)/airbnb_%/reviews.csv.gz:
	mkdir -p $(@D)
	curl -fL --retry 3 --retry-delay 10 -A "$(UA)" -o $@.part $(AIRBNB)/$(AIRBNB_$*)/$(DATE)/data/$(@F)
	mv $@.part $@

$(RAW)/airbnb_%/neighbourhoods.geojson:
	mkdir -p $(@D)
	curl -fL --retry 3 --retry-delay 10 -A "$(UA)" -o $@.part $(AIRBNB)/$(AIRBNB_$*)/$(DATE)/visualisations/$(@F)
	mv $@.part $@

# Overpass is rate limited: run without -j
$(RAW)/osm/pois_%.json: scripts/osm_query.overpass.in
	mkdir -p $(@D)
	sed 's/@BBOX@/$(BBOX_$*)/' $< | curl -sSf -m 600 --retry 5 --retry-delay 30 -A "$(UA)" --data-urlencode data@- \
		https://overpass-api.de/api/interpreter -o $@.part
	grep -q '"elements"' $@.part && ! grep -q 'runtime error' $@.part \
		|| { rm -f $@.part; echo "Overpass returned no data; retry later" >&2; exit 1; }
	mv $@.part $@
	sleep 5

# ~15 minutes; needs the OSM POIs
$(RAW)/wikipedia/articles.jsonl: $(foreach c,$(CITIES),$(RAW)/osm/pois_$(c).json)
	$(PYTHON) -u scripts/fetch_wikipedia.py --raw $(RAW)

# Cleans the raw data and builds data/processed/documents.jsonl (listings with nested reviews and POIs)
process: data/processed/documents.jsonl

data/processed/documents.jsonl: data_processing.py $(FILES)
	$(PYTHON) data_processing.py --snapshot $(DATE)

# Translates the reviews to English (data/processed/reviews_en.jsonl). Takes about 10 hours on a CPU and resumes when rerun.
# Not a file target: .DELETE_ON_ERROR would discard what was translated if it were interrupted.
translate: data/processed/documents.jsonl
	$(PYTHON) -u scripts/translate_reviews.py

# 01 characterizes the raw data, 02 the processed collection; together they produce every statistic in the report
analyze: data/processed/documents.jsonl
	rm -rf analysis/figures
	for nb in 01_eda 02_processed_eda; do \
		SNAPSHOT_DATE=$(DATE) $(PYTHON) -m jupyter nbconvert --to notebook --execute --inplace analysis/notebooks/$$nb.ipynb \
			--ExecutePreprocessor.timeout=1800 || exit 1; \
	done

solr-up:
	docker compose up -d --wait

solr-down:
	docker compose down

# Defines the schema of every setup in Solr and writes it to configs/schema_<setup>.json,
# without indexing. Only needed after changing a setup without reindexing (e.g. query-side analysis)
schema: solr-up
	$(PYTHON) -u scripts/solr_index.py --setup configs/setup1.json --schema-only
	$(PYTHON) -u scripts/solr_index.py --setup configs/setup2.json --schema-only
	$(PYTHON) -u scripts/solr_index.py --setup configs/dense.json --schema-only

# Vectors of the listings (scripts/get_embeddings.py): multilingual e5 for dense and the hybrids (also indexed in
# setup 2), and all-MiniLM-L6-v2 (tutorial 7) for the ablation of the model. About an hour on the CPU
# (both files in one run; the e5 one stands for the two)
VECTORS := data/processed/listing_vectors_e5.npz
embed: $(VECTORS)

$(VECTORS): data/processed/documents.jsonl configs/dense.json
	$(PYTHON) -u scripts/get_embeddings.py --setup configs/dense.json

# Aspect signals of P4 from the reviews (scripts/aspect_signals.py, words in configs/aspects.json), indexed in setup 2
signals: data/processed/aspects.csv

data/processed/aspects.csv: data/processed/reviews_clean.csv configs/aspects.json
	$(PYTHON) -u scripts/aspect_signals.py

# Defines the schema of every setup (configs/, also written to configs/schema_<setup>.json) and reindexes everything in each one
index: solr-up data/processed/documents.jsonl $(VECTORS) data/processed/aspects.csv
	$(PYTHON) -u scripts/solr_index.py --setup configs/setup1.json --reset $(ARGS)
	$(PYTHON) -u scripts/solr_index.py --setup configs/setup2.json --reset $(ARGS)
	$(PYTHON) -u scripts/solr_index.py --setup configs/dense.json --reset $(ARGS)

# Validates the topics and the query files
check-queries:
	$(PYTHON) scripts/check_queries.py

# Validates the TREC run files written by run-queries
check-runs:
	$(PYTHON) scripts/check_queries.py --runs runs/setup1.run runs/setup2.run runs/dense.run

# Runs the in-scope topics on every setup and writes TREC run files in runs/.
run-queries: check-queries solr-up
	mkdir -p runs
	for s in setup1 setup2 dense; do \
		rm -f runs/$$s.run; \
		for n in $(QUERY_IDS); do \
			$(PYTHON) scripts/solr_query.py scripts/queries/in$$n.$$s.json --setup configs/$$s.json --trec runs/$$s.run || exit 1; \
		done; \
	done

# Ablation study of the eDisMax tie: both setups, all needs, tie 0 to 1 (runs/tie/ and evaluation/tie_ablation.csv).
# With judgements, add ARGS="--qrels evaluation/qrels.txt" for P@10, P@50 and MAP per tie value
tie-ablation: check-queries solr-up
	$(PYTHON) scripts/tie_ablation.py $(ARGS)

# Evaluation pool: top 50 of the runs and of the tie variants, plus 10 listings per need chosen by tf-idf among
# the results ranked 51-200 (evaluation/pool.csv, to judge, and evaluation/pool_sources.csv)
pool: run-queries tie-ablation
	$(PYTHON) scripts/make_pool.py --extra-runs "runs/tie/*.run"

# Incremental pool for M3: the top 50 of every new system and variant (make m3-runs, make hybrid) that is not in
# evaluation/pool.csv yet (judge it with make judge RATER=<letter> ARGS="--pool evaluation/pool_m3.csv --independent")
pool-m3: hybrid
	$(PYTHON) scripts/make_pool.py --setup configs/setup2.json \
		--runs runs/dense.run runs/setup2_aspects.run runs/hybrid.run runs/p4_aspects.run $$(ls runs/m3/*.run | grep -v _check) \
		--tfidf-n 0 --exclude evaluation/pool.csv --out evaluation/pool_m3.csv

# Interactive judgement of the pool: make judge RATER=A [ARGS="--qids IN1"]. One decision per listing, any rater can
# judge any need; listings already judged by others are skipped. Answers go to evaluation/judgements_<RATER>.csv
# With ARGS="--independent" every rater judges every listing (needed to measure agreement), ignoring the others' files.
judge:
	$(PYTHON) scripts/judge.py --rater $(RATER) $(ARGS)

# Merges the judgements of every rater into evaluation/qrels.txt (one decision per listing; conflicts, if any, in
# evaluation/conflicts.csv)
qrels:
	$(PYTHON) scripts/merge_judgements.py --pool evaluation/pool.csv $(wildcard evaluation/pool_m3.csv)

# Agreement among all the raters per need and overall: share of listings with every rater in agreement and Fleiss' kappa
# (evaluation/agreement.csv); ARGS="--pairs" adds each pair of raters. Needs the judgements of at least two raters made
# with make judge ARGS="--independent"
agreement:
	$(PYTHON) scripts/agreement.py $(ARGS)

# P@50, AP, MAP, 11-point precision-recall curves and AUC of both setups (evaluation/metrics.csv, evaluation/figures/)
evaluate:
	$(PYTHON) scripts/evaluate.py

# Runs of the M3 variants computed in Solr (scripts/m3_runs.py): setup 2 + aspect signals (lexical part of P4) and
# its ablations, dense with MiniLM, re-ranking of the setup 2 top 100 by cosine and min-max score fusion; also
# confirms that setup 2 is unchanged after the reindex and writes evaluation/latency.csv
m3-runs: solr-up
	$(PYTHON) scripts/m3_runs.py

# Hybrid runs by RRF (k = 60, depth 100) of the runs of make run-queries and make m3-runs: hybrid = setup 2 +
# dense, and p4_aspects = setup 2 with the aspect signals + dense; plus the ablation of k and of the depth (runs/m3/)
hybrid: m3-runs
	$(PYTHON) scripts/hybrid.py --runs runs/setup2.run runs/dense.run --out runs/hybrid.run --name hybrid
	$(PYTHON) scripts/hybrid.py --runs runs/setup2_aspects.run runs/dense.run --out runs/p4_aspects.run --name p4_aspects
	for k in 10 100; do \
		$(PYTHON) scripts/hybrid.py --runs runs/setup2.run runs/dense.run --k $$k --out runs/m3/hybrid_k$$k.run --name hybrid_k$$k || exit 1; \
	done
	$(PYTHON) scripts/hybrid.py --runs runs/setup2.run runs/dense.run --depth 1000 --out runs/m3/hybrid_depth1000.run --name hybrid_depth1000

# Metrics of M3 on IN1-IN4 (after make qrels with the M3 pool judged), everything against setup 2 (a difference of
# at most 0.01 in AP is a tie):
#   evaluation/m3/          the setups of the report: setup1, setup2, dense, hybrid and p4_aspects
#   evaluation/m3_cut200/   the same on the first 200 listings of each run (the RRF runs have at most 200), to check
#                           that the comparison does not depend on the length of the runs
#   evaluation/m3_p4/       ablation of P4: its lexical part (setup2_aspects) and the variants of the signal
#   evaluation/m3_p4_alt/   P4 against simpler alternatives: the aspect words alone in the reviews, the Airbnb rating
#                           of the aspect instead of the signal, and weight 1.5 on the reviews
#   evaluation/m3_fusion/   ablation of the semantic part: MiniLM, re-ranking and min-max fusion instead of RRF
#   evaluation/m3_rrf/      ablation of the RRF k and depth (k = 60 and depth 100 were fixed before any run)
M3_SETUPS := runs/setup1.run runs/setup2.run runs/dense.run runs/hybrid.run runs/p4_aspects.run
evaluate-m3:
	$(PYTHON) scripts/evaluate.py --runs $(M3_SETUPS) --baseline setup2 --latex --out evaluation/m3
	$(PYTHON) scripts/evaluate.py --runs $(M3_SETUPS) --baseline setup2 --cut 200 --out evaluation/m3_cut200
	$(PYTHON) scripts/evaluate.py --runs runs/setup2.run runs/setup2_aspects.run runs/m3/setup2_aspects_praise.run \
		runs/m3/setup2_aspects_raw.run runs/hybrid.run runs/p4_aspects.run --baseline setup2 --latex --out evaluation/m3_p4
	$(PYTHON) scripts/evaluate.py --runs runs/setup2.run runs/setup2_aspects.run runs/m3/setup2_aspect_word.run \
		runs/m3/setup2_rating.run runs/m3/setup2_reviews15.run --baseline setup2 --latex --out evaluation/m3_p4_alt
	$(PYTHON) scripts/evaluate.py --runs runs/setup2.run runs/dense.run runs/m3/dense_minilm.run runs/hybrid.run \
		runs/m3/setup2_rerank.run runs/m3/setup2_minmax.run --baseline setup2 --latex --out evaluation/m3_fusion
	$(PYTHON) scripts/evaluate.py --runs runs/hybrid.run runs/m3/hybrid_k10.run runs/m3/hybrid_k100.run \
		runs/m3/hybrid_depth1000.run --baseline hybrid --out evaluation/m3_rrf

# Test queries (scripts/queries/test/, docs/topics/test_topics.trec, docs/test-relevance-criteria.md): only to see
# whether the gains on IN1-IN4 generalise. Their own runs (runs/test/), pool, judgements, qrels and metrics
# (evaluation/test/); never in the MAP of the INs and never used to choose a setting. Judged on the top 10 (P@10).
TEST_RUNS := runs/test/setup2.run runs/test/dense.run runs/test/hybrid.run runs/test/p4_aspects.run
test-runs: check-queries solr-up
	mkdir -p runs/test evaluation/test
	for s in setup2 dense; do \
		rm -f runs/test/$$s.run; \
		for f in scripts/queries/test/*.$$s.json; do \
			$(PYTHON) scripts/solr_query.py $$f --setup configs/$$s.json --trec runs/test/$$s.run > /dev/null || exit 1; \
		done; \
	done
	$(PYTHON) scripts/m3_runs.py --queries "scripts/queries/test/*.{setup}.json" --out runs/test \
		--latency evaluation/test/latency.csv --only setup2_aspects
	$(PYTHON) scripts/hybrid.py --runs runs/test/setup2.run runs/test/dense.run --out runs/test/hybrid.run --name hybrid
	$(PYTHON) scripts/hybrid.py --runs runs/test/setup2_aspects.run runs/test/dense.run --out runs/test/p4_aspects.run --name p4_aspects
	$(PYTHON) scripts/check_queries.py --runs $(TEST_RUNS)

# Pool of the test queries: the top 10 of each system (judge it with make judge RATER=<letter> ARGS="--pool
# evaluation/test/pool.csv --criteria docs/test-relevance-criteria.md --queries scripts/queries/test
# --out evaluation/test/judgements_<letter>.csv --independent")
pool-test: test-runs
	$(PYTHON) scripts/make_pool.py --setup configs/setup2.json --runs $(TEST_RUNS) --k 10 --tfidf-n 0 \
		--topics docs/topics/test_topics.trec --queries scripts/queries/test --out evaluation/test/pool.csv

qrels-test:
	$(PYTHON) scripts/merge_judgements.py --pool evaluation/test/pool.csv --dir evaluation/test

agreement-test:
	$(PYTHON) scripts/agreement.py --pool evaluation/test/pool.csv --dir evaluation/test $(ARGS)

# P@10 and the wins, ties and losses per query of every system against setup 2, on the test queries
evaluate-test:
	$(PYTHON) scripts/evaluate.py --qrels evaluation/test/qrels.txt --runs $(TEST_RUNS) --baseline setup2 --ks 10 \
		--out evaluation/test

# Search interface at http://127.0.0.1:5000 (Ctrl+C stops it, Solr keeps running). Needs make index and data/processed/
app: solr-up
	$(PYTHON) app/server.py $(ARGS)

adhoc:
	# This target is not part of the overall automation, but it can be useful to have something similar
	# to automate some less frequent operation that you might want to run only when strictly necessary
	# (e.g., organize all produced data/analysis and run a notebook for an easier visual verification of obtained results)
	# Rscript scripts/some_adhoc_script.R