"""Four more looks at the same losses: rate adequacy, data quality against AAL, the change between two sets of analyses, and EP by state. Pure functions plus the RMS
reads they need; the AAL itself always comes from locaal.py / accaal.py.

RATE ADEQUACY      technical premium = AAL x (1 + volatility load) / (1 - expenses - other losses - margin). The loads are the user's; nothing here knows the right ones.
DATA QUALITY       the AAL (not just the number of locations) that rests on a coarse geocode or on an unknown building characteristic.
CHANGE             AAL before -> lost accounts -> new accounts -> exposure -> risk and rate -> AAL after. The steps add up exactly. For an account in both, 'exposure' is what
                   the AAL would have moved by with its TIV alone; everything else (location mix, terms, data, model version) is 'risk and rate'.
EP BY STATE        read from RMS's own 'portfolio by state' level (exposure type 7962), which exists only if the output profile saved Admin1 (state) results. State curves
                   are never added up: the worst years of two states are different years."""
from __future__ import annotations

import re
from typing import Callable, Optional

import numpy as np
import pandas as pd

from . import locaal as L
from . import perils as P
from .accaal import account_aal
from .config import RESOLUTION_LABELS, redact
from .riskdata import as_list, g, gobj
from .tail import rms_curve_value

STATE_TYPE = 7962                                    # Risk Modeler exposure type 'portbystate'
STATE_RPS = [10, 25, 50, 100, 250, 500, 1000]
GOOD_GEOCODE = {1, 2, 3, 4, 13}                      # coordinate, parcel, street block, street name, user defined
STATES = dict(zip("""Alabama|Alaska|Arizona|Arkansas|California|Colorado|Connecticut|Delaware|District of Columbia|Florida|Georgia|Hawaii|Idaho|Illinois|Indiana|Iowa|Kansas|Kentucky|
Louisiana|Maine|Maryland|Massachusetts|Michigan|Minnesota|Mississippi|Missouri|Montana|Nebraska|Nevada|New Hampshire|New Jersey|New Mexico|New York|North Carolina|North Dakota|Ohio|
Oklahoma|Oregon|Pennsylvania|Rhode Island|South Carolina|South Dakota|Tennessee|Texas|Utah|Vermont|Virginia|Washington|West Virginia|Wisconsin|Wyoming|Puerto Rico|Alberta|
British Columbia|Manitoba|New Brunswick|Newfoundland and Labrador|Nova Scotia|Ontario|Prince Edward Island|Quebec|Saskatchewan""".replace("\n", "").upper().split("|"),
                  """AL AK AZ AR CA CO CT DE DC FL GA HI ID IL IN IA KS KY LA ME MD MA MI MN MS MO MT NE NV NH NJ NM NY NC ND OH OK OR PA RI SC SD TN TX UT VT VA WA WV WI WY PR
AB BC MB NB NL NS ON PE QC SK""".split()))


def _num(s) -> pd.Series:
    return pd.to_numeric(s, errors="coerce")


# ---------------------------------------------------------------------------------------------- 1. rate adequacy
def missing_perils(policies: pd.DataFrame, log: pd.DataFrame) -> list:
    """Perils the accounts have policies for, but that no analysis in the run covers: their premium is counted and their losses are not."""
    if policies.empty or log.empty or "Peril" not in log.columns:
        return []
    ran = {P.code_from_text(str(p)) for p in log.loc[log["Status"].astype(str).str.startswith("OK"), "Peril"].dropna()}
    held = {P.code_from_text(str(p)) for p in policies["Peril"].dropna()} - {"", "ALL"}
    return [P.PERIL_LABEL[c] for c in P.PERIL_ORDER if c in held - ran and c in P.PERIL_LABEL]


