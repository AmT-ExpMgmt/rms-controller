"""The exposure report: one analysis ID or one EDM -> a three-page summary (exposure, locations, premium, AAL, EP) as HTML to read, print or send, plus the tables for Excel.

WHAT IT COVERS.  The accounts of ONE portfolio, never the whole EDM by accident: an EDM often holds the same accounts again in _FF / _SS portfolios, and adding those up
would double the TIV. The portfolio's accounts are asked of RMS; if it does not say, the accounts with a loss in the analyses are used, and the report says so.
WHICH ANALYSES.  The one picked, plus (optional) the newest finished analysis of each other peril on the same portfolio and its _FF / _SS twins.
WHAT IS ADDED UP.  AAL is added over perils. PMLs are not: a table row per peril, and no all-perils PML.
UNCERTAINTY.  The standard deviation is the year-to-year swing RMS reports. For HD, the 95% range of the PML is the sampling noise of the simulated years: the exceedance
probability is known to +/- 1.96 x sqrt(p (1 - p) / N), read back through the EP curve. Neither covers errors in the data or in the model itself."""
from __future__ import annotations

import html
import math
from datetime import datetime
from typing import Callable, Optional
from urllib.parse import quote

import pandas as pd

from . import locaal as L
from .accaal import account_premiums, choose_mode, premium_evidence, read_accounts, read_policies
from .charts import fmt_money
from .config import redact
from .insight import missing_perils, quality_flags, state_code
from .riskdata import DETAIL_FIELDS, g, gobj
from .running import layer_of, make_ports
from .tail import rms_curve_value

TABLE_RPS = [10, 50, 100, 250, 500, 1000]
LINES = ["#257de0", "#f47230", "#00b894", "#f2a600", "#ee7fac", "#008a17"]            # fixed order, checked for colour-blind readers; the table carries the same numbers
MAX_LINES = len(LINES)


# ---------------------------------------------------------------------------------------------- which analyses, which accounts
def _usable(m: dict) -> bool:
    return (g(m, "isGroup").lower() != "true" and "group" not in g(m, "engineType").lower() and g(m, "analysisStatus").lower() in ("", "analyzed") and
            g(m, "exposureResourceType").upper() in ("", "PORTFOLIO"))


def edm_analyses(rd, edm_name: str) -> tuple:
    """Every usable single analysis of an EDM -> (list, error text)."""
    items, err = rd.paged(f"{rd.base}/analyses?filter={quote(f'exposureName=' + chr(34) + edm_name + chr(34), safe='=')}", 1000)
    return [m for m in items or [] if isinstance(m, dict) and g(m, "exposureName") == edm_name and _usable(m)], redact(err, rd.key)


def newest_per_peril(metas: list, first: Optional[dict] = None) -> list:
    """The newest analysis per peril and FF / SS; `first` (the one the user picked) always wins its own place."""
    out = {}
    for m in ([first] if first else []) + sorted(metas, key=lambda m: g(m, "createDate"), reverse=True):
        out.setdefault((g(m, "peril"), L.sub_peril(m)[0]), m)
    return list(out.values())


def portfolio_accounts(rd, pid: str, edm_name: str, known: set) -> set:
    """The account IDs of one portfolio (Risk Modeler 'Get accounts by portfolio'); empty when RMS does not give a usable list."""
    items, err = rd.paged(f"https://{rd.host}/riskmodeler/v1/portfolios/{pid}/accounts?datasource={quote(edm_name)}", 1000)
    ids = {L._text(L._ci(i, "accountId") or L._ci(i, "id")) for i in items or []} - {""}
    return ids if ids and not err and ids <= known else set()


# ---------------------------------------------------------------------------------------------- the numbers
def sampling_range(curves: dict, rp: float, years: Optional[int], name: str = "OEP") -> Optional[tuple]:
    """The 95% range of an HD loss at a return period, from the number of simulated years."""
    if not years or years * 1.0 / rp < 4:
        return None
    p = 1 / rp
    d = 1.96 * math.sqrt(p * (1 - p) / years)
    lo, hi = rms_curve_value(curves, 1 / (p + d), name), rms_curve_value(curves, 1 / (p - d), name) if p > d else None
    return (lo, hi) if lo is not None and hi is not None else None


