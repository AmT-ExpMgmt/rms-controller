"""PML by account and TVaR by policy (on the Losses screen): what drives the portfolio's loss at any return period, one table per analysis."""
from __future__ import annotations

from typing import Optional

import pandas as pd
import streamlit as st

from .. import exports
from ..config import redact
from ..tail import MAX_RP, MIN_RP, band_text, labels, summary_frame, tail_drivers
from . import common as C

ss = st.session_state
BASIS = {"Occurrence (OEP): the largest event of the year": "OEP", "Aggregate (AEP): the whole year": "AEP"}
RED, AMBER, GREEN = "#B23A48", "#B7791F", "#2E7D5B"


def render(conn: C.Conn, ids: Optional[list] = None, by: str = "account") -> None:
    """ids: the analyses picked on the Losses screen; None = a screen of its own, with its own picker. by: 'account' (PML) or 'policy' (TVaR)."""
    k_ = "td" if by == "account" else "tv"
    if ids is None:
        C.title("PML by account" if by == "account" else "TVaR by policy", "Pick one analysis per peril; see what drives the portfolio's tail.")
        ids = C.pick_analyses(conn, k_)
    a, b, c, d = st.columns([1, 1, 2.4, 1.6])
    persp = a.selectbox("Perspective", ["GR", "GU"], key=f"{k_}_persp", help="Gross or ground up. After treaties, a loss cannot be shared over accounts by adding up.")
    rp = int(b.number_input("Return period (years)", min_value=MIN_RP, max_value=MAX_RP, value=250, step=50, key=f"{k_}_rp",
                            help=f"Any whole number from {MIN_RP} to {MAX_RP:,}, for example 100, 250 or 1000. Change it and press the button again."))
    basis = c.selectbox("Curve", list(BASIS), key=f"{k_}_basis", help="Aggregate works for HD analyses only; DLM analyses always use occurrence.")
    top_n = d.number_input("Accounts to read (0 = all)", min_value=0, value=50, step=25, key=f"{k_}_top",
                           help="The accounts with the largest AAL. Each is a separate read from RMS, so more takes longer. The result says how much of the loss they cover.")
    if not ids:
        st.info("Select one or more analyses above.")
    else:
        st.caption(f"{len(ids)} analysis(es), each on its own. The analysis must have been run with an output profile that saves event losses by policy or account; if not, this says so.")
        if st.button("Find the accounts" if by == "account" else "Find the policies", type="primary", key=f"{k_}_go") and C.need_key(conn, "risk"):
            bar, res = st.progress(0.0, text="Starting..."), []
            for k, i in enumerate(ids):
                try:
                    res.append(tail_drivers(conn.risk(), i, persp, float(rp), BASIS[basis], int(top_n), lambda f, t, k=k: bar.progress((k + f) / len(ids), text=t)))
                except Exception as exc:                                          # noqa: BLE001 - one analysis must not lose the others
                    res.append({"Analysis ID": str(i), "Analysis Name": "", "Peril": "", "Engine": "", "Currency": "", "basis": BASIS[basis], "notes": [], "df": pd.DataFrame(),
                                "problem": redact(f"{type(exc).__name__}: {exc}", conn.risk_key)[:300]})
            bar.empty()
            summ, stamp = summary_frame(res, rp), exports.stamp()
            sheets = {"Summary": summ, **{f"{r['Peril'] or 'Analysis'} {r['Analysis ID']}": r["df"] for r in res if len(r["df"])}}
            ss[f"{k_}_result"] = {"by": by, "res": res, "rp": rp, "persp": persp, "ids": ids, "files": {f"{'pml_by_account' if by == 'account' else 'tvar_by_policy'}_{rp}_{stamp}.xlsx": exports.xlsx_bytes(sheets)}}
    _show(k_)


def _show(k_: str) -> None:
    held = ss.get(f"{k_}_result")
    if not held:
        return
    rp, lb, pol = held["rp"], labels(held["rp"]), held["by"] == "policy"
    for r in held["res"]:
        C.section(f"{r['Peril'] or 'Analysis'} {r['Analysis ID']} - {r['Analysis Name']}")
        if r["problem"]:
            st.error(r["problem"])
            continue
        df, ccy = r["df"], r["Currency"]
        gap = abs(r["pml"] / r["rms_pml"] - 1) * 100 if r["rms_pml"] else None
        cover, measure = (r["covered_tvar"], f"TVaR {rp}") if pol else (r["covered_pml"], f"1-in-{rp}")
        C.kpis([(f"1-in-{rp} ({r['basis']}, {held['persp']})", f"{r['pml']:,.0f}", ccy, "#14304D"),
                ("RMS's own figure", f"{r['rms_pml']:,.0f}" if r["rms_pml"] else "-", f"{gap:.1f}% apart" if gap is not None else "not available", GREEN if gap is not None and gap <= r["tolerance"] else AMBER),
                (f"TVaR {rp}", f"{r['tvar']:,.0f}", (f"RMS has {r['rms_tvar']:,.0f}" if r["rms_tvar"] else f"{ccy}, the average beyond the 1-in-{rp}"), "#1F4A75"),
                ("Covered", f"{cover:.0f}%", f"of the {measure}, by {r['read']:,} of {r['accounts']:,} accounts", GREEN if 90 <= cover <= 102 else AMBER)])
        if r.get("range"):
            st.caption(f"Uncertainty: with this many simulated years, the 1-in-{rp} is {r['range'][0]:,.0f} to {r['range'][1]:,.0f} (95% range). That is simulation noise only; it does not cover errors in the data or the model.")
        for t in r["notes"]:
            st.warning(t)
        if cover < 90:
            st.caption(f"The accounts read explain {cover:.0f}% of the {measure}. Raise 'Accounts to read' to find the rest: an account with a small AAL can still matter in the tail.")
        money = [lb["pml"], lb["tvar"], lb["alone"], lb["alone_tvar"], "Blanket Premium", "Blanket Limit", "TIV", f"AAL ({held['persp']})"]
        cfg = {**{x: st.column_config.NumberColumn(x, format="localized", step=1) for x in money},
               **{x: st.column_config.NumberColumn(x, format="%.1f%%") for x in (lb["pml%"], lb["cum"], lb["tvar%"], "% of AAL", lb["div"], lb["prem"])},
               **{x: st.column_config.NumberColumn(x, format="%.1fx") for x in (lb["ratio"], lb["tratio"])}}
        C.dataframe(df, hide_index=True, height=380, column_config={x: v for x, v in cfg.items() if x in df.columns}, **C.STRETCH)
        if pol:
            st.caption(f"{r['tail']}; event losses read {r['route']}. '{lb['tvar']}' is the policy's average loss when the portfolio is beyond its 1-in-{rp}; these add up. "
                       f"'{lb['alone_tvar']}' is its average loss beyond its own 1-in-{rp}; these do not. Diversification is the gap between the two. "
                       "The premium is the one on the policy record: if yours repeats the full premium on every peril, read '% of premium' with care.")
        else:
            st.caption(f"{r['tail']}; event losses read {r['route']}. Above 1x in '{lb['ratio']}' means the account weighs more in the tail than its AAL suggests. "
                       f"The contribution to the 1-in-{rp} is averaged over the {band_text(rp)} losses, because a single event would be a lottery.")
    st.caption("Each peril has its own PML and TVaR. They cannot be added up into an all-perils figure.")
    if any(len(r["df"]) for r in held["res"]):
        C.downloads("TVaR by policy" if pol else "PML by account", f"1_in_{rp}", held["files"], {"analyses": held["ids"], "perspective": held["persp"], "return_period": rp}, key=f"{k_}_dl")
