"""Dynamic layer (a view of the Losses screen): read one account's event losses once, then type layers and see their losses straight away."""
from __future__ import annotations

import pandas as pd
import streamlit as st

from .. import charts, exports
from .. import layer as Y
from ..config import redact
from . import common as C

ss = st.session_state
RED, AMBER, GREEN, INK, BLUE = "#B23A48", "#B7791F", "#2E7D5B", "#14304D", "#1F4A75"
START = {"Ground up (GU)": "GU", "Gross (GR): only if RMS has no layer on the account": "GR"}
MONEY = ["Average loss", "Volatility (SD)", *[f"1-in-{r}" for r in Y.RPS], "1-in-250, whole year", "Premium", "Loss before the layer (mean)", "Expected layer loss"]


def _cfg(df: pd.DataFrame) -> dict:
    out = {c: st.column_config.NumberColumn(c, format="localized", step=1) for c in df.columns if c in MONEY or "once in" in c or "AAL" in c or c == "Events"}
    out |= {c: st.column_config.NumberColumn(c, format="%.2f%%") for c in ("% of limit", "Loss ratio %") if c in df.columns}
    return out | ({"Annual rate": st.column_config.NumberColumn("Annual rate", format="%.6f")} if "Annual rate" in df.columns else {})


def _read(conn: C.Conn, ids: list, account: str, persp: str) -> None:
    bar, reads = st.progress(0.0, text="Starting..."), []
    for k, i in enumerate(ids):
        try:
            reads.append(Y.read_one(conn.risk(), i, account, persp, lambda f, t, k=k: bar.progress(min((k + f) / len(ids), 1.0), text=t)))
        except Exception as exc:                                                  # noqa: BLE001 - one analysis must not lose the others
            reads.append({"Analysis ID": str(i), "Analysis Name": "", "Peril": "", "Engine": "", "Currency": "", "code": "", "tag": "", "hd": False, "notes": [], "rows": pd.DataFrame(), "weight": 0.0, "aal": None,
                          "loc_aal": None, "gross_aal": None, "tiv": None, "route": "", "number": "", "name": "", "problem": redact(f"{type(exc).__name__}: {exc}", conn.risk_key)[:300]})
    bar.empty()
    ss["ly_loaded"] = {"reads": reads, "account": account, "persp": persp, "ids": list(ids)}


def render(conn: C.Conn, ids: list) -> None:
    a, b = st.columns([1.4, 2])
    account = a.text_input("Account number (or exact name)", key="ly_acc").strip()
    persp = START[b.selectbox("Start from", list(START), key="ly_start",
                              help="Ground up has no deductible in it. If RMS holds the account with its site deductibles but no layer, gross is the loss after those deductibles, which is a better start.")]
    if not ids:
        st.info("Select one or more analyses above.")
    elif not account:
        st.info("Type the account number, then load its losses.")
    elif st.button("Load the account's losses", type="primary", key="ly_go") and C.need_key(conn, "risk"):
        _read(conn, ids, account, persp)
    held = ss.get("ly_loaded")
    if held:
        if (account, persp, list(ids)) != (held["account"], held["persp"], held["ids"]):
            st.warning(f"Below is still account {held['account']} ({held['persp']}). Press the button to load your new choice.")
        _layers(held)


