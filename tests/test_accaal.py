"""AAL by account number against a fake RMS (no network)."""
import io
import json
import sys
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlparse

import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from rmsc import accaal as A  # noqa: E402
from rmsc import exports  # noqa: E402
from rmsc.http import Resp  # noqa: E402
from rmsc.riskdata import LOCATIONS, RiskData  # noqa: E402


class FakeHttp:
    def __init__(self, analyses, edms, fail=()):
        self.analyses, self.edms, self.fail = analyses, edms, fail

    def get(self, url, key, **_kw):
        u = urlparse(url)
        q, parts = parse_qs(u.query), u.path.split("/riskdata/v1/")[1].split("/")
        status, body = 200, []
        if any(f in url for f in self.fail):
            status, body = 500, {"message": "boom"}
        elif parts[0] == "analyses" and len(parts) == 2:
            body = self.analyses[parts[1]]["meta"]
        elif parts[0] == "analyses":
            an = self.analyses[parts[1]]
            if parts[2] == "location-aal":
                body = an["aal"]
            elif parts[2] == "stats":
                body = [{"purePremium": an.get("rms", sum(r["aal"] for r in an["aal"]))}]
        elif len(parts) == 1:
            flt = unquote(q["filter"][0])
            body = [{"exposureId": i, "exposureName": e["name"]} for i, e in self.edms.items() if e["name"] in flt]
        else:
            body = self.edms[parts[1]].get(parts[2], [])
        if status == 200 and "offset" in q:
            o, n = int(q["offset"][0]), int(q["limit"][0])
            body = body[o:o + n]
        return make_resp(status, body)


def make_resp(status, body):
    return Resp(status, json.dumps(body), {})


def meta(aid, peril, edm="EDM_A", pf="Property"):
    return {"analysisId": int(aid), "analysisName": f"{edm} {pf} {peril}", "peril": peril, "exposureName": edm, "exposureResourceName": pf, "exposureResourceId": 1,
            "exposureResourceType": "PORTFOLIO", "engineType": "DLM", "currency": {"currencyCode": "USD"}}


def loc(lid, acc, tiv):
    return {"location": {"property": {"locationId": lid, "locationNumber": str(lid), "accountId": acc}, "address": {}}, "tiv": tiv}


def acct(i, num, tiv, n):
    return {"accountId": i, "accountNumber": num, "accountName": f"Name {num}", "totalTIV": tiv, "locationsCount": n}


def pol(i, acc, num, peril, prem, ccy="USD"):
    return {"policyId": i, "accountId": acc, "policyNumber": num, "peril": peril, "blanketPremium": prem, "currency": {"code": ccy}}


def aal(**kw):
    return [{"locationId": int(k[1:]), "aal": v} for k, v in kw.items()]


def edm(policies):
    return {"name": "EDM_A", "accounts": [acct(10, "007", 1000, 3), acct(20, "P2", 500, 1)],
            "locations": [loc(1, 10, 400), loc(2, 10, 400), loc(3, 10, 200), loc(4, 20, 500)], "policies": policies}


EQWS = {"1": {"meta": meta("1", "Earthquake"), "aal": aal(l1=5, l2=7, l4=3)}, "2": {"meta": meta("2", "Windstorm"), "aal": aal(l1=1)}}


def run(analyses, edms, fail=(), persps=("GR",), **kw):
    LOCATIONS.forget()
    rd = RiskData(FakeHttp(analyses, edms, fail), "h", "k" * 20, "rg")
    return A.account_aal(rd, [{"analysis_id": a, "perspectives": list(persps)} for a in analyses], **kw)


def row(r, num):
    d = r["df"][r["df"]["Account Number"] == num]
    assert len(d) == 1
    return d.iloc[0]


def test_sums_locations_and_split_premium():
    r = run(EQWS, {"1": edm([pol(1, 10, "POL-7", "EQ", 60), pol(2, 10, "POL-7", "WS", 40), pol(3, 20, "POL-2", "EQ", 30)])})
    a, b = row(r, "007"), row(r, "P2")
    assert (a["Earthquake AAL (GR)"], a["Windstorm AAL (GR)"], a["Total AAL (GR)"]) == (12, 1, 13)
    assert a["Blanket Premium"] == 100 and a["Policy Number(s)"] == "POL-7" and a["Policy records"] == 2
    assert a["TIV"] == 1000 and a["Locations in RMS"] == 3 and a["Locations with AAL"] == 2          # the whole account, not only the locations with a loss
    assert a["Total AAL % of premium (GR)"] == pytest.approx(13)
    assert b["Windstorm AAL (GR)"] == 0 and b["Blanket Premium"] == 30
    assert set(r["log"]["Tie-out"]) == {"Ties"}


def test_repeated_premium_is_counted_once_and_layers_are_added():
    p = [pol(1, 10, "A", "EQ", 60), pol(2, 10, "B", "EQ", 40), pol(3, 10, "A", "WS", 60), pol(4, 10, "B", "WS", 40), pol(5, 20, "C", "EQ", 30), pol(6, 20, "C", "WS", 30)]
    r = run(EQWS, {"1": edm(p)})
    assert row(r, "007")["Blanket Premium"] == 100 and row(r, "007")["Policy Number(s)"] == "A; B" and row(r, "P2")["Blanket Premium"] == 30
    assert "once" in r["edms"][0]["Premium"]
    r = run(EQWS, {"1": edm(p)}, premium_mode="add")
    assert row(r, "007")["Blanket Premium"] == 200 and r["edms"][0]["Look"]


def test_mixed_is_flagged():
    r = run(EQWS, {"1": edm([pol(1, 10, "A", "EQ", 60), pol(2, 10, "A", "WS", 60), pol(3, 20, "C", "EQ", 30), pol(4, 20, "C", "WS", 10)])})
    assert r["edms"][0]["Look"] and row(r, "007")["Blanket Premium"] == 120


