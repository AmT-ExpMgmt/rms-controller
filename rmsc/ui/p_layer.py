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
    c = st.columns(3)
    limit = c[0].number_input("Limit (millions)", min_value=0.0, value=15.0, step=1.0, format="%.3f", key="ly_lim", help="The most the layer pays for one event, in the analysis's currency. 15 means 15,000,000.")
    attach = c[1].number_input("Attachment (millions)", min_value=0.0, value=10.0, step=1.0, format="%.3f", key="ly_att", help="The loss at which the layer starts to pay. 0 = a primary layer.")
    line = c[2].number_input("Line size (%)", min_value=0.0, max_value=100.0, value=100.0, step=5.0, format="%.2f", key="ly_line", help="Your share of the layer. The losses shown are for this share.")
    with st.expander("Optional: deductible, annual limit, premium, or more layers to compare"):
        d = st.columns(3)
        ded = d[0].number_input("Deductible (millions)", min_value=0.0, value=0.0, step=0.5, format="%.3f", key="ly_ded", help="One amount per event for the whole account, taken off before the attachment. 0 = none.")
        agg = d[1].number_input("Annual limit (millions)", min_value=0.0, value=0.0, step=1.0, format="%.3f", key="ly_agg", help="The most the layer pays in a year, for 100% of the layer. 0 = no annual limit.")
        prem = d[2].number_input("Premium for your line", min_value=0.0, value=0.0, step=10_000.0, format="%.0f", key="ly_prem", help="In full, not in millions. Gives a loss ratio. 0 = not known.")
        more = st.text_area("More layers, one per line", height=90, key="ly_text", placeholder="10m primary\n25m xs 25m 40% ded 2.5m agg 25m prem 400k",
                            help="Limit xs attachment. Add any of: 25% (your line), ded 2.5m, agg 15m, prem 400k. A number without a unit means millions.")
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
        _layers(held, Y.typed(limit, attach, line, ded, agg, prem), more)


def _not_included(held: dict, layers: list) -> str:
    """What the figures leave out, said plainly above them."""
    own = any(t.deductible for t in layers)
    perils = ", ".join(dict.fromkeys(" ".join(x for x in (r["Peril"], r["tag"]) if x) for r in held["reads"] if not r["problem"]))
    if held["persp"] == "GU":
        lead = ["**Deductibles**: " + ("only the one amount you typed. The site and percentage deductibles in RMS are not taken off" if own else "none are taken off, so the loss to the layer is likely to be too high"),
                "**Sublimits and other policy terms** held in RMS, such as a flood or earthquake sublimit"]
    else:
        lead = ["**Any layer already in RMS**: gross losses are after RMS's own policy terms. If the account has a limit or attachment there, this puts a layer on top of a layer and is wrong"]
    return "**Not included in these losses**\n" + "\n".join(f"- {x}" for x in [*lead, "**Your reinsurance**", f"**Other perils**: only {perils or 'the analyses you picked'} is in here",
                                                                          "**Expenses, profit and non-cat losses**, such as ordinary fire"])


def _layers(held: dict, main: tuple, more: str) -> None:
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
    extra, bad = Y.parse_layers(more)
    layers, problem = ([main[0]] if main[0] else []) + extra, main[1]
    for t in [problem] * bool(problem) + bad:
        st.error(t)
    if not layers:
        return
    done = held.setdefault("done", {})                                        # layers already worked out for this account: only a new one takes time
    with st.spinner("Working out the layers..."):
        r = Y.results(groups, layers, done)
    st.markdown("**Losses to the layer**" + (" - your line only" if any(t.share < 1 for t in layers) else ""))
    st.warning(_not_included(held, layers))
    C.dataframe(r["table"], hide_index=True, column_config=_cfg(r["table"]), **C.STRETCH)
    st.caption(f"{ccy}. '1-in-250' is the largest single event of the year; 'whole year' adds up all its events. '% of limit' is the average loss as a rate on line. "
               "For site deductibles, hold the account in RMS with its deductibles and no layer, then start from Gross.")
    for t in r["thin"]:
        st.warning(t)
    if len(groups) > 1:
        st.caption("Each peril is layered on its own. The average losses add up to 'All perils'; the return-period losses do not. An annual limit is applied to each peril separately, so with one the total is on the high side.")
    pick = st.selectbox("Show the curve for", list(r["curves"]), key="ly_curve") if len(r["curves"]) > 1 else next(iter(r["curves"]))
    st.altair_chart(charts.ep_chart(r["curves"][pick], title=f"{pick}: loss to the layer, largest event of the year", currency=ccy), **C.STRETCH)
    checks = Y.checks_frame(reads, held["persp"])
    left_out = pd.DataFrame({"Not included in these losses": [x[2:].replace("**", "") for x in _not_included(held, layers).splitlines()[1:]]})
    if len(r["events"]):
        with st.expander("The events that cost each layer the most"):
            C.dataframe(r["events"], hide_index=True, height=360, column_config=_cfg(r["events"]), **C.STRETCH)
    with st.expander("Checks"):
        C.dataframe(checks, hide_index=True, column_config=_cfg(checks), **C.STRETCH)
    curves = pd.concat([d.assign(Peril=k) for k, d in r["curves"].items()], ignore_index=True)[["Peril", "Curve", "Return period", "Loss"]].rename(columns={"Curve": "Layer"})
    C.downloads("Dynamic layer", held["account"], {f"dynamic_layer_{exports.slug(one['number'])}_{exports.stamp()}.xlsx": exports.xlsx_bytes({"Layers": r["table"], "Not included": left_out, "Curves": curves, "Events": r["events"], "Checks": checks})},
                {"analyses": held["ids"], "account": held["account"], "start": held["persp"], "layers": [t.name for t in layers]}, key="ly_dl")
