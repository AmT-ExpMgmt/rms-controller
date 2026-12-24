"""Uber H3 hexagons and accumulation circles for RMS locations. The hexagon sizes, the grid search and the circle rule are those of the EDW exposure dashboard
(rms-cleansing, edw_exposure.py), so an H6 cell here is the same cell there and the two can be joined on its id.

ACCUMULATION: every point is tried as the centre of a circle; the largest circles that do not overlap are listed, so no TIV is counted twice. The share of each circle's TIV
that is only geocoded to an area (postcode, city ...) is shown, because many addresses on one centroid look like an accumulation and are not."""
from __future__ import annotations

import numpy as np
import pandas as pd

from .insight import GOOD_GEOCODE

try:
    import h3 as _h3
except Exception:                                                                          # noqa: BLE001 - the rest of the app must work without it
    _h3 = None
HAS_H3 = _h3 is not None
R_KM = 6371.0088
H3_RES = {3: "~60 km", 4: "~22 km", 5: "~8 km", 6: "~3 km", 7: "~1.2 km", 8: "~460 m", 9: "~175 m"}
RADII = {"200 m (terror)": 0.2, "250 m": 0.25, "500 m": 0.5, "1 km": 1.0, "1 mile": 1.609344, "5 km": 5.0, "5 miles": 8.04672, "10 km": 10.0, "25 miles": 40.2336}


def located(loc: pd.DataFrame, aal_cols: list) -> pd.DataFrame:
    """The locations with usable coordinates: lat, lon, TIV, coarse (True = geocoded to an area), account, place, and the AAL columns as numbers."""
    lat, lon = pd.to_numeric(loc["Latitude"], errors="coerce"), pd.to_numeric(loc["Longitude"], errors="coerce")
    ok = lat.between(-90, 90) & lon.between(-180, 180) & ((lat.abs() > 1e-4) | (lon.abs() > 1e-4))
    d = pd.DataFrame({"lat": lat, "lon": lon, "TIV": pd.to_numeric(loc["TIV"], errors="coerce").fillna(0), "coarse": ~pd.to_numeric(loc["Geo Resolution Code"], errors="coerce").isin(GOOD_GEOCODE),
                      "account": loc["EDM Name"].astype(str) + "|" + loc["Account ID"].astype(str), "place": loc["City"].fillna("").astype(str) + ", " + loc["State"].fillna("").astype(str)})
    for c in aal_cols:
        d[c] = pd.to_numeric(loc[c], errors="coerce").fillna(0)
    return d[ok].reset_index(drop=True)


# ---------------------------------------------------------------------------------------------- hexagons
def cell_ids(lat, lon, res: int) -> np.ndarray:
    """The H3 cell of each point, worked out once per distinct point."""
    pts = pd.DataFrame({"a": np.round(np.asarray(lat, float), 5), "b": np.round(np.asarray(lon, float), 5)})
    u = pts.drop_duplicates()
    return pts.merge(u.assign(h=[_h3.latlng_to_cell(a, b, res) for a, b in zip(u["a"], u["b"])]), on=["a", "b"], how="left")["h"].to_numpy()


def auto_res(lat, lon) -> int:
    """A size that suits the spread of the points: the whole US -> 4 (~22 km), a state -> 5 or 6, a city -> 7 or 8."""
    if len(lat) < 2:
        return 6
    lo0, lo1 = np.percentile(lon, [3, 97])
    la0, la1 = np.percentile(lat, [3, 97])
    span = max(lo1 - lo0, (la1 - la0) * 1.3)
    return 4 if span > 18 else 5 if span > 6 else 6 if span > 2 else 7 if span > 0.6 else 8


def hexagons(d: pd.DataFrame, aal_cols: list, res: int) -> pd.DataFrame:
    """One row per hexagon, largest TIV first: Hexagon (H3 id), Place, TIV, Locations, Accounts, Loss rate % TIV, % coarse geocode and the AAL columns."""
    if d.empty:
        return pd.DataFrame(columns=["Hexagon", "Place", "TIV", "Locations", "Accounts", *aal_cols, "Loss rate % TIV", "% coarse geocode"])
    t = d.assign(Hexagon=cell_ids(d["lat"], d["lon"], res), bad=d["TIV"].where(d["coarse"], 0.0))
    c = t.groupby("Hexagon", sort=False).agg(TIV=("TIV", "sum"), Locations=("TIV", "size"), Accounts=("account", "nunique"), bad=("bad", "sum"), **{a: (a, "sum") for a in aal_cols})
    top = t.groupby(["Hexagon", "place"], sort=False)["TIV"].sum().reset_index().sort_values("TIV", ascending=False, kind="mergesort").drop_duplicates("Hexagon").set_index("Hexagon")["place"]
    c.insert(0, "Place", top.reindex(c.index))
    known = c["TIV"].where(c["TIV"] > 0)
    c["Loss rate % TIV"], c["% coarse geocode"] = (c[aal_cols[-1]] / known * 100 if aal_cols else float("nan")), c.pop("bad") / known * 100
    return c.reset_index().sort_values("TIV", ascending=False, kind="mergesort").reset_index(drop=True)


