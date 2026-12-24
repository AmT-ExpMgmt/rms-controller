"""Dynamic layer (a view of the Losses screen): read one account's event losses once, then type a layer and its terms and see the losses straight away."""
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
INK = "#14304D"
START = {"Ground up (GU)": "GU", "Gross (GR)": "GR"}
SCREEN = ["Layer", "Peril", "Average loss", "Average loss, no terms", "Rate on line %", "Loss ratio %", "Hit, once in (yrs)", "Full loss, once in (yrs)", "1-in-100", "1-in-250", "1-in-500"]
money = charts.fmt_money


def _cfg(df: pd.DataFrame) -> dict:
    out = {c: st.column_config.NumberColumn(c, format="localized", step=1) for c in df.columns if pd.api.types.is_numeric_dtype(df[c]) and "%" not in c}
    out |= {c: st.column_config.NumberColumn(c, format="%.2f%%" if "line" in c else "%.0f%%") for c in df.columns if "%" in c}
    return out | ({"Annual rate": st.column_config.NumberColumn("Annual rate", format="%.6f")} if "Annual rate" in df.columns else {})


# ---------------------------------------------------------------------------------------------- typed boxes
def _tidy(key: str, read, show) -> None:
    """After typing: 10M becomes 10,000,000. What cannot be read is left as it is, and the box says why."""
    try:
        ss[key] = show(read(ss[key])) if str(ss[key]).strip() else ""
    except ValueError:
        pass


def _box(where, label: str, key: str, start: str, tip: Optional[str], blank: str, read, show, bare: bool):
    """A typed box -> its number, or None when it cannot be read."""
    ss.setdefault(key, start)
    text = where.text_input(label, key=key, help=tip, placeholder=blank, on_change=_tidy, args=(key, read, show), label_visibility="collapsed" if bare else "visible")
    try:
        return read(text)
    except ValueError as exc:
        where.error(f"{label}: {exc}.")
        return None


def _money(where, label: str, key: str, start: str = "", tip: Optional[str] = None, blank: str = "e.g. 10M", bare: bool = False):
    return _box(where, label, key, start, tip, blank, Y.amount, Y.full, bare)


def _percent(where, label: str, key: str, start: str = "", tip: Optional[str] = None, blank: str = "e.g. 5%", bare: bool = False):
    return _box(where, label, key, start, tip, blank, Y.percent, lambda v: f"{v:g}%", bare)


# ---------------------------------------------------------------------------------------------- the screen
def render(conn: C.Conn, ids: list) -> None:
    c = st.columns([1.5, 1.2, 1.2, .8, 1.2])
    account = c[0].text_input("Account number", key="ly_acc", help="Or its exact name.").strip()
    limit = _money(c[1], "Limit", "ly_lim", "15,000,000", "Type 10M, 250K or the full number.")
    attach = _money(c[2], "Attachment", "ly_att", "10,000,000", "0 for a primary layer.")
    line = _percent(c[3], "Line size", "ly_line", "100%", "Your share of the layer.")
    prem = _money(c[4], "Premium for your line", "ly_prem", tip="Optional. Gives a loss ratio.", blank="e.g. 120K")
    with st.expander("More options"):
        d = st.columns(2)
        persp = START[d[0].selectbox("Start from", list(START), key="ly_start", help="Gross is after the policy terms in RMS. Use it only if RMS has the account with its deductibles and no layer.")]
        agg = _money(d[1], "Annual limit", "ly_agg", tip="The most the layer pays in a year, at 100%.", blank="none")
        more = st.text_area("Compare more layers, one per line", height=80, key="ly_text", placeholder="10M primary\n25M xs 25M 40% agg 25M prem 400K")
        together = st.checkbox("Add fire following to earthquake, and surge to wind, before the layer", value=True, key="ly_join", help="They come from the same events, so a layer pays on their sum.")
        by_site = st.checkbox("Read losses by site", value=True, key="ly_sites", help="Makes site deductibles exact when RMS has losses by location. Untick for speed on accounts with many sites.")
    if not ids:
        st.info("Select one or more analyses above.")
    elif not account:
        st.info("Type an account number.")
    elif st.button("Get the losses", type="primary", key="ly_go") and C.need_key(conn, "risk"):
        _read(conn, ids, account, persp, by_site)
    held = ss.get("ly_loaded")
    if held:
        if (account, persp, list(ids)) != (held["account"], held["persp"], held["ids"]):
            st.warning(f"Still showing account {held['account']} ({held['persp']}). Press the button to update.")
        _show(held, (None, "") if None in (limit, attach, line, agg, prem) else Y.typed(limit, attach, line, agg, prem), more, together)


