# Relevance criteria of the test queries

**Approved by the group on 2026-12-15, before any test run was produced.** The test queries (`scripts/queries/test/`,
`docs/topics/test_topics.trec`) check whether the M3 systems generalise beyond IN1–IN4. They are never INs: they
have their own runs (`runs/test/`), pool, judgements and qrels (`evaluation/test/`), they are left out of the MAP of
the INs, and no setting is chosen with them. The systems only get the text of the query and the filters that it
states (city, number of guests); everything else in these criteria (POIs, municipality, the aspect asked for) is
for the raters only.

## How to judge

- The same rules as in `docs/relevance-criteria.md`: 1 relevant, 0 not relevant, one clear review is enough, if most
  reviews say the opposite it is not relevant, and "?" in the notes when the evidence is missing.
- Only the top 10 of each system is judged (P@10), so every listing counts: judge it against the criteria, not
  against the other listings.
- "The Lisbon area" and "the Porto area" are the `city` of the listing (the whole metropolitan area of the
  collection). A named municipality (Sintra) or place (São Bento) is checked by hand.

## T01: Remote work in a quiet place

**Query:** "Peaceful flat in Lisbon to work remotely."

- **Relevant:** in the Lisbon area. The description or the reviews say it is quiet or calm.
- **Not relevant:** the reviews mainly complain about noise. Or nothing says it is quiet.
- **Doubtful:** quiet, but nothing about a desk or wifi. This is relevant: the need is the calm, the work part is
  context.

## T02: Family with small children

**Query:** "Apartment for a family with small children in Porto."

- **Relevant:** in the Porto area. It sleeps at least three. The description or the reviews mention families,
  children or things for babies (crib, high chair).
- **Not relevant:** it sleeps fewer than three. Or nothing mentions families or children.

## T03: Early flight

**Query:** "Smooth check-in for an early morning flight."

- **Relevant:** the reviews say check-in was easy or smooth. Or the listing has self check-in (lockbox, keypad,
  smart lock) in the amenities or the description.
- **Not relevant:** the reviews report problems with keys, codes or waiting for the host.
- **Doubtful:** self check-in in the amenities and one review with a problem that the host solved at once. This is
  relevant.

## T04: River view

**Query:** "Apartment with a river view in Porto."

- **Relevant:** in the Porto area. The description or the reviews say there is a view of the river (the Douro, or
  the Ribeira seen from Gaia).
- **Not relevant:** a view of something else only (the city, the sea, a garden). Or the river can only be seen from
  the street.
- **Doubtful:** "partial river view". This is relevant.

## T05: Parking

**Query:** "Place with easy parking in Lisbon."

- **Relevant:** in the Lisbon area. It has parking (amenity, garage, private space), or the reviews say parking
  nearby was easy.
- **Not relevant:** the reviews say parking was hard or expensive. Or nothing mentions parking.
- **Doubtful:** paid parking in the building. This is relevant.

## T06: Group of friends

**Query:** "Spacious apartment for a group of friends."

- **Relevant:** it sleeps at least four. The description or the reviews say it is spacious or large.
- **Not relevant:** it sleeps fewer than four. Or the reviews say it is small or cramped.

## T07: Clean and modern

**Query:** "Clean and modern apartment in Porto."

- **Relevant:** in the Porto area. The reviews say it is clean. The description or the reviews say it is modern,
  new or renovated.
- **Not relevant:** the reviews complain about cleanliness. Or it is described as old or dated.
- **Doubtful:** clean, but nothing about modern. This is not relevant: the query asks for both.

## T08: Balcony near the metro (Portuguese)

**Query:** "Apartamento com varanda perto do metro em Lisboa."

- **Relevant:** in the Lisbon area. The description, the amenities or the reviews mention a balcony or terrace
  (varanda, terraço, patio). A metro or train station is within 500 m (POI list or reviews).
- **Not relevant:** no balcony or terrace. Or no station within 500 m.

## T09: São Bento

**Query:** "Studio near São Bento station."

- **Relevant:** a studio (or a one-room flat). The São Bento station in Porto is within 500 m (POI list, or the
  description or the reviews say it is next to it).
- **Not relevant:** not a studio. Or farther than 500 m from the station.
- **Doubtful:** a São Bento in Lisbon (the parish). This is not relevant: the station is in Porto.

## T10: Couple in Sintra

**Query:** "Romantic stay for a couple in Sintra."

- **Relevant:** in the municipality of Sintra (`neighbourhood_group_cleansed`). It sleeps two. The description or
  the reviews say it suits a couple or is romantic (view, garden, fireplace, charm).
- **Not relevant:** outside Sintra. Or clearly meant for groups only.

## T11: Pets

**Query:** "Pet friendly apartment in Lisbon."

- **Relevant:** in the Lisbon area. The amenities ("Pets allowed"), the description or the reviews say pets are
  allowed.
- **Not relevant:** pets are not allowed. Or nothing says they are.