# ---------------------------------------------------------------------------------------------- accumulation
def _unit(lat, lon):
    la, lo = np.radians(np.asarray(lat, float)), np.radians(np.asarray(lon, float))
    return np.stack([np.cos(la) * np.cos(lo), np.cos(la) * np.sin(lo), np.sin(la)], axis=1)


def _chord(km: float) -> float:
    return 2 * np.sin(km / R_KM / 2)


def _circle_sums(xyz: np.ndarray, w: np.ndarray, radius_km: float, chunk: int = 6_000_000, max_pairs: float = 3e8) -> tuple:
    """-> (for every point, the sum of w within radius_km; True when only some points were tried as centres). Points are put in cubic cells of the radius on the unit sphere, so only the 27 cells around each are looked at.
    When that is still more than max_pairs comparisons (a big radius over a dense city), one centre is tried per square of a twentieth of the radius - the point with the largest
    w. Every circle tried is still added up in full; the best centre can be missed by a twentieth of the radius. Points not tried get -1."""
    cell = np.floor(xyz / (radius_km / R_KM)).astype(np.int64)
    cell -= cell.min(axis=0) - 1
    dims = cell.max(axis=0) + 2

    def key(c):
        return (c[:, 0] * dims[1] + c[:, 1]) * dims[2] + c[:, 2]
    k = key(cell)
    order = np.argsort(k, kind="stable")
    ukeys, start, count = np.unique(k[order], return_index=True, return_counts=True)
    sums, lim = np.zeros(len(xyz)), _chord(radius_km) ** 2
    around = []
    for off in np.array([(i, j, m) for i in (-1, 0, 1) for j in (-1, 0, 1) for m in (-1, 0, 1)]):
        kk = key(cell + off)
        pos = np.clip(np.searchsorted(ukeys, kk), 0, len(ukeys) - 1)
        around.append((pos, ukeys[pos] == kk))
    tried = np.ones(len(xyz), bool)
    thin = sum(int(count[pos[hit]].sum()) for pos, hit in around) > max_pairs
    if thin:
        small = pd.DataFrame(np.floor(xyz / (radius_km / 20 / R_KM)).astype(np.int64)).assign(w=w)
        tried[:] = False
        tried[small.sort_values("w", ascending=False, kind="mergesort").drop_duplicates([0, 1, 2]).index] = True
    for pos, hit in around:
        q = np.flatnonzero(hit & tried)
        n = count[pos[q]]
        ends, lo = np.cumsum(n), 0
        while lo < len(q):
            hi = max(int(np.searchsorted(ends, (ends[lo - 1] if lo else 0) + chunk, side="right")), lo + 1)
            nn, s = n[lo:hi], start[pos[q[lo:hi]]]
            a = np.repeat(q[lo:hi], nn)
            b = order[np.repeat(s, nn) + np.arange(int(nn.sum())) - np.repeat(np.cumsum(nn) - nn, nn)]
            dd = xyz[a] - xyz[b]
            ok = np.einsum("ij,ij->i", dd, dd) <= lim
            sums += np.bincount(a[ok], weights=w[b[ok]], minlength=len(xyz))
            lo = hi
    return np.where(tried, sums, -1.0), thin


def accumulate(d: pd.DataFrame, radius_km: float, aal_col: str = "", top: int = 20, exclude_coarse: bool = False) -> pd.DataFrame:
    """The largest circles that do not overlap (centres at least two radii apart)."""
    cols = ["Rank", "Place", "TIV", "Locations", "Accounts", *([aal_col] if aal_col else []), "% coarse geocode", "lat", "lon"]
    x = d[~d["coarse"]].reset_index(drop=True) if exclude_coarse else d
    if x.empty:
        return pd.DataFrame(columns=cols)
    site, first = np.unique(np.round(x[["lat", "lon"]].to_numpy(), 6), axis=0, return_inverse=True)            # buildings at one point are one site
    first = np.asarray(first).ravel()
    xyz, w = _unit(site[:, 0], site[:, 1]), np.bincount(first, weights=x["TIV"], minlength=len(site))
    (sums, thin), rows, chosen = _circle_sums(xyz, w, radius_km), [], []
    free = np.ones(len(site), bool)
    for i in np.argsort(-sums, kind="stable"):
        if len(chosen) >= top or sums[i] <= 0:
            break
        if not free[i]:
            continue
        chosen.append(i)
        dist = ((xyz - xyz[i]) ** 2).sum(axis=1)
        free &= dist >= _chord(2 * radius_km) ** 2
        p = x[(dist <= _chord(radius_km) ** 2)[first]]
        tiv = float(p["TIV"].sum())
        rows.append({"Rank": len(chosen), "Place": p.groupby("place")["TIV"].sum().idxmax(), "TIV": tiv, "Locations": len(p), "Accounts": int(p["account"].nunique()),
                     **({aal_col: float(p[aal_col].sum())} if aal_col else {}), "% coarse geocode": float(p.loc[p["coarse"], "TIV"].sum() / tiv * 100), "lat": site[i, 0], "lon": site[i, 1]})
    out = pd.DataFrame(rows, columns=cols)
    out.attrs["thinned"] = thin
    return out