def rate_adequacy(df: pd.DataFrame, persp: str, volatility: float, expenses: float, other: float, margin: float) -> tuple:
    """df: accaal's one row per account. The loads are in %. -> (table, totals dict)."""
    keep = 1 - (expenses + other + margin) / 100
    if keep <= 0:
        raise ValueError("Expenses, other losses and margin add up to 100% or more of the premium, which leaves nothing for the catastrophe losses.")
    d, aal = df.copy(), _num(df[L.total_label(persp)]).fillna(0)
    prem = _num(d["Blanket Premium"])
    same = d["Premium Currency"].eq("") | d["Currency"].eq("") | d["Premium Currency"].eq(d["Currency"].astype(str).str.upper())
    prem = prem.where((prem > 0) & same)
    tech = aal * (1 + volatility / 100) / keep
    ratio = prem / tech.where(tech > 0) * 100
    out = pd.DataFrame({"Account Number": d["Account Number"], "Account Name": d["Account Name"], "Policy Number(s)": d["Policy Number(s)"],
                        "Rating": np.select([prem.isna(), tech.eq(0), ratio < 95, ratio < 105], ["No premium", "No AAL", "Below technical", "Close"], "Above technical"),
                        f"AAL ({persp})": aal, "AAL % of premium": aal / prem * 100, "Technical premium": tech, "Actual premium": prem, "Actual % of technical": ratio,
                        "Shortfall": (tech - prem).clip(lower=0), "Rate change needed %": ((tech / prem - 1) * 100).clip(lower=0), "TIV": _num(d["TIV"]), "Currency": d["Currency"]})
    known = prem.notna()
    tot = {"technical": float(tech[known].sum()), "actual": float(prem.sum()), "aal": float(aal[known].sum()), "below": int((out["Rating"] == "Below technical").sum()),
           "no_premium": int((~known).sum()), "shortfall": float(out["Shortfall"].sum()), "currencies": sorted(set(d["Currency"]) - {""})}
    return out.sort_values("Shortfall", ascending=False, na_position="last", kind="mergesort").reset_index(drop=True), tot


# ---------------------------------------------------------------------------------------------- 4. data quality against AAL
def _unknown_text(s: pd.Series) -> pd.Series:
    t = s.fillna("").astype(str).str.strip().str.lower()
    return t.isin({"", "0", "none", "n/a", "-"}) | t.str.contains("unknown")


def quality_flags(loc: pd.DataFrame) -> pd.DataFrame:
    """One True / False column per problem."""
    code = _num(loc["Geo Resolution Code"])
    lat, lon = _num(loc["Latitude"]).fillna(0), _num(loc["Longitude"]).fillna(0)
    year = loc["Year Built"].fillna("").astype(str).str.contains(r"(?<!\d)(?:1[5-9]\d\d|20\d\d)(?!\d)")
    return pd.DataFrame({"Coarse or no geocode": ~code.isin(GOOD_GEOCODE) | (lat.eq(0) & lon.eq(0)), "Construction unknown": _unknown_text(loc["Building Class"]),
                         "Occupancy unknown": _unknown_text(loc["Occupancy"]), "Year built unknown": ~year, "Number of stories unknown": ~(_num(loc["Stories"]) > 0),
                         "TIV is zero": ~(_num(loc["TIV"]) > 0)}, index=loc.index)


