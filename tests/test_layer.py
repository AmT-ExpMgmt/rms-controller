"""Dynamic layer: the sums against brute-force simulation, what may be typed, and end to end against a fake RMS."""
import numpy as np
import pandas as pd
import pytest
from test_tail import N, Fake, make_elt, make_plt

from rmsc import layer as Y
from rmsc import tail as T
from rmsc.riskdata import LOCATIONS, RiskData


@pytest.mark.parametrize("text,want", [
    ("15m xs 10m", (15e6, 10e6, 1, 0, None, None)), ("15 x 10", (15e6, 10e6, 1, 0, None, None)), ("$15,000,000 xs $10,000,000", (15e6, 10e6, 1, 0, None, None)),
    ("25% of 15M XS 10M", (15e6, 10e6, .25, 0, None, None)), ("15m xs 10m, 40% share, ded 2.5m, agg 15m, prem 400k", (15e6, 10e6, .4, 2.5e6, 15e6, 4e5)), ("7.5m po 15m xs 10m", (15e6, 10e6, .5, 0, None, None)),
    ("25m primary", (25e6, 0, 1, 0, None, None)), ("primary 25m", (25e6, 0, 1, 0, None, None)), ("0.5bn xs 250m", (5e8, 2.5e8, 1, 0, None, None)), ("2.5m deductible 10m xs 0", (10e6, 0, 1, 2.5e6, None, None)),
    ("10m excess of 500k premium: 75,000", (10e6, 5e5, 1, 0, None, 75000)), ("USD 15mm xs 10mm", (15e6, 10e6, 1, 0, None, None)),
    ("15m xs 10m 2.5m ded 400k prem", (15e6, 10e6, 1, 2.5e6, None, 4e5)), ("15m xs 10m prem 400k ded 2.5m 25%", (15e6, 10e6, .25, 2.5e6, None, 4e5)), ("25m primary 40% ded 5m agg 25m prem 500k", (25e6, 0, .4, 5e6, 25e6, 5e5)),
    ("12.5% share of 15m xs 10m", (15e6, 10e6, .125, 0, None, None)), ("40% 15m xs 10m", (15e6, 10e6, .4, 0, None, None)), ("ded 1m 15m xs 10m", (15e6, 10e6, 1, 1e6, None, None))])
def test_typing(text, want):
    t = Y.parse_layer(text)
    assert (t.limit, t.excess, t.share, t.deductible, t.annual, t.premium) == want


@pytest.mark.parametrize("text", ["hello", "15m", "0 xs 10m", "150% 15m xs 10m", "15m xs 10m agg 5m", "15m xs 10m banana", "xs 10m", "15m xs 10m xs 5m", "7.5m po 15m xs 10m 25%", "15m xs 10m ded 1m ded 2m", "15m xs 10m 5m", "15m xs 10m ded"])
def test_typing_mistakes_are_said(text):
    out, bad = Y.parse_layers(text + "\n\n15m xs 10m")
    assert len(out) == 1 and len(bad) == 1


LAYERS = [Y.Layer(30_000, 10_000), Y.Layer(20_000, 0, .5, 5_000), Y.Layer(30_000, 10_000, 1, 0, 30_000)]


