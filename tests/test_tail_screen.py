"""The 1-in-250 screen with the real analyses picker."""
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
from rmsc.ui import common as C, p_tail

rows = T.make_plt()
pf = pd.concat(rows.values()).groupby(["periodId", "eventId"], as_index=False)["positionValue"].sum().assign(simulationPeriods=T.N)


class Conn:
    host, risk_key, li_key = "h", "k" * 20, ""

    def risk(self):
        return RiskData(T.Fake(rows, pf, "HD", MODE, 1.0), self.host, self.risk_key, "rg")


m = {{**T.meta("1", "Flood"), "createDate": "2026-12-07T12:13:00Z", "appAnalysisId": 77, "analysisStatus": "Analyzed", "username": "me"}}
C.analyses_store()[C._akey(Conn())] = {{"df": an.with_search_column(analyses_frame([m])), "when": "now", "seconds": 0, "new": None}}
p_tail.render(Conn())
"""


def go(mode):
    at = AppTest.from_string(SCRIPT.replace("MODE", repr(mode)), default_timeout=60).run()
    at.text_input(key="td_paste").set_value("1").run()
    at.button(key="td_go").click().run()
    assert not at.exception, at.exception[0].value
    return at


def test_screen_shows_the_accounts():
    at = go("policy")
    assert at.session_state["td_result"]["res"][0]["read"] == 3 and any("differs from RMS" in w.value for w in at.warning)


def test_screen_explains_when_nothing_was_saved():
    assert any("rerun" in e.value for e in go("none").error)
