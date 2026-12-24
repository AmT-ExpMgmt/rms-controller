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
    box = lambda k: at.text_input(key=k)                                       # noqa: E731
    assert not at.error and [box(k).value for k in ("ly_lim", "ly_att", "ly_line")] == ["15,000,000", "10,000,000", "100%"]
    calls, table = at.session_state["ly_loaded"], lambda: next(d.value for d in at.dataframe if "Average loss" in d.value.columns)
    missing = lambda: next(w.value for w in at.warning if "Not included" in w.value)                     # noqa: E731
    assert table()["Layer"].tolist() == ["15m xs 10m"] and "likely to be too high" in missing() and "only Flood" in missing()
    for k, v, full in (("ly_lim", "30k", "30,000"), ("ly_att", "10K", "10,000")):
        box(k).set_value(v).run()                                                # no button: it recalculates by itself
        assert box(k).value == full
    all_of_it = table()["Average loss"].iloc[0]
    box("ly_line").set_value("40").run()
    assert not at.exception and box("ly_line").value == "40%" and table()["Layer"].iloc[0] == "30k xs 10k, 40% line" and 0 < table()["Average loss"].iloc[0] < .41 * all_of_it
    at.text_area(key="ly_text").set_value("20k xs 0 50% prem 900\nnonsense").run()
    assert table()["Layer"].tolist() == ["30k xs 10k, 40% line", "20k xs 0, 50% line"] and "nonsense" in at.error[0].value
    before = table()["Average loss"].tolist()
    box("ly_flat_1").set_value("5k").run()
    assert not at.exception and "none typed, so the loss" not in missing() and at.session_state["ly_loaded"] is calls and box("ly_flat_1").value == "5,000"
    now = table()
    assert (now["Average loss"] < before).all() and now["Average loss, no deductibles or sublimits"].tolist() == before
    box("ly_sub_1").set_value("12,000").run()
    assert (table()["Average loss"] < now["Average loss"]).all() and "Yearly sublimits" in missing()
    box("ly_pct_1").set_value("5").run()
    assert not at.exception and any("5% per site, at least 5k; sublimit 12k (exact)" in c.value for c in at.caption)
    box("ly_sub_1").set_value("12").run()                                       # 12 what? nothing is shown until it is clear
    assert any("12M or 12K" in e.value for e in at.error) and not any("Average loss" in d.value.columns for d in at.dataframe) and box("ly_sub_1").value == "12"
    box("ly_sub_1").set_value("").run()
    box("ly_lim").set_value("0").run()                                           # the second layer is still shown, the empty box is pointed out
    assert not at.exception and any("limit of more than 0" in e.value for e in at.error)
    at.text_input(key="ly_acc").set_value("ACC20").run()
    assert any("still account ACC10" in w.value for w in at.warning)
    at.selectbox(key="ly_start").set_value("Gross (GR): only if RMS has no layer on the account").run()
    at.button(key="ly_go").click().run()
    assert not at.exception and any("layer on top of a layer" in w.value for w in at.warning)