def _layers(held: dict) -> None:
    reads, good = held["reads"], [r for r in held["reads"] if not r["problem"]]
    for r in reads:
        if r["problem"]:
            st.error(f"Analysis {r['Analysis ID']}: {r['problem']}")
        for t in r["notes"]:
            st.warning(f"Analysis {r['Analysis ID']}: {t}")
    if not good:
        return
    ccy = {r["Currency"] for r in good}
    if len(ccy) > 1:
        st.error(f"The analyses are in different currencies ({', '.join(sorted(ccy))}), so one layer cannot be put on them all. Pick one currency.")
        return
    ccy, one = ccy.pop(), good[0]
    C.section(f"Account {one['number']} - {one['name']}")
    together = any(r["tag"] for r in good) and st.checkbox("Add fire following to its earthquake, and surge to its wind, before the layer", value=True, key="ly_join",
                                                           help="They come from the same events, so a layer pays on their sum. Untick to see them apart.")
    groups, notes = Y.group([dict(r) for r in good], bool(together))
    for t in notes:
        st.warning(t)
    ties = all(r["loc_aal"] and abs(r["aal"] / r["loc_aal"] - 1) * 100 <= Y.TIE_PCT for r in good)
    gross = [r["gross_aal"] for r in good if r["gross_aal"] is not None]
    C.kpis([(f"Average loss before the layer ({held['persp']})", f"{sum(r['aal'] for r in good):,.0f}", f"{ccy} a year, all analyses", INK),
            ("RMS location AAL", f"{sum(r['loc_aal'] or 0 for r in good):,.0f}", "matches" if ties else "does not match: see above", GREEN if ties else AMBER),
            ("Gross, on the policy in RMS", f"{sum(gross):,.0f}" if gross else "-", "for comparison", BLUE), ("TIV", f"{one['tiv']:,.0f}" if one["tiv"] else "-", ccy, INK)])
    text = st.text_area("Layers, one per line", value="15m xs 10m", height=110, key="ly_text",
                        help="Limit xs excess. Add any of: 25% (your share), ded 2.5m (deductible per event, for the whole account), agg 15m (most it pays in a year), prem 400k (premium for your share).")
    st.caption("For example: **15m xs 10m**, or **25m primary 40% ded 5m agg 25m prem 500k**. A number without a unit means millions.")
    layers, bad = Y.parse_layers(text)
    for t in bad:
        st.error(t)
    if not layers:
        return
    done = held.setdefault("done", {})                                        # layers already worked out for this account: only a new one takes time
    with st.spinner("Working out the layers..."):
        r = Y.results(groups, layers, done)
    st.markdown("**Losses to the layer**" + (" - your share" if any(t.share < 1 for t in layers) else ""))
    C.dataframe(r["table"], hide_index=True, column_config=_cfg(r["table"]), **C.STRETCH)
    st.caption(f"{ccy}. '1-in-250' is the largest single event of the year; 'whole year' adds up all its events. '% of limit' is the average loss as a rate on line. "
               "Expenses and a load for volatility are not in it.")
    for t in r["thin"]:
        st.warning(t)
    if held["persp"] == "GU":
        st.info("This starts from ground-up loss, so RMS's site deductibles and sublimits are not in it. Use 'ded' for a rough one, or start from Gross if RMS has the account with deductibles and no layer.")
    if len(groups) > 1:
        st.caption("Each peril is layered on its own. The average losses add up to 'All perils'; the return-period losses do not. An annual limit is applied to each peril separately, so with one the total is on the high side.")
    pick = st.selectbox("Show the curve for", list(r["curves"]), key="ly_curve") if len(r["curves"]) > 1 else next(iter(r["curves"]))
    st.altair_chart(charts.ep_chart(r["curves"][pick], title=f"{pick}: loss to the layer, largest event of the year", currency=ccy), **C.STRETCH)
    checks = Y.checks_frame(reads, held["persp"])
    if len(r["events"]):
        with st.expander("The events that cost each layer the most"):
            C.dataframe(r["events"], hide_index=True, height=360, column_config=_cfg(r["events"]), **C.STRETCH)
    with st.expander("Checks"):
        C.dataframe(checks, hide_index=True, column_config=_cfg(checks), **C.STRETCH)
    curves = pd.concat([d.assign(Peril=k) for k, d in r["curves"].items()], ignore_index=True)[["Peril", "Curve", "Return period", "Loss"]].rename(columns={"Curve": "Layer"})
    C.downloads("Dynamic layer", held["account"], {f"dynamic_layer_{exports.slug(one['number'])}_{exports.stamp()}.xlsx": exports.xlsx_bytes({"Layers": r["table"], "Curves": curves, "Events": r["events"], "Checks": checks})},
                {"analyses": held["ids"], "account": held["account"], "start": held["persp"], "layers": [t.name for t in layers]}, key="ly_dl")
