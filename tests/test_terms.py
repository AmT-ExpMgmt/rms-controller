"""Deductibles and sublimits under the dynamic layer: against direct counts and exact sums, and end to end against a fake RMS."""
import json
from urllib.parse import parse_qs, urlparse

import numpy as np
import pandas as pd
import pytest
from test_accaal import loc
from test_layer import read
from test_tail import N, Fake, make_plt

from rmsc import layer as Y
from rmsc import tail as T
from rmsc import terms as D
from rmsc.http import Resp
from rmsc.riskdata import LOCATIONS, RiskData

LA, SF, FL = (34.0, -118.2, "CA"), (37.8, -122.3, "CA"), (25.8, -80.2, "FL")


def sites(places, tiv=2e7, aal=None):
    return pd.DataFrame([{"site": str(i), "tiv": tiv, "state": p[2], "lat": p[0] + .05 * (i % 5), "lon": p[1], "aal": 1.0} for i, p in enumerate(places)]).assign(**({"aal": aal} if aal is not None else {}))


def world(places, hd=False, seed=1, n=1500, tiv=2e7, idio=1.0):
    """Events that hit one region each, site by site. -> a read, as read_one gives it."""
    g, s = np.random.default_rng(seed), sites(places, tiv)
    regions = [(p[0], p[1]) for p in places]
    names = list(dict.fromkeys(regions))
    rows = []
    for e in range(1, n + 1):
        here, size = names[g.integers(len(names))], g.lognormal(-3.2, 1.1)
        for i, p in enumerate(regions):
            if p == here:
                rows.append((e, str(i), min(tiv * size * g.lognormal(-idio ** 2 / 2, idio), .9 * tiv)))
    d = pd.DataFrame(rows, columns=["eventId", "site", "x"])
    if hd:
        per = pd.Series(g.integers(1, N + 1, n + 1))
        d = d.assign(period=d["eventId"].map(per), loss=d["x"], weight=1 / N)
        acc = d.groupby(["period", "eventId"], as_index=False).agg(loss=("loss", "sum"), weight=("weight", "max"))
        s["aal"] = s["site"].map(d.groupby("site")["loss"].sum() / N)
    else:
        d = d.assign(rate=2e-5, mean=d["x"], sd=.8 * d["x"], exposed=tiv)
        k = d.assign(v=d["sd"] ** 2).groupby("eventId", as_index=False).agg(rate=("rate", "max"), mean=("mean", "sum"), sd=("sd", "sum"), v=("v", "sum"), exposed=("exposed", "sum"))
        acc = k.assign(sd=np.sqrt(.4 * k["sd"] ** 2 + .6 * k["v"])).drop(columns="v")                 # between independent and fully tied
        s["aal"] = s["site"].map((d["rate"] * d["mean"]).groupby(d["site"]).sum())
    return read("1", "", acc, hd=hd, weight=1 / N if hd else 0.0, sites=s, site_rows=d.drop(columns="x"), site_why="")


def losses(r, t, **kw):
    return D.apply(Y.group([dict(r, **kw)])[0], {"1": t})[0]["losses"]


BIG = Y.Layer(1e12, 0)
FIVE = [LA] * 5


def test_the_words():
    assert not D.Terms() and D.Terms(.05, 2.5e5, 1e7, ("CA",)).text == "deductible 5% per site, at least 250k; sublimit 10m (CA)" and D.Terms(flat=1e6).text == "deductible flat 1m"


@pytest.mark.parametrize("t", [D.Terms(.05), D.Terms(.05, 3e6), D.Terms(.02, 0, 1e7), D.Terms(.05, 2e6, 4e6, ("CA",)), D.Terms(0, 1e6, 6e6)])
def test_hd_against_a_direct_count(t):
    r = world([LA] * 3 + [FL] * 3, hd=True)
    tiv, state, want = dict(zip(r["sites"]["site"], r["sites"]["tiv"])), dict(zip(r["sites"]["site"], r["sites"]["state"])), 0.0
    for _e, x in r["site_rows"].groupby(["period", "eventId"]):
        off = {s: min(v, t.pct * tiv[s]) for s, v in zip(x["site"], x["loss"])}
        gross, ded = x["loss"].sum(), sum(off.values())
        net = max(gross - max(ded, t.flat), 0)
        inside = sum(v - off[s] for s, v in zip(x["site"], x["loss"]) if not t.states or state[s] in t.states) * (net / (gross - ded) if gross > ded else 0)
        net -= max(inside - (t.sublimit or 1e99), 0)
        want += min(max(net - 2e6, 0), 5e6) / N
    assert losses(r, t).layer(Y.Layer(5e6, 2e6))["aal"] == pytest.approx(want)


