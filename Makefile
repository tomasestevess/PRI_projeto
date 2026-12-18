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
XENC     := cross-encoder/ms-marco-TinyBERT-L2-v2
CITIES   := porto lisboa
AIRBNB_porto  := portugal/norte/porto
AIRBNB_lisboa := portugal/lisbon/lisbon
BBOX_porto    := 40.76,-8.79,41.46,-8.10
BBOX_lisboa   := 38.67,-9.5,39.31,-8.85
QUERY_IDS     := 1 2 3 4
P1_RUNS       ?= runs/p1-baseline.run runs/p1-amenity.run runs/p1-rules-desc.run runs/p1-rules.run runs/p1-xenc.run runs/p1-all.run

AIRBNB := https://data.insideairbnb.com
FILES  := $(foreach c,$(CITIES),$(addprefix $(RAW)/airbnb_$(c)/,listings.csv.gz reviews.csv.gz neighbourhoods.geojson) $(RAW)/osm/pois_$(c).json) $(RAW)/wikipedia/articles.jsonl

# `make clean all` for a fresh start
all: collect process analyze

clean:
	rm -rf data analysis/figures analysis/tables

.PHONY: all clean collect process translate analyze solr-up solr-down schema index check-queries check-runs run-queries tie-ablation runs pool judge qrels agreement evaluate app \
	translate-wikipedia index-p2 p2 p1-test p1 p1-xenc p1-evaluate p3-test p3-analysis p3-systems p3-systems-evaluate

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
$(RAW)/osm/pois_%.json: scripts/data/osm_query.overpass.in
	mkdir -p $(@D)
	sed 's/@BBOX@/$(BBOX_$*)/' $< | curl -sSf -m 600 --retry 5 --retry-delay 30 -A "$(UA)" --data-urlencode data@- \
		https://overpass-api.de/api/interpreter -o $@.part
	grep -q '"elements"' $@.part && ! grep -q 'runtime error' $@.part \
		|| { rm -f $@.part; echo "Overpass returned no data; retry later" >&2; exit 1; }
	mv $@.part $@
	sleep 5

# ~15 minutes; needs the OSM POIs
$(RAW)/wikipedia/articles.jsonl: $(foreach c,$(CITIES),$(RAW)/osm/pois_$(c).json)
	$(PYTHON) -u scripts/data/fetch_wikipedia.py --raw $(RAW)

process: data/processed/documents.jsonl

data/processed/documents.jsonl: data_processing.py $(FILES)
	$(PYTHON) data_processing.py --snapshot $(DATE)

# ~10 hours on a CPU, resumes when rerun. Not a file target: .DELETE_ON_ERROR would discard the progress
translate: data/processed/documents.jsonl
	$(PYTHON) -u scripts/data/translate_reviews.py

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
		$(PYTHON) -u scripts/solr/solr_index.py --setup configs/$$s.json --reset $(ARGS) || exit 1; \
	done

# P2: p2_synonyms = setup 2 + English synonyms + Wikipedia in English (configs/p2_synonyms.json, core airbnb_p2). Not in
# make index, as it needs make translate-wikipedia
index-p2: solr-up data/processed/documents.jsonl
	$(PYTHON) -u scripts/solr/solr_index.py --setup configs/p2_synonyms.json --reset $(ARGS)

# P2 ablation: synonyms on/off x wiki pt/en/both (evaluation/p2/ablation.csv, runs/p2/)
p2: solr-up
	$(PYTHON) scripts/solr/check_queries.py
	$(PYTHON) scripts/synonyms_wiki_ablation.py $(ARGS)

# Evaluation: SET=in (IN1-IN4, default), SET=test (test queries: own files, never used for tuning) or SET=p3
# (the location queries of P3: make runs SET=p3 -> make pool SET=p3 -> make judge SET=p3 RATER=A -> make qrels SET=p3)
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
else ifeq ($(SET),p3)
# P3: the five location queries (L01-L05), judged on their own, never used for tuning
QUERIES  := scripts/queries/p3
RUNS     := runs/p3
EVAL     := evaluation/p3
POOL     := $(EVAL)/pool.csv
CRITERIA := docs/p3-relevance-criteria.md
else
$(error SET must be in, test or p3)
endif