def year_band(v) -> str:
    y = pd.Series([str(v or "")]).str.extract(r"(?<!\d)(1[5-9]\d\d|20\d\d)(?!\d)")[0][0]
    if y != y or y is None:
        return "Unknown"
    y = int(y)
    return "Before 1980" if y < 1980 else "1980 to 1999" if y < 2000 else "2000 to 2009" if y < 2010 else "2010 and later"


def split(d: pd.DataFrame, by: str, top: int = 8, order: Optional[list] = None) -> pd.DataFrame:
    """TIV, locations and AAL by one field: the largest `top`, the rest as 'Other'. Shares are of the whole."""
    s = d[by].fillna("").astype(str).str.strip().replace("", "Unknown")
    t = d.assign(k=s).groupby("k").agg(TIV=("TIV", "sum"), Locations=("TIV", "size"), AAL=("AAL", "sum")).sort_values("TIV", ascending=False, kind="mergesort")
    if order:
        t = t.reindex([o for o in order if o in t.index])
    elif len(t) > top + 1:
        t = pd.concat([t.head(top), t.iloc[top:].sum().to_frame(f"Other ({len(t) - top})").T])
    t.insert(1, "% of TIV", t["TIV"] / d["TIV"].sum() * 100 if d["TIV"].sum() else 0.0)
    t["% of AAL"] = t["AAL"] / d["AAL"].sum() * 100 if d["AAL"].sum() else float("nan")
    return t.rename_axis(by).reset_index().astype({"Locations": int})