def data_quality(loc: pd.DataFrame, aal_cols: list) -> dict:
    """-> {'summary': one row per problem, 'locations': those with a problem by AAL, 'accounts', 'clean_aal': % of the AAL with none, 'unmatched': locations left out}."""
    matched = loc["Account ID"].ne("")
    d = loc[matched].reset_index(drop=True)
    unmatched = int((~matched).sum())
    if d.empty:
        return {"summary": pd.DataFrame(), "locations": pd.DataFrame(), "accounts": pd.DataFrame(), "clean_aal": None, "unmatched": unmatched}
    aal, tiv, fl = d[aal_cols].apply(_num).fillna(0).sum(axis=1), _num(d["TIV"]).fillna(0), quality_flags(d)

    def line(name, m):
        return {"Problem": name, "Locations": int(m.sum()), "% of locations": m.mean() * 100, "TIV": float(tiv[m].sum()), "% of TIV": tiv[m].sum() / tiv.sum() * 100 if tiv.sum() else 0.0,
                "AAL": float(aal[m].sum()), "% of AAL": aal[m].sum() / aal.sum() * 100 if aal.sum() else 0.0}
    any_ = fl.any(axis=1)
    summary = pd.DataFrame([line(c, fl[c]) for c in fl.columns]).sort_values("AAL", ascending=False, kind="mergesort")
    summary = pd.concat([summary, pd.DataFrame([line("Any of these", any_), line("None of these", ~any_)])], ignore_index=True)
    res = _num(d["Geo Resolution Code"]).map(lambda c: RESOLUTION_LABELS.get(int(c), "Unknown") if c == c else "Unknown")
    names = np.array(fl.columns)
    t = d.assign(AAL=aal, Problems=[", ".join(names[r]) for r in fl.to_numpy()], Geocode=res)
    share = (aal / aal.sum() * 100) if aal.sum() else aal
    t["% of AAL"] = share
    cols = ["Account ID", "Location ID", "Location Number", "Location Name", "Problems", "AAL", "% of AAL", "TIV", "Geocode", "Building Class", "Occupancy", "Year Built", "Stories", "Street Address",
            "City", "State", "Postal Code", "EDM Name"]
    worst = t[any_].sort_values("AAL", ascending=False, kind="mergesort")[cols].reset_index(drop=True)
    acc = pd.DataFrame({"EDM Name": d["EDM Name"], "Account ID": d["Account ID"], "Locations": 1, "With a problem": any_.astype(int), "AAL": aal, "bad": aal.where(any_, 0.0)})
    acc = acc.groupby(["EDM Name", "Account ID"], as_index=False).sum().rename(columns={"bad": "AAL with a problem"})
    acc["% of its AAL"] = acc["AAL with a problem"] / acc["AAL"].where(acc["AAL"] > 0) * 100
    return {"summary": summary, "locations": worst, "accounts": acc.sort_values("AAL with a problem", ascending=False, kind="mergesort").reset_index(drop=True),
            "clean_aal": float(aal[~any_].sum() / aal.sum() * 100) if aal.sum() else None, "unmatched": unmatched}


# ---------------------------------------------------------------------------------------------- 5. the change between two sets of analyses
def _side(df: pd.DataFrame, cols: list, match_on: str) -> pd.DataFrame:
    key = df[match_on].map(L.norm_number)
    key = key.where(key.ne(""), "ID " + df["Account ID"].astype(str))
    d = pd.DataFrame({"key": key, "Account Number": df["Account Number"], "Account Name": df["Account Name"], "AAL": df[cols].apply(_num).fillna(0).sum(axis=1),
                      "TIV": _num(df["TIV"]).fillna(0), "Premium": _num(df["Blanket Premium"])})
    return d.groupby("key", sort=False).agg({"Account Number": "first", "Account Name": "first", "AAL": "sum", "TIV": "sum", "Premium": lambda s: s.sum(min_count=1)})