def _read(conn: C.Conn, ids: list, account: str, persp: str, by_site: bool) -> None:
    bar, reads = st.progress(0.0, text="Starting..."), []
    for k, i in enumerate(ids):
        try:
            reads.append(Y.read_one(conn.risk(), i, account, persp, lambda f, t, k=k: bar.progress(min((k + f) / len(ids), 1.0), text=t), by_site))
        except Exception as exc:                                                  # noqa: BLE001 - one analysis must not lose the others
            reads.append({"Analysis ID": str(i), "Analysis Name": "", "Peril": "", "Engine": "", "Currency": "", "code": "", "tag": "", "hd": False, "notes": [], "rows": pd.DataFrame(), "weight": 0.0, "aal": None,
                          "loc_aal": None, "gross_aal": None, "tiv": None, "route": "", "number": "", "name": "", "sites": pd.DataFrame(), "site_rows": pd.DataFrame(), "site_why": "",
                          "problem": redact(f"{type(exc).__name__}: {exc}", conn.risk_key)[:300]})
    bar.empty()
    ss["ly_loaded"] = {"reads": reads, "account": account, "persp": persp, "ids": list(ids)}


def _name(r: dict) -> str:
    return " ".join(x for x in (r["Peril"], r["tag"]) if x) or f"Analysis {r['Analysis ID']}"


def _terms(good: list) -> Optional[dict]:
    """A small grid, one row per analysis -> {analysis ID: Terms}, or None when a box cannot be read."""
    st.markdown("**Deductibles and sublimits** per event, taken off from left to right before the layer")
    wide, out, ok = [1.3, 1, 1.2, 1.2, 1.3], {}, True
    for col, text in zip(st.columns(wide)[1:], ("Site deductible, % of value", "Minimum or flat deductible", "Sublimit", "Sublimit applies to")):
        col.caption(text)
    for r in good:
        i, name, c = r["Analysis ID"], _name(r) + (f" ({r['Analysis ID']})" if sum(_name(x) == _name(r) for x in good) > 1 else ""), st.columns(wide, vertical_alignment="center")
        c[0].markdown(name)
        pct = _percent(c[1], f"{name} site deductible", f"ly_pct_{i}", blank="Site %", bare=True)
        flat = _money(c[2], f"{name} minimum", f"ly_flat_{i}", blank="Minimum or flat", bare=True)
        sub = _money(c[3], f"{name} sublimit", f"ly_sub_{i}", blank="Sublimit", bare=True)
        there = sorted({x for x in r["sites"]["state"] if x}) if len(r["sites"]) else []
        only = c[4].multiselect(f"{name} sublimit applies to", there, key=f"ly_st_{i}", placeholder="All states", label_visibility="collapsed") if there else []
        ok = ok and None not in (pct, flat, sub)
        out[i] = D.Terms((pct or 0) / 100, flat or 0.0, sub or None, tuple(only) if len(only) < len(there) else ())
    return out if ok else None


def _warning(held: dict, layers: list, terms: dict) -> str:
    """What is missing, in one line."""
    good = [r for r in held["reads"] if not r["problem"]]
    rest = "reinsurance, expenses, other perils"
    if held["persp"] == "GR":
        return f"**Gross losses:** wrong if RMS already has a layer on this account. **Not included:** {rest}."
    bare = list(dict.fromkeys(_name(r) for r in good if not (terms[r["Analysis ID"]].pct or terms[r["Analysis ID"]].flat)))
    if any(t.deductible for t in layers):
        bare = []
    if bare and not any(terms.values()):
        return f"**No deductibles or sublimits, so losses are likely too high.** Also not included: {rest}."
    return (f"**No deductible for {', '.join(bare)}.** " if bare else "") + f"**Not included:** yearly sublimits, maximum deductibles, {rest}."


