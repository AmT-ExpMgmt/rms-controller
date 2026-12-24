"""AAL by policy / account (on the Losses screen) number: one row per account with its policy number(s), blanket premium, TIV and an AAL column per peril and perspective."""
from __future__ import annotations

import time
from typing import Optional

import pandas as pd
import streamlit as st

from .. import exports, levels
from ..accaal import PREMIUM_MODES, account_aal, account_totals, diagnose_policies
from ..config import PERSPECTIVE_CODES
from ..locaal import DEFAULT_TOLERANCE_PCT, RATE_UNITS, add_loss_rates, is_total, tie_out_frame, tie_out_summary
from . import common as C

ss = st.session_state
XLSX_MAX_ROWS = 50_000
MODE_OPTIONS = {v: k for k, v in PREMIUM_MODES.items()}
UNIT_OPTIONS = {RATE_UNITS[k][2]: k for k in ("pct", "permille", "ratio")}
RED, AMBER, GREEN = "#B23A48", "#B7791F", "#2E7D5B"


def _fmt(df: pd.DataFrame) -> pd.DataFrame:
    """A copy for the small tables on the screen, with thousands separators. (The downloads keep the numbers.)"""
    out = df.copy()
    for c in out.columns:
        if c.startswith(("AAL sum", "RMS analysis", "Total AAL", "Largest", "Blanket")) or c == "Difference":
            out[c] = pd.to_numeric(out[c], errors="coerce").map(lambda v: "" if v != v else f"{v:,.0f}")
    return out


def _columns(df: pd.DataFrame) -> dict:
    """Number formats for the main table, which stays numeric so that a click on a header sorts it properly."""
    cfg = {}
    for c in df.columns:
        if " AAL (" in c or is_total(c) or c in ("Blanket Premium", "TIV"):
            cfg[c] = st.column_config.NumberColumn(c, format="localized", step=1)
        elif " loss rate " in c:
            cfg[c] = st.column_config.NumberColumn(c, format="%.4f")
        elif "% of premium" in c:
            cfg[c] = st.column_config.NumberColumn(c, format="%.2f%%")
    return cfg