def compare(before: pd.DataFrame, after: pd.DataFrame, match_on: str = "Account Number") -> dict:
    """before / after: accaal tables. Only the AAL columns (peril, FF / SS, perspective) on BOTH sides are compared.
    -> {'accounts', 'bridge', 'perils', 'left_out': [columns on one side only], 'matched': accounts on both sides}."""
    ca, cb = L.aal_columns(before), L.aal_columns(after)
    cols = [c for c in ca if c in cb]
    left = [f"{c} (before only)" for c in ca if c not in cb] + [f"{c} (after only)" for c in cb if c not in ca]
    if not cols:
        return {"accounts": pd.DataFrame(), "bridge": pd.DataFrame(), "perils": pd.DataFrame(), "left_out": left, "matched": 0}
    m = _side(before, cols, match_on).join(_side(after, cols, match_on), how="outer", lsuffix=" before", rsuffix=" after")
    a_in, b_in = m["AAL before"].notna(), m["AAL after"].notna()
    a, b = m["AAL before"].fillna(0), m["AAL after"].fillna(0)
    both = a_in & b_in
    growth = (m["TIV after"] / m["TIV before"].where(m["TIV before"] > 0) - 1).where(m["TIV after"] > 0)
    exposure = (a * growth).where(both, 0).fillna(0)
    rate = (b - a - exposure).where(both, 0)
    out = pd.DataFrame({"Status": np.select([~a_in, ~b_in], ["New", "Lost"], "In both"), "Account Number": m["Account Number after"].fillna(m["Account Number before"]),
                        "Account Name": m["Account Name after"].fillna(m["Account Name before"]), "AAL before": a, "AAL after": b, "Change": b - a,
                        "Change %": (b / a.where(a > 0) - 1) * 100, "From exposure (TIV)": exposure, "From risk and rate": rate, "TIV before": m["TIV before"], "TIV after": m["TIV after"],
                        "Premium before": m["Premium before"], "Premium after": m["Premium after"]})
    out = out.reindex(out["Change"].abs().sort_values(ascending=False, kind="mergesort").index).reset_index(drop=True)
    base = float(a.sum())
    steps = [("AAL before", base, int(a_in.sum())), ("Lost accounts", 0.0 - float(a[~b_in].sum()), int((~b_in).sum())), ("New accounts", float(b[~a_in].sum()), int((~a_in).sum())),
             ("Exposure (TIV) change", float(exposure.sum()), int(both.sum())), ("Risk and rate change", float(rate.sum()), int(both.sum())), ("AAL after", float(b.sum()), int(b_in.sum()))]
    bridge = pd.DataFrame([{"Step": s, "AAL": v, "% of AAL before": v / base * 100 if base else float("nan"), "Accounts": k} for s, v, k in steps])
    per = pd.DataFrame([{"Peril": c, "Before": float(_num(before[c]).sum()), "After": float(_num(after[c]).sum())} for c in cols])
    per["Change"], per["Change %"] = per["After"] - per["Before"], (per["After"] / per["Before"].where(per["Before"] > 0) - 1) * 100
    return {"accounts": out, "bridge": bridge, "perils": per, "left_out": left, "matched": int(both.sum())}


def model_differences(rd, before: list, after: list) -> list:
    """Sentences for perils whose engine version, model profile or currency differ between the two sides: then part of the change is the model, not the business."""
    def read(ids):
        out = {}
        for i in ids:
            m, _why = rd.get_meta_ex(i)
            if m:
                out.setdefault(g(m, "peril") + (f" {L.sub_peril(m)[0]}" if L.sub_peril(m)[0] else ""), []).append(m)
        return out
    a, b, said = read(before), read(after), []
    for peril in [p for p in a if p in b]:
        for label, get in (("engine version", lambda m: g(m, "engineVersion")), ("model profile", lambda m: g(gobj(m, "modelProfile"), "name")), ("currency", lambda m: g(gobj(m, "currency"), "currencyCode"))):
            x, y = sorted({get(m) for m in a[peril]} - {""}), sorted({get(m) for m in b[peril]} - {""})
            if x and y and x != y:
                said.append(f"{peril}: {label} {', '.join(x)} before, {', '.join(y)} after")
    return said


