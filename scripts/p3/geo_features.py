"""Geographic features of every listing, to understand what a query asks for around it (proposal P3).

A query can ask for a concept near the listing ("near the beach"). A concept (CONCEPTS) is a name and the POI types
of data/processed/pois_clean.csv that count as it. For every listing and concept this script writes:
  dist_<concept>    metres to the nearest POI of the concept (in the city area of the listing)
  zone_<concept>_m  metres to the nearest POI of the concept that belongs to a zone
  zone_<concept>_n  number of POIs of that zone
A zone is a DBSCAN cluster of the POIs of the concept: at least --min-pois POIs (the point included) with each one
less than --eps metres from another of the zone. POIs that join no cluster are isolated and belong to no zone, so a
listing next to one monument is told apart from a listing in the historic centre, with dozens of them.
The file also has the municipality of the listing (neighbourhood_group_cleansed), its municipality_key (lower case,
no accents, to match what a query says) and the coordinates, so that a municipality has a centroid.

Distances are straight lines between the Cartesian coordinates of data_processing.to_xyz, as in the Proximity
association of the pipeline. They differ from the distance on the surface by less than a metre up to 50 km.

expand() is the fallback of the proposal: if the municipality of the query has (almost) no listing with the
concept, the nearest municipalities that do have it are searched too. It runs on the table written here:
    import geo_features as gf
    df = gf.load()
    gf.expand(df, "lisboa", "Lisboa", "beach")

Usage: python scripts/p3/geo_features.py                       build data/processed/geo_features.csv and print a report
       python scripts/p3/geo_features.py --expand lisboa Lisboa beach     municipalities searched for that query
To add a concept, add it to CONCEPTS and run the script again.
"""
import argparse
import re
import sys
import unicodedata
from pathlib import Path

import numpy as np
import pandas as pd
from scipy.spatial import cKDTree
from sklearn.cluster import DBSCAN

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))  # data_processing.py sits at the repo root
import data_processing as dp

PROCESSED = ROOT / "data/processed"
OUT = PROCESSED / "geo_features.csv"

# What a query can ask for -> the POI types that count as it (the types are the ones of pois_clean.csv)
CONCEPTS = {
    "beach": ["beach"],
    "park": ["park"],
    "supermarket": ["supermarket"],
    "parking": ["parking"],
    "metro": ["subway"],
    "museum": ["museum"],
    "historic": ["monument", "castle", "church", "memorial"],  # the types of the manual filter of IN1
    "food_drink": ["restaurant", "bar", "pub"],
}

# Parameters of P3. They are fixed here before any evaluation and are not tuned per query.
RADIUS_M = 500        # "near": a POI of the concept at most this far from the listing
ZONE_EPS_M = 200      # zone: maximum distance between neighbouring POIs
ZONE_MIN_POIS = 5     # zone: minimum number of POIs, the point included
MIN_SHARE = 0.01      # fallback: a municipality "has" the concept if at least this share of its listings is near it
MIN_CANDIDATES = 200  # fallback: stop adding municipalities when this many listings are near the concept
MAX_KM = 30           # fallback: never add a municipality whose centre is farther than this from the requested one


def norm(text):
    """Lower case, no accents, single spaces: "Póvoa  de Varzim" -> "povoa de varzim"."""
    text = unicodedata.normalize("NFKD", str(text)).encode("ascii", "ignore").decode()
    return re.sub(r"\s+", " ", text).strip().lower()


def read_inputs():
    listings = pd.read_csv(PROCESSED / "listings_clean.csv",
                           usecols=["id", "city", "neighbourhood_group_cleansed", "latitude", "longitude"])
    pois = pd.read_csv(PROCESSED / "pois_clean.csv", usecols=["osm_id", "city", "type", "latitude", "longitude"])
    unknown = {t for types in CONCEPTS.values() for t in types} - set(pois["type"])
    if unknown:
        sys.exit(f"CONCEPTS has POI types that pois_clean.csv does not: {sorted(unknown)}")
    return listings, pois


def find_zones(lat, lon, eps_m, min_pois):
    """DBSCAN label of each POI (haversine distance); -1 for the POIs that are in no zone."""
    dbscan = DBSCAN(eps=eps_m / dp.EARTH_RADIUS_M, min_samples=min_pois, metric="haversine", algorithm="ball_tree")
    return dbscan.fit_predict(np.radians(np.column_stack([lat, lon])))


