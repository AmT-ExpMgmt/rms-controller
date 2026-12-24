"""Dynamic layer (a view of the Losses screen): read one account's event losses once, then type layers and see their losses straight away."""
from __future__ import annotations

from typing import Optional

import pandas as pd
import streamlit as st

from .. import charts, exports
from .. import layer as Y
from .. import terms as D
from ..config import redact
from . import common as C

ss = st.session_state
RED, AMBER, GREEN, INK, BLUE = "#B23A48", "#B7791F", "#2E7D5B", "#14304D", "#1F4A75"
START = {"Ground up (GU)": "GU", "Gross (GR): only if RMS has no layer on the account": "GR"}
MONEY = ["Average loss", "Average loss, no deductibles or sublimits", "Volatility (SD)", *[f"1-in-{r}" for r in Y.RPS], "1-in-250, whole year", "Premium", "Loss before the layer (mean)", "Expected layer loss"]


def _cfg(df: pd.DataFrame) -> dict:
    out = {c: st.column_config.NumberColumn(c, format="localized", step=1) for c in df.columns if c in MONEY or "once in" in c or "AAL" in c or c == "Events"}
    out |= {c: st.column_config.NumberColumn(c, format="%.2f%%") for c in ("% of limit", "Loss ratio %") if c in df.columns}
    return out | ({"Annual rate": st.column_config.NumberColumn("Annual rate", format="%.6f")} if "Annual rate" in df.columns else {})


def _read(conn: C.Conn, ids: list, account: str, persp: str, by_site: bool) -> None:
    bar, reads = st.progress(0.0, text="Starting..."), []
    for k, i in enumerate(ids):
        try:
            reads.append(Y.read_one(conn.risk(), i, account, persp, lambda f, t, k=k: bar.progress(min((k + f) / len(ids), 1.0), text=t), by_site))
        except Exception as exc:                                                  # noqa: BLE001 - one analysis must not lose the others
            reads.append({"Analysis ID": str(i), "Analysis Name": "", "Peril": "", "Engine": "", "Currency": "", "code": "", "tag": "", "hd": False, "notes": [], "rows": pd.DataFrame(), "weight": 0.0, "aal": None,
                          "loc_aal": None, "gross_aal": None, "tiv": None, "route": "", "number": "", "name": "", "sites": pd.DataFrame(), "site_rows": pd.DataFrame(), "site_why": "", "problem": redact(f"{type(exc).__name__}: {exc}", conn.risk_key)[:300]})
    bar.empty()
    ss["ly_loaded"] = {"reads": reads, "account": account, "persp": persp, "ids": list(ids)}


def render(conn: C.Conn, ids: list) -> None:
    a, b = st.columns([1.4, 2])
    account = a.text_input("Account number (or exact name)", key="ly_acc").strip()
    persp = START[b.selectbox("Start from", list(START), key="ly_start",
                              help="Ground up has no deductible in it. If RMS holds the account with its site deductibles but no layer, gross is the loss after those deductibles, which is a better start.")]
    c = st.columns(3)
    limit = _money(c[0], "Limit", "ly_lim", "15,000,000", "The most the layer pays for one event.")
    attach = _money(c[1], "Attachment", "ly_att", "10,000,000", "The loss at which the layer starts to pay. 0 or blank = a primary layer.")
    line = _percent(c[2], "Line size", "ly_line", "100%", "Your share of the layer. The losses shown are for this share.")
    st.caption("Type amounts any way you like: **10M**, **250K** or **10,000,000**. The box shows the full number, so you can check it.")
    with st.expander("Optional: annual limit, premium, or more layers to compare"):
        d = st.columns(2)
        agg = _money(d[0], "Annual limit", "ly_agg", "", "The most the layer pays in a year, for 100% of the layer. Blank = no annual limit.")
        prem = _money(d[1], "Premium for your line", "ly_prem", "", "Gives a loss ratio. Blank = not known.")
        more = st.text_area("More layers, one per line", height=90, key="ly_text", placeholder="10M primary\n25M xs 25M 40% agg 25M prem 400K",
                            help="Limit xs attachment. Add any of: 25% (your line), agg 15M, prem 400K. A small number without a letter means millions. "
                                 "'ded 2.5M' takes a further amount off, on top of the deductibles by peril.")
    by_site = st.checkbox("Read the losses by site too", value=True, key="ly_sites", help="Makes a % site deductible and a sublimit by state exact, if RMS saved losses by location. One read per site, so untick it for a quick look at an account with many sites.")
    if not ids:
        st.info("Select one or more analyses above.")
    elif not account:
        st.info("Type the account number, then load its losses.")
    elif st.button("Load the account's losses", type="primary", key="ly_go") and C.need_key(conn, "risk"):
        _read(conn, ids, account, persp, by_site)
    held = ss.get("ly_loaded")
    if held:
        if (account, persp, list(ids)) != (held["account"], held["persp"], held["ids"]):
            st.warning(f"Below is still account {held['account']} ({held['persp']}). Press the button to load your new choice.")
        _layers(held, (None, "") if None in (limit, attach, line, agg, prem) else Y.typed(limit, attach, line, agg, prem), more)