def gather(rd, analysis_id: str = "", edm: Optional[dict] = None, portfolio: str = "", persp: str = "GR", rp: float = 250, all_perils: bool = True, include_sub: bool = True,
           premium_mode: str = "auto", progress: Optional[Callable[[float, str], None]] = None) -> dict:
    """analysis_id, or edm {'id', 'name'} and a portfolio ID ('' = the only one there is). -> everything the report shows; {'problem': text} when it cannot be made."""
    def say(f, t):
        if progress:
            progress(min(f, 1.0), t)

    say(0.02, "Finding the EDM and its portfolios")
    first, notes = None, []
    if analysis_id:
        first, why = rd.get_meta_ex(analysis_id)
        if not first:
            return {"problem": redact(why, rd.key)}
        if not _usable(first):
            return {"problem": "this is a grouped, unfinished or account-level analysis; pick a finished portfolio analysis"}
        edm_id, how = rd.resolve_edm(first)
        if not edm_id:
            return {"problem": f"the EDM behind this analysis was not found ({how})"}
        edm, portfolio = {"id": edm_id, "name": g(first, "exposureName")}, g(first, "exposureResourceId")
    ports = make_ports(rd.paged(f"{rd.base}/exposures/{edm['id']}/portfolios", 100)[0])
    mains = [p for p in ports if p["role"] == "MAIN"]
    if not portfolio and len(mains) == 1:
        portfolio = mains[0]["id"]
    me = next((p for p in ports if p["id"] == portfolio), None)
    if not portfolio or not (me or first):
        return {"problem": "this EDM has several portfolios; choose one" if ports else "this EDM has no portfolio"}
    name = me["name"] if me else g(first, "exposureResourceName")
    twins = [p for p in ports if p["layer"] == layer_of(name)] or ([me] if me else [])
    main = next((p for p in twins if p["role"] == "MAIN"), me)                               # a picked _FF analysis is still about its main portfolio's exposure

    say(0.06, "Finding the analyses")
    metas = [first] if first else []
    if all_perils or not first:
        found, err = edm_analyses(rd, edm["name"])
        metas = newest_per_peril([m for m in found if g(m, "exposureResourceId") in {p["id"] for p in twins} | {portfolio}], first)
        if err:
            notes.append(f"The list of analyses could not be read in full ({err[:120]}), so a peril may be missing.")

    say(0.1, "Reading the locations")
    det, lerr = rd.location_details(edm["id"], progress=lambda n: say(0.1 + min(0.25, n / 400_000), f"{n:,} locations read"))
    if not det:
        return {"problem": f"the EDM's locations could not be read ({redact(lerr, rd.key)[:160] or 'none came back'})"}
    if lerr:
        notes.append("The locations could not all be read, so the exposure is too low.")
    loc = pd.DataFrame.from_dict(det, orient="index", columns=DETAIL_FIELDS).rename_axis("Location ID").reset_index()
    loc["TIV"] = pd.to_numeric(loc["TIV"], errors="coerce").fillna(0)

    # losses, analysis by analysis
    loss, aal_by_loc = [], pd.Series(0.0, index=loc["Location ID"])
    main_hits = set()
    for k, m in enumerate(metas):
        aid, tag = g(m, "analysisId"), L.sub_peril(m)[0]
        say(0.38 + 0.4 * k / len(metas), f"{g(m, 'peril')} {aid}: AAL and EP")
        r = rd.ep_and_stats(aid, m, [persp])
        curves, st = r["ep"].get(persp) or {}, r["stats"].get(persp) or {}
        hd = "HD" in g(m, "engineType").upper()
        years = rd.plt(g(m, "appAnalysisId") or aid, persp, max_rows=1)["simulation_periods"] if hd and curves else None
        items, err = rd.location_aal(aid, persp)
        part = pd.Series([L._num(L._ci(i, "aal")) or 0.0 for i in items], index=[L._text(L._ci(i, "locationId")) for i in items], dtype=float).groupby(level=0).sum()
        if err:
            notes.append(f"{g(m, 'peril')}: the location AAL could not be read in full, so the split by state and account is too low.")
        counted = include_sub or not tag
        if counted:
            aal_by_loc = aal_by_loc.add(part.reindex(aal_by_loc.index).fillna(0), fill_value=0)
        if not tag:
            main_hits |= set(part.index)
        aal = st.get("purePremium")
        loss.append({"Peril": g(m, "peril") + (f" {tag}" if tag else ""), "Analysis ID": aid, "Engine": g(m, "engineType"), "Version": g(m, "engineVersion"), "Run": g(m, "createDate")[:10],
                     "Currency": g(gobj(m, "currency"), "currencyCode"), "AAL": aal if aal is not None else (float(part.sum()) if len(part) and not err else None), "Std deviation": st.get("stdDev"),
                     "curves": curves, "counted": counted, "range": sampling_range(curves, rp, years), "years": years})
        if not curves and aal is None and not len(part):
            notes.append(f"{g(m, 'peril')} {aid}: RMS returned no {persp} results.")

    # the accounts of the portfolio
    say(0.8, "Reading the accounts, policies and premium")
    accounts, aerr = read_accounts(rd, edm["id"])
    known, own = set(loc["Account ID"]) | set(accounts), set()
    if len(ports) > 1:
        own = portfolio_accounts(rd, main["id"], edm["name"], known) if main else set()
        hit = set(loc.loc[loc["Location ID"].isin(main_hits), "Account ID"]) - {""}
        if not own or len(hit - own) > 0.01 * max(len(hit), 1):
            own = hit
            notes.append("RMS did not list the portfolio's accounts, so the exposure covers the accounts with a loss in these analyses. Accounts with no loss at all are missing." if own else
                         f"RMS did not say which accounts are in this portfolio, so the exposure is the whole EDM ({len(ports)} portfolios). Accounts in more than one portfolio may be counted twice.")
    if own:
        loc = loc[loc["Account ID"].isin(own)]
    loc = loc.assign(AAL=loc["Location ID"].map(aal_by_loc).fillna(0.0)).reset_index(drop=True)
    if loc.empty:
        return {"problem": "no location belongs to this portfolio"}
    if aerr:
        notes.append("Some account names could not be read.")
    pol, perr = read_policies(rd, edm["id"])
    pol = pol[pol["Account ID"].isin(set(loc["Account ID"]) - {""})]
    prem, how, prem_ccy, by_acc = None, "", [], pd.DataFrame()
    if perr or pol.empty:
        notes.append(f"Premium: {perr or 'these accounts have no policies'}.")
    else:
        mode, how, look = choose_mode(premium_mode, premium_evidence(pol))
        by_acc = account_premiums(pol, mode)
        paid = by_acc[by_acc["Blanket Premium"].notna()]
        prem_ccy = sorted(set(paid["Premium Currency"]) - {""})
        prem = float(paid["Blanket Premium"].sum()) if len(prem_ccy) < 2 and len(paid) else None
        if len(prem_ccy) > 1:
            notes.append("Premium is in several currencies (" + ", ".join(prem_ccy) + "), so there is no total.")
        notes.append(f"Premium: {how}.")
    gone = missing_perils(pol, pd.DataFrame([{"Peril": x["Peril"], "Status": "OK"} for x in loss])) if len(pol) and loss else []
    if gone:
        notes.append("The accounts also have policies for " + ", ".join(gone) + ", which no analysis here covers. The premium includes them; the AAL does not.")

    ccys = sorted({x["Currency"] for x in loss} - {""})
    parts = [x["AAL"] for x in loss if x["counted"]]
    aal = float(sum(parts)) if parts and all(v is not None for v in parts) and len(ccys) < 2 else None
    sds = [x["Std deviation"] for x in loss if x["counted"]]
    sd = math.sqrt(sum(v * v for v in sds)) if aal is not None and sds and all(v is not None for v in sds) else None
    if len(ccys) > 1:
        notes.append("The analyses are in several currencies, so there is no total AAL.")
    if any("FF" in x["Peril"].split() or "SS" in x["Peril"].split() for x in loss):
        notes.append("Fire following (FF) and storm surge (SS) are " + ("added to the total AAL. If the main analysis already contains them, they are counted twice." if include_sub else "left out of the total AAL."))
    loc["State"] = loc["State"].map(state_code)
    loc["Year band"] = loc["Year Built"].map({v: year_band(v) for v in loc["Year Built"].unique()})
    fl = quality_flags(loc)
    tiv = float(loc["TIV"].sum())
    acc = loc.groupby("Account ID").agg(TIV=("TIV", "sum"), Locations=("TIV", "size"), AAL=("AAL", "sum")).sort_values("TIV", ascending=False, kind="mergesort").reset_index()
    acc.insert(0, "Account", [(accounts.get(i, {}).get("number") or i or "(none)") for i in acc["Account ID"]])
    acc.insert(1, "Name", [accounts.get(i, {}).get("name", "") for i in acc["Account ID"]])
    acc["Premium"] = acc["Account ID"].map(by_acc["Blanket Premium"]) if len(by_acc) else float("nan")
    acc["% of TIV"] = acc["TIV"] / tiv * 100 if tiv else 0.0
    say(0.98, "Writing the report")
    d = {"problem": "", "edm": edm["name"], "portfolio": (main or {}).get("name") or name, "portfolio_id": (main or {}).get("id") or portfolio, "analysis": analysis_id, "persp": persp, "rp": rp,
         "currency": ccys[0] if len(ccys) == 1 else "", "premium_currency": prem_ccy[0] if len(prem_ccy) == 1 else "", "made": datetime.now().strftime("%d %B %Y"), "tiv": tiv, "locations": len(loc),
         "accounts": int(acc["Account ID"].ne("").sum()), "policies": int(pol["Policy Number"].replace("", pd.NA).nunique()) if len(pol) else 0, "premium": prem, "aal": aal, "sd": sd, "loss": loss, "notes": notes,
         "states": split(loc, "State"), "occupancy": split(loc, "Occupancy", 6), "construction": split(loc, "Building Class", 6),
         "years": split(loc, "Year band", order=["Before 1980", "1980 to 1999", "2000 to 2009", "2010 and later", "Unknown"]), "top_accounts": acc,
         "top_locations": loc.sort_values("TIV", ascending=False, kind="mergesort").head(100)[["Location Number", "Location Name", "Street Address", "City", "State", "Occupancy", "Building Class", "TIV", "AAL"]],
         "bad_geocode": float(loc.loc[fl["Coarse or no geocode"], "TIV"].sum() / tiv * 100) if tiv else 0.0}
    d["has_loss"] = bool(loss)
    d["points"] = key_points(d)
    return d


