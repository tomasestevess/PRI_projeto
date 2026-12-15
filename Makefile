# Recipes need a POSIX shell: on Windows use Git's bash (8.3 path, no spaces), not cmd.exe or the WSL stub
ifeq ($(OS),Windows_NT)
SHELL := $(firstword $(wildcard C:/PROGRA~1/Git/usr/bin/bash.exe C:/PROGRA~1/Git/bin/bash.exe) bash)
# Git's tools (mkdir, sed, curl...) are not on the PATH of a bash started by make
export PATH := C:/PROGRA~1/Git/usr/bin;$(PATH)
else
SHELL := bash
endif
.SHELLFLAGS := -eu -o pipefail -c
# A failed recipe deletes its target, so a half-written file is not taken as done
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

# `make clean all` for a fresh start
all: collect process analyze

clean:
	rm -rf data analysis/figures analysis/tables

.PHONY: all clean collect process translate analyze solr-up solr-down index runs pool judge qrels agreement evaluate app \
	translate-wikipedia index-p2 p2 pool-p2

# Downloads to data/raw/; existing files are skipped, so reruns resume
collect: $(FILES)

# .part until complete, so an interrupted download is not taken as done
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

process: data/processed/documents.jsonl

data/processed/documents.jsonl: data_processing.py $(FILES)
	$(PYTHON) data_processing.py --snapshot $(DATE)

# ~10 hours on a CPU, resumes when rerun. Not a file target: .DELETE_ON_ERROR would discard the progress
translate: data/processed/documents.jsonl
	$(PYTHON) -u scripts/translate_reviews.py

# Wikipedia articles in English for P2 (data/processed/wikipedia_en.jsonl, ~1 hour, resumes)
translate-wikipedia: data/processed/documents.jsonl
	$(PYTHON) -u scripts/translate_wikipedia.py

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

# e5 and MiniLM vectors of the listings (~1 hour, resumes); the e5 file stands for both
VECTORS := data/processed/listing_vectors_e5.npz
$(VECTORS): data/processed/documents.jsonl configs/dense.json
	$(PYTHON) -u scripts/get_embeddings.py --setup configs/dense.json

# Aspect signals of P4 (words in configs/aspects.json)
SIGNALS := data/processed/aspects.csv
$(SIGNALS): data/processed/reviews_clean.csv configs/aspects.json
	$(PYTHON) -u scripts/aspect_signals.py

# Computes the vectors and signals if missing. ARGS="--schema-only" or ARGS="--limit 500"
SETUPS := setup1 setup2 dense
index: solr-up data/processed/documents.jsonl $(VECTORS) $(SIGNALS)
	for s in $(SETUPS); do \
		$(PYTHON) -u scripts/solr_index.py --setup configs/$$s.json --reset $(ARGS) || exit 1; \
	done

# P2: setup 3 = setup 2 + English synonyms + Wikipedia in English (configs/setup3.json, core airbnb_s3). Not in
# make index, as it needs make translate-wikipedia
index-p2: solr-up data/processed/documents.jsonl
	$(PYTHON) -u scripts/solr_index.py --setup configs/setup3.json --reset $(ARGS)

# P2 ablation: synonyms on/off x wiki pt/en/both (evaluation/p2/ablation.csv, runs/p2/)
p2: solr-up
	$(PYTHON) scripts/check_queries.py
	$(PYTHON) scripts/synonyms_wiki_ablation.py $(ARGS)

