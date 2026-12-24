"""11 - Exposure report: one analysis ID or one EDM -> a three-page summary to read, print or send."""
from __future__ import annotations

import streamlit as st
import streamlit.components.v1 as components

from .. import exports, report
from ..accaal import PREMIUM_MODES
from ..config import redact
from ..running import make_ports
from ..tail import MAX_RP, MIN_RP
from . import common as C
from .p_run import _pick_edm

ss = st.session_state
MODES = {v: k for k, v in PREMIUM_MODES.items()}


def _portfolio(conn: C.Conn, edm: dict) -> str:
    """The EDM's portfolio to report on; asked only when there is more than one."""
    cache = ss.setdefault("xr_ports", {})
    if edm["id"] not in cache:
        if not C.need_key(conn, "risk"):
            return ""
        with st.spinner("Reading the portfolios..."):
            rd = conn.risk()
            items, err = rd.paged(f"{rd.base}/exposures/{edm['id']}/portfolios", 100)
        if err and not items:
            st.error("Could not read the portfolios. " + redact(err, conn.risk_key))
            return ""
        cache[edm["id"]] = [p for p in make_ports(items) if p["role"] == "MAIN"]
    mains = {p["id"]: p["name"] for p in cache[edm["id"]]}
    if len(mains) < 2:
        return next(iter(mains), "")
    return st.selectbox("Portfolio", list(mains), format_func=mains.get, key=f"xr_port_{edm['id']}") or ""


def render(conn: C.Conn) -> None:
    C.title("Exposure report", "One analysis or one EDM in, a short report out: exposure, locations, premium, AAL and EP. Read it here, print it to PDF, or download it.")
    by_id = st.radio("Start from", ["An analysis ID", "An EDM"], horizontal=True, key="xr_from") == "An analysis ID"
    aid, edm, port = "", None, ""
    if by_id:
        aid = st.text_input("Analysis ID (long or short)", key="xr_id", placeholder="3312548").strip()
    else:
        edm = _pick_edm(conn, "xr")
        port = _portfolio(conn, edm) if edm else ""
    a, b, c = st.columns([1, 1.2, 2.6])
    persp = a.selectbox("Perspective", ["GR", "GU"], key="xr_persp")
    rp = int(b.number_input("Return period (years)", min_value=MIN_RP, max_value=MAX_RP, value=250, step=50, key="xr_rp"))
    mode = c.selectbox("Blanket premium", list(MODES), key="xr_mode", help="Is the premium split by peril, or repeated in full on each?")
    more = st.checkbox("Add the other perils run on the same portfolio (the newest analysis of each)", value=True, key="xr_all") if by_id else True
    sub = st.checkbox("Count fire following and storm surge in the total AAL", value=True, key="xr_sub", help="Untick if the main earthquake / windstorm analysis already contains them.")
    ready = bool(aid) if by_id else bool(edm and port)
    if st.button("Make the report", type="primary", key="xr_go", disabled=not ready) and C.need_key(conn, "risk"):
        bar = st.progress(0.0, text="Starting...")
        d = report.gather(conn.risk(), aid, edm, port, persp, float(rp), bool(more), bool(sub), MODES[mode], lambda f, t: bar.progress(f, text=t))
        bar.empty()
        res = {"problem": d["problem"]}
        if not d["problem"]:
            page, name = report.to_html(d), f"exposure_report_{exports.slug(d['portfolio'] or d['edm'], 40)}_{exports.stamp()}"
            res.update(html=page, files={f"{name}.html": page.encode("utf-8"), f"{name}.xlsx": exports.xlsx_bytes(report.sheets(d))}, label=d["portfolio"] or d["edm"], info={"edm": d["edm"], "analysis": aid})
        ss["xr_result"] = res
    held = ss.get("xr_result")
    if not held:
        return
    if held["problem"]:
        st.error("No report: " + held["problem"])
        return
    C.downloads("Exposure report", held["label"], held["files"], held["info"], key="xr_dl")
    st.caption("For a PDF, open the HTML file in your browser and choose Print, then Save as PDF.")
    components.html(held["html"], height=1100, scrolling=True)
