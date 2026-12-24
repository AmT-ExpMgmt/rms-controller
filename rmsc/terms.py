"""Deductibles and sublimits for the dynamic layer: an account's event losses -> the same losses after its policy terms, ready for a layer.

THE ORDER, for every event of one peril:
    1. site deductible     a % of each site's value (TIV), taken off that site's own loss - never more than the loss
    2. minimum             the deductibles of all the sites together are at least this amount per event (with no %, it is a plain flat deductible)
    3. sublimit            what is left is cut at the sublimit, for all sites or only those in the chosen states
    4. fire following / surge, after terms of their own, are added to their main peril; then the layer (layer.py).

WHY SITES MATTER.  5% per site is not 5% of the account: an event that hits one building of twenty erodes one deductible, not twenty. So a % needs each event's loss BY SITE.
    exact       RMS saved event losses by location: each site's loss is used. DLM: every site's beta distribution is sampled, tied together so that the account's own
                standard deviation in that event is met. HD: the simulated losses as they are.
    one site    the account's loss is the site's loss: also exact.
    estimate    RMS has them by account only. Each event is given to ONE cluster of sites (sites within 150 km of each other), as often as the cluster's share of the
                average loss, and shared out unevenly inside it in proportion to the sites' average losses. That is an assumption, not the model, and the screen says so.
A flat deductible or a sublimit over all sites does not need the sites, so it is never an estimate.

DLM results come from samples (fixed seed, so the same terms always give the same answer); without terms layer.py's exact sums are used."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from typing import Optional

import numpy as np
import pandas as pd

from . import locaal as L
from .config import redact
from .layer import RPS, STEPS, DlmLosses, HdLosses, Layer, empty_result, merge, short, whole_year
from .levels import YES, figures, judge
from .riskdata import as_list, fetch_pages
from .tail import PAGE, tidy_elt, tidy_plt

DRAWS, MIN_SAMPLES, MAX_SAMPLES = 15_000_000, 10, 400
MAX_SITES, MAX_SITE_ROWS = 400, 3_000_000                                   # more sites than this are not read one by one
CLUSTER_KM, MAX_PER_CLUSTER, COVER_PCT = 150.0, 200, 2.0


@dataclass(frozen=True)
class Terms:
    pct: float = 0.0                                                          # of each site's value, 0.05 = 5%
    flat: float = 0.0                                                         # minimum per event, or a flat deductible when pct is 0
    sublimit: Optional[float] = None
    states: tuple = ()                                                        # the sublimit covers only these; () = every site

    def __bool__(self) -> bool:
        return bool(self.pct or self.flat or self.sublimit)

    @property
    def by_site(self) -> bool:
        return self.pct > 0 or bool(self.sublimit and self.states)

    @property
    def text(self) -> str:
        ded = f"{self.pct * 100:g}% per site" + (f", at least {short(self.flat)}" if self.flat else "") if self.pct else f"flat {short(self.flat)}" if self.flat else ""
        sub = f"sublimit {short(self.sublimit)}" + (f" ({', '.join(self.states)})" if self.states else "") if self.sublimit else ""
        return "; ".join(x for x in (f"deductible {ded}" if ded else "", sub) if x)


# ---------------------------------------------------------------------------------------------- the sites and their event losses
def site_table(loc: pd.DataFrame, accounts: list, cols: list) -> pd.DataFrame:
    """The account's sites with a loss: site, tiv, state, lat, lon, aal."""
    d = loc[loc["Account ID"].isin(accounts)]

    def num(c):
        return pd.to_numeric(d[c], errors="coerce") if c in d.columns else pd.Series(np.nan, index=d.index)
    out = pd.DataFrame({"site": d["Location ID"].astype(str), "tiv": num("TIV"), "state": d["State"].astype(str).str.strip().str.upper() if "State" in d.columns else "", "lat": num("Latitude"), "lon": num("Longitude"),
                        "aal": sum((pd.to_numeric(d[c], errors="coerce").fillna(0) for c in cols), pd.Series(0.0, index=d.index))})
    return out[out["aal"] > 0].sort_values("aal", ascending=False, kind="mergesort").reset_index(drop=True)


