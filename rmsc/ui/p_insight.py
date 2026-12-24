"""Rate adequacy, data quality, change between two sets of analyses, and EP by state (views of the Losses screen)."""
from __future__ import annotations

import pandas as pd
import streamlit as st

from .. import charts, exports
from .. import insight as I
from .. import locaal as L
from ..accaal import PREMIUM_MODES, account_aal
from ..config import redact
from ..tail import MAX_RP, MIN_RP
from . import common as C

ss = st.session_state
MODES = {v: k for k, v in PREMIUM_MODES.items()}
RED, AMBER, GREEN, INK, BLUE = "#B23A48", "#B7791F", "#2E7D5B", "#14304D", "#1F4A75"


def _cfg(df: pd.DataFrame) -> dict:
    """Number formats by column name: percentages, money, and whatever else as it is."""
    out = {}
    for c in df.columns:
        if not pd.api.types.is_numeric_dtype(df[c]):
            continue
        if "%" in c:
            out[c] = st.column_config.NumberColumn(c, format="%.4f%%" if c.startswith("Loss rate") else "%.1f%%")
        elif c not in ("Accounts", "Locations", "With a problem", "Rank"):
            out[c] = st.column_config.NumberColumn(c, format="localized", step=1)
    return out


def _table(df: pd.DataFrame, **kw) -> None:
    C.dataframe(df, hide_index=True, column_config=_cfg(df), **kw, **C.STRETCH)


def _start(conn: C.Conn, ids: list, label: str, key: str) -> bool:
    if not ids:
        st.info("Select one or more analyses above.")
        return False
    return st.button(label, type="primary", key=key) and C.need_key(conn, "risk")


def _bad(log: pd.DataFrame) -> None:
    for r in log.to_dict("records"):
        if not str(r["Status"]).startswith("OK"):
            st.warning(f"Analysis {r['Analysis ID']}: {r['Status']}")


# ---------------------------------------------------------------------------------------------- rate adequacy
def rate(conn: C.Conn, ids: list) -> None:
    a, b = st.columns([1, 3])
    persp = a.selectbox("Perspective", ["GR", "GU"], key="lrt_persp")
    mode = b.selectbox("Blanket premium", list(MODES), key="lrt_mode", help="Is the premium split by peril, or repeated in full on each? See AAL by policy / account.")
    c = st.columns(4)
    vol = c[0].number_input("Volatility load (% of AAL)", 0.0, 1000.0, 30.0, 5.0, key="lrt_vol", help="Extra charged on top of the average loss because cat losses are uncertain.")
    exp = c[1].number_input("Expenses (% of premium)", 0.0, 100.0, 30.0, 1.0, key="lrt_exp", help="Commission, tax and running costs.")
    oth = c[2].number_input("Other losses (% of premium)", 0.0, 100.0, 20.0, 1.0, key="lrt_oth", help="Expected non-cat losses, such as fire and theft.")
    mar = c[3].number_input("Profit margin (% of premium)", 0.0, 100.0, 5.0, 1.0, key="lrt_mar")
    st.caption("These loads are example values, not your company's. Set your own before using the result. Changing them recalculates straight away.")
    if _start(conn, ids, "Read AAL and premium", "lrt_go"):
        bar = st.progress(0.0, text="Starting...")
        r = account_aal(conn.risk(), [{"analysis_id": i, "perspectives": [persp]} for i in ids], lambda f, t: bar.progress(f, text=t), MODES[mode], check_totals=False)
        bar.empty()
        ss["lrt_result"] = {"r": r, "persp": persp, "ids": ids}
    held = ss.get("lrt_result")
    if not held:
        return
    r, persp = held["r"], held["persp"]
    _bad(r["log"])
    if r["df"].empty or L.total_label(persp) not in r["df"]:
        return
    try:
        df, t = I.rate_adequacy(r["df"], persp, vol, exp, oth, mar)
    except ValueError as exc:
        st.error(str(exc))
        return
    pct = t["actual"] / t["technical"] * 100 if t["technical"] else None
    C.section("Result")
    if len(t["currencies"]) > 1:
        st.warning("The accounts are in several currencies, so the totals mix them: " + ", ".join(t["currencies"]) + ".")
    C.kpis([("Actual premium", f"{t['actual']:,.0f}", f"{len(df) - t['no_premium']:,} accounts with a premium", INK), ("Technical premium", f"{t['technical']:,.0f}", "same accounts", BLUE),
            ("Actual % of technical", f"{pct:.0f}%" if pct is not None else "-", "100% or more is adequate", GREEN if pct and pct >= 100 else RED),
            ("Below technical", f"{t['below']:,}", f"accounts, short by {t['shortfall']:,.0f}", RED if t["below"] else GREEN)])
    gone = I.missing_perils(r["policies"], r["log"])
    if gone:
        st.warning("These accounts also have policies for " + ", ".join(gone) + ", but no such analysis was picked. Their premium is counted and their losses are not, so the rates look better than "
                   "they are.")
    for e in r["edms"]:
        if e["Premium problem"]:
            st.warning(f"{e['EDM Name']}: premium left blank - {e['Premium problem']}.")
        elif e["Premium"]:
            (st.warning if e["Look"] else st.caption)(f"{e['EDM Name']}: blanket premium {e['Premium']}.")
    if t["no_premium"]:
        st.caption(f"{t['no_premium']:,} account(s) have no usable premium and are left out of the totals.")
    _table(df, height=420)
    loads = pd.DataFrame([{"Load": k, "%": v} for k, v in (("Volatility (of AAL)", vol), ("Expenses", exp), ("Other losses", oth), ("Margin", mar))])
    C.downloads("Rate adequacy", f"{len(df)}_accounts", {f"rate_adequacy_{exports.stamp()[:8]}.xlsx": exports.xlsx_bytes({"Rate adequacy": df, "Loads": loads})}, {"analyses": held["ids"]}, key="lrt_dl")