def test_dlm_flat_terms_match_the_exact_sums():
    r = world(FIVE)
    m, lay = Y.DlmLosses(r["rows"]), Y.Layer(8e6, 2e6)
    a, b = losses(r, D.Terms(flat=1e6)).layer(lay), m.layer(Y.Layer(8e6, 2e6, 1, 1e6))
    c, d = losses(r, D.Terms(flat=1e6, sublimit=5e6)).layer(lay), m.layer(Y.Layer(3e6, 2e6, 1, 1e6))                      # 8m xs 2m under a 5m sublimit pays 3m at most
    for got, want in ((a, b), (c, d)):
        assert got["aal"] == pytest.approx(want["aal"], rel=.01) and got["sd"] == pytest.approx(want["sd"], rel=.01) and got["attach"] == pytest.approx(want["attach"], rel=.01)
        for rp in (50, 100, 250):
            assert got["oep"][rp] == pytest.approx(want["oep"][rp], rel=.02, abs=3e4) and got["aep"][rp] == pytest.approx(want["aep"][rp], rel=.02, abs=5e4)
    assert losses(r, D.Terms(flat=1e6)).layer(lay)["aal"] == a["aal"]                                                    # the same answer every time


def test_dlm_site_deductible_matches_the_exact_average():
    """E[max(loss - deductible, 0)] adds up over sites whatever ties them together, so the average is known exactly."""
    r = world(FIVE)
    c = T.EventCurve(r["site_rows"].reset_index(drop=True))
    want = float((c.rate * (c.loss_above(1e6) - 1e6 * c.above(1e6))).sum())
    got = losses(r, D.Terms(.05))
    assert got.aal == pytest.approx(want, rel=.01)
    raw = losses(r, D.Terms(1e-12))                                              # no terms to speak of: the account's own mean and spread must come back
    acc = r["rows"].sort_values("eventId")
    assert raw.loss.mean() == pytest.approx(acc["mean"].mean(), rel=.01) and np.median(raw.loss.std(1) / acc["sd"].to_numpy()) == pytest.approx(1, abs=.04)


@pytest.mark.parametrize("hd", [False, True])
@pytest.mark.parametrize("places", [[LA] * 8, [LA] * 4 + [SF] * 4 + [FL] * 4])
def test_the_estimate_is_near_the_exact_answer(hd, places):
    r = world(places, hd, n=6000 if hd else 1500)
    none, gross = {"site_rows": pd.DataFrame(), "site_why": "RMS has none"}, Y.group([dict(r)])[0][0]["losses"].layer(Y.Layer(2e7, 5e6))["aal"]
    for t in (D.Terms(.05), D.Terms(.05, 0, 1.5e7, ("CA",))):
        a, b = losses(r, t).layer(Y.Layer(2e7, 5e6))["aal"], losses(r, t, **none).layer(Y.Layer(2e7, 5e6))["aal"]
        assert a < gross and b < gross and b == pytest.approx(a, rel=.15), (gross, a, b)
    assert D.method(dict(r, **none), t) == "estimate" and "Estimate" in D.notes([dict(r, **none)], {"1": t})[0] and not D.notes([r], {"1": t})


def test_one_site_is_exact_without_site_losses():
    r = world([LA], hd=True)
    a, b = losses(r, D.Terms(.05)), losses(r, D.Terms(.05), site_rows=pd.DataFrame())
    assert a.aal == pytest.approx(b.aal) and D.method(dict(r, site_rows=pd.DataFrame()), D.Terms(.05)) == "exact"


def test_more_terms_never_cost_more():
    r = world([LA] * 4 + [FL] * 4)
    for x in ({}, {"site_rows": pd.DataFrame()}):
        a = [losses(r, D.Terms(p), **x).aal for p in (.001, .02, .05, .1)]
        assert a == sorted(a, reverse=True) and losses(r, D.Terms(.02, 0, 3e6), **x).aal < a[1] and losses(r, D.Terms(.02, 5e6), **x).aal < a[1]


def test_clusters_and_many_sites():
    assert list(D.clusters(sites([LA, LA, SF, FL]))) == [0, 0, 1, 2]
    assert list(D.clusters(sites([LA, SF, FL]).assign(lat=np.nan))) == [0, 0, 1]
    s = sites([LA] * 900)
    assert len(D._merge_small(s)) == D.MAX_PER_CLUSTER and D._merge_small(s)["tiv"].sum() == s["tiv"].sum()
    out = D.estimate(np.array([1e5, 1e12]), sites([LA, FL]), D.Terms(.05), np.random.default_rng(1))                     # a loss larger than all the sites together
    assert out[0] == 0 and out[1] == pytest.approx(1e12 - 2e6)


