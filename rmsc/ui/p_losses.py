"""6 - Losses: AAL by location, AAL by policy / account, PML by account and TVaR by policy, on one screen with one choice of analyses."""
from __future__ import annotations

import streamlit as st

from . import common as C
from . import p_accaal, p_locaal, p_tail

VIEWS = {"AAL by location": (p_locaal, "Every location with its address, TIV and the AAL for each peril side by side."),
         "AAL by policy / account": (p_accaal, "One row per account number with its policy number(s), blanket premium and the AAL for each peril side by side."),
         "PML by account": (p_tail, "How much each account adds to the portfolio's loss at the return period you type, and to the average loss beyond it (TVaR). One table per analysis."),
         "TVaR by policy": (p_tail, "How much each policy adds to the portfolio's average loss beyond the return period you type, against its own TVaR and its premium.")}


def render(conn: C.Conn) -> None:
    C.title("Losses", "Pick analyses once, then look at them by location, by policy / account, or in the tail.")
    ids = C.pick_analyses(conn, "ls")
    view = st.radio("Show", list(VIEWS), horizontal=True, key="ls_view")
    page, text = VIEWS[view]
    C.section(view)
    st.caption(text)
    if view == "TVaR by policy":
        page.render(conn, ids, by="policy")
    else:
        page.render(conn, ids)