@pytest.mark.parametrize("busy", [1, 40])                                    # a rare peril, and one with several losses a year
def test_dlm_against_simulation(busy):
    e = T.tidy_elt(make_elt()[0]["10"]).assign(rate=lambda x: x["rate"] * busy)
    m = Y.DlmLosses(e)
    c, g, years = m.curve, np.random.default_rng(5), 1_500_000
    yr = np.repeat(np.arange(years), g.poisson(e["rate"].sum(), years))
    k = g.integers(0, len(e), len(yr))
    loss = g.beta(c.a[k], c.b[k]) * c.top[k]
    for t in LAYERS:
        paid = np.clip(loss - t.deductible - t.excess, 0, t.limit) * t.share
        s, big = np.bincount(yr, paid, years), np.zeros(years)
        np.maximum.at(big, yr, paid)
        s = np.minimum(s, t.annual) if t.annual else s
        r = m.layer(t)
        assert r["aal"] == pytest.approx(s.mean(), rel=0.02) and r["sd"] == pytest.approx(s.std(), rel=0.02)
        assert r["attach"] == pytest.approx((big > 0).mean(), rel=0.02) and r["exhaust"] == pytest.approx((big >= t.limit * t.share * .999999).mean(), rel=0.05)
        for rp in (25, 100, 250):
            top = np.sort(big)[::-1][years // rp - 1], np.sort(s)[::-1][years // rp - 1]
            assert r["oep"][rp] == pytest.approx(top[0], rel=0.03, abs=60) and r["aep"][rp] == pytest.approx(top[1], rel=0.03, abs=60)


def test_uncertainty_matters():
    """An event of 9 on average still reaches an excess of 10 some of the time: mean losses alone would say nothing is paid."""
    e = pd.DataFrame({"eventId": [1], "rate": [.01], "mean": [9e6], "sd": [4e6], "exposed": [1e8]})
    r = Y.DlmLosses(e).layer(Y.Layer(15e6, 10e6))
    assert r["aal"] > 1000 and Y.DlmLosses(e.assign(sd=0.0)).layer(Y.Layer(15e6, 10e6))["aal"] == 0


def test_layers_add_up_to_the_ground_up_loss():
    m, h = Y.DlmLosses(T.tidy_elt(make_elt()[0]["10"])), Y.HdLosses(T.tidy_plt(make_plt()["10"]), 1 / N)
    for x in (m, h):
        parts = [x.layer(t)["aal"] for t in (Y.Layer(1e4, 0), Y.Layer(2e4, 1e4), Y.Layer(1e9, 3e4))]
        assert sum(parts) == pytest.approx(x.aal, rel=1e-6)
        assert x.layer(Y.Layer(1e6, 1e12))["aal"] == 0


@pytest.mark.parametrize("t", LAYERS)
def test_hd_against_a_direct_count(t):
    p = T.tidy_plt(make_plt()["10"])
    r = Y.HdLosses(p, 1 / N).layer(t)
    y = np.zeros(N + 1), np.zeros(N + 1)
    for per, x in zip(p["period"].astype(int), p["loss"]):
        v = min(max(x - t.deductible - t.excess, 0), t.limit) * t.share
        y[0][per], y[1][per] = max(y[0][per], v), y[1][per] + v
    s = np.minimum(y[1], t.annual * t.share) if t.annual else y[1]
    assert r["aal"] == pytest.approx(s.sum() / N) and r["attach"] == pytest.approx((y[0] > 0).sum() / N) and r["sd"] == pytest.approx(s.std(), rel=1e-3)
    assert r["oep"][250] == pytest.approx(np.sort(y[0])[::-1][199]) and r["aep"][250] == pytest.approx(np.sort(s)[::-1][199])


def rd(engine="HD", mode="policy", change=None):
    LOCATIONS.forget()                                                       # other tests use the same host and EDM ID
    rows = make_plt() if engine == "HD" else make_elt()[0]
    pf = (pd.concat(rows.values()).groupby(["periodId", "eventId"], as_index=False)["positionValue"].sum().assign(simulationPeriods=N) if engine == "HD"
          else pd.concat(rows.values()).groupby("eventId", as_index=False).agg({"rate": "max", "positionValue": "sum", "stdDevI": "sum", "stdDevC": "sum", "expValue": "sum"}))
    f = Fake(rows, pf, engine, mode, 1.0)
    true = {a: (d["positionValue"].sum() / N if engine == "HD" else (d["rate"] * d["positionValue"]).sum()) for a, d in rows.items()}
    f.analyses["1"]["aal"] = [{"locationId": i, "aal": true[a]} for i, a in enumerate(rows, 1)]
    if change:
        change(f)
    return RiskData(f, "h", "k" * 20, "rg"), rows


@pytest.mark.parametrize("engine", ["HD", "DLM"])
@pytest.mark.parametrize("mode", ["policy", "account", "policy_acc"])
def test_end_to_end(engine, mode):
    r, rows = rd(engine, mode)
    got = Y.read_one(r, "1", "acc10")
    assert not got["problem"] and not got["notes"], got
    assert got["number"] == "ACC10" and got["aal"] == pytest.approx(got["loc_aal"])
    groups, notes = Y.group([got])
    want = (Y.HdLosses(T.tidy_plt(rows["10"]), 1 / N) if engine == "HD" else Y.DlmLosses(T.tidy_elt(rows["10"]))).layer(LAYERS[0])
    t = Y.results(groups, LAYERS[:1])["table"].iloc[0]
    assert not notes and t["Average loss"] == pytest.approx(want["aal"]) and t["1-in-250"] == pytest.approx(want["oep"][250])


def test_what_cannot_be_done_is_said():
    r, _ = rd()
    assert "Did you mean ACC10" in Y.read_one(r, "1", "ACC1")["problem"]
    assert "Rerun" in Y.read_one(rd(mode="none")[0], "1", "ACC10")["problem"]
    off = rd(change=lambda f: f.analyses["1"]["aal"][0].update(aal=1e9))[0]
    assert "Check why" in Y.read_one(off, "1", "ACC10")["notes"][0]


def test_the_same_loss_under_two_policies_counts_once():
    def two(f):
        p = [x for x in f.edms["1"]["policies"]]
        f.edms["1"]["policies"] = p + [{**p[0], "policyId": 16}]
        f.rows = {**f.rows, "11": f.rows["10"]}
    got = Y.read_one(rd(change=two)[0], "1", "ACC10")
    assert got["aal"] == pytest.approx(got["loc_aal"]) and "counted once" in got["notes"][0], got["notes"]


def read(i, tag, rows, code="EQ", **kw):
    return {"Analysis ID": i, "Analysis Name": "", "Peril": "Earthquake", "Engine": "DLM", "Currency": "USD", "code": code, "tag": tag, "hd": False, "problem": "", "notes": [], "rows": rows, "weight": 0.0, **kw}


def test_fire_following_joins_its_earthquake():
    eq = pd.DataFrame({"eventId": [1, 2], "rate": [.01, .01], "mean": [8.0, 3.0], "sd": 0.0, "exposed": 100.0})
    ff = pd.DataFrame({"eventId": [1], "rate": [.01], "mean": [4.0], "sd": 0.0, "exposed": 100.0})
    t = Y.Layer(15, 10)
    g1, n1 = Y.group([read("1", "", eq), read("2", "FF", ff)])
    assert len(g1) == 1 and not n1 and g1[0]["name"] == "Earthquake + Fire following" and Y.results(g1, [t])["table"]["Average loss"].iloc[0] == pytest.approx(.02)
    g2, _ = Y.group([read("1", "", eq), read("2", "FF", ff)], False)
    assert len(g2) == 2 and Y.results(g2, [t])["table"]["Average loss"].sum() == 0
    g3, n3 = Y.group([read("1", "", eq), read("3", "", eq), read("2", "FF", ff)])
    assert len(g3) == 3 and "2 main analyses" in n3[0] and len({x["name"] for x in g3}) == 3
    _, n4 = Y.group([read("1", "", eq), read("2", "FF", ff.assign(eventId=99))])
    assert "same event set" in n4[0]


def test_the_boxes_on_the_screen():
    assert Y.typed(15e6, 10e6, 100) == (Y.Layer(15e6, 10e6), "") and Y.typed(2.5e6, 0, 12.5, 5e6, 2e5) == (Y.Layer(2.5e6, 0, .125, 0, 5e6, 2e5), "")
    assert all(Y.typed(*x)[0] is None and Y.typed(*x)[1] for x in ((0, 1e7, 100), (15e6, 1e7, 0), (15e6, 1e7, 100, 5e6), (15e6, 1e7, 10, 0, 2e6)))
    m = Y.HdLosses(T.tidy_plt(make_plt()["10"]), 1 / N)
    full, part = (m.layer(Y.typed(3e4, 1e4, x)[0]) for x in (100, 40))
    assert part["aal"] == pytest.approx(.4 * full["aal"]) and part["oep"][250] == pytest.approx(.4 * full["oep"][250]) and part["attach"] == full["attach"]


@pytest.mark.parametrize("text,want,shown", [("10M", 1e7, "10,000,000"), ("10m", 1e7, "10,000,000"), ("$10 million", 1e7, "10,000,000"), ("10,000,000", 1e7, "10,000,000"), ("10000", 1e4, "10,000"), ("250K", 2.5e5, "250,000"),
                                            ("2.5m", 2.5e6, "2,500,000"), ("1.5bn", 1.5e9, "1,500,000,000"), ("USD 7.25M", 7.25e6, "7,250,000"), ("", 0, "0"), ("0", 0, "0"), ("1234.5", 1234.5, "1,234.5")])
def test_amounts_are_shown_in_full(text, want, shown):
    assert Y.amount(text) == want and Y.full(want) == shown and Y.amount(shown) == want


@pytest.mark.parametrize("text", ["15", "10,5", "1,00,000", "10X", "ten", "-5m", "10m 5m", "1.000.000"])
def test_unclear_amounts_are_asked_about(text):
    with pytest.raises(ValueError):
        Y.amount(text)


def test_percentages():
    assert [Y.percent(x) for x in ("40", "40%", "12.5 %", "", ".5")] == [40, 40, 12.5, 0, .5]
    for x in ("140", "x", "-1"):
        with pytest.raises(ValueError):
            Y.percent(x)


def test_account_curve_matches_the_exact_one():
    m, h = Y.DlmLosses(T.tidy_elt(make_elt()[0]["10"])), Y.HdLosses(T.tidy_plt(make_plt()["10"]), 1 / N)
    got = Y.account_ep([m], [50, 250, 1000])
    assert got == pytest.approx([m.curve.loss_at(1 / r) for r in (50, 250, 1000)], rel=.005)
    top = h.plt.groupby("period")["loss"].max().sort_values(ascending=False).to_numpy()
    assert Y.account_ep([h], [50, 250, 1000]) == pytest.approx([top[N // r - 1] for r in (50, 250, 1000)], rel=.03)


def test_all_perils_against_simulation():
    """Two unrelated perils: averages add up, and the layer's EP curve is that of the larger of the two in every year."""
    e, n = T.tidy_elt(make_elt()[0]["10"]), 2_000_000
    eq, ws = read("1", "", e), read("2", "", e.assign(eventId=e["eventId"] + 9000, mean=e["mean"] * .6, sd=e["sd"] * .6), code="WS", Peril="Windstorm")
    groups, t, g, big = Y.group([eq, ws])[0], Y.Layer(30_000, 10_000), np.random.default_rng(8), np.zeros(n)
    for grp in groups:
        c, d = grp["losses"].curve, grp["losses"].elt
        yr = np.repeat(np.arange(n), g.poisson(d["rate"].sum(), n))
        k = g.integers(0, len(d), len(yr))
        np.maximum.at(big, yr, g.beta(c.a[k], c.b[k]) * c.top[k])
    r = Y.results(groups, [t])
    a = r["table"].set_index("Peril")
    paid, s = np.sort(np.clip(big - t.excess, 0, t.limit))[::-1], np.sort(big)[::-1]
    assert list(a.index) == ["All perils", "Earthquake", "Windstorm"] and a.loc["All perils", "Average loss"] == pytest.approx(a["Average loss"].iloc[1:].sum())
    assert a.loc["All perils", "Hit, once in (yrs)"] == pytest.approx(1 / (paid > 0).mean(), rel=.02) and a.loc["All perils", "1-in-100"] == pytest.approx(paid[n // 100 - 1], rel=.02, abs=100)
    acc = Y.ep_frames(groups)["All perils"].set_index("Return period")["Loss"]
    assert acc[100] == pytest.approx(s[n // 100 - 1], rel=.02) and acc[500] == pytest.approx(s[n // 500 - 1], rel=.03)
    assert "All perils" not in set(Y.results(Y.group([eq, read("3", "", e)])[0], [t])["table"]["Peril"])               # the same peril twice is not a total
