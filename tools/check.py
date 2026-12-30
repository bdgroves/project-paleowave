"""
Re-check PaleoWave's numbers from the files in this repo, and write site/checks.json.

Four questions, each answered only from committed data, so anyone can run it:

1. How well does the terrain model find a fossil place it has never seen? v3's leave-one-out
   (notebook 10) held out one PBDB *record* at a time, but the 30 records sit at 18 places (six on one
   pin for Merriam's early finds), so the held-out record's twins stayed in training. This holds out whole
   places instead, as notebook 07 did, with a stricter pass mark (a score of 0.5, not the top 10%), on the v1/v2 feature table (features_pbdb_terrain.csv + the background points),
   the only feature set whose comparison points are in the repo. v3's rasters aren't committed, so its
   numbers can't be re-checked here. The comparison points aren't random: they're a 0.1 degree grid kept
   at least 25 km from the 16 places with elevation data. And the test runs three times: with ruggedness,
   without it (question 2 shows it was measured two ways), and without slope as well.
2. Was ruggedness measured the same way for fossil sites and for comparison points? TRI at the fossil
   sites came from the 8 m DEM (mean difference to 8 neighbours); for background points it came from an
   ~18 m fetch as |z - 3x3 mean|. The ratio TRI / tan(slope) shows whether the two agree. (Slope came from
   the same two sources, so the test without ruggedness may still flatter the model a little.)
3. Do the targets sit on the mapped Triassic marine rocks? Distance from every v3 target and every known
   record to the TRc / TRmt polygons in data/geology/triassic_marine.shp, the layer v1-v3 used, which left
   out the Luning and Gabbs rocks; and again to every marine Triassic unit on v4's 1:250,000 map
   (data/v4/units.geojson, outlines slightly simplified).
4. Did v3 measure its comparison points? Its elevation file covers 38-41 N, 117-119 W. Points outside it
   were filled with the column median (notebook 10, section 5); this counts them.

The counts in question 1 move between scikit-learn versions (7 of 16 places with 1.8.0, 9 of 16 with 1.9.1),
so the version is pinned in pixi.toml and in the weekly workflow, and written into the output.

    python tools/check.py
"""
import json
from pathlib import Path

import geopandas as gpd
import numpy as np
import pandas as pd
import sklearn
from sklearn.ensemble import RandomForestClassifier
from sklearn.metrics import roc_auc_score
from sklearn.model_selection import KFold

ROOT = Path(__file__).resolve().parents[1]
D = ROOT / "data"
F = ["elevation_m", "slope_deg", "aspect_deg", "tri"]
NO_TRI = F[:3]
NO_TRI_SLOPE = ["elevation_m", "aspect_deg"]
RF = dict(n_estimators=300, max_depth=6, class_weight="balanced", random_state=42, n_jobs=-1)

pres = pd.read_csv(D / "features_pbdb_terrain.csv")
bg = pd.read_csv(D / "pbdb" / "paleowave_background_proper.csv")
pres["place"] = pres.latitude.round(3).astype(str) + "," + pres.longitude.round(3).astype(str)


def held_out(groups, feats=F):
    """Score every fossil record with a model that never saw its group."""
    p = np.zeros(len(pres))
    Xb = bg[feats].values
    for g in pd.unique(groups):
        te = groups == g
        X = np.vstack([pres.loc[~te, feats].values, Xb])
        y = np.r_[np.ones((~te).sum()), np.zeros(len(Xb))]
        p[te] = RandomForestClassifier(**RF).fit(X, y).predict_proba(pres.loc[te, feats].values)[:, 1]
    return p


def background(feats=F):
    """Score every comparison point with a model that never saw it (5 folds)."""
    Xb = bg[feats].values
    p = np.zeros(len(bg))
    for tr, te in KFold(5, shuffle=True, random_state=0).split(Xb):
        m = RandomForestClassifier(**RF).fit(np.vstack([pres[feats].values, Xb[tr]]), np.r_[np.ones(len(pres)), np.zeros(len(tr))])
        p[te] = m.predict_proba(Xb[te])[:, 1]
    return p


def places_found(p):
    return int((pres.assign(p=p).groupby("place").p.mean() >= 0.5).sum())