def _tidy(key: str, read, show) -> None:
    """After typing: 10M becomes 10,000,000. What cannot be read is left as it is, and the box says why."""
    try:
        ss[key] = show(read(ss[key])) if str(ss[key]).strip() else ""
    except ValueError:
        pass


def _box(where, label: str, key: str, start: str, tip: str, read, show, blank: str):
    """A typed box -> its number, or None when it cannot be read."""
    ss.setdefault(key, start)
    text = where.text_input(label, key=key, help=tip, placeholder=blank, on_change=_tidy, args=(key, read, show))
    try:
        return read(text)
    except ValueError as exc:
        where.error(f"{label}: {exc}.")
        return None


def _money(where, label: str, key: str, start: str, tip: str, blank: str = "none"):
    return _box(where, label, key, start, tip, Y.amount, Y.full, blank)


def _percent(where, label: str, key: str, start: str, tip: str, blank: str = "none"):
    return _box(where, label, key, start, tip, Y.percent, lambda v: f"{v:g}%", blank)


def _headline(table: pd.DataFrame, layer: Y.Layer, ccy: str) -> None:
    """The first layer in four figures."""
    d = table[table["Layer"] == layer.name]
    each = d[d["Peril"] != "All perils"]
    total = float(each["Average loss"].sum())
    first, most = each.sort_values("Any loss, once in (yrs)").iloc[0], each.sort_values("Average loss", ascending=False).iloc[0]
    by = (lambda r: f" from {r['Peril']}") if len(each) > 1 else (lambda r: "")
    hit = first["Any loss, once in (yrs)"]
    big = each.sort_values("1-in-250", ascending=False).iloc[0]
    ratio = (f"{total / layer.premium:.0%}", f"of the {layer.premium:,.0f} premium, before expenses") if layer.premium else (f"{total / (layer.limit * layer.share):.2%}", "average loss as a % of the limit")
    C.kpis([("Average loss a year", f"{total:,.0f}", ccy + (f", {most['Average loss'] / total:.0%} of it from {most['Peril']}" if len(each) > 1 and total else ""), INK),
            ("Loss ratio" if layer.premium else "Rate on line, loss only", *ratio, INK),
            ("The layer is hit", f"1 in {hit:,.0f} years" if hit == hit else "never", ("most often" + by(first)) if len(each) > 1 and hit == hit else "in this model", INK),
            ("1-in-250 loss", f"{big['1-in-250']:,.0f}", f"{ccy}, largest single event{by(big)}", INK)])


def _name(r: dict) -> str:
    return " ".join(x for x in (r["Peril"], r["tag"]) if x) or f"Analysis {r['Analysis ID']}"


def _terms(good: list, persp: str) -> Optional[dict]:
    """One line of boxes per analysis -> {analysis ID: Terms}, or None when a box cannot be read."""
    st.markdown("**Deductibles and sublimits, per event** - leave blank for none")
    out, ok = {}, True
    for r in good:
        i, name = r["Analysis ID"], _name(r) + (f" ({r['Analysis ID']})" if sum(_name(x) == _name(r) for x in good) > 1 else "")
        c = st.columns([1.2, 1.2, 1.2, 1.5])
        pct = _percent(c[0], f"{name}: site deductible %", f"ly_pct_{i}", "", "A % of each site's own value (its TIV), taken off that site's loss.")
        flat = _money(c[1], f"{name}: minimum or flat", f"ly_flat_{i}", "", "With a site %, the least the deductibles add up to in one event. Without one, a flat deductible for the whole account.")
        sub = _money(c[2], f"{name}: sublimit", f"ly_sub_{i}", "", "The most this peril can pay in one event, after the deductible and before the layer.")
        there = sorted({x for x in r["sites"]["state"] if x}) if len(r["sites"]) else []
        only = c[3].multiselect(f"{name}: sublimit covers", there, key=f"ly_st_{i}", placeholder="All sites", help="Pick states if the sublimit is only for sites there, such as California earthquake.") if there else []
        ok = ok and None not in (pct, flat, sub)
        out[i] = D.Terms((pct or 0) / 100, flat or 0.0, sub or None, tuple(only) if len(only) < len(there) else ())
    st.caption("Order: site deductible, then the minimum, then the sublimit, then the layer." + (" Gross already has RMS's own deductibles and sublimits in it, so anything here is taken off as well." if persp == "GR" else ""))
    return out if ok else None