def ep_table(d: dict) -> pd.DataFrame:
    """One row per analysis; the PML columns are RMS's own OEP curve."""
    rows = []
    for x in d["loss"]:
        c = x["curves"]
        rows.append({"Peril": x["Peril"], "Engine": x["Engine"], "AAL": x["AAL"], "Std deviation": x["Std deviation"],
                     **{f"OEP 1-in-{r:,g}": rms_curve_value(c, r, "OEP") for r in sorted({*TABLE_RPS, d["rp"]})}, f"AEP 1-in-{d['rp']:,g}": rms_curve_value(c, d["rp"], "AEP"),
                     f"1-in-{d['rp']:,g} low": (x["range"] or (None, None))[0], f"1-in-{d['rp']:,g} high": (x["range"] or (None, None))[1], "Analysis ID": x["Analysis ID"], "Version": x["Version"], "Run": x["Run"]})
    return pd.DataFrame(rows)


def key_points(d: dict) -> list:
    """The three to five things a reader should take away, from the numbers only."""
    out, s = [], d["states"]
    known = s[~s["State"].str.startswith(("Other", "Unknown"))]
    if len(known) and d["tiv"]:
        a = known.iloc[0]
        t = f"{a['State']} holds {a['% of TIV']:.0f}% of the TIV"
        if d["aal"] and a["% of AAL"] == a["% of AAL"]:
            t += f" and {a['% of AAL']:.0f}% of the AAL"
            b = known.loc[known["% of AAL"].idxmax()]
            if b["State"] != a["State"]:
                t += f". {b['State']} drives the most AAL ({b['% of AAL']:.0f}%) on {b['% of TIV']:.0f}% of the TIV"
        out.append(t + ".")
    if d["accounts"] > 10:
        out.append(f"The ten largest accounts hold {d['top_accounts'].head(10)['% of TIV'].sum():.0f}% of the TIV.")
    counted = [x for x in d["loss"] if x["counted"] and x["AAL"]]
    if d["aal"] and len(counted) > 1:
        x = max(counted, key=lambda x: x["AAL"])
        out.append(f"{x['Peril']} is the largest part of the AAL ({x['AAL'] / d['aal']:.0%}).")
    if d["aal"] and d["premium"] and d["currency"] in ("", d["premium_currency"]):
        out.append(f"The AAL uses {d['aal'] / d['premium']:.0%} of the blanket premium.")
    if d["bad_geocode"] >= 5:
        out.append(f"{d['bad_geocode']:.0f}% of the TIV is geocoded to postcode level or worse, so its losses are less certain.")
    return out