# New top-50 listings of the P2 runs (evaluation/p2/pool.csv), judged with
# make judge RATER=A ARGS="--pool evaluation/p2/pool.csv --setup configs/setup3.json"
pool-p2:
	$(PYTHON) scripts/make_pool.py --setup configs/setup3.json --query-setup setup2 --runs runs/p2/*.run --tfidf-n 0 \
		--exclude evaluation/pool.csv --out evaluation/p2/pool.csv

# Evaluation: SET=in (IN1-IN4, default) or SET=test (test queries: own files, never used for tuning)
# make runs -> pool -> judge RATER=A -> qrels -> agreement -> evaluate
SET ?= in
ifeq ($(SET),test)
QUERIES  := scripts/queries/test
RUNS     := runs/test
EVAL     := evaluation/test
POOL     := $(EVAL)/pool.csv
CRITERIA := docs/test-relevance-criteria.md
else ifeq ($(SET),in)
QUERIES  := scripts/queries
RUNS     := runs
EVAL     := evaluation
# The M2 pool (evaluation/pool.csv) is closed; new listings go to the M3 pool
POOL     := $(EVAL)/pool_m3.csv
CRITERIA := docs/relevance-criteria.md
else
$(error SET must be in or test)
endif

define run_setups
	mkdir -p $(RUNS) $(EVAL)
	for s in $(1); do \
		rm -f $(RUNS)/$$s.run; \
		for f in $(2); do \
			$(PYTHON) scripts/solr_query.py $$f --setup configs/$$s.json --trec $(RUNS)/$$s.run > /dev/null || exit 1; \
		done; \
	done
endef

# Runs every system and ablation of the set (details in the README) and validates queries and runs
runs: solr-up
	$(PYTHON) scripts/check_queries.py
ifeq ($(SET),test)
	$(call run_setups,setup2 dense,$(QUERIES)/*.$$s.json)
	$(PYTHON) scripts/m3_runs.py --queries "$(QUERIES)/*.{setup}.json" --out $(RUNS) --latency $(EVAL)/latency.csv \
		--only setup2_aspects
	$(PYTHON) scripts/hybrid.py --runs $(RUNS)/setup2.run $(RUNS)/dense.run --out $(RUNS)/hybrid.run --name hybrid
	$(PYTHON) scripts/hybrid.py --runs $(RUNS)/setup2_aspects.run $(RUNS)/dense.run --out $(RUNS)/p4_aspects.run --name p4_aspects
	$(PYTHON) scripts/check_queries.py --runs $(RUNS)/setup2.run $(RUNS)/dense.run $(RUNS)/hybrid.run $(RUNS)/p4_aspects.run
else
	$(call run_setups,$(SETUPS),$(foreach n,$(QUERY_IDS),$(QUERIES)/in$(n).$$s.json))
	$(PYTHON) scripts/tie_ablation.py $(if $(wildcard evaluation/qrels.txt),--qrels evaluation/qrels.txt)
	$(PYTHON) scripts/m3_runs.py
	$(PYTHON) scripts/hybrid.py --runs runs/setup2.run runs/dense.run --out runs/hybrid.run --name hybrid
	$(PYTHON) scripts/hybrid.py --runs runs/setup2_aspects.run runs/dense.run --out runs/p4_aspects.run --name p4_aspects
	for k in 10 100; do \
		$(PYTHON) scripts/hybrid.py --runs runs/setup2.run runs/dense.run --k $$k --out runs/m3/hybrid_k$$k.run --name hybrid_k$$k || exit 1; \
	done
	$(PYTHON) scripts/hybrid.py --runs runs/setup2.run runs/dense.run --depth 1000 --out runs/m3/hybrid_depth1000.run \
		--name hybrid_depth1000
	$(PYTHON) scripts/check_queries.py --runs runs/setup1.run runs/setup2.run runs/dense.run runs/setup2_aspects.run \
		runs/hybrid.run runs/p4_aspects.run $$(ls runs/m3/*.run | grep -v _check)
	$(PYTHON) scripts/latency.py
endif

# SET=in: top 50 of the M3 systems and top 10 of the ablations, without the listings of the M2 and P2 pools
pool:
ifeq ($(SET),test)
	$(PYTHON) scripts/make_pool.py --setup configs/setup2.json --k 10 --tfidf-n 0 \
		--runs $(RUNS)/setup2.run $(RUNS)/dense.run $(RUNS)/hybrid.run $(RUNS)/p4_aspects.run \
		--topics docs/topics/test_topics.trec --queries $(QUERIES) --out $(POOL)
else
	$(PYTHON) scripts/make_pool.py --setup configs/setup2.json --tfidf-n 0 --out $(POOL) \
		--exclude evaluation/pool.csv evaluation/p2/pool.csv --runs runs/dense.run runs/hybrid.run runs/p4_aspects.run \
		--extra-k 10 --extra-runs runs/setup2_aspects.run $$(ls runs/m3/*.run | grep -v _check)
endif

# ARGS="--qids IN1" or ARGS="--recheck"
judge:
	$(PYTHON) scripts/judge.py --rater $(RATER) --pool $(POOL) --criteria $(CRITERIA) --queries $(QUERIES) \
		--out $(EVAL)/judgements_$(RATER).csv --independent $(ARGS)

# SET=in merges the M2, P2 and M3 pools into one qrels
qrels:
ifeq ($(SET),test)
	$(PYTHON) scripts/merge_judgements.py --pool $(POOL) --dir $(EVAL)
else
	$(PYTHON) scripts/merge_judgements.py --pool evaluation/pool.csv $(wildcard evaluation/p2/pool.csv $(POOL))
endif

# ARGS="--pool evaluation/pool.csv" for the M2 pool; ARGS="--pairs" adds each pair of raters
agreement:
	$(PYTHON) scripts/agreement.py --pool $(POOL) --dir $(EVAL) $(ARGS)

# SET=in: the M3 setups and each ablation against setup 2 (evaluation/m3*/), on the current qrels, and the change
# of the M2 setups from the M2 qrels to these (evaluation/m3/qrels_change.csv). The M2 metrics (evaluation/metrics.csv)
# are frozen with their qrels (evaluation/qrels_m2.txt): python scripts/evaluate.py --qrels evaluation/qrels_m2.txt
M3_SETUPS := runs/setup1.run runs/setup2.run runs/dense.run runs/hybrid.run runs/p4_aspects.run
evaluate:
ifeq ($(SET),test)
	$(PYTHON) scripts/evaluate.py --qrels $(EVAL)/qrels.txt --baseline setup2 --ks 10 --out $(EVAL) \
		--runs $(RUNS)/setup2.run $(RUNS)/dense.run $(RUNS)/hybrid.run $(RUNS)/p4_aspects.run