def run_compare(rd, before_ids: list, after_ids: list, persp: str, match_on: str, premium_mode: str = "auto", progress: Optional[Callable] = None) -> dict:
    def part(lo):
        return (lambda f, t: progress(lo + f * 0.5, t)) if progress else None
    a = account_aal(rd, [{"analysis_id": i, "perspectives": [persp]} for i in before_ids], part(0.0), premium_mode, check_totals=False)
    b = account_aal(rd, [{"analysis_id": i, "perspectives": [persp]} for i in after_ids], part(0.5), premium_mode, check_totals=False)
    res = compare(a["df"], b["df"], match_on)
    bad = [f"{r['Analysis ID']}: {r['Status']}" for lg in (a["log"], b["log"]) for r in lg.to_dict("records") if not str(r["Status"]).startswith("OK")]
    kept = sum(int(x["df"]["Note"].str.contains("kept apart").sum()) for x in (a, b))
    return {**res, "problems": bad, "models": model_differences(rd, before_ids, after_ids), "kept_apart": kept, "log": pd.concat([a["log"].assign(Side="Before"), b["log"].assign(Side="After")])}


# ---------------------------------------------------------------------------------------------- EP by state
def state_code(text) -> str:
    """'FL' / 'Florida' / 'US-FL' / 'United States, Florida' -> 'FL'; anything else is returned as it is."""
    t = re.sub(r"\s+", " ", str(text or "")).strip().upper()
    if t in STATES.values():
        return t
    for part in [t, *re.split(r"\s*[,;:/|_-]\s*", t)[::-1]]:
        if part in STATES:
            return STATES[part]
        if part in STATES.values():
            return part
    return t


def parse_state_ep(items: list) -> tuple:
    """Risk Modeler EP rows -> ({state: {curve: {return period: loss}}}, exposure types RMS labelled them with). Both documented shapes are read: epType + value, and
    metricName + metricValue[].value."""
    out, types = {}, set()
    for it in items:
        if not isinstance(it, dict):
            continue
        t = L._ci(it, "exposureType")
        t = L._text(L._ci(t, "id") or L._ci(t, "code")) if isinstance(t, dict) else L._text(t)
        types |= {t} - {""}
        name = next((x for x in (L._text(L._ci(it, k)) for k in ("exposureResourceNumber", "exposureNumber", "exposureResourceName", "exposureName", "admin1Code", "admin1Name", "state")) if x), "")
        rid = next((x for x in (L._text(L._ci(it, k)) for k in ("exposureResourceId", "exposureId")) if x), "")
        who = state_code(name) if name else (f"State ID {rid}" if rid else "")
        curve = (L._text(L._ci(it, "epType")) or L._text(L._ci(it, "metricName"))).upper().replace("-", "_")
        vals = L._ci(it, "value")
        blocks = [vals] if isinstance(vals, dict) else [L._ci(x, "value") for x in (L._ci(it, "metricValue") or []) if isinstance(x, dict)]
        for v in blocks:
            if isinstance(v, dict) and curve:
                pts = {float(r): L._num(p) for r, p in zip(L._ci(v, "returnPeriods") or [], L._ci(v, "positionValues") or []) if L._num(r) and L._num(p) is not None}
                if pts:
                    out.setdefault(who, {})[curve] = pts
    return out, types


def read_state_ep(rd, meta: dict, analysis_id: str, persp: str) -> tuple:
    """-> ({state: curves}, '' or why there is none)."""
    app = g(meta, "appAnalysisId") or analysis_id
    r = rd.http.get(f"https://{rd.host}/riskmodeler/v2/analyses/{app}/ep?perspective={persp}&exposureType={STATE_TYPE}", rd.key)
    if r.status not in (200, 204, 404):
        return {}, f"RMS refused the request (HTTP {r.status}: {redact(' '.join((r.text or '').split()), rd.key)[:140]}), so it is not known whether state curves were saved"
    curves, types = parse_state_ep(as_list(r.json())) if r.status == 200 else ({}, set())
    curves = {s: c for s, c in curves.items() if any(v for pts in c.values() for v in pts.values())}
    if not curves:
        return {}, "this analysis has no state-level curves"
    if types and str(STATE_TYPE) not in types or set(curves) == {""}:
        return {}, "RMS sent curves that are not by state, so they were not used"
    whole, _err = rd.ep(analysis_id, meta, persp)
    port = next((sorted(v.items()) for k, v in whole.items() if k.upper() == "OEP"), None)
    if port and len(curves) == 1 and not types:
        mine = next(iter(curves.values())).get("OEP", {})
        if all(abs((mine.get(float(k)) or 0) - (L._num(v) or 0)) < 0.01 for k, v in port):
            return {}, "RMS sent the whole portfolio's curve, so it was not used"
    return curves, ""