y = np.r_[np.ones(len(pres)), np.zeros(len(bg))]
by_record = held_out(np.arange(len(pres)))
by_place = held_out(pres["place"].values)
bgp = background()
by_place_nt = held_out(pres["place"].values, NO_TRI)
bgp_nt = background(NO_TRI)
by_place_ns = held_out(pres["place"].values, NO_TRI_SLOPE)
bgp_ns = background(NO_TRI_SLOPE)

# ruggedness: same yardstick?
def ratio(d):
    d = d[(d.slope_deg > 1) & (d.elevation_m > 0)]
    return float((d.tri / np.tan(np.radians(d.slope_deg))).median())

# the targets and the mapped Triassic
geo = gpd.read_file(D / "geology" / "triassic_marine.shp").to_crs(32611)
tri_union = geo.union_all()
t = pd.read_csv(D / "model" / "paleowave_v3_top50.csv")
tg = gpd.GeoSeries(gpd.points_from_xy(t.longitude, t.latitude), crs=4326).to_crs(32611)
t_km = tg.distance(tri_union) / 1000
k = pd.read_csv(D / "model" / "paleowave_v3_training_features.csv")
kg = gpd.GeoSeries(gpd.points_from_xy(k.longitude, k.latitude), crs=4326).to_crs(32611)
k_km = kg.distance(tri_union) / 1000
full = gpd.read_file(D / "v4" / "units.geojson").to_crs(32611)
full_union = full.geometry.buffer(0).union_all()
tf_km, kf_km = tg.distance(full_union) / 1000, kg.distance(full_union) / 1000

# v3's elevation file (bounds printed in notebook 10) and the comparison points it never covered
W, S_, E, N = -119.00056, 37.99944, -116.99944, 41.00056
unmeasured = int((~(bg.longitude.between(W, E) & bg.latitude.between(S_, N))).sum())

out = {
    "sklearn": sklearn.__version__,
    "records": int(len(k)), "places": int(k[["latitude", "longitude"]].round(4).drop_duplicates().shape[0]),
    "largest_place_records": int(k.groupby(["latitude", "longitude"]).size().max()),
    "v12": {
        "records": int(len(pres)), "places": int(pres.place.nunique()), "background": int(len(bg)),
        "recall_by_record": round(float((by_record >= 0.5).mean()), 3),
        "recall_by_place_records": round(float((by_place >= 0.5).mean()), 3),
        "places_found": places_found(by_place),
        "background_flagged": round(float((bgp >= 0.5).mean()), 3),
        "auc_by_record": round(float(roc_auc_score(y, np.r_[by_record, bgp])), 3),
        "auc_by_place": round(float(roc_auc_score(y, np.r_[by_place, bgp])), 3),
    },
    "v12_no_ruggedness": {
        "places_found": places_found(by_place_nt),
        "background_flagged": round(float((bgp_nt >= 0.5).mean()), 3),
        "auc_by_place": round(float(roc_auc_score(y, np.r_[by_place_nt, bgp_nt])), 3),
    },
    "v12_no_ruggedness_no_slope": {
        "places_found": places_found(by_place_ns),
        "background_flagged": round(float((bgp_ns >= 0.5).mean()), 3),
        "auc_by_place": round(float(roc_auc_score(y, np.r_[by_place_ns, bgp_ns])), 3),
    },
    "v3": {"background": int(len(bg)), "background_unmeasured": unmeasured},
    "tri": {"fossil_ratio": round(ratio(pres), 2), "background_ratio": round(ratio(bg), 2),
            "fossil_median": round(float(pres.tri.median()), 2), "background_median": round(float(bg.tri.median()), 2),
            "background_elev_zero": int((bg.elevation_m == 0).sum())},
    "geology": {"targets_on_unit": int((t_km < 0.05).sum()), "targets": int(len(t)),
                "target_median_km": round(float(t_km.median()), 1), "target_max_km": round(float(t_km.max()), 1),
                "records_on_unit": int((k_km < 0.05).sum()), "record_median_km": round(float(k_km.median()), 1)},
    "geology_full_map": {"targets_on_unit": int((tf_km < 0.05).sum()), "target_median_km": round(float(tf_km.median()), 1),
                         "records_on_unit": int((kf_km < 0.05).sum())},
}
(ROOT / "site").mkdir(exist_ok=True)
(ROOT / "site" / "checks.json").write_text(json.dumps(out, indent=1))
print(json.dumps(out, indent=1))
