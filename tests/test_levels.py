"""Which levels an analysis holds, against a fake RMS that can behave in each of the ways the documentation describes."""
import json
from urllib.parse import parse_qs, urlparse

import pytest
from test_accaal import EQWS, FakeHttp, edm, meta, pol

from rmsc import levels as V
from rmsc.http import Resp
from rmsc.riskdata import LOCATIONS, RiskData

NONE = Resp(200, "[]", {})


def body(metric, amount, label, rid=1):
    row = {"exposureResourceType": label, "exposureResourceId": rid} if label else {}
    row.update({"stats": {"purePremium": amount}, "ep": {"epType": "OEP", "value": {"returnPeriods": [250], "positionValues": [amount]}},
                "elt": {"eventId": 7, "positionValue": amount}, "plt": {"periodId": 3, "eventId": 7, "positionValue": amount}}[metric])
    return Resp(200, json.dumps([row] if amount is not None else []), {})


class Fake(FakeHttp):
    """answer(metric, level, id) -> Resp for the levels below the portfolio."""
    def __init__(self, answer, engine="DLM", portfolio=100.0):
        super().__init__({"1": {**EQWS["1"], "meta": {**meta("1", "Earthquake"), "engineType": engine}}}, {"1": edm([pol(5, 10, "A", "FL", 1), pol(6, 10, "A", "EQ", 1)])})
        self.answer, self.portfolio, self.asked = answer, portfolio, []

    def get(self, url, key, **kw):
        u = urlparse(url)
        q, metric = parse_qs(u.query), u.path.split("/")[-1]
        if metric not in ("stats", "ep", "elt", "plt"):
            return super().get(url, key, **kw)
        level, rid = q["exposureResourceType"][0], q.get("exposureResourceId", [""])[0]
        self.asked.append((metric, level, rid))
        return body(metric, self.portfolio, "PORTFOLIO") if level == "PORTFOLIO" else self.answer(metric, level, rid)


def check(answer, **kw):
    LOCATIONS.forget()
    http = Fake(answer, **kw)
    return V.check_analysis(RiskData(http, "h", "k" * 20, "rg"), "1"), http


def verdicts(r, level):
    return [r["levels"][level][m][0] for m in V.METRICS]


def test_everything_by_policy_id():
    r, http = check(lambda m, lv, i: body(m, 9.0, lv) if lv == "POLICY" and i == "6" else NONE)
    assert verdicts(r, "POLICY") == ["Yes"] * 3 and verdicts(r, "ACCOUNT") == ["No"] * 3
    assert "Contribution to TVaR 250" in r["says"] and r["Sample"] == "account 10"
    assert ("elt", "POLICY", "10") in http.asked and not any(m == "plt" for m, _l, _i in http.asked)


def test_policy_addressed_by_account_id_and_hd_uses_the_plt():
    r, http = check(lambda m, lv, i: body(m, 9.0, lv) if lv == "POLICY" and i == "10" else NONE, engine="HD")
    assert verdicts(r, "POLICY") == ["Yes"] * 3 and not any(m == "elt" for m, _l, _i in http.asked)


@pytest.mark.parametrize("label", ["PORTFOLIO", ""])
def test_portfolio_answer_is_never_a_yes(label):
    r, _ = check(lambda m, lv, i: body(m, 100.0, label), engine="HD")
    assert all(verdicts(r, lv) == ["No"] * 3 for lv in V.LEVELS) and "rerun" in r["says"]


def test_same_figures_with_the_right_label_is_unclear():
    r, _ = check(lambda m, lv, i: body(m, 100.0, lv))
    assert verdicts(r, "ACCOUNT") == ["Unclear"] * 3 and "unclear" in r["says"]


def test_refusals_are_not_a_no():
    r, _ = check(lambda m, lv, i: Resp(403, "forbidden", {}))
    assert verdicts(r, "POLICY") == ["Not checked"] * 3 and "rerun" not in r["says"]


def test_only_curves_and_unlabelled_difference():
    r, _ = check(lambda m, lv, i: body(m, 9.0, "") if m == "ep" and lv == "ACCOUNT" else NONE)
    assert r["levels"]["ACCOUNT"]["ep"][0] == "Yes" and "did not label" in r["levels"]["ACCOUNT"]["ep"][1] and r["says"].startswith("Standalone PML")


def test_zero_losses_are_not_a_yes():
    r, _ = check(lambda m, lv, i: body(m, 0.0, lv))
    assert verdicts(r, "POLICY") == ["No"] * 3


def test_no_sample_means_unclear_and_groups_are_skipped():
    LOCATIONS.forget()
    http = Fake(lambda *a: NONE)
    http.analyses["1"]["aal"] = []
    r = V.check_analysis(RiskData(http, "h", "k" * 20, "rg"), "1")
    assert verdicts(r, "POLICY") == ["Unclear"] * 3 and verdicts(r, "LOCATION") == ["Not checked"] * 3
    http.analyses["1"]["meta"]["isGroup"] = True
    r = V.check_levels(RiskData(http, "h", "k" * 20, "rg"), ["1"])
    assert "grouped" in r[0]["says"] and V.summary_frame(r).empty and V.detail_frame(r).empty


def test_server_error_beats_an_empty_answer_but_bad_request_does_not():
    r, _ = check(lambda m, lv, i: Resp(500, "boom", {}) if i == "6" else NONE)
    assert verdicts(r, "POLICY") == ["Not checked"] * 3 and verdicts(r, "ACCOUNT") == ["No"] * 3
    r, _ = check(lambda m, lv, i: Resp(400, "bad id", {}) if i == "" else NONE)
    assert verdicts(r, "POLICY") == ["No"] * 3