else
	$(PYTHON) scripts/evaluate.py --runs $(M3_SETUPS) --baseline setup2 --latex --out evaluation/m3
	$(PYTHON) scripts/qrels_change.py
	$(PYTHON) scripts/evaluate.py --runs $(M3_SETUPS) --baseline setup2 --cut 200 --out evaluation/m3_cut200
	$(PYTHON) scripts/evaluate.py --runs runs/setup2.run runs/setup2_aspects.run runs/m3/setup2_aspects_praise.run \
		runs/m3/setup2_aspects_raw.run runs/hybrid.run runs/p4_aspects.run --baseline setup2 --latex --out evaluation/m3_p4
	$(PYTHON) scripts/evaluate.py --runs runs/setup2.run runs/setup2_aspects.run runs/m3/setup2_aspect_word.run \
		runs/m3/setup2_rating.run runs/m3/setup2_reviews15.run --baseline setup2 --latex --out evaluation/m3_p4_alt
	$(PYTHON) scripts/evaluate.py --runs runs/setup2.run runs/dense.run runs/m3/dense_minilm.run runs/hybrid.run \
		runs/m3/setup2_rerank.run runs/m3/setup2_minmax.run --baseline setup2 --latex --out evaluation/m3_fusion
	$(PYTHON) scripts/evaluate.py --runs runs/hybrid.run runs/m3/hybrid_k10.run runs/m3/hybrid_k100.run \
		runs/m3/hybrid_depth1000.run --baseline hybrid --out evaluation/m3_rrf
endif

app: solr-up
	$(PYTHON) app/server.py $(ARGS)
