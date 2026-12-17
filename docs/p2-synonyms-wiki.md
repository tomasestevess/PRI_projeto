# P2: synonyms and Wikipedia in English

**Motivation.** Setup 2 (M2) has no synonyms, so "lift" does not find "elevator". And 98% of the Wikipedia articles
(766 of 782) are in Portuguese while the queries are in English, so the words of a query rarely match an article.

**Goal.** See if closing these vocabulary and language gaps finds more relevant listings without losing precision.

## Method

`p2_synonyms` (`configs/p2_synonyms.json`, core `airbnb_p2`) is setup 2 with two additions, each of which can be switched on or off:

- **Synonyms**: English synonym lists (`SYNONYMS["en"]` in `scripts/solr/solr_analysis.py`), applied to the query only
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
on the M2 qrels (MAP 0.428, P@50 0.605). Results: `evaluation/p2/ablation.csv`, runs in `runs/p2/`.

The same variants are fused with dense by RRF (`scripts/hybrid.py`, k = 60, depth 100), as setup 2 is in the hybrid
setup, to see whether the result holds there. The metrics against setup 2 and against hybrid are in `evaluation/m3_p2/`
and `evaluation/m3_p2_hybrid/` (`scripts/evaluation/evaluate.py`, wins, ties and losses per need).

## Results

On the current qrels (`evaluation/qrels.txt`: the M2, P2 and M3 pools, 483 relevant listings). The 34 listings that the
variants brought into their top 50 were judged in the M3 pool, so every top 50 is judged (judged@50 = 1.0) and the
MAP of setup 2 is 0.412 instead of the 0.428 of the M2 qrels.

On setup 2:

| Synonyms | Wiki | MAP | P@10 | P@50 | IN1 AP | IN2 AP | IN3 AP | IN4 AP | new in top 50 |
|---|---|---|---|---|---|---|---|---|---|
| off | pt (setup 2) | 0.412 | 0.525 | 0.615 | 0.531 | 0.432 | 0.388 | 0.297 | 0 |
| off | en | 0.399 | 0.525 | 0.605 | 0.533 | 0.377 | 0.388 | 0.297 | 6.0 |
| off | both | 0.413 | 0.550 | 0.620 | 0.533 | 0.435 | 0.388 | 0.297 | 1.8 |
| on | pt | 0.401 | 0.575 | 0.605 | 0.531 | 0.433 | 0.387 | 0.254 | 8.2 |
| on | en | 0.390 | 0.550 | 0.605 | 0.537 | 0.381 | 0.387 | 0.256 | 11.5 |
| on | both | 0.404 | 0.575 | 0.615 | 0.538 | 0.433 | 0.387 | 0.256 | 8.0 |

On the hybrid setup (each variant fused with dense):

| Synonyms | Wiki | MAP | P@10 | P@50 | IN1 AP | IN2 AP | IN3 AP | IN4 AP |
|---|---|---|---|---|---|---|---|---|
| off | pt (hybrid) | 0.469 | 0.725 | 0.655 | 0.488 | 0.523 | 0.471 | 0.393 |
| off | en | 0.435 | 0.700 | 0.640 | 0.465 | 0.416 | 0.471 | 0.388 |
| off | both | 0.464 | 0.700 | 0.660 | 0.466 | 0.532 | 0.471 | 0.388 |
| on | pt | 0.458 | 0.725 | 0.680 | 0.480 | 0.525 | 0.471 | 0.356 |
| on | both | 0.458 | 0.725 | 0.670 | 0.479 | 0.524 | 0.471 | 0.357 |

## Discussion

- **Neither addition is kept.** The rule of the final system asks for a MAP gain above 0.01. The English Wikipedia next
  to the Portuguese one adds 0.001 on setup 2 and loses 0.005 on the hybrid setup; the synonyms lose 0.011 on setup 2
  and on the hybrid setup.
- **Wikipedia in English alone hurts IN2** (AP 0.432 → 0.377). The English text repeats the words of the query that
  say nothing about the need: "lisbon" is in the text of 196,057 POI documents in `wikipedia_text_en` against 8,484 in
  `wikipedia_text` (the Portuguese text says "Lisboa"), and "family" in 54,539 against 306. So the POI part of the score
  rewards any listing near any Lisbon POI with an article, not the ones near a beach. With **both** fields, eDisMax
  keeps the best field per word (tie 0.1), so IN2 does not lose, but the gain is within 0.003 in every need.
- **IN1 already worked in Portuguese**: the Portuguese stemmer reduces "monuments" and "historic" to the same stems as
  "monumentos" and "histórico" (90,554 and 67,848 POI documents match), so the translation adds little there.
- **IN3 does not change**: it depends on the reviews, which were already in English.
- **The synonyms help the top of IN1 and IN4 and hurt IN4 overall.** On setup 2 they raise P@50 of IN1 from 0.70 to 0.74
  and P@10 of IN4 from 0.4 to 0.7, but lower the AP of IN4 by 0.043: "elevator"/"lift"
  also match reviews and descriptions that say "no lift" or "no elevator", and "working" matches "hard-working hosts".
  The synonyms widen the negation problem that P1 addresses, so the gain at the top does not make up for it.
