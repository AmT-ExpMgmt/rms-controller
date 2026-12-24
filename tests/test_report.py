"""The exposure report against a fake RMS with a main, an _FF and a second portfolio in one EDM."""
import io
import json
from urllib.parse import parse_qs, unquote, urlparse

import pandas as pd
import pytest
from test_accaal import FakeHttp, aal, acct, meta, pol

from rmsc import exports
from rmsc import report as R
from rmsc import tail as T
from rmsc.http import Resp
from rmsc.riskdata import LOCATIONS, RiskData


def place(lid, acc, tiv, state, year="1995", geo=2, wall="Wood"):
    return {"location": {"property": {"locationId": lid, "locationNumber": f"L{lid}", "accountId": acc, "yearBuilt": year, "stories": 2, "occupancyType": {"name": "Office"}, "buildingClass": {"name": wall}},
                         "address": {"admin1Code": state, "geoResolutionCode": geo, "latitude": 30, "longitude": -80, "streetAddress": f"{lid} <Main> St", "cityName": "Town"}}, "tiv": tiv}


def an(aid, peril, amount, pid=1, pf="Property", date="2026-12-01", engine="DLM", **kw):
    return {"meta": {**meta(aid, peril, pf=pf), "exposureResourceId": pid, "createDate": date, "engineType": engine, "analysisStatus": "Analyzed", "appAnalysisId": int(aid) + 900, **kw}, "aal": amount}


class Fake(FakeHttp):
    v1 = True

    def get(self, url, key, **kw):
        u = urlparse(url)
        q, last = parse_qs(u.query), u.path.split("/")[-1]

        def page(body):
            o, n = int(q.get("offset", ["0"])[0]), int(q.get("limit", ["9999"])[0])
            return Resp(200, json.dumps(body[o:o + n]), {})
        if "/riskmodeler/v1/portfolios/" in url:
            return page([{"id": i} for i in {"1": (10, 20), "2": (30,), "3": (40,)}[u.path.split("/")[-2]]]) if self.v1 else Resp(404, "no", {})
        if last == "analyses" and "filter" in q:
            return page([a["meta"] for a in self.analyses.values() if a["meta"]["exposureName"] in unquote(q["filter"][0])])
        if last == "ep":
            s = sum(r["aal"] for r in self.analyses[u.path.split("/")[-2]]["aal"])
            return Resp(200, json.dumps([{"epType": "OEP", "value": {"returnPeriods": [2, 10, 50, 100, 200, 250, 333, 500, 1000], "positionValues": [k * s for k in (0, 5, 20, 40, 60, 70, 80, 100, 150)]}}]), {})
        if "/riskmodeler/v2/analyses/" in url:
            return page([{"periodid": 1, "eventid": 1, "perspvalue": 1, "simulationPeriods": 50000}]) if last == "plt" else Resp(200, '{"exposureId": 2}', {})
        r = super().get(url, key, **kw)
        if last == "stats":
            row = json.loads(r.text)[0]
            return Resp(200, json.dumps([{**row, "totalStdDev": row["purePremium"] * 4}]), {})
        return r


def rms(v1=True):
    e = {"name": "EDM_A", "accounts": [acct(10, "A10", 0, 2), acct(20, "A20", 0, 1), acct(30, "A10", 0, 2), acct(40, "Z", 0, 1)],
         "portfolios": [{"portfolioId": 1, "portfolioName": "Property"}, {"portfolioId": 2, "portfolioName": "Property_FF"}, {"portfolioId": 3, "portfolioName": "Programs"}],
         "locations": [place(1, 10, 600e6, "FL"), place(2, 10, 200e6, "TX", "9999", 5, "Unknown"), place(3, 20, 200e6, "FL"), place(4, 30, 800e6, "FL"), place(5, 40, 5e9, "CA")],
         "policies": [pol(1, 10, "P1", "EQ", 3e6), pol(2, 10, "P1", "WS", 2e6), pol(3, 20, "P2", "WS", 1e6), pol(4, 40, "P9", "EQ", 9e6), pol(5, 20, "P2", "FL", 1e6)]}
    a = {"1": an("1", "Earthquake", aal(l1=1e5, l2=2e5)), "2": an("2", "Windstorm", aal(l1=6e5, l3=1e5), engine="HD"), "3": an("3", "Windstorm", aal(l1=9e9), date="2025-01-01", engine="HD"),
         "4": an("4", "Earthquake", aal(l4=5e4), pid=2, pf="Property_FF"), "5": an("5", "Earthquake", aal(l5=7e7), pid=3, pf="Programs")}
    f = Fake(a, {"1": e})
    f.v1 = v1
    LOCATIONS.forget()
    return RiskData(f, "h", "k" * 20, "rg")