# ---------------------------------------------------------------------------------------------- drawing it
def _e(v) -> str:
    return html.escape("" if v is None or v != v else str(v))


def _m(v) -> str:
    return "-" if v is None or v != v else fmt_money(v)


def ep_svg(loss: list, rp: float, currency: str) -> str:
    """The OEP curves, one line per peril, on a log return-period axis with the chosen return period marked."""
    series = [(x["Peril"], sorted((float(r), float(v)) for r, v in next((c for k, c in x["curves"].items() if k.upper() == "OEP"), {}).items() if v is not None and 5 <= float(r) <= 1000)) for x in loss]
    series = [(n, p) for n, p in series if len(p) > 1 and max(v for _r, v in p) > 0]
    if not series:
        return ""
    drawn = sorted(series, key=lambda s: -s[1][-1][1])[:MAX_LINES]
    keep = [s for s in series if s in drawn]                                                # colours follow the peril's place in the table, not its size
    w, h, l, r_, t, b = 720, 270, 62, 18, 12, 34
    top = max(v for _n, p in keep for _r, v in p)
    step = 10 ** math.floor(math.log10(top / 4))
    step = next(step * k for k in (1, 2, 2.5, 5, 10) if top / (step * k) <= 4.5)
    ymax = math.ceil(top / step) * step

    def x(v):
        return l + (math.log(v) - math.log(5)) / (math.log(1000) - math.log(5)) * (w - l - r_)

    def y(v):
        return h - b - v / ymax * (h - t - b)
    out = [f'<svg viewBox="0 0 {w} {h}" role="img" aria-label="Loss by return period for each peril; the same numbers are in the table">']
    k = 0
    while k * step <= ymax * 1.0001:
        out.append(f'<line x1="{l}" x2="{w - r_}" y1="{y(k * step):.1f}" y2="{y(k * step):.1f}" class="grid"/><text x="{l - 8}" y="{y(k * step) + 4:.1f}" text-anchor="end">{_m(k * step) if k else 0}</text>')
        k += 1
    for tick in (5, 10, 25, 50, 100, 250, 500, 1000):
        out.append(f'<text x="{x(tick):.1f}" y="{h - 14}" text-anchor="{"end" if tick == 1000 else "middle"}">{tick:,}</text>')
    if 5 < rp < 1000:
        out.append(f'<line x1="{x(rp):.1f}" x2="{x(rp):.1f}" y1="{t}" y2="{h - b}" class="ref"/><text x="{x(rp) - 6:.1f}" y="{t + 9}" text-anchor="end">1-in-{rp:,g}</text>')
    for (n, p), col in zip(keep, LINES):
        pts = " ".join(f"{x(a):.1f},{y(v):.1f}" for a, v in p)
        out.append(f'<polyline points="{pts}" fill="none" stroke="{col}" stroke-width="2" stroke-linejoin="round" stroke-linecap="round"><title>{_e(n)}</title></polyline>')
        v = rms_curve_value({"OEP": dict(p)}, rp, "OEP")
        if v is not None:
            out.append(f'<circle cx="{x(rp):.1f}" cy="{y(v):.1f}" r="4" fill="{col}" stroke="#fff" stroke-width="2"><title>{_e(n)}: {v:,.0f} {_e(currency)} at 1-in-{rp:,g}</title></circle>')
    out.append("</svg>")
    legend = "".join(f'<span><i style="background:{c}"></i>{_e(n)}</span>' for (n, _p), c in zip(keep, LINES)) if len(keep) > 1 else f"<span>{_e(keep[0][0])}</span>"
    more = f'<p class="small">The {MAX_LINES} largest are drawn; the table has all of them.</p>' if len(series) > MAX_LINES else ""
    return f'<div class="legend">{legend}</div>{"".join(out)}<p class="small">Return period in years (across), loss {_e(currency)} (up).</p>{more}'


