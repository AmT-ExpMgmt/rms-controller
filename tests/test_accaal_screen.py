"""The Account AAL screen with the REAL analyses picker (search, filters, table): two widgets with one key only fail when both are on the page."""
from pathlib import Path

from streamlit.testing.v1 import AppTest

HERE = Path(__file__).resolve().parent
SCRIPT = f"""
import sys
sys.path[:0] = [{str(HERE.parent)!r}, {str(HERE)!r}]
import test_accaal as T
from rmsc import analyses as an
from rmsc.riskdata import RiskData, analyses_frame
from rmsc.ui import common as C, p_accaal


class Conn:
    host, risk_key, li_key = "h", "k" * 20, ""

    def risk(self):
        p = [T.pol(1, 10, "POL-7", "EQ", 60), T.pol(2, 10, "POL-7", "WS", 40), T.pol(3, 20, "POL-2", "EQ", 30)]
        return RiskData(T.FakeHttp(T.EQWS, {{"1": T.edm(p)}}), self.host, self.risk_key, "rg")


metas = [{{**a["meta"], "createDate": "2026-12-07T12:13:00Z", "appAnalysisId": 100 + i, "analysisStatus": "Analyzed", "username": "me"}} for i, a in enumerate(T.EQWS.values())]
C.analyses_store()[C._akey(Conn())] = {{"df": an.with_search_column(analyses_frame(metas)), "when": "now", "seconds": 0, "new": None}}
p_accaal.render(Conn())
"""


def test_screen_with_the_real_picker():
    at = AppTest.from_string(SCRIPT, default_timeout=60).run()
    assert not at.exception, at.exception[0].value
    at.text_input(key="aa_paste").set_value("1, 2").run()
    at.checkbox(key="aa_portfolio").check().run()
    at.button(key="aa_test").click().run()
    at.button(key="aa_levels").click().run()
    assert not at.exception, at.exception[0].value
    assert len(at.session_state["aa_level_result"]["res"]) == 2
    at.button(key="aa_go").click().run()
    assert not at.exception, at.exception[0].value
    df = at.session_state["aa_result"]["df"]
    assert df["Blanket Premium"].tolist() == [100, 30] and "Portfolio Name" in df.columns
    for label in at.selectbox(key="aa_premium_mode").options:                  # every premium choice, with a result already on the page
        at.selectbox(key="aa_premium_mode").select(label).run()
        at.button(key="aa_go").click().run()
        assert not at.exception, at.exception[0].value