def test_fire_following_keeps_its_own_terms():
    """5% on the earthquake, nothing on the fire; the earthquake sublimit does not cut the fire."""
    eq = pd.DataFrame({"eventId": [1], "rate": [.01], "mean": [40.0], "sd": 0.0, "exposed": 1000.0})
    ff = eq.assign(mean=30.0)
    one = {"sites": sites([LA], tiv=200.0), "site_rows": pd.DataFrame(), "site_why": ""}
    grp, _ = Y.group([read("1", "", eq, **one), read("2", "FF", ff, **one)])
    m = D.apply(grp, {"1": D.Terms(.05, 0, 20.0)})[0]["losses"]
    assert m.aal == pytest.approx(.01 * (20 + 30))


class SiteFake(Fake):
    """Account 10 with three sites; its event losses by location when by_site."""
    def __init__(self, by_site, rows, pf):
        super().__init__(rows, pf, "HD", "policy", 1.0)
        g, d = np.random.default_rng(7), rows["10"]
        w = g.dirichlet([1, 1, 1], len(d))
        self.by_site = {str(k): d.assign(positionValue=d["positionValue"] * w[:, j]) for j, k in enumerate((1, 4, 5))} if by_site else {}
        true = {a: x["positionValue"].sum() / N for a, x in rows.items()}
        self.analyses["1"]["aal"] = [{"locationId": k, "aal": true["10"] * w[:, j].mean()} for j, k in enumerate((1, 4, 5))] + [{"locationId": 2, "aal": true["20"]}, {"locationId": 3, "aal": true["30"]}]
        self.edms["1"]["locations"] += [loc(4, 10, 1000), loc(5, 10, 1000)]
        if by_site:                                                             # the location AAL agrees with the event losses
            for x in self.analyses["1"]["aal"][:3]:
                x["aal"] = self.by_site[str(x["locationId"])]["positionValue"].sum() / N

    def get(self, url, key, **kw):
        q = parse_qs(urlparse(url).query)
        rid = q.get("exposureResourceId", [""])[0]
        if q.get("exposureResourceType", [""])[0] == "LOCATION" and rid in self.by_site:
            o, n = int(q["offset"][0]), int(q["limit"][0])
            return Resp(200, json.dumps(self.by_site[rid].iloc[o:o + n].assign(exposureResourceType="LOCATION").to_dict("records")), {})
        return super().get(url, key, **kw)


@pytest.mark.parametrize("by_site", [True, False])
def test_end_to_end(by_site):
    LOCATIONS.forget()
    rows = make_plt()
    pf = pd.concat(rows.values()).groupby(["periodId", "eventId"], as_index=False)["positionValue"].sum().assign(simulationPeriods=N)
    r = Y.read_one(RiskData(SiteFake(by_site, rows, pf), "h", "k" * 20, "rg"), "1", "ACC10")
    assert not r["problem"] and not r["notes"] and len(r["sites"]) == 3 and r["sites"]["tiv"].tolist() == [1000] * 3
    assert D.method(r, D.Terms(.05)) == ("exact" if by_site else "estimate") and ("no event losses by location" in r["site_why"]) != by_site
    before = Y.results(Y.group([dict(r)])[0], [Y.Layer(3e4, 1e4)])
    now = Y.results(D.apply(Y.group([dict(r)])[0], {"1": D.Terms(5.0)}), [Y.Layer(3e4, 1e4)], None, before)["table"].iloc[0]       # 500% of a tiny TIV
    assert 0 < now["Average loss"] < now["Average loss, no terms"] == before["table"]["Average loss"].iloc[0]


def test_curves_after_terms():
    r = world([LA] * 4 + [FL] * 4)
    m = losses(r, D.Terms(1e-12))
    xs = np.geomspace(1e4, 5e7, 30)
    direct = np.array([1 - np.exp(-(m.rate[:, None] / m.n * (m.loss > x)).sum()) for x in xs])
    assert m.exceed(xs) == pytest.approx(direct)
    grp = Y.group([dict(r)])[0]
    f = Y.ep_frames(grp, D.apply(grp, {"1": D.Terms(.05)}))["Earthquake"].pivot(index="Return period", columns="Curve", values="Loss")
    assert (f["After terms"] <= f["Before terms"] * 1.02).all() and f["After terms"].loc[250] < .95 * f["Before terms"].loc[250]
    for x in (Y.DlmLosses(r["rows"]), m):                                         # the grid the all-perils curve is made from agrees with the layer's own curve
        y = x.layer(Y.Layer(2e7, 5e6), Y.CURVE_RPS)
        f = -np.log1p(-y["beyond"])
        assert [Y.steps_at(f, k) * 2e5 for k in (100, 250, 500)] == pytest.approx([y["oep"][k] for k in (100, 250, 500)], rel=.02, abs=2e5)