# ---------------------------------------------------------------------------------------------- data quality
def quality(conn: C.Conn, ids: list) -> None:
    persp = st.columns([1, 3])[0].selectbox("Perspective", ["GR", "GU"], key="ldq_persp")
    if _start(conn, ids, "Check the data", "ldq_go"):
        bar = st.progress(0.0, text="Starting...")
        loc, log = L.location_aal_by_peril(conn.risk(), [{"analysis_id": i, "perspectives": [persp]} for i in ids], progress=lambda f, t: bar.progress(min(f, 1.0), text=t))
        bar.empty()
        q = I.data_quality(loc, L.aal_columns(loc)) if len(loc) else None
        files = {}
        if q and len(q["summary"]):
            files = {f"data_quality_{exports.stamp()}.xlsx": exports.xlsx_bytes({"Summary": q["summary"], "Accounts": q["accounts"], "Locations to fix": q["locations"].head(50_000)})}
        ss["ldq_result"] = {"q": q, "log": log, "ids": ids, "files": files}
    held = ss.get("ldq_result")
    if not held:
        return
    _bad(held["log"])
    q = held["q"]
    if not q or q["summary"].empty:
        st.info("No locations with details came back, so there is nothing to check.")
        return
    C.section("Result")
    top = q["summary"].iloc[0]
    C.kpis([("AAL on complete data", f"{q['clean_aal']:.0f}%" if q["clean_aal"] is not None else "-", "of the AAL has none of these problems", GREEN if (q["clean_aal"] or 0) >= 80 else AMBER),
            ("Biggest problem", top["Problem"], f"{top['% of AAL']:.0f}% of the AAL", INK), ("Locations to look at", f"{len(q['locations']):,}", "with at least one problem", BLUE)])
    if q["unmatched"]:
        st.warning(f"{q['unmatched']:,} location(s) could not be found in the EDM and are left out.")
    _table(q["summary"])
    st.markdown("**Fix these first** - the locations with a problem, largest AAL first")
    _table(q["locations"], height=360)
    with st.expander("By account"):
        _table(q["accounts"])
    C.downloads("Data quality", "check", held["files"], {"analyses": held["ids"]}, key="ldq_dl")