def read_sites(rd, reader, sites: pd.DataFrame, hd: bool, whole: tuple, account_aal: float, weight: float, say) -> tuple:
    """Every site's event losses. -> (tidy rows with a 'site' column, '' or why they cannot be used)."""
    none = pd.DataFrame()
    if len(sites) > MAX_SITES:
        return none, f"the account has {len(sites):,} sites, more than the {MAX_SITES} that are read one by one"
    ids, tidy = list(sites["site"]), tidy_plt if hd else tidy_elt
    seen = []
    for s in ids[:2]:                                                         # two sites first: is this level there, and does RMS tell them apart?
        r = rd.http.get(f"{reader._url('LOCATION', s)}&limit=5&offset=0", rd.key)
        v, why = judge("events", "LOCATION", r, whole)
        if v != YES:
            return none, f"RMS holds no event losses by location ({redact(why, rd.key)})"
        seen.append(figures("events", [x for x in as_list(r.json()) if isinstance(x, dict)]))
    if len(seen) == 2 and seen[0] == seen[1]:
        return none, "RMS sent the same losses for different locations"

    def one(s):
        def page(offset, size):
            r = rd.http.get(f"{reader._url('LOCATION', s)}&limit={size}&offset={offset}", rd.key)
            return (200, [], "") if r.status in (204, 404) else (r.status, as_list(r.json()) if r.status == 200 else [], r.text)
        rows, err, cut = fetch_pages(page, PAGE, MAX_SITE_ROWS, 1)
        return pd.DataFrame(rows), err or ("too many rows" if cut else "")
    parts, n = [], 0
    pool = ThreadPoolExecutor(max_workers=6)
    try:
        futs = {pool.submit(one, s): s for s in ids}
        for k, f in enumerate(as_completed(futs), 1):
            rows, err = f.result()
            if err:
                return none, f"the event losses of location {futs[f]} could not be read ({redact(err, rd.key)[:120]})"
            t = tidy(rows)
            n += len(t)
            if n > MAX_SITE_ROWS:
                return none, f"the sites have more than {MAX_SITE_ROWS:,} event losses"
            parts.append(t.assign(site=futs[f]))
            say(k / len(ids), f"{k:,} of {len(ids):,} sites read")
    finally:
        pool.shutdown(wait=False, cancel_futures=True)
    out = pd.concat([p for p in parts if len(p)], ignore_index=True) if any(len(p) for p in parts) else none
    if out.empty:
        return none, "RMS sent no event losses for the sites"
    aal = float(out["loss"].sum() * weight if hd else (out["rate"] * out["mean"]).sum())
    if abs(aal / account_aal - 1) * 100 > COVER_PCT:
        return none, f"the sites' event losses add up to {aal:,.0f} a year and the account's to {account_aal:,.0f}"
    return out, ""


def clusters(sites: pd.DataFrame, km: float = CLUSTER_KM) -> np.ndarray:
    """A cluster number per site: sites joined by steps of at most km. Without coordinates: by state."""
    lat, lon = np.radians(sites["lat"].to_numpy(float)), np.radians(sites["lon"].to_numpy(float))
    ok = np.isfinite(lat) & np.isfinite(lon) & ((lat != 0) | (lon != 0))
    if not ok.all():
        return pd.factorize(sites["state"])[0]
    xyz = np.c_[np.cos(lat) * np.cos(lon), np.cos(lat) * np.sin(lon), np.sin(lat)]
    near, out, k = np.cos(km / 6371.0), np.full(len(sites), -1), 0
    for i in range(len(sites)):
        if out[i] < 0:
            out[i], todo = k, [i]
            while todo:
                j = todo.pop()
                new = np.flatnonzero((out < 0) & (xyz @ xyz[j] >= near))
                out[new] = k
                todo += list(new)
            k += 1
    return out


# ---------------------------------------------------------------------------------------------- terms on losses
def after(loss, ded_sum, region_net, t: Terms):
    """An event's loss, the site deductibles it eroded and the net loss of the sublimited sites -> its loss after all the terms."""
    net = np.maximum(loss - np.maximum(ded_sum, t.flat), 0)
    if t.sublimit:
        before = loss - ded_sum
        part = net if region_net is None else region_net * np.divide(net, before, out=np.zeros_like(net), where=before > 0)      # a minimum bites into every site alike
        net = net - np.maximum(part - t.sublimit, 0)
    return net


