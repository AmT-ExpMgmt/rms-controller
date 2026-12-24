"""The grouped menu, and the short notes above a result (every warning is made to show once)."""
import importlib
import re
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

from rmsc.ui import style
from test_tail_screen import go

ROOT = Path(__file__).resolve().parent.parent
NAMES = [label for _g, screens in style.MENU for label, _m in screens]


def test_every_screen_is_on_the_menu_once():
    assert len(set(NAMES)) == len(NAMES) == 11 and len(set(style.SCREENS)) == 11
    assert all(callable(importlib.import_module(f"rmsc.ui.{m}").render) for m in style.SCREENS)


def test_group_names_stand_above_the_right_screen():
    at = [int(n) for n in re.findall(r"nth-of-type\((\d+)\)::before \{ content", style.CSS)]
    firsts = [NAMES.index(screens[0][0]) + 1 for _g, screens in style.MENU]
    assert at == firsts == [1, 6, 7, 10]


def test_nothing_points_at_a_screen_by_number():
    files = [ROOT / "README.md", ROOT / "streamlit_app.py", *(ROOT / "rmsc").rglob("*.py")]
    assert not [f.name for f in files if re.search(r"\bscreens? \d", f.read_text(encoding="utf-8"))]


def _view(view, button, key):
    at = go("policy")
    at.radio(key="ls_view").set_value(view).run()
    at.button(key=button).click().run()
    assert not at.exception, at.exception[0].value
    return at, at.session_state[key]


VIEWS = [("AAL by location", "la_go", "la_result"), ("AAL by policy / account", "aa_go", "aa_result")]


@pytest.mark.parametrize("view,button,key", VIEWS)
def test_a_problem_still_warns_and_an_empty_result_opens(view, button, key):
    at, res = _view(view, button, key)
    assert [t.label for t in at.tabs][-1] == "Checks" and len(at.warning) <= 1
    log = res["log"].copy()
    log["Overwritten cells"], log["Number conflicts"], log["Numbers from EDM"] = 2, 3, 4
    log["Status"] = "Skipped - Sub-peril: not split out"
    res = {**res, "log": log}
    if key == "aa_result":
        res.update(unmatched=2, other_currency=1, edms=[{"EDM Name": "E", "Premium": "added up", "Look": True, "Premium problem": "", "Account problem": "timeout"}])
    else:
        res.update(zero_filled=5, top_n=10)
    at.session_state[key] = res
    at.run()
    assert not at.exception, at.exception[0].value
    said = " ".join(w.value for w in at.warning)
    wanted = ["Two analyses fill the same column", "gave no location AAL"]
    wanted += ["have no account", "another currency", "Check the premium", "Account numbers may be missing"] if key == "aa_result" else ["3 rows not matched", "was not split out"]
    assert all(w in said for w in wanted), said
    at.session_state[key] = {**res, "df": res["df"].iloc[0:0]}
    at.run()
    assert not at.exception, at.exception[0].value