def test_policy_failure_leaves_premium_blank_not_wrong():
    r = run(EQWS, {"1": edm([pol(1, 10, "A", "EQ", 60)])}, fail=("/policies",))
    assert r["df"]["Blanket Premium"].isna().all() and r["edms"][0]["Premium problem"] and r["df"]["Total AAL (GR)"].sum() == 16


def test_missing_and_zero_premium_and_no_field():
    r = run(EQWS, {"1": edm([pol(1, 10, "A", "EQ", 0), pol(2, 20, "C", "EQ", None)])})
    assert row(r, "007")["Blanket Premium"] == 0 and pd.isna(row(r, "P2")["Blanket Premium"])
    assert r["df"]["Total AAL % of premium (GR)"].isna().all()
    r = run(EQWS, {"1": edm([{"policyId": 1, "accountId": 10, "policyNumber": "A"}])})
    assert "fields returned" in r["edms"][0]["Premium problem"]


def test_currencies():
    r = run(EQWS, {"1": edm([pol(1, 10, "A", "EQ", 60), pol(2, 10, "A", "WS", 40, "CAD"), pol(3, 20, "C", "EQ", 30, "GBP")])})
    assert pd.isna(row(r, "007")["Blanket Premium"])
    assert row(r, "P2")["Blanket Premium"] == 30 and pd.isna(row(r, "P2")["Total AAL % of premium (GR)"]) and r["other_currency"] == 1


def ff_case(ff_peril="Earthquake", ff_pf="Property_FF"):
    an = {**EQWS, "3": {"meta": meta("3", ff_peril, pf=ff_pf), "aal": aal(l9=2)}}
    e = edm([pol(1, 10, "A", "EQ", 60), pol(9, 90, "A", "EQ", 60)])
    e["accounts"].append(acct(90, "007 ", 1000, 1))
    e["locations"].append(loc(9, 90, 1000))
    return an, {"1": e}


def test_ff_account_with_other_id_shares_the_row_without_doubling():
    a = row(run(*ff_case()), "007")
    assert (a["Earthquake AAL (GR)"], a["Earthquake FF AAL (GR)"], a["Total AAL (GR)"]) == (12, 2, 15)
    assert a["TIV"] == 1000 and a["Blanket Premium"] == 60 and a["Account ID"] == "10; 90"
    assert row(run(*ff_case(), include_sub=False), "007")["Total AAL (GR)"] == 13


def test_same_column_twice_is_kept_apart():
    r = run(*ff_case(ff_pf="Programs"))
    d = r["df"][r["df"]["Account Number"].str.strip() == "007"]
    assert len(d) == 2 and d["Note"].str.contains("kept apart").all() and r["df"]["Total AAL (GR)"].sum() == 18


def test_two_edms():
    b = {**edm([pol(1, 10, "A", "WS", 60)]), "name": "COPY_B"}
    an = {"1": EQWS["1"], "2": {"meta": meta("2", "Windstorm", "COPY_B"), "aal": aal(l1=1)}}
    r = run(an, {"1": edm([pol(1, 10, "A", "EQ", 60)]), "2": b})
    a = row(r, "007")
    assert a["Total AAL (GR)"] == 13 and a["Blanket Premium"] == 60 and a["TIV"] == 1000
    assert len(run(an, {"1": edm([]), "2": b}, combine=False)["df"]) == 3


def test_unmatched_location_stays_in_the_total():
    r = run({"1": {"meta": meta("1", "Earthquake"), "aal": aal(l1=5, l77=4)}}, {"1": edm([pol(1, 10, "A", "EQ", 60)])})
    assert r["unmatched"] == 1 and r["df"]["Total AAL (GR)"].sum() == 9 and row(r, A.UNMATCHED)["Total AAL (GR)"] == 4


def test_perspectives_and_excel_and_grouped():
    r = run(EQWS, {"1": edm([pol(1, 10, "A", "EQ", 60)])}, persps=("GR", "GU"))
    assert {"Total AAL (GR)", "Total AAL (GU)"} <= set(r["df"].columns)
    x = exports.xlsx_bytes({"AAL by Account": r["df"], "Policies": r["policies"], "Totals": A.account_totals(r["df"], r["made"])})
    assert "007" in pd.read_excel(io.BytesIO(x), dtype=str)["Account Number"].tolist()
    m = {**meta("1", "All Perils"), "isGroup": True}
    assert run({"1": {"meta": m, "aal": []}}, {"1": edm([])})["df"].empty


def test_portfolio_columns_are_optional():
    an = {**EQWS, "2": {**EQWS["2"], "meta": {**meta("2", "Windstorm", pf="Programs"), "exposureResourceId": 2}, "aal": aal(l3=1)}}
    e = {"1": edm([pol(1, 10, "A", "EQ", 60)])}
    off, on = run(an, e)["df"], run(an, e, with_portfolio=True)["df"]
    assert not set(A.PORTFOLIO_COLUMNS) & set(off.columns)
    pd.testing.assert_frame_equal(on.drop(columns=A.PORTFOLIO_COLUMNS), off)
    a = on[on["Account Number"] == "007"].iloc[0]
    assert (a["Portfolio ID"], a["Portfolio Name"]) == ("1; 2", "Property; Programs")


def test_diagnose():
    LOCATIONS.forget()
    rd = RiskData(FakeHttp(EQWS, {"1": edm([pol(1, 10, "A", "EQ", 60)])}), "h", "k" * 20, "rg")
    assert all(s["OK"] for s in A.diagnose_policies(rd, "1"))