def _bars(t: pd.DataFrame, label: str, loss: bool) -> str:
    top = float(t["% of TIV"].max() or 1)
    head = f'<tr><th></th><th></th><th class="n">TIV</th><th class="n">% TIV</th>' + ('<th class="n">% AAL</th>' if loss else "") + "</tr>"
    body = "".join(f'<tr><td class="k">{_e(r[label if label in t else t.columns[0]])}</td><td class="b"><div style="width:{max(r["% of TIV"] / top * 100, 0.6):.1f}%"></div></td><td class="n">{_m(r["TIV"])}</td>'
                   f'<td class="n">{r["% of TIV"]:.0f}%</td>' + (f'<td class="n">{"-" if r["% of AAL"] != r["% of AAL"] else format(r["% of AAL"], ".0f") + "%"}</td>' if loss else "") + "</tr>" for r in t.to_dict("records"))
    return f'<table class="bars"><thead>{head}</thead><tbody>{body}</tbody></table>'


CSS = """
:root{--navy:#00183E;--slate:#5C6B83;--rule:#E3E9EF;--bar:#527699;color-scheme:light}
*{box-sizing:border-box}body{margin:0;background:#fff;color:var(--navy);font:14px/1.45 "Segoe UI",-apple-system,"Helvetica Neue",Arial,sans-serif;-webkit-print-color-adjust:exact;print-color-adjust:exact}
main{max-width:980px;margin:0 auto;padding:28px 24px 40px}header{border-bottom:2px solid var(--navy);padding-bottom:12px;margin-bottom:18px}
h1{font-size:28px;font-weight:300;letter-spacing:-.02em;margin:0 0 4px;overflow-wrap:anywhere}h2{font-size:17px;font-weight:500;margin:26px 0 8px}
p{margin:0}.sub,.small{color:var(--slate)}.small{font-size:12px;margin-top:4px}
.kpis{display:grid;grid-template-columns:repeat(4,1fr);gap:10px}.kpi{border:1px solid var(--rule);border-radius:6px;padding:10px 12px}
.kpi span{display:block;font-size:12px;color:var(--slate)}.kpi b{display:block;font-size:23px;font-weight:400;letter-spacing:-.01em;line-height:1.3}
ul{margin:16px 0 0;padding-left:18px}li{margin:3px 0}.two{display:grid;grid-template-columns:1fr 1fr;gap:0 32px}
table{width:100%;border-collapse:collapse;font-size:12.5px}th{font-weight:500;color:var(--slate);text-align:left;border-bottom:1px solid #BAC8D6;padding:4px 8px 4px 0;vertical-align:bottom}
td{border-bottom:1px solid var(--rule);padding:4px 8px 4px 0;vertical-align:top;overflow-wrap:anywhere}.n{text-align:right;font-variant-numeric:tabular-nums;white-space:nowrap}th:last-child,td:last-child{padding-right:0}
tr.total td{font-weight:600;border-top:1px solid var(--navy)}.bars .k{width:32%}.bars .b{width:30%}.b div{height:12px;margin-top:3px;background:var(--bar);border-radius:0 4px 4px 0}
svg{width:100%;height:auto;display:block}svg text{font-size:11px;fill:#5C6B83}.grid{stroke:#E3E9EF;stroke-width:1}.ref{stroke:#5C6B83;stroke-width:1.5;stroke-dasharray:6 4}
.legend{display:flex;flex-wrap:wrap;gap:4px 18px;font-size:12.5px;margin-bottom:6px}.legend i{display:inline-block;width:14px;height:3px;border-radius:2px;margin-right:6px;vertical-align:4px}
.scroll{overflow-x:auto}.scroll td:first-child{min-width:92px;overflow-wrap:normal}.notes{font-size:12.5px;color:var(--slate)}section{break-inside:avoid}
@media(max-width:640px){.kpis{grid-template-columns:1fr 1fr}.two{grid-template-columns:1fr}main{padding:18px 14px}}
@page{size:A4;margin:12mm}@media print{main{max-width:none;padding:0}body{font-size:12px}h2{margin-top:18px}table{font-size:11px}.two{grid-template-columns:1fr 1fr}.kpis{grid-template-columns:repeat(4,1fr)}.scroll{overflow:visible}}
"""


