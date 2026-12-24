"""Rate adequacy, data quality, change and EP by state."""
import json
from urllib.parse import urlparse

import pandas as pd
import pytest
from test_accaal import EQWS, FakeHttp, aal, acct, edm, loc, meta, pol

from rmsc import insight as I
from rmsc import locaal as L
from rmsc.accaal import account_aal
from rmsc.http import Resp
from rmsc.riskdata import LOCATIONS, RiskData


def rd(analyses, edms, http=FakeHttp, **kw):
    LOCATIONS.forget()
    return RiskData(http(analyses, edms, **kw), "h", "k" * 20, "rg")


# ---- rate adequacy
def test_rate_adequacy():
    r = account_aal(rd(EQWS, {"1": edm([pol(1, 10, "A", "EQ", 60), pol(2, 20, "C", "EQ", 5), pol(3, 20, "C", "FL", 5)])}), [{"analysis_id": i, "perspectives": ["GR"]} for i in EQWS])
    d, t = I.rate_adequacy(r["df"], "GR", 50, 30, 15, 5)
    a = d.set_index("Account Number")
    assert a.loc["007", "Technical premium"] == pytest.approx(13 * 1.5 / 0.5) and a.loc["007", "Rating"] == "Above technical"
    assert a.loc["P2", "Technical premium"] == pytest.approx(9) and t["technical"] == pytest.approx(48)
    assert I.missing_perils(r["policies"], r["log"]) == ["Flood"]
    with pytest.raises(ValueError):
        I.rate_adequacy(r["df"], "GR", 0, 60, 30, 10)
    d2, _ = I.rate_adequacy(r["df"].assign(**{"Premium Currency": "GBP"}), "GR", 0, 0, 0, 0)
    assert set(d2["Rating"]) == {"No premium"}


# ---- data quality
def rows(**kw):
    base = {"Account ID": "1", "Location ID": "1", "Location Number": "1", "Location Name": "", "EDM Name": "E", "Latitude": 30.0, "Longitude": -80.0, "Geo Resolution Code": "2", "Building Class": "Wood",
            "Occupancy": "Office", "Year Built": "1995", "Stories": "2", "TIV": 100.0, "Street Address": "", "City": "", "State": "FL", "Postal Code": "", "Flood AAL (GR)": 10.0}
    return {**base, **kw}


def test_data_quality():
    d = pd.DataFrame([rows(), rows(**{"Geo Resolution Code": "5", "Flood AAL (GR)": 30.0}), rows(**{"Building Class": "Unknown", "Year Built": "9999", "Flood AAL (GR)": 60.0}),
                      rows(**{"Account ID": "", "Flood AAL (GR)": 99.0})])
    q = I.data_quality(d, ["Flood AAL (GR)"])
    s = q["summary"].set_index("Problem")["% of AAL"]
    assert s["Coarse or no geocode"] == 30 and s["Construction unknown"] == 60 and s["Year built unknown"] == 60 and s["Any of these"] == 90 and q["clean_aal"] == pytest.approx(10)
    assert q["locations"]["AAL"].tolist() == [60, 30] and q["unmatched"] == 1 and "Construction unknown, Year built unknown" == q["locations"]["Problems"][0]


@pytest.mark.parametrize("year,known", [("1995", True), ("1995-12-31T00:00:00", True), ("12/31/9999", False), ("0", False), ("", False), (None, False), ("9999", False)])
def test_year_built(year, known):
    assert I.quality_flags(pd.DataFrame([rows(**{"Year Built": year})]))["Year built unknown"][0] != known


# ---- change
def side(items, col="Flood AAL (GR)"):
    return pd.DataFrame([{"Account Number": n, "Account Name": "N" + n, "Account ID": n, col: a, "TIV": t, "Blanket Premium": 1.0} for n, a, t in items])


def test_change_adds_up():
    r = I.compare(side([("A", 100, 1000), ("B", 50, 500), ("C", 20, 0)]), side([("a ", 150, 1200), ("D", 70, 700), ("C", 25, 10)]))
    b = r["bridge"].set_index("Step")["AAL"]
    assert b["Lost accounts"] == -50 and b["New accounts"] == 70 and b["Exposure (TIV) change"] == pytest.approx(20) and b["Risk and rate change"] == pytest.approx(35)
    assert b.iloc[:-1].sum() == pytest.approx(b["AAL after"]) == 245 and r["matched"] == 2 and sorted(r["accounts"]["Status"]) == ["In both", "In both", "Lost", "New"]