define run_setups
	mkdir -p $(RUNS) $(EVAL)
	for s in $(1); do \
		rm -f $(RUNS)/$$s.run; \
		for f in $(2); do \
			$(PYTHON) scripts/solr/solr_query.py $$f --setup configs/$$s.json --trec $(RUNS)/$$s.run > /dev/null || exit 1; \
		done; \
	done
endef

# Runs every system and ablation of the set (details in the README) and validates queries and runs
runs: solr-up
	$(PYTHON) scripts/solr/check_queries.py
ifeq ($(SET),p3)
	$(PYTHON) scripts/p3/run_p3.py --queries $(QUERIES) --out $(RUNS)
	$(PYTHON) scripts/solr/check_queries.py --runs $(RUNS)/p3_*.run
else ifeq ($(SET),test)
	$(call run_setups,setup2 dense,$(QUERIES)/*.$$s.json)
	$(PYTHON) scripts/m3_runs.py --queries "$(QUERIES)/*.{setup}.json" --out $(RUNS) --latency $(EVAL)/latency.csv \
		--only setup2_aspects
	$(PYTHON) scripts/hybrid.py --runs $(RUNS)/setup2.run $(RUNS)/dense.run --out $(RUNS)/hybrid.run --name hybrid
	$(PYTHON) scripts/hybrid.py --runs $(RUNS)/setup2_aspects.run $(RUNS)/dense.run --out $(RUNS)/p4_aspects.run --name p4_aspects
	mkdir -p $(RUNS)/m3
	$(PYTHON) scripts/hybrid.py --runs $(RUNS)/setup2_aspects.run $(RUNS)/dense.run --depth 1000 \
		--out $(RUNS)/m3/p4_aspects_depth1000.run --name p4_aspects_depth1000
	$(PYTHON) scripts/final_system.py --base $(RUNS)/m3/p4_aspects_depth1000.run --queries $(QUERIES) --xenc-model $(XENC) \
		--out $(RUNS)/final.run
	# the final system with P3 (p3_location): the same system, limited to the places that the text of the query names
	$(PYTHON) scripts/p3/run_p3.py --queries $(QUERIES) --xenc-model $(XENC) --final-run $(RUNS)/final_p3.run
	$(PYTHON) scripts/solr/check_queries.py --runs $(RUNS)/setup2.run $(RUNS)/dense.run $(RUNS)/hybrid.run $(RUNS)/p4_aspects.run \
		$(RUNS)/final_p3.run
else
	$(call run_setups,$(SETUPS),$(foreach n,$(QUERY_IDS),$(QUERIES)/in$(n).$$s.json))
	$(PYTHON) scripts/evaluation/tie_ablation.py $(if $(wildcard evaluation/qrels.txt),--qrels evaluation/qrels.txt)
	$(PYTHON) scripts/m3_runs.py
	$(PYTHON) scripts/hybrid.py --runs runs/setup2.run runs/dense.run --out runs/hybrid.run --name hybrid
	$(PYTHON) scripts/hybrid.py --runs runs/setup2_aspects.run runs/dense.run --out runs/p4_aspects.run --name p4_aspects
	$(PYTHON) scripts/hybrid.py --runs runs/setup2_aspects.run runs/dense.run --depth 1000 \
		--out runs/m3/p4_aspects_depth1000.run --name p4_aspects_depth1000
	$(PYTHON) scripts/final_system.py --base runs/m3/p4_aspects_depth1000.run --queries $(QUERIES) --xenc-model $(XENC) \
		--out runs/final.run
	# the final system with P3 (p3_location): P3 takes the place of the manual POI filters of IN1 and IN2
	$(PYTHON) scripts/p3/run_p3.py --queries $(QUERIES) --qids $(foreach n,$(QUERY_IDS),IN$(n)) --drop-poi-filters \
		--xenc-model $(XENC) --final-run runs/final_p3.run
	# ablation of the final system: without the cross-encoder, and with RRF depth 100
	$(PYTHON) scripts/final_system.py --base runs/m3/p4_aspects_depth1000.run --queries $(QUERIES) \
		--out runs/m3/final_no_xenc.run --name final_no_xenc
	$(PYTHON) scripts/final_system.py --base runs/p4_aspects.run --queries $(QUERIES) --xenc-model $(XENC) \
		--out runs/m3/final_depth100.run --name final_depth100
	for k in 10 100; do \
		$(PYTHON) scripts/hybrid.py --runs runs/setup2.run runs/dense.run --k $$k --out runs/m3/hybrid_k$$k.run --name hybrid_k$$k || exit 1; \
	done
	$(PYTHON) scripts/hybrid.py --runs runs/setup2.run runs/dense.run --depth 1000 --out runs/m3/hybrid_depth1000.run \
		--name hybrid_depth1000
	$(PYTHON) scripts/solr/check_queries.py --runs runs/setup1.run runs/setup2.run runs/dense.run runs/setup2_aspects.run \
		runs/hybrid.run runs/p4_aspects.run runs/final_p3.run $$(ls runs/m3/*.run | grep -v _check)
	$(PYTHON) scripts/latency.py
endif

# P1 unit tests (no Solr needed): elevator rules, recency, audit, fusion and ranking.
p1-test:
	$(PYTHON) scripts/p1/test_p1.py

# P3 unit tests (no Solr and no geo_features.csv needed): query parser, fallback by municipality, filters, boost.
p3-test:
	$(PYTHON) scripts/p3/test_p3.py

# P3 analyses for the report (evaluation/p3/): agreement with the manual filters of IN1 and IN2 (needs runs/p3_in, made by
# run_p3.py --queries scripts/queries --qids IN1 IN2 IN3 IN4 --drop-poi-filters --out runs/p3_in) and the 1 km sensitivity.
p3-analysis:
	$(PYTHON) scripts/p3/analysis.py

# P1 variants that do not need sentence-transformers. Reindex setup 2 first after a scoring or schema change
# (`python scripts/solr/solr_index.py --setup configs/setup2.json --reset`).
p1: p1-test solr-up
	for v in baseline amenity rules-desc rules; do \
		$(PYTHON) scripts/p1/p1_experiment.py --variant $$v || exit 1; \
	done

# Optional cross-encoder variants (install `scripts/requirements-p1.txt` first).
p1-xenc: solr-up
	for v in xenc all; do \
		$(PYTHON) scripts/p1/p1_experiment.py --variant $$v || exit 1; \
	done

# Evaluates setup 2 and all P1 runs on the same qrels, then builds evaluation/p1_summary.{csv,md}; then each P1 run
# in place of setup 2 in the hybrid system (RRF with the dense run), against the hybrid system (evaluation/m3_p1).
p1-evaluate:
	$(PYTHON) scripts/evaluation/evaluate.py --qrels evaluation/qrels.txt \
		--runs $(P1_RUNS) runs/setup2.run --out evaluation/p1
	$(PYTHON) scripts/p1/p1_report.py
	for v in amenity rules-desc rules xenc all; do \
		$(PYTHON) scripts/hybrid.py --runs runs/p1-$$v.run runs/dense.run --out runs/m3_p1/hybrid_p1-$$v.run \
			--name hybrid_p1-$$v || exit 1; \
	done
	$(PYTHON) scripts/evaluation/evaluate.py --runs runs/hybrid.run \
		$(foreach v,amenity rules-desc rules xenc all,runs/m3_p1/hybrid_p1-$(v).run) \
		runs/p4_aspects.run runs/final.run --baseline hybrid --latex --out evaluation/m3_p1

# P3 in every system (scripts/p3/run_p3_systems.py): the variants none, manual, muni, filter and boost on setup 2,
# dense, hybrid and the final system, for the P3 queries, the INs and the test queries (runs/p3_systems/). The runs of
# the final system with the variants v0-v3 are make runs SET=p3 (scripts/p3/run_p3.py).
p3-systems: solr-up
	$(PYTHON) scripts/p3/geo_features.py
	$(PYTHON) scripts/p3/query_parser.py --check
	$(PYTHON) scripts/p3/run_p3_systems.py --variants none muni filter boost
	$(PYTHON) scripts/p3/run_p3_systems.py --queries scripts/queries --qids IN1 IN2 IN3 IN4 --out runs/p3_systems/in
	$(PYTHON) scripts/p3/run_p3_systems.py --queries scripts/queries/test --out runs/p3_systems/test \
		--variants none muni filter boost

# Metrics of p3-systems (evaluation/p3_systems/): the P3 queries on the P3 qrels (make qrels SET=p3, which also
# merges evaluation/p3/pool_systems.csv, the listings of these runs that the P3 pool does not have) with 500 m and 1 km
# (near misses relevant), the INs on evaluation/qrels.txt and the test queries on evaluation/test/qrels.txt
P3S := runs/p3_systems
p3-systems-evaluate:
	$(PYTHON) scripts/evaluation/merge_judgements.py --pool evaluation/p3/pool.csv evaluation/p3/pool_systems.csv --dir evaluation/p3
	$(PYTHON) scripts/p3/qrels_1km.py
	for s in setup2 dense hybrid final; do \
		$(PYTHON) scripts/evaluation/evaluate.py --qrels evaluation/p3/qrels.txt --ks 10 20 --baseline $${s}_none \
			--runs $(P3S)/p3/$${s}_none.run $(P3S)/p3/$${s}_muni.run $(P3S)/p3/$${s}_filter.run $(P3S)/p3/$${s}_boost.run \
			--out evaluation/p3_systems/p3/$$s || exit 1; \
		$(PYTHON) scripts/evaluation/evaluate.py --qrels evaluation/p3/qrels_1km.txt --ks 10 20 --baseline $${s}_none \
			--runs $(P3S)/p3/$${s}_none.run $(P3S)/p3/$${s}_muni.run $(P3S)/p3/$${s}_filter.run $(P3S)/p3/$${s}_boost.run \
			--out evaluation/p3_systems/p3_1km/$$s || exit 1; \
		$(PYTHON) scripts/evaluation/evaluate.py --qrels evaluation/qrels.txt --baseline $${s}_manual \
			--runs $(P3S)/in/$${s}_manual.run $(P3S)/in/$${s}_none.run $(P3S)/in/$${s}_muni.run \
			$(P3S)/in/$${s}_filter.run $(P3S)/in/$${s}_boost.run --out evaluation/p3_systems/in/$$s || exit 1; \
		$(PYTHON) scripts/evaluation/evaluate.py --qrels evaluation/test/qrels.txt --ks 10 --baseline $${s}_none \
			--runs $(P3S)/test/$${s}_none.run $(P3S)/test/$${s}_muni.run $(P3S)/test/$${s}_filter.run \
			$(P3S)/test/$${s}_boost.run --out evaluation/p3_systems/test/$$s || exit 1; \
	done

# SET=in: one M3 pool for every new system (dense, hybrid and each proposal): the top 50 of the systems and of the
# P1 and P2 variants and the top 10 of the other ablations, without the listings of the closed M2 pool. Listings
# already in the M3 pool are kept, so rerunning it only adds new ones; the runs that brought each listing are in
# evaluation/pool_m3_sources.csv
pool:
ifeq ($(SET),p3)
	$(PYTHON) scripts/p3/make_pool_p3.py --out $(POOL)
else ifeq ($(SET),test)
	$(PYTHON) scripts/evaluation/make_pool.py --setup configs/setup2.json --k 10 --tfidf-n 0 \
		--runs $(RUNS)/setup2.run $(RUNS)/dense.run $(RUNS)/hybrid.run $(RUNS)/p4_aspects.run $(RUNS)/final.run \
		--topics docs/topics/test_topics.trec --queries $(QUERIES) --out $(POOL) \
		--keep $(wildcard $(POOL))
else
	$(PYTHON) scripts/evaluation/make_pool.py --setup configs/setup2.json --tfidf-n 0 --out $(POOL) \
		--keep $(wildcard $(POOL)) --exclude evaluation/pool.csv \
		--runs runs/dense.run runs/hybrid.run runs/p4_aspects.run runs/final.run $(wildcard runs/final_maxp.run runs/m3/final_*.run runs/p1-*.run runs/p2/*.run) \
		--extra-k 10 --extra-runs runs/setup2_aspects.run $$(ls runs/m3/*.run | grep -v _check)
endif

# ARGS="--qids IN1" or ARGS="--recheck"
judge:
	$(PYTHON) scripts/evaluation/judge.py --rater $(RATER) --pool $(POOL) --criteria $(CRITERIA) --queries $(QUERIES) \
		--out $(EVAL)/judgements_$(RATER).csv --independent $(ARGS)

# SET=in merges the M2 and M3 pools into one qrels; SET=p3 also merges evaluation/p3/pool_systems.csv, if it exists
qrels:
ifneq ($(filter $(SET),test p3),)
	$(PYTHON) scripts/evaluation/merge_judgements.py --pool $(POOL) $(wildcard $(EVAL)/pool_systems.csv) --dir $(EVAL)
else
	$(PYTHON) scripts/evaluation/merge_judgements.py --pool evaluation/pool.csv $(POOL)
endif

# ARGS="--pool evaluation/pool.csv" for the M2 pool; ARGS="--pairs" adds each pair of raters
agreement:
	$(PYTHON) scripts/evaluation/agreement.py --pool $(POOL) --dir $(EVAL) $(ARGS)

# SET=in: the M3 setups and each ablation against setup 2 (evaluation/m3*/), on the current qrels, and the change
# of the M2 setups from the M2 qrels to these (evaluation/m3/qrels_change.csv). The M2 metrics (evaluation/metrics.csv)
# are frozen with their qrels (evaluation/qrels_m2.txt): python scripts/evaluation/evaluate.py --qrels evaluation/qrels_m2.txt
M3_SETUPS := runs/setup1.run runs/setup2.run runs/dense.run runs/hybrid.run runs/p4_aspects.run runs/final.run \
	runs/final_p3.run
