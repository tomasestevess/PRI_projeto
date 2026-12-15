# P2: synonyms and Wikipedia in English

**Motivation.** Setup 2 (M2) has no synonyms, so "lift" does not find "elevator". And 98% of the Wikipedia articles
(766 of 782) are in Portuguese while the queries are in English, so the words of a query rarely match an article.

**Goal.** See if closing these vocabulary and language gaps finds more relevant listings without losing precision.

## Method

Setup 3 (`configs/setup3.json`, core `airbnb_s3`) is setup 2 with two additions, each of which can be switched on or off:

- **Synonyms**: English synonym lists (`SYNONYMS["en"]` in `scripts/solr_analysis.py`), applied to the query only
  (Solr `ManagedSynonymGraphFilter` in the query analyzer of `text_en_fold` and `text_multi`). The lists of M2 were
  kept (apartment/flat, quiet/peaceful/calm/silent, elevator/lift, broken/faulty...), and general travel vocabulary was
  added: monument/landmark, beach/seaside, children/kids, easy/smooth/effortless, functioning/working/operational.
  Only single words work: with `sow=true` eDisMax analyses each word of the query alone.
- **Wikipedia in English**: the articles were translated from Portuguese to English with the same method as the
  reviews (`scripts/translate_wikipedia.py`: Argos Translate pt→en through CTranslate2, sentence by sentence). The
  16 articles already in English are copied. The translation is indexed in `wikipedia_text_en` (English analyzer),
  next to the Portuguese `wikipedia_text`. The English Wikipedia is not used because more than half of the articles
  have no English version.

`make p2` (`scripts/synonyms_wiki_ablation.py`) runs the four needs with synonyms off/on × the POI query searching
`wikipedia_text` (pt), `wikipedia_text_en` (en) or both. Only `poi_text`'s `qf` changes between wiki variants. The
synonyms are switched without reindexing, because they are query-side only. Every variant uses the query files of
setup 2 and is applied the same way to every need. The variant **off + pt is setup 2**: it gives exactly the M2 numbers
(MAP 0.428, P@50 0.605). Results: `evaluation/p2/ablation.csv`, runs in `runs/p2/`.

## Results before judging the new listings (15 Dec 2026)

The top 50 of the new variants have 34 listings that were never judged (IN1 10, IN2 10, IN3 1, IN4 13). Here they count
as not relevant, so the variants with more of them are penalised. They are in `evaluation/p2/pool.csv`, to be judged.
"MAP judged" is the MAP of each run without its unjudged listings: it favours the runs with more of them, so it is not
a fair comparison either, but when it ranks the variants differently from MAP the difference may come from missing
judgements.

| Synonyms | Wiki | MAP | MAP judged | P@10 | P@50 | judged@50 | new in top 50 |
|---|---|---|---|---|---|---|---|
| off | pt (setup 2) | 0.428 | 0.562 | 0.525 | 0.605 | 0.985 | 0 |
| off | en | 0.399 | 0.551 | 0.525 | 0.575 | 0.960 | 6.0 |
| off | both | **0.432** | 0.567 | **0.550** | **0.615** | 0.990 | 1.8 |
| on | pt | 0.395 | 0.575 | 0.500 | 0.550 | 0.875 | 8.2 |
| on | en | 0.370 | 0.565 | 0.475 | 0.535 | 0.865 | 11.5 |
| on | both | 0.401 | **0.579** | 0.500 | 0.565 | 0.885 | 8.0 |

AP and P@50 per need:

| Synonyms | Wiki | IN1 AP | IN1 P@50 | IN2 AP | IN2 P@50 | IN3 AP | IN3 P@50 | IN4 AP | IN4 P@50 |
|---|---|---|---|---|---|---|---|---|---|
| off | pt | 0.582 | 0.68 | 0.422 | 0.48 | 0.400 | 0.72 | 0.308 | 0.54 |
| off | en | 0.593 | 0.68 | 0.298 | 0.34 | 0.400 | 0.72 | 0.306 | 0.56 |
| off | both | 0.595 | 0.70 | 0.425 | 0.48 | 0.400 | 0.72 | 0.306 | 0.56 |
| on | pt | 0.516 | 0.60 | 0.416 | 0.46 | 0.399 | 0.72 | 0.251 | 0.42 |
| on | en | 0.534 | 0.64 | 0.295 | 0.34 | 0.399 | 0.72 | 0.254 | 0.44 |
| on | both | 0.532 | 0.64 | 0.417 | 0.46 | 0.399 | 0.72 | 0.254 | 0.44 |

## First observations

- **Wikipedia in English alone hurts IN2** (AP 0.422 → 0.298). The English text repeats the words of the query that
  say nothing about the need: "lisbon" is in the text of 196,057 POI documents in `wikipedia_text_en` against 8,484 in
  `wikipedia_text` (the Portuguese text says "Lisboa"), and "family" in 54,539 against 306. So the POI part of the score
  rewards any listing near any Lisbon POI with an article, not the ones near a beach. With **both** fields, eDisMax
  keeps the best field per word (tie 0.1), and IN1 gains a little (0.582 → 0.595) without losing IN2.
- **IN1 already worked in Portuguese**: the Portuguese stemmer reduces "monuments" and "historic" to the same stems as
  "monumentos" and "histórico" (90,554 and 67,848 POI documents match), so the translation adds little there.
- **IN3 does not change**: it depends on the reviews, which were already in English.
- **Synonyms bring many new listings** (8 to 12 of the top 50 per need) and lower IN1 and IN4 if the unjudged listings
  are not relevant. Part of them really are not: in IN4, "working" matches "hard-working hosts", and "elevator"/"lift"
  match reviews that say "no elevator" or "no lift". But "MAP judged" goes up (0.562 → 0.579), so the final answer
  depends on the judgements of the new listings.

## To finish

1. Judge the 34 new listings, every rater, as in M2:
   `make judge RATER=A ARGS="--independent --pool evaluation/p2/pool.csv --setup configs/setup3.json"`.
   The evidence shown also has the reviews that match through a synonym (e.g. "lift" for IN4).
2. `make qrels` (it merges `evaluation/pool.csv` and `evaluation/p2/pool.csv`), then `make p2` again and update the
   tables above.