def build(eps_m=ZONE_EPS_M, min_pois=ZONE_MIN_POIS):
    """The table of features, one row per listing, and a summary of the zones found per city and concept."""
    listings, pois = read_inputs()
    df = listings.rename(columns={"neighbourhood_group_cleansed": "municipality"})
    df = df[["id", "city", "municipality", "latitude", "longitude"]]
    df.insert(3, "municipality_key", df["municipality"].map(norm))
    cols = {f"{kind}_{c}{suffix}": np.full(len(df), np.nan)
            for c in CONCEPTS for kind, suffix in (("dist", ""), ("zone", "_m"), ("zone", "_n"))}
    summary = []
    for city in sorted(df["city"].unique()):
        idx = np.flatnonzero(df["city"].to_numpy() == city)
        xyz = dp.to_xyz(df["latitude"].to_numpy()[idx], df["longitude"].to_numpy()[idx])
        for concept, types in CONCEPTS.items():
            p = pois[(pois["city"] == city) & pois["type"].isin(types)]
            if p.empty:
                continue
            lat, lon = p["latitude"].to_numpy(), p["longitude"].to_numpy()
            cols[f"dist_{concept}"][idx] = cKDTree(dp.to_xyz(lat, lon)).query(xyz)[0]
            labels = find_zones(lat, lon, eps_m, min_pois)
            zoned = labels >= 0
            sizes = np.bincount(labels[zoned])  # POIs per zone (empty without zones)
            summary.append({"city": city, "concept": concept, "pois": len(p), "zones": len(sizes),
                            "in_zones": int(zoned.sum()), "largest": int(sizes.max()) if len(sizes) else 0})
            if zoned.any():
                dist, nearest = cKDTree(dp.to_xyz(lat[zoned], lon[zoned])).query(xyz)
                cols[f"zone_{concept}_m"][idx] = dist
                cols[f"zone_{concept}_n"][idx] = sizes[labels[zoned][nearest]]
    for name, values in cols.items():
        df[name] = values.round(1)
        if name.endswith("_n"):
            df[name] = df[name].astype("Int64")
    return df, pd.DataFrame(summary)


def load(path=OUT):
    """The table written by this script."""
    return pd.read_csv(path, dtype={"municipality": str, "municipality_key": str})


def municipalities(df, concept, radius=RADIUS_M):
    """One row per city area and municipality: listings, how many have the concept within the radius, their share
    and the centroid of the listings."""
    column = f"dist_{concept}"
    if column not in df:
        raise ValueError(f"unknown concept {concept!r}; known concepts: {', '.join(CONCEPTS)}")
    table = (df.assign(has=df[column] <= radius)
             .groupby(["city", "municipality_key"])
             .agg(municipality=("municipality", "first"), listings=("id", "size"), have=("has", "sum"),
                  lat=("latitude", "mean"), lon=("longitude", "mean"))
             .reset_index())
    table["share"] = table["have"] / table["listings"]
    return table


def expand(df, city, municipality, concept, radius=RADIUS_M, min_share=MIN_SHARE, min_candidates=MIN_CANDIDATES,
           max_km=MAX_KM):
    """The municipalities to search for listings within `radius` of the concept, for a query that names
    `municipality` of the city area `city` ("lisboa" or "porto").

    The municipality of the query comes first. If at least `min_share` of its listings are near the concept, that is
    all. Otherwise the others of the same city area are tried by distance between centroids: the ones where fewer than
    `min_share` of the listings are near the concept are skipped (they would add nothing), the others are added until
    `min_candidates` listings near the concept are found or the next municipality is farther than `max_km`.

    Returns a table with one row per municipality, in the order they were added: municipality, km from the requested
    one, listings, have (listings near the concept), share and role ("requested" or "added")."""
    table = municipalities(df, concept, radius)
    table = table[table["city"] == city.lower()].reset_index(drop=True)
    home = np.flatnonzero(table["municipality_key"] == norm(municipality))
    if not len(home):
        raise ValueError(f"unknown municipality {municipality!r} in {city}; known: "
                         f"{', '.join(sorted(table['municipality']))}")
    xyz = dp.to_xyz(table["lat"].to_numpy(), table["lon"].to_numpy())
    table["km"] = np.linalg.norm(xyz - xyz[home[0]], axis=1) / 1000
    table["role"] = "added"
    table.loc[home[0], "role"] = "requested"
    chosen = [home[0]]
    found = table.loc[home[0], "have"]
    if table.loc[home[0], "share"] < min_share:
        for i in table.sort_values("km").index:
            if i == home[0] or table.loc[i, "share"] < min_share:
                continue
            if table.loc[i, "km"] > max_km or found >= min_candidates:
                break
            chosen.append(i)
            found += table.loc[i, "have"]
    return table.loc[chosen, ["municipality", "km", "listings", "have", "share", "role"]].reset_index(drop=True)