def render(conn: C.Conn, ids: Optional[list] = None) -> None:
    """ids: the analyses picked on the Losses screen; None = a screen of its own, with its own picker."""
    if ids is None:
        C.title("AAL by account", "Pick analyses; get one row per account number with its policy number(s), blanket premium and the AAL for each peril side by side.")
        ids = C.pick_analyses(conn, "aa")
    a, b, c = st.columns([1.2, 2.2, 2.4], vertical_alignment="bottom")
    persps = a.multiselect("Perspectives", PERSPECTIVE_CODES, default=["GR"], key="aa_persp", help="Each must have been saved by the analysis's output profile.")
    mode_label = b.selectbox("Blanket premium", list(MODE_OPTIONS), key="aa_premium_mode",
                             help="RMS holds one policy record per peril. If each holds that peril's share, the shares are added. If each repeats the full premium, it must be "
                                  "counted once. Automatic compares the amounts and tells you which it used. Layers of one peril are always added.")
    combine = c.checkbox("One row per account number", value=True, key="aa_combine",
                         help="The FF and SS portfolios, or a copy of the EDM, can hold the same account number under another RMS Account ID. Ticked: they share one row, unless "
                              "two of them have a loss in the same column. Unticked: one row per RMS account.")
    with_pf = c.checkbox("Include portfolio name and ID", value=False, key="aa_portfolio",
                         help="Adds the Portfolio ID and Portfolio Name columns to the table and the downloads. The rows and figures stay the same: an account in two "
                              "portfolios stays on one row and lists both.")
    with st.expander("Totals, loss rate and the check against RMS"):
        x1, x2, x3 = st.columns(3)
        total_sub = x1.checkbox("Include fire following and storm surge in the total", value=True, key="aa_total_sub",
                                help="Untick if the main earthquake / windstorm analysis already contains them, so they are not counted twice.")
        refresh = x1.checkbox("Re-read the EDM locations", value=False, key="aa_refresh", help="They are kept for 10 minutes. Tick this after the EDM has been changed.")
        add_rate = x2.checkbox("Add loss rate (AAL / TIV)", value=True, key="aa_rate")
        unit_label = x2.selectbox("Loss rate as", list(UNIT_OPTIONS), key="aa_rate_unit", disabled=not add_rate)
        tie = x3.checkbox("Check each analysis against RMS's own AAL", value=True, key="aa_tie", help="Adds up each analysis's location AAL and compares it with the AAL RMS reports.")
        tol = x3.number_input("Tolerance (%)", min_value=0.0, max_value=100.0, value=float(DEFAULT_TOLERANCE_PCT), step=0.1, key="aa_tol", disabled=not tie)
    if not ids:
        st.info("Select one or more analyses above.")
        _show_results()
        return
    if not persps:
        st.info("Choose at least one perspective.")
        return
    st.caption(f"{len(ids)} analysis(es) x {len(persps)} perspective(s). Grouped (All Perils) analyses have no location-level results and are skipped.")
    g1, g2, g3, _ = st.columns([1.3, 1.8, 2.0, 2])
    go = g1.button("Get AAL by account", type="primary", key="aa_go")
    test = g2.button("Test accounts and premium (quick)", key="aa_test", help="Reads a few accounts and policies from the first analysis's EDM and shows what RMS sends.")
    probe = g3.button("What can I get by policy? (quick)", key="aa_levels", help="Asks RMS whether these analyses hold statistics, PML curves and event losses by policy, "
                      f"account or location, using one sample account. The first {levels.MAX_ANALYSES} analyses are checked. Nothing is changed in RMS.")
    if go and C.need_key(conn, "risk"):
        bar, t0 = st.progress(0.0, text="Starting..."), time.time()
        r = account_aal(conn.risk(), [{"analysis_id": i, "perspectives": persps} for i in ids], progress=lambda f, t: bar.progress(f, text=t),
                        premium_mode=MODE_OPTIONS[mode_label], include_sub=bool(total_sub), combine=bool(combine), with_portfolio=bool(with_pf), refresh_locations=bool(refresh),
                        check_totals=bool(tie), tolerance_pct=float(tol))
        bar.empty()
        df, unit = r["df"], UNIT_OPTIONS[unit_label]
        if add_rate:
            df, _new = add_loss_rates(df, unit)
        totals, ties, stamp = account_totals(df, r["made"]), tie_out_frame(r["log"]) if tie else pd.DataFrame(), exports.stamp()
        files = {}
        if len(df) <= XLSX_MAX_ROWS and len(r["policies"]) <= 4 * XLSX_MAX_ROWS:
            files[f"account_aal_{stamp}.xlsx"] = exports.xlsx_bytes({"AAL by Account": df, "Policies": r["policies"], "Totals": totals,
                                                                     "Tie-out": ties if not ties.empty else None, "Log": r["log"]})
        files.update({f"account_aal_{stamp}.csv": exports.csv_bytes(df), f"account_policies_{stamp}.csv": exports.csv_bytes(r["policies"]),
                      f"account_aal_log_{stamp}.csv": exports.csv_bytes(r["log"])})
        ss["aa_result"] = {**r, "df": df, "totals": totals, "ties": ties, "tie_on": bool(tie), "files": files, "ids": ids, "persps": persps,
                           "seconds": time.time() - t0, "rate": RATE_UNITS[unit][2] if add_rate else ""}
    if test and C.need_key(conn, "risk"):
        with st.spinner("Testing..."):
            ss["aa_diag"] = diagnose_policies(conn.risk(), ids[0])
    if probe and C.need_key(conn, "risk"):
        bar = st.progress(0.0, text="Starting...")
        ss["aa_level_result"] = {"persp": persps[0], "asked": len(ids), "res": levels.check_levels(conn.risk(), ids, persps[0], lambda f, t: bar.progress(f, text=t))}
        bar.empty()
    _show_levels()
    if ss.get("aa_diag"):
        C.section("Test of the first analysis")
        for s_ in ss["aa_diag"]:
            st.markdown(f"{':green[OK]' if s_['OK'] else ':red[Failed]'} **{s_['Step']}** - {s_['Detail']}")
    _show_results()


def _show_levels() -> None:
    held = ss.get("aa_level_result")
    if not held:
        return
    res = held["res"]
    C.section(f"What RMS holds by policy, account and location ({held['persp']})")
    if held["asked"] > len(res):
        st.caption(f"The first {len(res)} of {held['asked']} analyses were checked.")
    for r in res:
        st.markdown(f"**{r['Peril'] or 'Analysis'} {r['Analysis ID']}** ({r['Engine'] or 'unknown engine'}) - {r['says']}")
    C.dataframe(levels.summary_frame(res), hide_index=True, **C.STRETCH)
    with st.expander("Details - what RMS answered"):
        C.dataframe(levels.detail_frame(res), hide_index=True, **C.STRETCH)
        st.caption("Each analysis was tested with one account: the one with the largest location AAL.")


