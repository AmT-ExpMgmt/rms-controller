"""The 1-in-250 shared over accounts: against brute-force simulation, and end to end against a fake RMS."""
import json
from urllib.parse import parse_qs, urlparse

import numpy as np
import pandas as pd
import pytest
from test_accaal import FakeHttp, acct, loc, meta, pol

from rmsc import tail as T
from rmsc.http import Resp
from rmsc.riskdata import LOCATIONS, RiskData

N, ACCS = 50_000, ["10", "20", "30"]


def make_elt(seed=1, n=400):
    """Per-account ELT rows and the portfolio's, added up the way RMS does."""
    g = np.random.default_rng(seed)
    rows = {a: pd.DataFrame({"eventId": range(1, n + 1), "rate": 0.0002, "positionValue": g.lognormal(mu, 1.2, n), "stdDevI": 0.0, "stdDevC": 0.0, "expValue": 5e5})
            for a, mu in zip(ACCS, (9, 8, 6))}
    for d in rows.values():
        d["stdDevC"] = 0.5 * d["positionValue"]
        d["stdDevI"] = 0.2 * d["positionValue"]
    pf = T.tidy_elt(pd.concat(rows.values()))
    return rows, pf


def make_plt(seed=2):
    g = np.random.default_rng(seed)
    n = 12_000
    ev = pd.DataFrame({"periodId": g.integers(1, N + 1, n), "eventId": np.arange(1, n + 1)})
    return {a: ev.assign(positionValue=g.lognormal(mu, 1.3, n)) for a, mu in zip(ACCS, (9, 8, 6))}


def test_betainc_matches_scipy():
    sp = pytest.importorskip("scipy.special")
    g = np.random.default_rng(0)
    a, b, x = 10 ** g.uniform(-2, 4, 3000), 10 ** g.uniform(-2, 4, 3000), g.uniform(0, 1, 3000)
    assert np.abs(T.betainc(a, b, x) - sp.betainc(a, b, x)).max() < 1e-7
    assert T.betainc(2, 3, [0, 1]).tolist() == [0, 1]


def test_dlm_against_simulation():
    rows, pf = make_elt()
    t = T.DlmTail(pf, 250)
    c = T.EventCurve(pf)
    g = np.random.default_rng(3)
    lam, years = pf["rate"].sum(), 4_000_000
    k = g.poisson(lam, years)
    yr = np.repeat(np.arange(years), k)
    e = g.integers(0, len(pf), len(yr))
    loss = g.beta(c.a[e], c.b[e]) * c.top[e]
    best = np.zeros(years)
    np.maximum.at(best, yr, loss)
    top = np.sort(best)[::-1]
    m = years // 250
    assert t.pml == pytest.approx(top[m - 1], rel=0.015) and t.tvar == pytest.approx(top[:m].mean(), rel=0.015)
    hit = loss > t.pml                                                       # the events beyond the PML, shared by mean loss
    share = {a: (loss[hit] * (d["positionValue"].to_numpy() / pf["mean"].to_numpy())[e[hit]]).sum() / hit.sum() for a, d in rows.items()}
    got = {a: t.share(d) for a, d in rows.items()}
    for a in ACCS:
        assert got[a]["tvar"] == pytest.approx(share[a], rel=0.02)
    assert sum(v["tvar"] for v in got.values()) == pytest.approx(t.tvar) and sum(v["pml"] for v in got.values()) == pytest.approx(t.pml)


def test_dlm_without_uncertainty_is_plain_ranking():
    e = pd.DataFrame({"eventId": [1, 2, 3], "rate": [0.001, 0.002, 0.01], "mean": [900.0, 500.0, 100.0], "sd": 0.0, "exposed": 1e4})
    t = T.DlmTail(e, 250)                                                    # total rate 0.013: the 250 falls on the 100 event
    assert t.pml == pytest.approx(100, rel=1e-3)
    with pytest.raises(ValueError):
        T.DlmTail(e, 50)