def show_expand(df, city, municipality, concept, radius=RADIUS_M):
    t = expand(df, city, municipality, concept, radius)
    t["share"] = (100 * t["share"]).round(1).astype(str) + "%"
    print(f"\n{concept} within {radius:.0f} m in {municipality} ({city}):")
    print(t.to_string(index=False, float_format=lambda x: f"{x:.1f}"))


def report(df, summary, radius):
    """Zones found per city and concept, and how much they narrow down the listings that are near a POI."""
    print(f"\nZones per city and concept ({len(df)} listings; listings within {radius:.0f} m of a POI / of a zone)")
    print(f"{'city':7}{'concept':12}{'POIs':>6}{'zones':>7}{'in zones':>10}{'largest':>9}{'near POI':>10}{'near zone':>11}")
    for r in summary.itertuples():
        d = df[df["city"] == r.city]
        print(f"{r.city:7}{r.concept:12}{r.pois:6d}{r.zones:7d}{100 * r.in_zones / r.pois:9.0f}%{r.largest:9d}"
              f"{100 * (d[f'dist_{r.concept}'] <= radius).mean():9.1f}%"
              f"{100 * (d[f'zone_{r.concept}_m'] <= radius).mean():10.1f}%")


def agreement(df, radius):
    """Compares the condition dist_<concept> <= radius with the manual POI filters of IN1 (historic POI, Porto) and
    IN2 (beach, Lisboa) in scripts/queries: the listings linked to such a POI in data/processed/proximity.csv, which
    keeps the 5 nearest POIs of each category of a listing (and those with a Wikipedia article)."""
    pois = pd.read_csv(PROCESSED / "pois_clean.csv", usecols=["osm_id", "type"])
    links = pd.read_csv(PROCESSED / "proximity.csv", usecols=["listing_id", "distance_m", "osm_id"])
    links = links[links["distance_m"] <= radius].merge(pois, on="osm_id")
    print(f"\nAgreement with the manual filters (POI condition within {radius:.0f} m; the other filters are ignored)")
    rows = []
    for need, city, concept in (("IN1", "porto", "historic"), ("IN2", "lisboa", "beach")):
        in_city = df["city"] == city
        manual = set(links.loc[links["type"].isin(CONCEPTS[concept]), "listing_id"]) & set(df.loc[in_city, "id"])
        auto = set(df.loc[in_city & (df[f"dist_{concept}"] <= radius), "id"])
        print(f"  {need} {concept} in {city}: manual {len(manual)}, automatic {len(auto)}, both {len(manual & auto)}, "
              f"only manual {len(manual - auto)}, only automatic {len(auto - manual)}")
        rows.append({"need": need, "city": city, "concept": concept, "manual": len(manual), "automatic": len(auto),
                     "both": len(manual & auto), "only_manual": len(manual - auto), "only_automatic": len(auto - manual)})
    return rows


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--eps", type=float, default=ZONE_EPS_M, help="zone: metres between neighbouring POIs")
    ap.add_argument("--min-pois", type=int, default=ZONE_MIN_POIS, help="zone: minimum number of POIs")
    ap.add_argument("--radius", type=float, default=RADIUS_M, help="metres that count as near")
    ap.add_argument("--expand", nargs=3, metavar=("CITY", "MUNICIPALITY", "CONCEPT"),
                    help="show the municipalities searched for that query, from the table already built")
    args = ap.parse_args()
    if args.expand:
        if not OUT.exists():
            sys.exit(f"{OUT} does not exist: run the script without --expand first")
        try:
            show_expand(load(), *args.expand, args.radius)
        except ValueError as e:
            sys.exit(str(e))
        return
    df, summary = build(args.eps, args.min_pois)
    df.to_csv(OUT, index=False)
    print(f"wrote {OUT}: {len(df)} listings, {len(CONCEPTS)} concepts, zones of >= {args.min_pois} POIs "
          f"less than {args.eps:.0f} m apart")
    report(df, summary, args.radius)
    agreement(df, args.radius)
    show_expand(df, "lisboa", "Lisboa", "beach", args.radius)
    show_expand(df, "porto", "Porto", "historic", args.radius)


if __name__ == "__main__":
    main()