def _merge_small(s: pd.DataFrame) -> pd.DataFrame:
    """A cluster of very many sites -> 200 groups of similar sites (same state, similar loss rate), so the estimate stays quick."""
    if len(s) <= MAX_PER_CLUSTER:
        return s
    s = s.assign(r=s["aal"] / s["tiv"]).sort_values(["state", "r"]).reset_index(drop=True)
    return s.groupby([s["state"], s.index * MAX_PER_CLUSTER // len(s)], as_index=False).agg(state=("state", "first"), tiv=("tiv", "sum"), aal=("aal", "sum"))


def estimate(loss: np.ndarray, sites: pd.DataFrame, t: Terms, g) -> np.ndarray:
    """Account losses (any number of them) -> after terms, with each loss placed on one cluster of sites (see the top of the file)."""
    sites = sites.assign(tiv=sites["tiv"].fillna(0).clip(lower=0))
    cl = clusters(sites)
    parts = [_merge_small(p) for _k, p in sites.groupby(cl, sort=True)]
    share, room = np.array([p["aal"].sum() for p in parts]), np.array([p["tiv"].sum() if (p["tiv"] > 0).all() else np.inf for p in parts])
    order = np.argsort(-room, kind="mergesort")                                 # largest first: a loss fits in the first few clusters, or in none
    cum, fits = np.cumsum(share[order]), np.searchsorted(-room[order], -loss, side="right")
    where = np.searchsorted(cum, g.random(len(loss)) * np.where(fits > 0, cum[np.maximum(fits, 1) - 1], 0), side="right")
    pick = np.where(fits > 0, order[np.minimum(where, np.maximum(fits, 1) - 1)], -1)
    out = np.zeros(len(loss))
    for k in np.unique(pick):
        p = _merge_small(sites) if k < 0 else parts[k]                         # larger than any one cluster: over all the sites
        w, tiv, inside = p["aal"].to_numpy(float), p["tiv"].to_numpy(float), p["state"].isin(t.states).to_numpy() if t.states else None
        cap, ded = np.where(tiv > 0, tiv, np.inf), t.pct * tiv
        rows, size = np.flatnonzero(pick == k), max(1, 4_000_000 // len(p))
        for a in range(0, len(rows), size):
            i = rows[a:a + size]
            u = w * (g.standard_exponential((len(i), len(p))) if len(p) > 1 else 1.0)
            each = np.minimum(loss[i, None] * u / np.broadcast_to(u, (len(i), len(p))).sum(1, keepdims=True), cap)           # what does not fit stays in the total, without a deductible
            off = np.minimum(each, ded)
            out[i] = after(loss[i], off.sum(1), ((each - off) * inside).sum(1) if inside is not None else None, t)
    return out


def _betas(rows: pd.DataFrame, target: np.ndarray, first: np.ndarray, n: int, g) -> np.ndarray:
    """n samples of every row's beta distribution. Rows of one event (first = where each event starts) move together just enough to give the event the standard deviation RMS has for the account."""
    c = DlmLosses(rows).curve
    x = np.sort(g.beta(np.where(c.fixed, 1.0, c.a)[:, None], np.where(c.fixed, 1.0, c.b)[:, None], (len(rows), n)), axis=1) * c.top[:, None]
    x = np.where(c.fixed[:, None], c.mean[:, None], x)
    size, sd = np.diff(np.append(first, len(rows))), rows["sd"].to_numpy(float)
    alone, tied = np.add.reduceat(sd ** 2, first), np.add.reduceat(sd, first) ** 2
    rho = np.clip(np.divide(target ** 2 - alone, tied - alone, out=np.ones_like(alone), where=tied - alone > 1e-9 * tied), 0, 1)
    z = np.repeat(np.sqrt(rho), size)[:, None] * np.repeat(g.standard_normal((len(first), n)), size, axis=0) + np.repeat(np.sqrt(1 - rho), size)[:, None] * g.standard_normal((len(rows), n))
    return np.take_along_axis(x, np.argsort(np.argsort(z, axis=1), axis=1), axis=1)


def _exact(r: dict) -> bool:
    return len(r["site_rows"]) > 0


def method(r: dict, t: Terms) -> str:
    return "" if not t else "exact" if not t.by_site or _exact(r) or len(r["sites"]) == 1 else "estimate"


def dlm_points(r: dict, t: Terms, n: int, g) -> tuple:
    """-> (event ids, rates, loss before terms, loss after terms); the last two are events x n."""
    acc = r["rows"][(r["rows"]["rate"] > 0) & (r["rows"]["mean"] > 0)].sort_values("eventId").reset_index(drop=True)
    if t.by_site and _exact(r):
        rows = r["site_rows"].sort_values(["eventId", "site"], kind="mergesort").reset_index(drop=True)
        rows = rows[(rows["rate"] > 0) & (rows["mean"] > 0)].reset_index(drop=True)
        ids, first = np.unique(rows["eventId"].to_numpy(), return_index=True)
        info = r["sites"].set_index("site")
        ded = t.pct * rows["site"].map(info["tiv"]).fillna(0).to_numpy(float)[:, None]
        rate, target = acc.set_index("eventId")["rate"].reindex(ids), acc.set_index("eventId")["sd"].reindex(ids).fillna(0).to_numpy(float)
        rate = rate.fillna(pd.Series(rows["rate"].to_numpy()[first], index=ids)).to_numpy(float)
        inside = rows["site"].map(info["state"]).isin(t.states).to_numpy()[:, None] if t.states else None
        gross, net, step = [], [], max(1, 2_000_000 // n)
        cuts = [0]                                                               # whole events at a time, about 2m samples each
        for k in range(1, len(first)):
            if first[k] - first[cuts[-1]] >= step:
                cuts.append(k)
        for a, b in zip(cuts, [*cuts[1:], len(first)]):
            lo, hi = first[a], first[b] if b < len(first) else len(rows)
            f, x = first[a:b] - lo, _betas(rows.iloc[lo:hi].reset_index(drop=True), target[a:b], first[a:b] - lo, n, g)
            off = np.minimum(x, ded[lo:hi])
            tot, d = np.add.reduceat(x, f, axis=0), np.add.reduceat(off, f, axis=0)
            gross.append(tot)
            net.append(after(tot, d, np.add.reduceat((x - off) * inside[lo:hi], f, axis=0) if inside is not None else None, t))
        return ids, rate, np.concatenate(gross), np.concatenate(net)
    x = _betas(acc, acc["sd"].to_numpy(float), np.arange(len(acc)), n, g)
    if t.by_site:
        net = estimate(x.ravel(), r["sites"], t, g).reshape(x.shape)
    else:
        net = after(x, np.zeros_like(x), None, t)
    return acc["eventId"].to_numpy(), acc["rate"].to_numpy(float), x, net


def hd_net(r: dict, t: Terms, g) -> pd.DataFrame:
    """-> period, eventId, loss (after terms), weight."""
    p = r["rows"]
    if t.by_site and _exact(r):
        s, info = r["site_rows"], r["sites"].set_index("site")
        off = np.minimum(s["loss"], t.pct * s["site"].map(info["tiv"]).fillna(0))
        d = s.assign(off=off, part=(s["loss"] - off) * (s["site"].map(info["state"]).isin(t.states) if t.states else 1))
        p = d.groupby(["period", "eventId"], as_index=False).agg(loss=("loss", "sum"), off=("off", "sum"), part=("part", "sum"), weight=("weight", "max"))
        net = after(p["loss"].to_numpy(float), p["off"].to_numpy(float), p["part"].to_numpy(float) if t.states else None, t)
    elif t.by_site:
        net = estimate(p["loss"].to_numpy(float), r["sites"], t, g)
    else:
        net = after(p["loss"].to_numpy(float), np.zeros(len(p)), None, t)
    out = p[["period", "eventId", "weight"]].assign(loss=net)
    return out[out["loss"] > 0]


# ---------------------------------------------------------------------------------------------- losses after terms
class SampledLosses:
    """DLM events as equally likely samples: events x n losses after terms."""
    kind = "DLM"

    def __init__(self, ids: np.ndarray, rate: np.ndarray, loss: np.ndarray, before: np.ndarray):
        self.ids, self.rate, self.loss, self.before, self.n = ids, rate, loss, before, loss.shape[1]
        self.aal = float((rate * loss.mean(1)).sum())
        self.most = float(loss.max()) if loss.size else 0.0

    def exceed(self, xs) -> np.ndarray:
        edges = np.append(np.asarray(xs, float), np.inf)                            # each sample counted at the last x it is above
        at = np.searchsorted(edges, self.loss.ravel(), side="left")
        w = np.bincount(at, np.repeat(self.rate / self.n, self.n), len(edges) + 1)
        return -np.expm1(-(np.cumsum(w[::-1])[::-1][1:len(edges)]))

    def layer(self, t: Layer, rps=RPS) -> dict:
        out, a = empty_result(rps), t.deductible + t.excess
        paid = np.clip(self.loss - a, 0, t.limit)
        each, w = paid.mean(1), np.broadcast_to((self.rate / self.n)[:, None], paid.shape)
        hit = paid > 0
        if not hit.any():
            return out
        y, wy = paid[hit], w[hit]
        order = np.argsort(-y, kind="mergesort")
        ys, often = y[order], np.cumsum(wy[order])
        out["attach"], out["exhaust"] = -np.expm1(-often[-1]), -np.expm1(-float(wy[y >= t.limit * (1 - 1e-9)].sum()))
        for r in rps:
            k = int(np.searchsorted(often, -np.log1p(-1 / r)))
            out["oep"][r] = t.share * float(ys[k]) if k < len(ys) else 0.0
        h = t.limit / STEPS
        above = np.append(0.0, often)[np.searchsorted(-ys, -np.arange(STEPS) * h, side="left")]                                    # how often the layer pays more than j steps
        out["beyond"] = np.append(-np.expm1(-above), out["exhaust"])
        cell = np.minimum((y / h).astype(int), STEPS - 1)                          # each loss split over its two nearest grid points, which keeps the mean
        up = y / h - cell
        mass = np.bincount(cell, wy * (1 - up), STEPS + 1) + np.bincount(cell + 1, wy * up, STEPS + 1)
        mass[0] = 0.0
        whole_year(out, mass, h, t, rps, float((self.rate * each).sum()))
        some = each > 0
        out["events"] = pd.DataFrame({"Event ID": self.ids[some].astype("int64"), "Annual rate": self.rate[some], "Loss before the layer (mean)": self.loss.mean(1)[some], "Expected layer loss": t.share * each[some]})
        return out


def samples_for(reads: list, terms: dict) -> int:
    rows = sum(len(r["site_rows"]) if terms[r["Analysis ID"]].by_site and _exact(r) else len(r["rows"]) * (min(len(r["sites"]), MAX_PER_CLUSTER) if terms[r["Analysis ID"]].by_site else 1) for r in reads)
    return int(np.clip(DRAWS // max(rows, 1), MIN_SAMPLES, MAX_SAMPLES))


def apply(groups: list, terms: dict) -> list:
    """The groups of layer.group() with each analysis's terms taken off. terms = {analysis ID: Terms}. A group without terms keeps its exact losses."""
    out = []
    for grp in groups:
        reads, g = grp["reads"], np.random.default_rng(20)
        own = {r["Analysis ID"]: terms.get(r["Analysis ID"]) or Terms() for r in reads}
        if not any(own.values()):
            out.append(grp)
        elif reads[0]["hd"]:
            out.append({**grp, "losses": HdLosses(merge([hd_net(r, own[r["Analysis ID"]], g) for r in reads], True), reads[0]["weight"])})
        else:
            n = samples_for(reads, own)
            parts = [dlm_points(r, own[r["Analysis ID"]], n, g) for r in reads]
            ids = np.unique(np.concatenate([p[0] for p in parts]))
            rate, x, net = np.zeros(len(ids)), np.zeros((len(ids), n)), np.zeros((len(ids), n))
            for i, rt, before, after_ in parts:                                  # in one event, a bad earthquake goes with a bad fire: samples are paired in order of size
                at = np.searchsorted(ids, i)
                if len(parts) > 1:
                    o = np.argsort(before, axis=1, kind="stable")
                    before, after_ = np.take_along_axis(before, o, axis=1), np.take_along_axis(after_, o, axis=1)
                rate[at] = np.maximum(rate[at], rt)
                x[at] += before
                net[at] += after_
            out.append({**grp, "losses": SampledLosses(ids, rate, net, x)})
    return out


def notes(reads: list, terms: dict) -> list:
    """What is an estimate, and why."""
    out = []
    for r in reads:
        t = terms.get(r["Analysis ID"]) or Terms()
        if method(r, t) == "estimate":
            out.append(f"**Estimate:** {' '.join(x for x in (r['Peril'], r['tag']) if x)} {'site deductible' if t.pct else 'sublimit by state'}. RMS has no losses by location for this, so it could be up to 30% too low.")
        no_tiv = int((r["sites"]["tiv"].fillna(0) <= 0).sum()) if t.pct else 0
        if no_tiv:
            out.append(f"{no_tiv:,} site(s) have no TIV, so no % deductible for them.")
    return out
