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

.PHONY: all clean collect process translate analyze solr-up solr-down schema index check-queries check-runs run-queries tie-ablation pool judge qrels agreement evaluate adhoc \
	translate-wikipedia index-p2 p2 pool-p2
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

# Translates the Wikipedia articles from Portuguese to English with the same models as the reviews
# (data/processed/wikipedia_en.jsonl, about an hour; resumes when rerun). Used by setup 3 (P2)
translate-wikipedia: data/processed/documents.jsonl
	$(PYTHON) -u scripts/translate_wikipedia.py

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

# Defines the schema of both setups in Solr and writes it to configs/schema_setup1.json and schema_setup2.json,
# without indexing. Only needed after changing a setup without reindexing (e.g. query-side analysis)
schema: solr-up
	$(PYTHON) -u scripts/solr_index.py --setup configs/setup1.json --schema-only
	$(PYTHON) -u scripts/solr_index.py --setup configs/setup2.json --schema-only

# Defines the schema of both setups (configs/, also written to configs/schema_setupN.json) and reindexes everything in each one
index: solr-up data/processed/documents.jsonl
	$(PYTHON) -u scripts/solr_index.py --setup configs/setup1.json --reset $(ARGS)
	$(PYTHON) -u scripts/solr_index.py --setup configs/setup2.json --reset $(ARGS)

# P2: setup 3 = setup 2 + English synonyms + the Wikipedia translated to English (configs/setup3.json, core airbnb_s3).
# Needs make translate-wikipedia (and make translate, as setup 2). Only this core is reindexed
index-p2: solr-up data/processed/documents.jsonl
	$(PYTHON) -u scripts/solr_index.py --setup configs/setup3.json --reset $(ARGS)

# P2: MAP and P@50 per need with and without synonyms and with wiki pt, en or both (evaluation/p2/ablation.csv,
# runs/p2/). Run make index-p2 first
p2: check-queries solr-up
	$(PYTHON) scripts/synonyms_wiki_ablation.py $(ARGS)

# P2: the listings of the top 50 of the P2 runs that are not in evaluation/pool.csv, to judge with
# make judge RATER=A ARGS="--independent --pool evaluation/p2/pool.csv --setup configs/setup3.json" (evaluation/p2/pool.csv)
pool-p2:
	$(PYTHON) scripts/make_pool.py --setup configs/setup3.json --query-setup setup2 --runs runs/p2/*.run --tfidf-n 0 \
		--exclude evaluation/pool.csv --out evaluation/p2/pool.csv

# Validates the topics and the query files
check-queries:
	$(PYTHON) scripts/check_queries.py

# Validates the TREC run files written by run-queries
check-runs:
	$(PYTHON) scripts/check_queries.py --runs runs/setup1.run runs/setup2.run

# Runs the in-scope topics on both setups and writes TREC run files in runs/.
run-queries: check-queries solr-up
	mkdir -p runs
	for s in setup1 setup2; do \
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

# Interactive judgement of the pool: make judge RATER=A [ARGS="--qids IN1"]. One decision per listing, any rater can
# judge any need; listings already judged by others are skipped. Answers go to evaluation/judgements_<RATER>.csv
# With ARGS="--independent" every rater judges every listing (needed to measure agreement), ignoring the others' files.
judge:
	$(PYTHON) scripts/judge.py --rater $(RATER) $(ARGS)

# Merges the judgements of every rater into evaluation/qrels.txt (one decision per listing; conflicts, if any, in
# evaluation/conflicts.csv)
qrels:
	$(PYTHON) scripts/merge_judgements.py --pool evaluation/pool.csv $(wildcard evaluation/p2/pool.csv)

# Agreement among all the raters per need and overall: share of listings with every rater in agreement and Fleiss' kappa
# (evaluation/agreement.csv); ARGS="--pairs" adds each pair of raters. Needs the judgements of at least two raters made
# with make judge ARGS="--independent"
agreement:
	$(PYTHON) scripts/agreement.py $(ARGS)

# P@50, AP, MAP, 11-point precision-recall curves and AUC of both setups (evaluation/metrics.csv, evaluation/figures/)
evaluate:
	$(PYTHON) scripts/evaluate.py

adhoc:
	# This target is not part of the overall automation, but it can be useful to have something similar
	# to automate some less frequent operation that you might want to run only when strictly necessary
	# (e.g., organize all produced data/analysis and run a notebook for an easier visual verification of obtained results)
	# Rscript scripts/some_adhoc_script.R