@pytest.mark.parametrize("basis", ["OEP", "AEP"])
def test_hd_against_a_direct_count(basis):
    rows = make_plt()
    pf = T.tidy_plt(pd.concat(rows.values()))
    t = T.HdTail(pf, 250, basis, N)
    years = pf.groupby("period")["loss"].agg("max" if basis == "OEP" else "sum").sort_values(ascending=False)
    worst = years.index[:200]
    assert t.pml == years.iloc[199] and t.tvar == pytest.approx(years.iloc[:200].mean())
    got = {a: t.share(d) for a, d in rows.items()}
    d = rows["10"][rows["10"]["periodId"].isin(worst)]
    if basis == "OEP":
        big = pf.loc[pf.groupby("period")["loss"].idxmax(), "eventId"]
        d = d[d["eventId"].isin(big)]
    assert got["10"]["tvar"] == pytest.approx(d["positionValue"].sum() / 200)
    assert sum(v["tvar"] for v in got.values()) == pytest.approx(t.tvar) and sum(v["pml"] for v in got.values()) == pytest.approx(t.pml)
    assert sum(v["alone"] for v in got.values()) >= t.pml * 0.9


def test_hd_needs_years():
    pf = T.tidy_plt(make_plt()["10"])
    with pytest.raises(ValueError, match="number of simulated years"):
        T.HdTail(pf, 250, "OEP", None)
    assert T.HdTail(pf.assign(weight=1 / N), 250, "OEP", None).pml == T.HdTail(pf, 250, "OEP", N).pml
    with pytest.raises(ValueError, match="too few"):
        T.HdTail(pf, 250, "OEP", 200)


class Fake(FakeHttp):
    """Accounts 10 / 20 / 30, one location and one policy (id = account + 5) each. mode: where RMS keeps the event losses."""
    def __init__(self, rows, pf_rows, engine, mode, rms_250, fail=""):
        an = {"1": {"meta": {**meta("1", "Flood"), "engineType": engine, "appAnalysisId": 77}, "aal": [{"locationId": i, "aal": v} for i, v in ((1, 9.0), (2, 5.0), (3, 1.0))]}}
        e = {"name": "EDM_A", "accounts": [acct(int(a), "ACC" + a, 1000, 1) for a in ACCS], "locations": [loc(i, int(a), 1000) for i, a in enumerate(ACCS, 1)],
             "policies": [pol(int(a) + 5, int(a), "P" + a, "FL", 50) for a in ACCS]}
        super().__init__(an, {"1": e})
        self.rows, self.pf, self.mode, self.rms, self.failing = rows, pf_rows, mode, rms_250, fail

    def get(self, url, key, **kw):
        u = urlparse(url)
        q, last = parse_qs(u.query), u.path.split("/")[-1]
        ok = lambda b: Resp(200, json.dumps(b), {})                                      # noqa: E731
        if "/riskmodeler/v2/analyses/77" in url and last != "plt":
            return ok({"exposureId": 2})
        if last == "ep":
            return ok([{"epType": "OEP", "value": {"returnPeriods": [100, 250, 500], "positionValues": [1, self.rms, self.rms * 2]}}])
        if last not in ("elt", "plt"):
            return super().get(url, key, **kw)
        o, n = int(q["offset"][0]), int(q["limit"][0])
        lv, rid = q.get("exposureResourceType", ["PORTFOLIO"])[0], q.get("exposureResourceId", [""])[0]
        d, label = None, lv
        if lv == "PORTFOLIO":
            d = self.pf
        elif self.mode == "account" and lv == "ACCOUNT":
            d = self.rows[rid]
        elif self.mode == "policy" and lv == "POLICY" and rid not in ACCS:
            d = self.rows[str(int(rid) - 5)]
        elif self.mode == "policy_acc" and lv == "POLICY" and rid in ACCS:
            d = self.rows[rid]
        elif self.mode == "ignores_id" and lv == "POLICY":
            d = self.rows["10"]
        elif self.mode == "portfolio":
            d, label = self.pf, ""
        if self.failing and rid == self.failing and n > 5:
            return Resp(403, "forbidden", {})
        return ok([] if d is None else d.iloc[o:o + n].assign(exposureResourceType=label).to_dict("records"))


