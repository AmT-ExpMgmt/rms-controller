"""The Losses screen (its four views share one picker) with the real analyses picker."""
from pathlib import Path

from streamlit.testing.v1 import AppTest

HERE = Path(__file__).resolve().parent
SCRIPT = f"""
import sys
sys.path[:0] = [{str(HERE.parent)!r}, {str(HERE)!r}]
import pandas as pd
import test_tail as T
from rmsc import analyses as an
from rmsc.riskdata import RiskData, analyses_frame
from rmsc.ui import common as C, p_losses

rows = T.make_plt()
pf = pd.concat(rows.values()).groupby(["periodId", "eventId"], as_index=False)["positionValue"].sum().assign(simulationPeriods=T.N)


class Conn:
    host, risk_key, li_key = "h", "k" * 20, ""

    def risk(self):
        return RiskData(T.Fake(rows, pf, "HD", MODE, 1.0), self.host, self.risk_key, "rg")


m = {{**T.meta("1", "Flood"), "createDate": "2026-12-07T12:13:00Z", "appAnalysisId": 77, "analysisStatus": "Analyzed", "username": "me"}}
C.analyses_store()[C._akey(Conn())] = {{"df": an.with_search_column(analyses_frame([m])), "when": "now", "seconds": 0, "new": None}}
p_losses.render(Conn())
"""


def go(mode, rp=250):
    at = AppTest.from_string(SCRIPT.replace("MODE", repr(mode)), default_timeout=60).run()
    at.text_input(key="ls_paste").set_value("1").run()
    at.radio(key="ls_view").set_value("PML by account").run()
    at.number_input(key="td_rp").set_value(rp).run()
    at.button(key="td_go").click().run()
    assert not at.exception, at.exception[0].value
    return at


def test_screen_shows_the_accounts():
    at = go("policy")
    assert at.session_state["td_result"]["res"][0]["read"] == 3 and any("differs from RMS" in w.value for w in at.warning)


def test_screen_explains_when_nothing_was_saved():
    assert any("rerun" in e.value for e in go("none").error)


def test_any_return_period():
    r = go("policy", 175).session_state["td_result"]["res"][0]
    assert "Contribution to 1-in-175" in r["df"].columns and not r["problem"]


def test_all_views_use_the_same_pick():
    at = go("policy")
    for view, button, key in (("AAL by location", "la_go", "la_result"), ("AAL by policy / account", "aa_go", "aa_result")):
        at.radio(key="ls_view").set_value(view).run()
        at.button(key=button).click().run()
        assert not at.exception, at.exception[0].value
        assert len(at.session_state[key]["df"]) == 3
    at.radio(key="ls_view").set_value("PML by account").run()                    # the earlier result is still there
    assert not at.exception and at.session_state["td_result"]["res"][0]["read"] == 3


def test_tvar_by_policy_view():
    at = go("policy")
    at.radio(key="ls_view").set_value("TVaR by policy").run()
    at.number_input(key="tv_rp").set_value(200).run()
    at.button(key="tv_go").click().run()
    assert not at.exception, at.exception[0].value
    assert "Contribution to TVaR 200" in at.session_state["tv_result"]["res"][0]["df"].columns and at.session_state["td_result"]["rp"] == 250


def test_the_other_views():
    at = go("policy")
    for view, k in (("Rate adequacy", "lrt"), ("Data quality", "ldq"), ("EP by state", "lst")):
        at.radio(key="ls_view").set_value(view).run()
        at.button(key=f"{k}_go").click().run()
        assert not at.exception, (view, at.exception[0].value)
        assert f"{k}_result" in at.session_state and not at.error, view
    at.radio(key="ls_view").set_value("Rate adequacy").run()
    at.number_input(key="lrt_exp").set_value(90).run()
    assert "100% or more" in at.error[0].value and not at.exception
    at.radio(key="ls_view").set_value("Change").run()
    assert "at least two" in at.info[0].value


def test_change_view():
    at = AppTest.from_string(SCRIPT.replace("MODE", "'policy'").replace("class Conn:", "twin = lambda f: (f.analyses.update({'2': {**f.analyses['1'], 'meta': {**f.analyses['1']['meta'], 'analysisId': 2}}}), f)[1]\n\n\nclass Conn:")
                             .replace("RiskData(T.Fake(rows, pf, \"HD\", 'policy', 1.0)", "RiskData(twin(T.Fake(rows, pf, \"HD\", 'policy', 1.0))"), default_timeout=60).run()
    at.text_input(key="ls_paste").set_value("1, 2").run()
    at.radio(key="ls_view").set_value("Change").run()
    at.multiselect(key="lch_before").set_value(["1"]).run()
    at.button(key="lch_go").click().run()
    assert not at.exception, at.exception[0].value
    assert at.session_state["lch_result"]["r"]["bridge"]["AAL"].tolist() == [15, 0, 0, 0, 0, 15]


def test_dynamic_layer_view():
    at = go("policy")
    at.radio(key="ls_view").set_value("Dynamic layer").run()
    assert "Type the account number" in at.info[0].value
    at.text_input(key="ly_acc").set_value("ACC10").run()
    at.button(key="ly_go").click().run()
    assert not at.exception, at.exception[0].value
    assert not at.error and at.text_area(key="ly_text").value == "15m xs 10m"
    calls = at.session_state["ly_loaded"]
    at.text_area(key="ly_text").set_value("30k xs 10k\n20k xs 0 50% prem 900\nnonsense").run()                  # no button: it recalculates by itself
    assert not at.exception, at.exception[0].value
    tables = [d.value for d in at.dataframe if "Average loss" in d.value.columns]
    assert tables[0]["Layer"].tolist() == ["30k xs 10k", "20k xs 0, 50% share"] and (tables[0]["Average loss"] > 0).all()
    assert "nonsense" in at.error[0].value and at.session_state["ly_loaded"] is calls
    at.text_input(key="ly_acc").set_value("ACC20").run()
    assert any("still account ACC10" in w.value for w in at.warning)