def to_html(d: dict) -> str:
    rp, ccy, pc, loss = d["rp"], d["currency"], d["premium_currency"], d["has_loss"]
    kp = [("Total insured value", _m(d["tiv"])), ("Locations", f"{d['locations']:,}"), ("Accounts", f"{d['accounts']:,}"), (f"Blanket premium {pc}".strip(), _m(d["premium"]))]
    if loss:
        worst = max(((x["Peril"], rms_curve_value(x["curves"], rp, "OEP")) for x in d["loss"]), key=lambda v: v[1] or 0)
        kp += [(f"AAL {ccy}".strip(), _m(d["aal"])), ("AAL per 100 of TIV", f"{d['aal'] / d['tiv'] * 100:.3f}" if d["aal"] is not None and d["tiv"] else "-"),
               ("AAL % of premium", f"{d['aal'] / d['premium']:.0%}" if d["aal"] is not None and d["premium"] and ccy in ("", pc) else "-"),
               (f"Largest 1-in-{rp:,g}" + (f": {worst[0]}" if worst[1] else ""), _m(worst[1]))]
    else:
        kp += [("Policy numbers", f"{d['policies']:,}"), ("Average TIV per location", _m(d["tiv"] / d["locations"])), ("States", f"{sum(d['states']['State'].str.len() == 2):,}"), ("Coarse geocode", f"{d['bad_geocode']:.0f}% of TIV")]
    out = [f'<!DOCTYPE html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Exposure report - {_e(d["portfolio"])}</title><style>{CSS}</style></head><body><main>',
           f'<header><h1>{_e(d["portfolio"] or d["edm"])}</h1><p class="sub">Exposure report. EDM {_e(d["edm"])}, portfolio {_e(d["portfolio_id"])}. {"Gross" if d["persp"] == "GR" else "Ground up"} losses. {_e(d["made"])}</p></header>',
           '<div class="kpis">' + "".join(f"<div class='kpi'><span>{_e(a)}</span><b>{_e(b)}</b></div>" for a, b in kp) + "</div>"]
    if d["points"]:
        out.append("<ul>" + "".join(f"<li>{_e(p)}</li>" for p in d["points"]) + "</ul>")
    if loss:
        t, rps = ep_table(d), sorted({*TABLE_RPS, rp})
        rng = any(x["range"] for x in d["loss"])
        head = '<tr><th>Peril</th><th class="n">AAL</th><th class="n">Std dev</th>' + "".join(f'<th class="n">1-in-{r:,g}</th>' for r in rps) + (f'<th class="n">1-in-{rp:,g}, 95% range</th>' if rng else "") + "</tr>"
        body = "".join(f'<tr><td>{_e(r["Peril"])}</td><td class="n">{_m(r["AAL"])}</td><td class="n">{_m(r["Std deviation"])}</td>' + "".join(f'<td class="n">{_m(r[f"OEP 1-in-{q:,g}"])}</td>' for q in rps) +
                       ((f'<td class="n">{_m(x["range"][0])} to {_m(x["range"][1])}</td>' if x["range"] else '<td class="n">-</td>') if rng else "") + "</tr>" for r, x in zip(t.to_dict("records"), d["loss"]))
        if len(d["loss"]) > 1 and d["aal"] is not None:
            body += f'<tr class="total"><td>Total</td><td class="n">{_m(d["aal"])}</td><td class="n">{_m(d["sd"])}</td>' + '<td class="n"></td>' * (len(rps) + rng) + "</tr>"
        out.append(f'<section><h2>Losses by return period</h2>{ep_svg(d["loss"], rp, ccy)}</section><section><h2>AAL and PML by peril {_e(ccy)}</h2><div class="scroll"><table><thead>{head}</thead><tbody>{body}</tbody></table></div>'
                   '<p class="small">PMLs are the largest single event in a year (OEP), and cannot be added over perils. The total standard deviation treats the perils as independent.' +
                   (" The 95% range is the noise from simulating a limited number of years (HD models only); it does not cover errors in the data or the model." if rng else "") + "</p></section>")
    out.append(f'<section><h2>Where it is</h2>{_bars(d["states"], "State", loss)}</section>')
    out.append(f'<div class="two"><section><h2>Construction</h2>{_bars(d["construction"].rename(columns={"Building Class": "Construction"}), "Construction", False)}</section><section><h2>Occupancy</h2>{_bars(d["occupancy"], "Occupancy", False)}</section></div>')
    out.append(f'<section><h2>Year built</h2>{_bars(d["years"].rename(columns={"Year band": "Year built"}), "Year built", loss)}</section>')
    a = d["top_accounts"].head(10)
    out.append('<section><h2>Ten largest accounts</h2><div class="scroll"><table><thead><tr><th>Account</th><th>Name</th><th class="n">Locations</th><th class="n">TIV</th><th class="n">% TIV</th><th class="n">Premium</th>' + ('<th class="n">AAL</th>' if loss else "") +
               "</tr></thead><tbody>" + "".join(f'<tr><td>{_e(r["Account"])}</td><td>{_e(r["Name"])}</td><td class="n">{r["Locations"]:,}</td><td class="n">{_m(r["TIV"])}</td><td class="n">{r["% of TIV"]:.0f}%</td><td class="n">{_m(r["Premium"])}</td>' +
                                                (f'<td class="n">{_m(r["AAL"])}</td>' if loss else "") + "</tr>" for r in a.to_dict("records")) + "</tbody></table></div></section>")
    b = d["top_locations"].head(10)
    out.append('<section><h2>Ten largest locations</h2><div class="scroll"><table><thead><tr><th>Location</th><th>Address</th><th>Occupancy</th><th class="n">TIV</th>' + ('<th class="n">AAL</th>' if loss else "") + "</tr></thead><tbody>" +
               "".join(f'<tr><td>{_e(r["Location Name"] or r["Location Number"])}</td><td>{_e(", ".join(x for x in (r["Street Address"], r["City"], r["State"]) if x))}</td><td>{_e(r["Occupancy"])}</td><td class="n">{_m(r["TIV"])}</td>' +
                       (f'<td class="n">{_m(r["AAL"])}</td>' if loss else "") + "</tr>" for r in b.to_dict("records")) + "</tbody></table></div></section>")
    src = "; ".join(f"{x['Peril']} {x['Analysis ID']} ({', '.join(v for v in (x['Engine'], x['Version'], x['Run']) if v)})" for x in d["loss"])
    notes = d["notes"] + ([f"Analyses: {src}."] if src else ["No analysis was found for this portfolio, so there is no AAL or EP."])
    out.append('<section><h2>Notes</h2><ul class="notes">' + "".join(f"<li>{_e(n)}</li>" for n in notes) + "</ul></section></main></body></html>")
    return "".join(out)


def sheets(d: dict) -> dict:
    """The tables behind the report, for Excel."""
    head = [("EDM", d["edm"]), ("Portfolio", d["portfolio"]), ("Perspective", d["persp"]), ("Made", d["made"]), ("TIV", d["tiv"]), ("Locations", d["locations"]), ("Accounts", d["accounts"]), ("Policy numbers", d["policies"]),
            ("Blanket premium", d["premium"]), ("Premium currency", d["premium_currency"]), ("AAL", d["aal"]), ("Standard deviation", d["sd"]), ("Loss currency", d["currency"])]
    return {"Summary": pd.DataFrame([{"Item": a, "Value": "" if b is None else b} for a, b in head]), "AAL and EP": ep_table(d) if d["has_loss"] else None, "States": d["states"], "Construction": d["construction"],
            "Occupancy": d["occupancy"], "Year built": d["years"], "Accounts": d["top_accounts"], "Largest locations": d["top_locations"], "Notes": pd.DataFrame({"Note": d["notes"]})}