def _show_results() -> None:
    res = ss.get("aa_result")
    if not res:
        return
    df, log, pol = res["df"], res["log"], res["policies"]
    C.section("Result")
    bad = log[~log["Status"].astype(str).str.startswith("OK")] if not log.empty else log
    prem, has = pd.to_numeric(df["Blanket Premium"], errors="coerce"), int(df["Blanket Premium"].notna().sum())
    ccys = sorted({x for x in df.loc[prem.notna(), "Premium Currency"] if x})
    total = next(iter(res["made"]), None)
    aal_ccys = sorted({x for x in df["Currency"] if x})
    summ = tie_out_summary(log) if res["tie_on"] else None
    C.kpis([("Accounts", f"{len(df):,}", "rows", "#14304D"),
            ("Blanket premium", f"{prem.sum():,.0f}" if has and len(ccys) < 2 else "-", "several currencies" if len(ccys) > 1 else f"{' '.join(ccys)} on {has:,} of {len(df):,} rows".strip(),
             GREEN if has == len(df) and has else AMBER),
            (total or "Total AAL", f"{df[total].sum():,.0f}" if total and len(aal_ccys) < 2 else "-", "several currencies" if len(aal_ccys) > 1 else " ".join(aal_ccys), "#1F4A75"),
            ("Tie-out", "off" if summ is None else f"{summ['ties']} of {summ['checked']}", "not requested" if summ is None else "tie to RMS" + (f", {summ['gaps']} gap(s)" if summ["gaps"] else ""),
             "#8A94A6" if summ is None else RED if summ["gaps"] else GREEN if summ["checked"] else AMBER),
            ("Problems", f"{len(bad):,}", f"see the log below, {res['seconds']:.0f} s", RED if len(bad) else GREEN)])
    for e in res["edms"]:
        if e["Premium problem"]:
            st.warning(f"{e['EDM Name']}: the blanket premium is left blank - {e['Premium problem']}.")
        elif e["Premium"]:
            (st.warning if e["Look"] else st.caption)(f"{e['EDM Name']}: blanket premium {e['Premium']}.")
        else:
            st.warning(f"{e['EDM Name']}: none of these accounts has a policy in RMS, so there is no premium.")
        if e["Account problem"]:
            st.warning(f"{e['EDM Name']}: some account numbers may be missing - {e['Account problem']}.")
    if res["unmatched"]:
        st.warning(f"{res['unmatched']:,} location(s) with an AAL could not be matched to an account. They are on their own row so that the total still adds up.")
    apart = int(df["Note"].str.contains("kept apart").sum())
    if apart:
        st.warning(f"{apart:,} rows share an account number but were kept apart, because adding them could count the same loss twice. The Note column says why; the premium at the top counts each of them.")
    if int(log.get("Overwritten cells", pd.Series([0])).fillna(0).sum()):
        st.warning("Two of the analyses fill the same column for the same locations; the later one replaced the earlier. The log says which.")
    if res["other_currency"]:
        st.warning(f"{res['other_currency']:,} row(s) have a premium in another currency than the AAL, so their AAL % of premium is blank.")
    if len(bad):
        st.warning("Some analyses were skipped or returned no location AAL. The log says why.")
    if not df.empty:
        st.caption("AAL % of premium compares the perils you picked with the premium for ALL the account's policies, so pick every peril before reading it as a loss ratio. "
                   "Accounts with no AAL row in these analyses are not listed." + (f" Loss rate = AAL / TIV in {res['rate']}." if res["rate"] else ""))
        C.dataframe(df, hide_index=True, height=420, column_config=_columns(df), **C.STRETCH)
        C.downloads("Account AAL", f"{len(df)}_accounts", res["files"], {"analyses": res["ids"], "perspectives": res["persps"], "accounts": len(df), "tie_out": summ}, key="aa_dl")
    if not res["totals"].empty:
        with st.expander("Totals by column"):
            C.dataframe(_fmt(res["totals"]), hide_index=True, **C.STRETCH)
    if len(pol):
        with st.expander(f"Policies - {len(pol):,} records with their own premium"):
            C.dataframe(_fmt(pol), hide_index=True, **C.STRETCH)
    if summ is not None and not res["ties"].empty:
        with st.expander("Tie-out against RMS's own AAL", expanded=bool(summ["gaps"])):
            C.dataframe(_fmt(res["ties"]), hide_index=True, **C.STRETCH)
    with st.expander("Log - one row per analysis and perspective", expanded=bool(len(bad))):
        C.dataframe(log, hide_index=True, **C.STRETCH)