def test_change_only_uses_common_perils():
    a, b = side([("A", 100, 1000)]).assign(**{"Earthquake AAL (GR)": 5}), side([("A", 100, 1000)])
    r = I.compare(a, b)
    assert r["left_out"] == ["Earthquake AAL (GR) (before only)"] and r["bridge"]["AAL"].iloc[0] == 100
    assert I.compare(side([("A", 1, 1)], "Flood AAL (GR)"), side([("A", 1, 1)], "Wildfire AAL (GR)"))["bridge"].empty


def test_run_compare_flags_the_model():
    an = {"1": {"meta": {**meta("1", "Earthquake"), "engineVersion": "RL23"}, "aal": aal(l1=5)}, "2": {"meta": {**meta("2", "Earthquake"), "engineVersion": "RL25"}, "aal": aal(l1=8, l4=1)}}
    r = I.run_compare(rd(an, {"1": edm([pol(1, 10, "A", "EQ", 60)])}), ["1"], ["2"], "GR", "Account Number")
    assert "engine version RL23 before, RL25 after" in r["models"][0] and r["bridge"]["AAL"].tolist() == [5, 0, 1, 0, 3, 9] and not r["problems"]


# ---- EP by state
class StateHttp(FakeHttp):
    def __init__(self, *a, states=None, status=200, **k):
        super().__init__(*a, **k)
        self.states, self.status = states, status

    def get(self, url, key, **kw):
        path = urlparse(url).path
        if path.endswith("/ep"):
            whole = [{"epType": "OEP", "value": {"returnPeriods": [100, 250], "positionValues": [50, 100]}}]
            if "/riskmodeler/v2/" not in path:
                return Resp(200, json.dumps(whole), {})
            assert "exposureType=7962" in url and "/analyses/77/" in path
            return Resp(self.status, json.dumps(whole if self.states == "whole" else self.states or []), {})
        return super().get(url, key, **kw)


def st_row(name, v, shape=1, **kw):
    pts = {"returnPeriods": [10, 100, 250, 1000], "positionValues": [0, v / 2, v, v * 2]}
    return {"exposureNumber": name, **({"epType": "OEP", "value": pts} if shape == 1 else {"metricName": "OEP", "metricValue": [{"id": 0, "value": pts}]}), **kw}


def by_state(states, status=200):
    e = edm([pol(1, 10, "A", "EQ", 60)])
    for x, s in zip(e["locations"], ("FL", "FL", "TX", "TX")):
        x["location"]["address"]["admin1Code"] = s
    an = {"1": {"meta": {**meta("1", "Earthquake"), "appAnalysisId": 77}, "aal": aal(l1=5, l2=7, l4=3)}}
    return I.ep_by_state(rd(an, {"1": e}, StateHttp, states=states, status=status), "1", rp=250)


@pytest.mark.parametrize("shape", [1, 2])
def test_state_curves_line_up_with_the_aal(shape):
    r = by_state([st_row("Florida", 80, shape), st_row("TX", 60, shape)])
    d = r["df"].set_index("State")
    assert not r["problem"] and not r["no_ep"] and not r["notes"] and d.loc["FL", "OEP 1-in-250"] == 80 and d.loc["FL", "AAL (GR)"] == 12 and d.loc["TX", "OEP 1-in-100"] == 30
    assert r["portfolio"] == 100 and len(I.curve_frame(r["curves"]["FL"])) == 4


def test_state_without_curves_still_shows_aal():
    r = by_state([])
    assert "no state-level curves" in r["no_ep"] and r["df"]["State"].tolist() == ["FL", "TX"] and "OEP 1-in-250" not in r["df"]
    assert "refused" in by_state(None, 403)["no_ep"]


def test_wrong_answers_are_not_shown_as_states():
    assert by_state("whole")["no_ep"] and by_state([st_row("X", 9, exposureType=8017)])["no_ep"]
    assert "cannot be right" in by_state([st_row("FL", 900)])["notes"][0]


def test_state_code():
    assert [I.state_code(x) for x in ("Florida", "US-FL", "fl", "United States, New York", "", "Surrey")] == ["FL", "FL", "FL", "NY", "", "SURREY"]
    assert len(I.STATES) == 62 and I.STATES["WYOMING"] == "WY" and I.STATES["SASKATCHEWAN"] == "SK" and I.STATES["LOUISIANA"] == "LA" and I.STATES["OKLAHOMA"] == "OK"