def drivers(mode, engine="HD", rms=None, fail="", **kw):
    LOCATIONS.forget()
    if engine == "HD":
        rows = make_plt()
        pf = pd.concat(rows.values()).groupby(["periodId", "eventId"], as_index=False)["positionValue"].sum().rename(columns={"periodId": "periodid", "eventId": "eventid", "positionValue": "perspvalue"})
        pf["simulationPeriods"] = N
        right = T.HdTail(T.tidy_plt(pf), 250, "OEP", N).pml
        pf = pf.assign(positionValue=pf["perspvalue"], periodId=pf["periodid"], eventId=pf["eventid"]).drop(columns=["perspvalue", "periodid", "eventid"])
    else:
        rows, p = make_elt()
        right = T.DlmTail(p, 250).pml
        pf = p.rename(columns={"mean": "positionValue", "sd": "stdDevC", "exposed": "expValue"}).assign(stdDevI=0.0)
    http = Fake(rows, pf, engine, mode, rms or right, fail)
    return T.tail_drivers(RiskData(http, "h", "k" * 20, "rg"), "1", **kw)


@pytest.mark.parametrize("engine", ["HD", "DLM"])
@pytest.mark.parametrize("mode", ["account", "policy", "policy_acc"])
def test_end_to_end_adds_up(mode, engine):
    r = drivers(mode, engine)
    assert not r["problem"] and not r["notes"] and r["route"] == T.ROUTES[mode]
    lb, d = T.labels(250), r["df"]
    assert d["Account Number"].tolist()[0] == "ACC10" and d[lb["pml%"]].sum() == pytest.approx(100) and d[lb["tvar%"]].sum() == pytest.approx(100)
    assert d[lb["cum"]].iloc[-1] == pytest.approx(100) and d["Blanket Premium"].tolist() == [50, 50, 50]
    assert len(T.summary_frame([r], 250)) == 1


def test_top_n_shows_what_is_missing():
    r = drivers("account", top_n=1)
    assert r["read"] == 1 and r["accounts"] == 3 and 30 < r["covered_pml"] < 95


@pytest.mark.parametrize("mode", ["none", "portfolio", "ignores_id"])
def test_no_usable_account_losses_stops_with_a_reason(mode):
    r = drivers(mode)
    assert "rerun" in r["problem"] and r["df"].empty


def test_disagreement_with_rms_is_flagged():
    r = drivers("account", rms=1.0)
    assert any("differs from RMS" in n for n in r["notes"])


def test_failed_account_is_blank_not_zero():
    r = drivers("account", fail="20")
    row = r["df"].set_index("Account Number").loc["ACC20"]
    assert pd.isna(row[T.labels(250)["pml"]]) and "Not read" in row["Note"] and r["read"] == 2


def test_dlm_aggregate_falls_back_and_rl_is_refused():
    assert "aggregate" in drivers("account", "DLM", basis="AEP")["notes"][0]
    assert "GU" in drivers("account", perspective="RL")["problem"]


def test_any_return_period_and_its_limits():
    small, big = drivers("account", rp=60), drivers("account", rp=5000)
    assert not small["problem"] and small["tolerance"] == T.TIE_BETWEEN_PCT and small["pml"] < big["pml"]
    assert any("simulated years lie beyond" in n for n in big["notes"]) and "between" in drivers("account", rp=1)["problem"]
    d = drivers("account", "DLM", rp=137)
    assert d["df"][T.labels(137)["pml%"]].sum() == pytest.approx(100)