def ep_by_state(rd, analysis_id, persp: str = "GR", rp: float = 250, progress: Optional[Callable[[float, str], None]] = None) -> dict:
    """-> {'Analysis ID', 'Analysis Name', 'Peril', 'Engine', 'Currency', 'problem', 'no_ep': why there are no curves, 'df': one row per state, 'curves', 'notes'}."""
    meta, why = rd.get_meta_ex(analysis_id)
    out = {"Analysis ID": str(analysis_id), "Analysis Name": g(meta, "analysisName"), "Peril": g(meta, "peril"), "Engine": g(meta, "engineType"), "Currency": g(gobj(meta, "currency"), "currencyCode"),
           "problem": "", "no_ep": "", "df": pd.DataFrame(), "curves": {}, "notes": []}
    if not meta:
        return {**out, "problem": redact(why, rd.key)}
    aid = g(meta, "analysisId") or str(analysis_id)
    out["curves"], out["no_ep"] = read_state_ep(rd, meta, aid, persp)
    loc, log = L.location_aal_by_peril(rd, [{"analysis_id": aid, "perspectives": [persp]}], progress=progress)
    cols = L.aal_columns(loc)
    tab = pd.DataFrame(columns=["State", "Locations", "TIV", f"AAL ({persp})"])
    if len(loc) and cols:
        d = pd.DataFrame({"State": loc["State"].map(state_code).replace("", "(unknown)"), "Locations": 1, "TIV": _num(loc["TIV"]).fillna(0), f"AAL ({persp})": loc[cols].apply(_num).fillna(0).sum(axis=1)})
        tab = d.groupby("State", as_index=False).sum()
    if out["curves"]:
        rps = sorted({*STATE_RPS, rp})
        rows = [{"State": s, **{f"OEP 1-in-{r:g}": rms_curve_value(c, r, "OEP") for r in rps}, f"AEP 1-in-{rp:g}": rms_curve_value(c, rp, "AEP")} for s, c in out["curves"].items()]
        tab = tab.merge(pd.DataFrame(rows), how="outer", on="State")
        whole, _err = rd.ep(aid, meta, persp)
        port = rms_curve_value(whole, rp, "OEP")
        out["portfolio"] = port
        col = _num(tab[f"OEP 1-in-{rp:g}"])
        if port and col.max() > port * 1.02:
            out["notes"].append(f"A state's 1-in-{rp:g} is larger than the whole portfolio's ({port:,.0f}), which cannot be right. Do not use these curves.")
        if any(str(s).startswith("State ID") for s in out["curves"]):
            out["notes"].append("RMS gave state IDs without names, so the curves could not be lined up with the AAL and TIV.")
    elif tab.empty:
        out["problem"] = "no location AAL either: " + (str(log["Status"].iloc[0]) if len(log) else "nothing came back")
        return out
    a = _num(tab[f"AAL ({persp})"])
    tab.insert(4, "% of AAL", a / a.sum() * 100 if a.sum() else float("nan"))
    tab.insert(5, "Loss rate % TIV", a / _num(tab["TIV"]).where(_num(tab["TIV"]) > 0) * 100)
    out["df"] = tab.sort_values(f"AAL ({persp})", ascending=False, na_position="last", kind="mergesort").reset_index(drop=True)
    return out


def curve_frame(curves: dict) -> pd.DataFrame:
    """One state's curves in the form charts.ep_chart draws."""
    return pd.DataFrame([{"Return period": r, "Curve": c, "Loss": v} for c, pts in curves.items() for r, v in sorted(pts.items()) if 2 <= r <= 10_000], columns=["Return period", "Curve", "Loss"])