# ---------------------------------------------------------------------------------------------- change
def change(conn: C.Conn, ids: list) -> None:
    if len(ids) < 2:
        st.info("Select at least two analyses above: the earlier one(s) and the later one(s).")
        return
    held_list = C.cached_analyses(conn)
    names = {}
    if held_list is not None and {"analysisId", "analysisName", "peril"} <= set(held_list["df"].columns):
        d = held_list["df"]
        names = {str(i): f"{p} - {n} ({i})" for i, n, p in zip(d["analysisId"], d["analysisName"], d["peril"])}
    C._keep_valid("lch_before", ids)
    before = st.multiselect("Which of these are the earlier ones?", ids, key="lch_before", format_func=lambda i: names.get(str(i), str(i)), help="The rest are taken as the later ones. Use the same "
                            "perils on both sides.")
    after = [i for i in ids if i not in before]
    a, b, c = st.columns([1, 1.6, 2.4])
    persp = a.selectbox("Perspective", ["GR", "GU"], key="lch_persp")
    match = b.selectbox("Match accounts on", ["Account Number", "Account Name"], key="lch_match", help="Use the name if account numbers change at renewal.")
    mode = c.selectbox("Blanket premium", list(MODES), key="lch_mode")
    if not before or not after:
        st.info("Choose the earlier analyses; leave at least one as the later side.")
    elif st.button("Compare", type="primary", key="lch_go") and C.need_key(conn, "risk"):
        bar = st.progress(0.0, text="Starting...")
        r = I.run_compare(conn.risk(), before, after, persp, match, MODES[mode], lambda f, t: bar.progress(min(f, 1.0), text=t))
        bar.empty()
        files = {f"aal_change_{exports.stamp()}.xlsx": exports.xlsx_bytes({"Bridge": r["bridge"], "By peril": r["perils"], "Accounts": r["accounts"], "Log": r["log"]})} if len(r["bridge"]) else {}
        ss["lch_result"] = {"r": r, "files": files, "ids": ids, "match": match}
    held = ss.get("lch_result")
    if not held:
        return
    r = held["r"]
    for t in r["problems"]:
        st.warning(f"Analysis {t}")
    if r["bridge"].empty:
        st.error("The two sides have no peril in common, so there is nothing to compare.")
        return
    C.section("Result")
    v = r["bridge"].set_index("Step")["AAL"]
    diff = v["AAL after"] - v["AAL before"]
    C.kpis([("AAL before", f"{v['AAL before']:,.0f}", "", INK), ("AAL after", f"{v['AAL after']:,.0f}", f"{diff:+,.0f}" + (f" ({diff / v['AAL before']:+.1%})" if v["AAL before"] else ""), BLUE),
            ("New less lost accounts", f"{v['New accounts'] + v['Lost accounts']:+,.0f}", "business won and lost", INK),
            ("Accounts in both", f"{v['Exposure (TIV) change'] + v['Risk and rate change']:+,.0f}", f"{r['matched']:,} accounts", INK)])
    if r["models"]:
        st.warning("The model differs between the two sides, so part of the change is the model and not the business. " + "; ".join(r["models"]) + ".")
    if r["left_out"]:
        st.warning("Only perils on both sides are compared. Left out: " + ", ".join(r["left_out"]) + ".")
    if r["matched"] < 0.2 * len(r["accounts"]):
        st.warning(f"Only {r['matched']:,} of {len(r['accounts']):,} accounts were found on both sides. If numbers change at renewal, match on Account Name instead.")
    if r["kept_apart"]:
        st.warning(f"{r['kept_apart']:,} row(s) share an account number across several RMS accounts with a loss for the same peril; they were added up here and may count a loss twice.")
    _table(r["bridge"])
    with st.expander("By peril", expanded=len(r["perils"]) > 1):
        _table(r["perils"])
    st.markdown("**Accounts** - largest change first")
    _table(r["accounts"], height=420)
    C.downloads("AAL change", "compare", held["files"], {"analyses": held["ids"], "matched_on": held["match"]}, key="lch_dl")


# ---------------------------------------------------------------------------------------------- EP by state
def state(conn: C.Conn, ids: list) -> None:
    a, b, _ = st.columns([1, 1, 3])
    persp = a.selectbox("Perspective", ["GR", "GU"], key="lst_persp")
    rp = int(b.number_input("Return period (years)", min_value=MIN_RP, max_value=MAX_RP, value=250, step=50, key="lst_rp"))
    if _start(conn, ids, "Get EP by state", "lst_go"):
        bar, res = st.progress(0.0, text="Starting..."), []
        for k, i in enumerate(ids):
            try:
                res.append(I.ep_by_state(conn.risk(), i, persp, rp, lambda f, t, k=k: bar.progress(min((k + f) / len(ids), 1.0), text=t)))
            except Exception as exc:                                              # noqa: BLE001 - one analysis must not lose the others
                res.append({"Analysis ID": str(i), "Analysis Name": "", "Peril": "", "problem": redact(f"{type(exc).__name__}: {exc}", conn.risk_key)[:300], "df": pd.DataFrame(), "curves": {}})
        bar.empty()
        sheets = {f"{r['Peril'] or 'Analysis'} {r['Analysis ID']}": r["df"] for r in res if len(r["df"])}
        ss["lst_result"] = {"res": res, "rp": rp, "ids": ids, "files": {f"ep_by_state_{exports.stamp()}.xlsx": exports.xlsx_bytes(sheets)} if sheets else {}}
    held = ss.get("lst_result")
    if not held:
        return
    for r in held["res"]:
        C.section(f"{r['Peril'] or 'Analysis'} {r['Analysis ID']} - {r['Analysis Name']}")
        if r["problem"]:
            st.error(r["problem"])
            continue
        if r["no_ep"]:
            st.warning(f"No EP by state: {r['no_ep']}. RMS saves it only when the output profile includes the Admin1 (state) output level for EP; the analysis then has to be rerun. "
                       "AAL and TIV by state are shown below, because they come from the locations.")
        for t in r["notes"]:
            st.warning(t)
        _table(r["df"], height=360)
        if r["curves"]:
            if r.get("portfolio"):
                st.caption(f"The whole portfolio's 1-in-{held['rp']} (OEP) is {r['portfolio']:,.0f} {r['Currency']}. The states add up to more, because their worst years are different years.")
            order = [s for s in r["df"]["State"] if s in r["curves"]] or list(r["curves"])
            pick = st.selectbox("Show the curve for", order, key=f"lst_curve_{r['Analysis ID']}")
            frame = I.curve_frame(r["curves"][pick])
            if len(frame):
                st.altair_chart(charts.ep_chart(frame, title=pick, currency=r["Currency"], mark_rp=held["rp"]), **C.STRETCH)
    if held["files"]:
        C.downloads("EP by state", f"1_in_{held['rp']}", held["files"], {"analyses": held["ids"]}, key="lst_dl")