@pytest.mark.parametrize("v1", [True, False])
def test_from_an_analysis_covers_only_its_portfolio(v1):
    d = R.gather(rms(v1), "1")
    assert not d["problem"] and d["tiv"] == 1e9 and d["locations"] == 3 and d["accounts"] == 2 and d["premium"] == 7e6
    assert sorted(x["Analysis ID"] for x in d["loss"]) == ["1", "2", "4"] and d["aal"] == pytest.approx(3e5 + 7e5 + 5e4)       # newest windstorm, plus the FF twin; not Programs
    s = d["states"].set_index("State")
    assert s.loc["FL", "TIV"] == 8e8 and s.loc["FL", "AAL"] == 8e5 and d["bad_geocode"] == pytest.approx(20)
    assert any("Flood" in n for n in d["notes"]) and any("did not list" in n for n in d["notes"]) != v1
    hd = next(x for x in d["loss"] if x["Analysis ID"] == "2")
    assert hd["range"][0] < 70 * 7e5 < hd["range"][1] and next(x for x in d["loss"] if x["Analysis ID"] == "1")["range"] is None


def test_from_an_edm_and_one_peril_only():
    assert "several portfolios" in R.gather(rms(), edm={"id": "1", "name": "EDM_A"})["problem"]
    d = R.gather(rms(), edm={"id": "1", "name": "EDM_A"}, portfolio="3")
    assert d["tiv"] == 5e9 and d["aal"] == 7e7 and d["portfolio"] == "Programs"
    one = R.gather(rms(), "2", all_perils=False)
    assert [x["Analysis ID"] for x in one["loss"]] == ["2"] and one["tiv"] == 1e9
    assert R.gather(rms(), "4", include_sub=False)["tiv"] == 1e9 and R.gather(rms(), "4", include_sub=False)["aal"] == pytest.approx(1e6)


def test_html_and_excel():
    d = R.gather(rms(), "1")
    page = R.to_html(d)
    assert "<Main>" not in page and "&lt;Main&gt;" in page and "nan" not in page.lower().replace("financ", "") and page.count("<polyline") == 3 and "1.0B" in page
    x = pd.read_excel(io.BytesIO(exports.xlsx_bytes(R.sheets(d))), sheet_name=None)
    assert len(x["AAL and EP"]) == 3 and len(x["Accounts"]) == 2


def test_edm_without_analyses_still_reports_the_exposure():
    r = rms()
    r.http.analyses.clear()
    d = R.gather(r, edm={"id": "1", "name": "EDM_A"}, portfolio="1")
    page = R.to_html(d)
    assert d["tiv"] == 1e9 and not d["has_loss"] and "no AAL or EP" in page and "<polyline" not in page


def test_sampling_range():
    c = {"OEP": {r: float(r) for r in (2, 100, 200, 250, 300, 1000)}}
    lo, hi = R.sampling_range(c, 250, 50000)
    assert 215 < lo < 225 and 285 < hi < 297 and R.sampling_range(c, 250, 500) is None and R.sampling_range(c, 250, None) is None
    assert T.HdTail(T.tidy_plt(pd.DataFrame({"periodId": range(1, 1001), "eventId": range(1, 1001), "positionValue": range(1, 1001)})), 250, "OEP", 50000).range[0] < 801 < 830


def test_screen():
    from pathlib import Path

    from streamlit.testing.v1 import AppTest
    here = Path(__file__).resolve().parent
    at = AppTest.from_string(f"""
import sys
sys.path[:0] = [{str(here.parent)!r}, {str(here)!r}]
import pandas as pd, streamlit as st, test_report as T
from rmsc.ui import p_report
st.session_state["edms_df"] = pd.DataFrame([{{"exposureId": 1, "exposureName": "EDM_A"}}])
class Conn:
    host, risk_key, li_key = "h", "k" * 20, ""
    def risk(self): return T.rms()
p_report.render(Conn())
""", default_timeout=60).run()
    at.text_input(key="xr_id").set_value("1").run()
    at.button(key="xr_go").click().run()
    assert not at.exception and not at.error and len(at.session_state["xr_result"]["files"]) == 2
    at.radio(key="xr_from").set_value("An EDM").run()
    at.selectbox(key="xr_edm").select("EDM_A").run()
    at.selectbox(key="xr_port_1").select("3").run()
    at.button(key="xr_go").click().run()
    assert not at.exception and at.session_state["xr_result"]["label"] == "Programs"