evaluate:
ifeq ($(SET),p3)
	$(PYTHON) scripts/evaluation/evaluate.py --qrels $(EVAL)/qrels.txt --baseline p3_v0 --ks 10 20 --out $(EVAL) \
		--runs $(RUNS)/p3_v0.run $(RUNS)/p3_vm.run $(RUNS)/p3_v1.run $(RUNS)/p3_v1_nofallback.run $(RUNS)/p3_v2.run \
		$(RUNS)/p3_v3.run
else ifeq ($(SET),test)
	$(PYTHON) scripts/evaluation/evaluate.py --qrels $(EVAL)/qrels.txt --baseline setup2 --ks 10 --out $(EVAL) \
		--runs $(RUNS)/setup2.run $(RUNS)/dense.run $(RUNS)/hybrid.run $(RUNS)/p4_aspects.run $(RUNS)/final.run \
		$(RUNS)/final_p3.run
else
	$(PYTHON) scripts/evaluation/evaluate.py --runs $(M3_SETUPS) --baseline setup2 --latex --out evaluation/m3
	$(PYTHON) scripts/qrels_change.py
	$(PYTHON) scripts/evaluation/evaluate.py --runs $(M3_SETUPS) --baseline setup2 --cut 200 --out evaluation/m3_cut200
	$(PYTHON) scripts/evaluation/evaluate.py --runs runs/setup2.run runs/setup2_aspects.run runs/m3/setup2_aspects_praise.run \
		runs/m3/setup2_aspects_raw.run runs/hybrid.run runs/p4_aspects.run --baseline setup2 --latex --out evaluation/m3_p4
	$(PYTHON) scripts/evaluation/evaluate.py --runs runs/setup2.run runs/setup2_aspects.run runs/m3/setup2_aspect_word.run \
		runs/m3/setup2_rating.run runs/m3/setup2_reviews15.run --baseline setup2 --latex --out evaluation/m3_p4_alt
	$(PYTHON) scripts/evaluation/evaluate.py --runs runs/setup2.run runs/dense.run runs/m3/dense_minilm.run runs/hybrid.run \
		runs/m3/setup2_rerank.run runs/m3/setup2_minmax.run --baseline setup2 --latex --out evaluation/m3_fusion
	$(PYTHON) scripts/evaluation/evaluate.py --runs runs/hybrid.run runs/m3/hybrid_k10.run runs/m3/hybrid_k100.run \
		runs/m3/hybrid_depth1000.run --baseline hybrid --out evaluation/m3_rrf
	$(PYTHON) scripts/evaluation/evaluate.py --runs runs/p4_aspects.run runs/m3/p4_aspects_depth1000.run \
		runs/m3/final_no_xenc.run runs/m3/final_depth100.run runs/final_maxp.run runs/final.run runs/final_p3.run --baseline final \
		--latex --out evaluation/m3_final
endif

app: solr-up
	$(PYTHON) app/server.py $(ARGS)
