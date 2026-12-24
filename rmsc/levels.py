"""Which results does an analysis hold by policy, account and location? A few small reads per analysis; nothing is changed in RMS.

RMS can only return what the analysis's output profile saved. For one sample account - the one holding the location with the largest AAL, so a loss is certain to
exist - this asks for three things at each level:
    Statistics     /stats   AAL and standard deviation
    PML curves     /ep      OEP / AEP (and TCE = TVaR on DLM)
    Event losses   /elt (DLM) or /plt (HD): loss by event, or by simulated year. Needed for a contribution to the portfolio's TVaR.

A 200 ANSWER IS NOT ENOUGH.  RMS documents that /stats on an HD analysis ignores the level and returns the whole analysis. So every answer is compared with the
portfolio's own answer: it is a Yes only when RMS labels it with the level asked for (or leaves it unlabelled) and the figures are not the portfolio's.
The RMS documentation shows the ID for POLICY both as an account ID and as the policy's own, so both are tried, then no ID at all.

    Yes             this level is there
    No              RMS answered, and there is nothing at this level (or it sent the portfolio's figures instead)
    Unclear         the figures equal the portfolio's (normal when the portfolio is one account), or there was no account with a loss to test with
    Not checked     RMS refused or failed the request, so nothing can be said"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from typing import Callable, Optional
from urllib.parse import quote

import pandas as pd

from . import locaal as L
from . import perils as P
from .accaal import parse_policy
from .config import redact
from .riskdata import as_list, g, gobj, parse_location

LEVELS = ["POLICY", "ACCOUNT", "LOCATION"]
METRICS = {"stats": "Statistics", "ep": "PML curves", "events": "Event losses"}
YES, NO, UNCLEAR, UNCHECKED = "Yes", "No", "Unclear", "Not checked"
MAX_ANALYSES, MAX_POLICIES, SAMPLE = 10, 5, 5


# ---------------------------------------------------------------------------------------------- reading one answer
def _rows(resp) -> list:
    j = resp.json()
    return [r for r in (as_list(j) or ([j] if isinstance(j, dict) else [])) if isinstance(r, dict)]


def figures(metric: str, rows: list) -> tuple:
    """The non-zero numbers of an answer, in a form that can be compared with another answer. () = nothing in it."""
    out = []
    for r in rows:
        if metric == "stats":
            v = L._num(L._ci(r, "purePremium"))
            out += [round(v, 4)] if v else []
        elif metric == "ep":
            val = L._ci(r, "value")
            pos = [L._num(x) for x in (L._ci(val, "positionValues") or [])] if isinstance(val, dict) else [L._num(L._ci(r, "positionValue"))]
            pos = [round(x, 4) for x in pos if x]
            out += [(g(r, "epType"), *pos)] if pos else []
        else:
            v = L._num(L._ci(r, "positionValue"))
            out += [(L._text(L._ci(r, "periodId")), L._text(L._ci(r, "eventId")), round(v, 4))] if v else []
    return tuple(sorted(out, key=str))


def judge(metric: str, level: str, resp, portfolio: tuple) -> tuple:
    """One RMS answer -> (verdict, reason). portfolio = figures() of the same request at portfolio level."""
    if resp.status in (204, 404):
        return NO, f"nothing saved (HTTP {resp.status})"
    if resp.status != 200:
        return UNCHECKED, f"HTTP {resp.status}: {' '.join((resp.text or 'no answer').split())[:140]}"
    rows = _rows(resp)
    if not rows:
        return NO, "0 rows"
    fig = figures(metric, rows)
    if not fig:
        return NO, "rows came back without a loss"
    labels = {str(L._ci(r, "exposureResourceType") or "").upper() for r in rows} - {"", "UNRECOGNIZED"}
    if labels and level not in labels:
        return NO, f"RMS sent {'/'.join(sorted(labels)).lower()} results instead"
    if level != "PORTFOLIO" and fig == portfolio:
        return (UNCLEAR, "the figures are the same as the portfolio's") if labels else (NO, "RMS sent the portfolio's figures instead")
    kinds = sorted({g(r, "epType") for r in rows} - {""}) if metric == "ep" else []
    return YES, (", ".join(kinds) if kinds else "found") + ("" if labels or level == "PORTFOLIO" else " (RMS did not label the level; the figures differ from the portfolio's)")


# ---------------------------------------------------------------------------------------------- the sample account
def find_sample(rd, aid: str, meta: dict, perspective: str) -> dict:
    """The account of the location with the largest AAL, and its policies (those for the analysis's peril first)."""
    out = {"location": "", "account": "", "number": "", "policies": [], "note": ""}
    items, err = rd.location_aal(aid, perspective, max_rows=1)
    lid = L._text(L._ci(items[0], "locationId")) if items and (L._num(L._ci(items[0], "aal")) or 0) > 0 else ""
    edm_id, how = rd.resolve_edm(meta)
    if not lid or not edm_id:
        out["note"] = f"no location AAL to pick a sample from ({redact(err, rd.key)[:100] or 'no loss for ' + perspective})" if not lid else how
        return out
    out["location"] = lid
    base = f"{rd.base}/exposures/{edm_id}"
    r = rd.http.get(f"{base}/locations/{lid}", rd.key)
    one = parse_location(r.json()) if r.status == 200 else None
    det = one[1] if one and one[0] == lid else rd.location_details(edm_id)[0].get(lid)      # the full list only when the single read is refused
    out["account"] = dict(zip(L.DETAIL_FIELDS, det)).get("Account ID", "") if det else ""
    if not out["account"]:
        out["note"] = f"location {lid} could not be matched to an account"
        return out
    r = rd.http.get(f"{base}/accounts/{out['account']}", rd.key)
    out["number"] = L._text(L._ci(r.json(), "accountNumber")) if r.status == 200 else ""
    items, err = rd.paged(f"{base}/policies?filter={quote('accountId=' + out['account'], safe='=')}", 100, 100)
    main = L.main_peril_code(meta)
    pols = [p for p in map(parse_policy, items or []) if p and p["Policy ID"] and p["Account ID"] in ("", out["account"])]
    pols.sort(key=lambda p: P.code_from_text(p["_peril"]) not in (main, "ALL"))
    out["policies"] = [p["Policy ID"] for p in pols[:MAX_POLICIES]]
    if err:
        out["note"] = f"the account's policies could not be read ({redact(err, rd.key)[:100]})"
    return out


# ---------------------------------------------------------------------------------------------- one analysis
def _best(answers: list) -> tuple:
    """Several tries at one level -> the most informative. A plain bad request (HTTP 400: an ID form RMS does not
    accept) beside a proper 'nothing there' does not hide it; a permission or server error does, because the answer might have been behind it."""
    failed = next((a for a in answers if a[0] == UNCHECKED and not a[1].startswith("HTTP 400")), None)
    if failed and not any(a[0] == YES for a in answers):
        return failed
    for want in (YES, UNCLEAR, NO, UNCHECKED):
        hit = next((a for a in answers if a[0] == want), None)
        if hit:
            return hit
    return UNCHECKED, "nothing to ask with"


def check_analysis(rd, analysis_id, perspective: str = "GR") -> dict:
    """-> {'Analysis ID', 'Analysis Name', 'Peril', 'Engine', 'Output profile', 'Sample', 'problem', 'levels': {level: {metric: (verdict, reason)}}, 'says'}"""
    meta, why = rd.get_meta_ex(analysis_id)
    out = {"Analysis ID": str(analysis_id), "Analysis Name": g(meta, "analysisName"), "Peril": g(meta, "peril"), "Engine": g(meta, "engineType"),
           "Output profile": g(gobj(meta, "outputProfile"), "name"), "Sample": "", "problem": "", "levels": {}, "says": ""}
    if not meta:
        out["problem"] = redact(why, rd.key)
    elif g(meta, "isGroup").lower() == "true" or "group" in out["Engine"].lower():
        out["problem"] = "a grouped analysis: check the analyses inside it"
    if out["problem"]:
        out["says"] = "Not checked - " + out["problem"]
        return out
    aid = g(meta, "analysisId") or str(analysis_id)
    s = find_sample(rd, aid, meta, perspective)
    out["Sample"] = (f"account {s['number'] or s['account']}" if s["account"] else "none") + (f" - {s['note']}" if s["note"] else "")
    hd = "HD" in out["Engine"].upper()
    paths = {"stats": "stats", "ep": "ep", "events": "plt" if hd else "elt"}

    def ask(metric, level, rid):
        url = f"{rd.base}/analyses/{aid}/{paths[metric]}?perspectiveCode={perspective}&exposureResourceType={level}"
        url += (f"&exposureResourceId={rid}" if rid else "") + (f"&limit={SAMPLE}&offset=0" if metric == "events" or level != "PORTFOLIO" else "")
        return rd.http.get(url, rd.key)

    rtype, rid = rd.exposure_resource(meta)
    ids = {"POLICY": [s["account"], *s["policies"], ""], "ACCOUNT": [s["account"], ""], "LOCATION": [s["location"]]}
    with ThreadPoolExecutor(max_workers=6) as pool:
        pf = dict(zip(METRICS, pool.map(lambda m: ask(m, rtype, rid), METRICS)))
        jobs = [(lv, m, i) for lv in LEVELS for m in METRICS for i in dict.fromkeys(ids[lv]) if i or lv != "LOCATION"]
        got = list(pool.map(lambda j: ask(j[1], j[0], j[2]), jobs))
    ref = {m: figures(m, _rows(r)) if r.status == 200 else () for m, r in pf.items()}
    out["levels"]["PORTFOLIO"] = {m: judge(m, "PORTFOLIO", pf[m], ()) if rtype == "PORTFOLIO" else judge(m, rtype, pf[m], ()) for m in METRICS}
    for lv in LEVELS:
        out["levels"][lv] = {}
        for m in METRICS:
            v = _best([judge(m, lv, r, ref[m]) for (jl, jm, _i), r in zip(jobs, got) if (jl, jm) == (lv, m)])
            if v[0] == NO and not (s["location"] if lv == "LOCATION" else s["account"]):       # no account known to have a loss: an empty answer proves nothing
                v = (UNCLEAR, "no account with a loss to test with")
            out["levels"][lv][m] = (v[0], redact(v[1], rd.key))
    out["says"] = conclusion(out)
    return out


def conclusion(res: dict) -> str:
    """One sentence: what could be built from this analysis as it stands."""
    lv = res["levels"]

    def where(metric):
        return [x.lower() for x in LEVELS if lv[x][metric][0] == YES]
    ev, ep, stt = where("events"), where("ep"), where("stats")
    if ev and lv["PORTFOLIO"]["events"][0] == YES:
        return f"Contribution to TVaR 250, standalone PML and standalone TVaR can be built (event losses by {ev[0]})."
    if ev:
        return f"Event losses are there by {ev[0]}, but the portfolio's own were not found, so a contribution to its 250 cannot be measured yet."
    if ep:
        return f"Standalone PML can be read ({ep[0]} curves). Contribution to 250 cannot: no event losses below portfolio level were found."
    if any(lv[x][m][0] in (UNCLEAR, UNCHECKED) for x in LEVELS for m in ("events", "ep")):
        return "No PML or event losses were confirmed below portfolio level, but some answers were unclear or refused - see the details."
    return ("Only " + ("AAL and standard deviation" if stt else "location AAL") + " below portfolio level. PML and contribution to 250 need a rerun with an output profile "
            "that saves policy-level EP and loss tables.")


def check_levels(rd, analysis_ids: list, perspective: str = "GR", progress: Optional[Callable[[float, str], None]] = None) -> list:
    out, ids = [], list(analysis_ids)[:MAX_ANALYSES]
    for k, i in enumerate(ids):
        if progress:
            progress(k / len(ids), f"Analysis {i}: asking RMS what it holds")
        out.append(check_analysis(rd, i, perspective))
    return out


def summary_frame(results: list) -> pd.DataFrame:
    """One row per analysis and level, one column per kind of result."""
    return pd.DataFrame([{"Analysis ID": r["Analysis ID"], "Peril": r["Peril"], "Engine": r["Engine"], "Level": lv.capitalize(), **{METRICS[m]: v[0] for m, v in d.items()}}
                         for r in results for lv, d in r["levels"].items()], columns=["Analysis ID", "Peril", "Engine", "Level", *METRICS.values()])


def detail_frame(results: list) -> pd.DataFrame:
    return pd.DataFrame([{"Analysis ID": r["Analysis ID"], "Output profile": r["Output profile"], "Sample": r["Sample"], "Level": lv.capitalize(), "Result": METRICS[m],
                          "Answer": v[0], "What RMS said": v[1]} for r in results for lv, d in r["levels"].items() for m, v in d.items()],
                        columns=["Analysis ID", "Output profile", "Sample", "Level", "Result", "Answer", "What RMS said"])