def _not_included(held: dict, layers: list, terms: dict) -> str:
    """What the figures leave out, said plainly above them."""
    good = [r for r in held["reads"] if not r["problem"]]
    perils, extra = ", ".join(dict.fromkeys(map(_name, good))), any(t.deductible for t in layers)

    def without(has):
        return ", ".join(dict.fromkeys(_name(r) for r in good if not has(terms[r["Analysis ID"]])))
    no_ded, no_sub = without(lambda t: t.pct or t.flat), without(lambda t: t.sublimit)
    lead = []
    if held["persp"] == "GU":
        if no_ded and not extra:
            lead.append(f"**Deductibles** for {no_ded}: none typed, so the loss to the layer is likely to be too high")
        if no_sub:
            lead.append(f"**Sublimits** for {no_sub}: none typed")
        lead.append("**What RMS holds on the policy**: the deductibles and sublimits here are only the ones you typed, so check them against the slip")
    else:
        lead.append("**Any layer already in RMS**: gross losses are after RMS's own policy terms. If the account has a limit or attachment there, this puts a layer on top of a layer and is wrong")
    if any(t.sublimit for t in terms.values()):
        lead.append("**Yearly sublimits**: a sublimit here starts fresh for every event, even if the policy's is used up over the year")
    lead.append("**Other policy terms**: maximum deductibles, downtime waiting periods, margin clauses and sublimits by flood zone or county")
    return "**Not included in these losses**\n" + "\n".join(f"- {x}" for x in [*lead, "**Your reinsurance**", f"**Other perils**: only {perils or 'the analyses you picked'} included",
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
    terms = _terms(good, held["persp"])
    extra, bad = Y.parse_layers(more)
    layers, problem = ([main[0]] if main[0] else []) + extra, main[1]
    for t in [problem] * bool(problem) + bad:
        st.error(t)
    if terms is None:
        st.info("Correct the box marked in red to see the losses.")
        return
    if not layers:
        return
    done = held.setdefault("done", {})                                        # layers already worked out for this account: only a new one takes time
    with st.spinner("Working out the layers..."):
        r = plain = Y.results(groups, layers, done)
        if any(terms.values()):
            key = (bool(together), tuple(sorted(terms.items())))                  # the losses after these terms, kept so that a new layer is quick
            kept = held.setdefault("after", {})
            if key not in kept:
                while len(kept) >= 3:                                          # they are large: only the last few are kept
                    kept.pop(next(iter(kept)))
                kept[key] = (D.apply(groups, terms), {})
            r = Y.results(kept[key][0], layers, kept[key][1], plain)
    C.section((f"{main[0].name}: losses" if main[0] else "Losses to the layers") + (", your line only" if any(t.share < 1 for t in layers) else ""))
    if main[0]:
        _headline(r["table"], main[0], ccy)
    for t in D.notes(good, terms):
        st.warning(t)
    st.warning(_not_included(held, layers, terms))
    if any(terms.values()):
        st.caption("Applied before the layer: " + ". ".join(f"{_name(x)}: {terms[x['Analysis ID']].text} ({D.method(x, terms[x['Analysis ID']])})" for x in good if terms[x["Analysis ID"]]) + ".")
    C.dataframe(r["table"], hide_index=True, column_config=_cfg(r["table"]), **C.STRETCH)
    st.caption(f"{ccy}. '1-in-250' is the largest single event of the year; 'whole year' adds up all its events. '% of limit' is the average loss as a rate on line. "
               "Expenses and a load for volatility are not in it.")
    for t in r["thin"]:
        st.warning(t)
    if len(groups) > 1:
        st.caption("Each peril is layered on its own. The average losses add up to 'All perils'; the return-period losses do not. An annual limit is applied to each peril separately, so with one the total is on the high side.")
    pick = st.selectbox("Show the curve for", list(r["curves"]), key="ly_curve") if len(r["curves"]) > 1 else next(iter(r["curves"]))
    st.altair_chart(charts.ep_chart(r["curves"][pick], title=f"{pick}: loss to the layer, largest event of the year", currency=ccy), **C.STRETCH)
    checks = Y.checks_frame(reads, held["persp"])
    used = pd.DataFrame([{"Analysis ID": x["Analysis ID"], "Peril": _name(x), "Deductible and sublimit": terms[x["Analysis ID"]].text or "none", "How": D.method(x, terms[x["Analysis ID"]]), "Sites": len(x["sites"]),
                          "Losses by site": "read from RMS" if len(x["site_rows"]) else x["site_why"] or "one site"} for x in good])
    left_out = pd.DataFrame({"Not included in these losses": [x[2:].replace("**", "") for x in _not_included(held, layers, terms).splitlines()[1:]]})
    if len(r["events"]):
        with st.expander("The events that cost each layer the most"):
            C.dataframe(r["events"], hide_index=True, height=360, column_config=_cfg(r["events"]), **C.STRETCH)
    with st.expander("Checks"):
        C.dataframe(checks, hide_index=True, column_config=_cfg(checks), **C.STRETCH)
    curves = pd.concat([d.assign(Peril=k) for k, d in r["curves"].items()], ignore_index=True)[["Peril", "Curve", "Return period", "Loss"]].rename(columns={"Curve": "Layer"})
    C.downloads("Dynamic layer", held["account"], {f"dynamic_layer_{exports.slug(one['number'])}_{exports.stamp()}.xlsx": exports.xlsx_bytes({"Layers": r["table"], "Terms": used, "Not included": left_out, "Curves": curves, "Events": r["events"], "Checks": checks})},
                {"analyses": held["ids"], "account": held["account"], "start": held["persp"], "terms": {k: t.text for k, t in terms.items() if t}, "layers": [t.name for t in layers]}, key="ly_dl")