def _in_full(held: dict, terms: dict) -> list:
    """The same, spelled out: for the Checks tab and the Excel file."""
    good = [r for r in held["reads"] if not r["problem"]]

    def without(has):
        return ", ".join(dict.fromkeys(_name(r) for r in good if not has(terms[r["Analysis ID"]])))
    no_ded, no_sub = without(lambda t: t.pct or t.flat), without(lambda t: t.sublimit)
    out = ["Any layer already in RMS: gross is after RMS's own terms, so a layer there would be counted twice"] if held["persp"] == "GR" else ["Terms held in RMS: only the deductibles and sublimits typed here are used, so check them against the slip"]
    out += [f"Deductibles for {no_ded}: none typed"] * bool(no_ded) + [f"Sublimits for {no_sub}: none typed"] * bool(no_sub)
    return out + ["Yearly sublimits: a sublimit here starts again for every event", "Maximum deductibles, waiting periods, margin clauses, and sublimits by county or flood zone", "Your reinsurance",
                  f"Other perils: only {', '.join(dict.fromkeys(map(_name, good)))} included", "Expenses, profit and non-cat losses"]


def _show(held: dict, main: tuple, more: str, together: bool) -> None:
    good = [r for r in held["reads"] if not r["problem"]]
    for r in held["reads"]:
        if r["problem"]:
            st.error(f"Analysis {r['Analysis ID']}: {r['problem']}")
        for t in r["notes"]:
            st.warning(f"Analysis {r['Analysis ID']}: {t}")
    if not good:
        return
    if len({r["Currency"] for r in good}) > 1:
        st.error("The analyses are in different currencies. Pick one currency.")
        return
    ccy, one = good[0]["Currency"], good[0]
    groups, notes = Y.group([dict(r) for r in good], together)
    ties = all(r["loc_aal"] and abs(r["aal"] / r["loc_aal"] - 1) * 100 <= Y.TIE_PCT for r in good)
    C.section(f"Account {one['number']} - {one['name']}")
    st.caption(f"{'Ground-up' if held['persp'] == 'GU' else 'Gross'} average loss {money(sum(r['aal'] for r in good))} {ccy} a year, {'matches RMS' if ties else 'does not match RMS'}. TIV {money(one['tiv'])}. "
               f"{len({x for r in good if len(r['sites']) for x in r['sites']['site']}):,} sites with a loss.")
    terms = _terms(good)
    extra, bad = Y.parse_layers(more)
    layers = ([main[0]] if main[0] else []) + extra
    for t in [main[1]] * bool(main[1]) + bad:
        st.error(t)
    if terms is None or not layers:
        return
    with st.spinner("Working out the losses..."):
        r = plain = Y.results(groups, layers, held.setdefault("done", {}))
        after, key = None, (together, tuple(sorted(terms.items())))
        if any(terms.values()):                                                  # the losses after these terms are kept, so that a new layer is quick
            kept = held.setdefault("after", {})
            if key not in kept:
                while len(kept) >= 3:                                          # they are large: only the last few
                    kept.pop(next(iter(kept)))
                kept[key] = (D.apply(groups, terms), {})
            after = kept[key][0]
            r = Y.results(after, layers, kept[key][1], plain)
        eps = held.setdefault("ep", {})
        if key not in eps:
            eps[key] = Y.ep_frames(groups, after)

    first, table = layers[0], r["table"]
    top = table[table["Layer"].eq(first.name)].sort_values("Average loss", ascending=False, kind="mergesort").iloc[0]                    # all perils when there is such a row, otherwise the costliest
    who = "" if top["Peril"] == Y.ALL or len(groups) == 1 else f", {top['Peril']} only"
    C.section(first.name + who)
    hit = top["Hit, once in (yrs)"]
    C.kpis([("Average annual loss", money(top["Average loss"]), f"{ccy}, your line", INK),
            ("Loss ratio", f"{top['Loss ratio %']:.0f}%", "before expenses", INK) if first.premium else ("Rate on line", f"{top['Rate on line %']:.2f}%", "loss only", INK),
            ("Layer is hit", f"1 in {hit:,.0f} years" if hit == hit else "Never", f"full loss 1 in {top['Full loss, once in (yrs)']:,.0f}" if top["Full loss, once in (yrs)"] == top["Full loss, once in (yrs)"] else "", INK),
            ("1 in 250 (OEP)", money(top["1-in-250"]), "largest single event", INK)])
    st.warning("  \n".join([_warning(held, layers, terms), *D.notes(good, terms), *notes, *r["thin"]]))

    t1, t2, t3, t4 = st.tabs(["EP curves", "Losses", "Top events", "Checks"])
    with t1:
        pick = st.radio("Peril", list(r["curves"]), horizontal=True, key="ly_curve", label_visibility="collapsed") if len(r["curves"]) > 1 else next(iter(r["curves"]))
        a, b = st.columns(2)
        a.altair_chart(charts.ep_chart(eps[key][pick], title="Account loss, largest event", currency=ccy, height=340,
                                       levels=((first.excess, f"Attachment {money(first.excess)}"), (first.excess + first.limit, f"Top {money(first.excess + first.limit)}")) if first.excess else ((first.limit, f"Top {money(first.limit)}"),)), **C.STRETCH)
        lay = r["curves"][pick]
        frame = lay if len(layers) == 1 else lay[lay["Curve"].eq("OEP")].assign(Curve=lambda x: x["Layer"])
        b.altair_chart(charts.ep_chart(frame, title="Loss to your line" if len(layers) == 1 else "Loss to each layer, largest event", currency=ccy, height=340), **C.STRETCH)
    with t2:
        shown = table[[c for c in SCREEN if c in table.columns and (c != "Layer" or len(layers) > 1)]]
        shown = shown.round({c: 0 for c in shown.columns if pd.api.types.is_numeric_dtype(shown[c]) and "%" not in c})                    # the table would cut 252.9 to 252
        C.dataframe(shown, hide_index=True, column_config=_cfg(shown), **C.STRETCH)
        st.caption(f"{ccy}, your line. " + ("Averages add up over perils. Return periods do not." if len(groups) > 1 else ""))
        if len(groups) > 1 and not Y.separate(groups):
            st.caption("No all-perils total, because the same peril was picked more than once.")
    with t3:
        if len(r["events"]):
            C.dataframe(r["events"], hide_index=True, height=360, column_config=_cfg(r["events"]), **C.STRETCH)
        else:
            st.info("No event reaches this layer.")
    checks = Y.checks_frame(held["reads"], held["persp"])
    used = pd.DataFrame([{"Peril": _name(x), "Terms": terms[x["Analysis ID"]].text or "none", "Method": D.method(x, terms[x["Analysis ID"]]) or "exact", "Sites": len(x["sites"]),
                          "Losses by site": "read from RMS" if len(x["site_rows"]) else x["site_why"] or "one site"} for x in good])
    left_out = pd.DataFrame({"Not included": _in_full(held, terms)})
    with t4:
        for d in (used, checks, left_out):
            C.dataframe(d, hide_index=True, column_config=_cfg(d), **C.STRETCH)
    curves = pd.concat([d.assign(Peril=k) for k, d in r["curves"].items()] + [d.assign(Peril=k, Layer="Whole account") for k, d in eps[key].items()], ignore_index=True)[["Peril", "Layer", "Curve", "Return period", "Loss"]]
    book = {"Layers": table, "Terms": used, "Not included": left_out, "EP curves": curves, "Events": r["events"], "Checks": checks}
    C.downloads("Dynamic layer", held["account"], {f"dynamic_layer_{exports.slug(one['number'])}_{exports.stamp()}.xlsx": exports.xlsx_bytes(book)},
                {"analyses": held["ids"], "account": held["account"], "start": held["persp"], "terms": {k: t.text for k, t in terms.items() if t}, "layers": [t.name for t in layers]}, key="ly_dl")
