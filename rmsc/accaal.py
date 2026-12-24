"""AAL by account number, with the policy number(s) and the blanket premium: one row per account instead of one row per location.

HOW THE AAL IS BUILT.  The location AAL is read exactly as on the Location AAL screen (locaal.py: the FF / SS columns, the log, the tie-out to RMS) and each
account's locations are added up. AAL is an average, so adding it over locations and over perils is exact - unlike a return-period loss.

WHAT COMES FROM WHERE
    AAL                                            /analyses/{id}/location-aal, summed by the location's Account ID
    Account number, name, TIV, location count      /exposures/{edm}/accounts   (TIV is the whole account's; if RMS gives none, the TIV of the locations in the results)
    Policy number(s), blanket premium              /exposures/{edm}/policies   (blanketPremium = BLANPREAMT in your ACC file)

THE BLANKET PREMIUM.  RMS holds one policy record PER PERIL, so an account written for EQ, WS and FL has three records. Two ways of filling them in are common:
    split      each record holds that peril's share              -> the account's premium is the SUM over the perils
    repeated   each record holds the full premium again           -> the account's premium must be counted ONCE
Layers (several records for one peril) are always added. mode='add' / 'once' says which; 'auto' looks at the accounts with a premium on two or more perils:
90 % or more with identical amounts = repeated; 10 % or fewer = split; anything between is reported as mixed and added. The screen always says what was used.

A premium is left BLANK, never guessed, when: the policy list could not be read in full, no record holds a premium, or an account's records are in several currencies.

ONE ACCOUNT NUMBER, SEVERAL RMS ACCOUNTS.  The FF / SS portfolios, or a copy of the EDM, can hold the same account number under another Account ID. Those are put on
one row when their AALs fall in DIFFERENT columns. TIV, premium and policies then come from one of them (the one with the main perils, then the largest TIV), so
nothing is counted twice. If two of them have a loss in the SAME column they are kept as separate rows and the Note says so.

NOT SPLIT BY POLICY.  Location AAL is a figure for the account's location across all its policies; RMS does not say which policy it belongs to. An account with
several policy numbers therefore has one row that lists them all; the Policies table has each record with its own premium."""
from __future__ import annotations

from typing import Callable, Optional

import pandas as pd

from . import locaal as L
from . import perils as P
from .config import redact
from .riskdata import g

PREMIUM_MODES = {"auto": "Automatic (look at the policies)", "add": "Add the perils up (premium is split by peril)",
                 "once": "Count once (the same premium is repeated on each peril)"}
ACCOUNT_COLUMNS = ["Account Number", "Account Name", "Policy Number(s)", "Policy records", "Blanket Premium", "Premium Currency", "TIV", "Locations in RMS",
                   "Locations with AAL", "EDM Name", "Portfolio ID", "Portfolio Name", "Account ID", "Currency"]
PORTFOLIO_COLUMNS = ["Portfolio ID", "Portfolio Name"]                     # left out unless asked for
POLICY_COLUMNS = ["EDM Name", "Account ID", "Account Number", "Policy ID", "Policy Number", "Peril", "Blanket Premium", "Premium Currency", "Blanket Limit",
                  "Inception", "Expiry", "Status"]
UNMATCHED = "(location not matched to an account)"
REPEATED_SHARE, SPLIT_SHARE = 0.90, 0.10


# ---------------------------------------------------------------------------------------------- reading RMS rows
def _money(v) -> Optional[float]:
    """A number, or an object holding one ({'amount': 5}). None when there is none."""
    if isinstance(v, dict):
        v = next((x for x in (L._ci(v, k) for k in ("amount", "value")) if x is not None), None)
    return L._num(v)


def _currency(raw: dict) -> str:
    for k in ("blanketPremiumCurrency", "premiumCurrency", "currency", "currencyCode"):
        v = L._ci(raw, k)
        if isinstance(v, dict):
            v = L._ci(v, "code") or L._ci(v, "currencyCode") or L._ci(v, "name")
        if isinstance(v, str) and v.strip():
            return v.strip().upper()
    return ""


def _state(v) -> str:
    return L._text(L._ci(v, "name") if isinstance(v, dict) else v)


def parse_policy(item) -> Optional[dict]:
    """One /policies item -> a flat record, tolerant of upper / lower case and of a {'policy': {...}} wrapper. None when it is not a policy."""
    if not isinstance(item, dict):
        return None
    inner = L._ci(item, "policy")
    raw = inner if isinstance(inner, dict) else item
    acc = L._ci(raw, "account") if isinstance(L._ci(raw, "account"), dict) else {}
    aid = L._ci(raw, "accountId") or L._ci(item, "accountId") or L._ci(acc, "accountId") or L._ci(acc, "id")
    texts = P.policy_peril_texts(raw)
    label = next((P.PERIL_LABEL[c] for c in map(P.code_from_text, texts) if c in P.PERIL_LABEL), " / ".join(texts))
    return {"Account ID": L._text(aid), "Policy ID": L._text(L._ci(raw, "policyId") or L._ci(raw, "id")), "Policy Number": L._text(L._ci(raw, "policyNumber")).strip(),
            "Peril": label, "_peril": " / ".join(texts).upper(), "Blanket Premium": _money(L._ci(raw, "blanketPremium")), "Premium Currency": _currency(raw),
            "Blanket Limit": _money(L._ci(raw, "blanketLimit")), "Inception": L._text(L._ci(raw, "inceptionDate"))[:10],
            "Expiry": L._text(L._ci(raw, "expirationDate"))[:10], "Status": _state(L._ci(raw, "status"))}


def read_policies(rd, edm_id, progress=None) -> tuple:
    """-> (DataFrame of policy records, problem text). A problem means the premiums must not be used."""
    items, err = rd.paged(f"{rd.base}/exposures/{edm_id}/policies", 1000, None, progress)
    recs = [r for r in map(parse_policy, items or []) if r]
    df = pd.DataFrame(recs, columns=["Account ID", "Policy ID", "Policy Number", "Peril", "_peril", "Blanket Premium", "Premium Currency", "Blanket Limit",
                                     "Inception", "Expiry", "Status"])
    df["Blanket Premium"] = pd.to_numeric(df["Blanket Premium"], errors="coerce")
    if err:
        return df, f"the policy list could not be read in full ({redact(err, getattr(rd, 'key', ''))[:160]})"
    if df.empty:
        return df, "RMS returned no policies for this EDM"
    fields = ", ".join(sorted(map(str, items[0])))[:300]
    if df["Account ID"].eq("").any():
        return df, f"{int(df['Account ID'].eq('').sum()):,} policies came back without an account ID (fields returned: {fields})"
    if df["Blanket Premium"].isna().all():
        return df, f"no policy came back with a blanket premium (fields returned: {fields})"
    return df, ""


def read_accounts(rd, edm_id, progress=None) -> tuple:
    """-> ({account id: {number, name, tiv, locations}}, error text)."""
    items, err = rd.paged(f"{rd.base}/exposures/{edm_id}/accounts", 1000, None, progress)
    out = {}
    for it in items or []:
        aid = L._text(L._ci(it, "accountId"))
        if aid:
            out[aid] = {"number": L._text(L._ci(it, "accountNumber")).strip(), "name": L._text(L._ci(it, "accountName")).strip(),
                        "tiv": L._num(L._ci(it, "totalTIV")), "locations": L._num(L._ci(it, "locationsCount"))}
    return out, redact(err, getattr(rd, "key", ""))[:200]


# ---------------------------------------------------------------------------------------------- the premium
def premium_evidence(pol: pd.DataFrame) -> dict:
    """Accounts with a premium on two or more perils, and how many of them hold the SAME amount on every peril."""
    d = pol[pol["Blanket Premium"] > 0]
    by = d.groupby(["Account ID", "_peril"])["Blanket Premium"].sum().groupby(level=0).agg(["size", "min", "max"]) if len(d) else pd.DataFrame(columns=["size", "min", "max"])
    by = by[by["size"] > 1]
    same = int(((by["max"] - by["min"]).abs() <= 0.005).sum()) if len(by) else 0
    return {"multi": int(len(by)), "same": same}


def choose_mode(mode: str, ev: dict) -> tuple:
    """-> ('add' / 'once', sentence for the screen, True when it needs a look)."""
    n, same = ev["multi"], ev["same"]
    seen = f"{same:,} of {n:,} account(s) with a premium on several perils hold the same amount on every one"
    if mode != "auto":
        odd = n > 0 and ((mode == "add" and same / n >= REPEATED_SHARE) or (mode == "once" and same / n <= SPLIT_SHARE))
        return mode, ("added over the perils" if mode == "add" else "counted once per account") + (f", as you chose - but {seen}" if odd else ", as you chose"), odd
    if n == 0:
        return "add", "no account has a premium on more than one peril, so nothing can be counted twice", False
    if same / n >= REPEATED_SHARE:
        return "once", f"counted once per account, because {seen} (it looks repeated, not split)", False
    if same / n <= SPLIT_SHARE:
        return "add", f"added over the perils, because only {seen} (it looks split by peril)", False
    return "add", f"added over the perils, but the policies are mixed: {seen}. Check the Policies table", True


def account_premiums(pol: pd.DataFrame, mode: str) -> pd.DataFrame:
    """One row per Account ID: policy numbers, number of records, premium, its currency. Layers of one peril are added; perils are added ('add') or the largest is
    taken ('once')."""
    if pol.empty:
        return pd.DataFrame(columns=["Policy Number(s)", "Policy records", "Blanket Premium", "Premium Currency"])
    by = pol.groupby(["Account ID", "_peril"])["Blanket Premium"].sum(min_count=1).groupby(level=0)
    prem = by.max() if mode == "once" else by.sum(min_count=1)

    def join(s):
        return "; ".join(dict.fromkeys(x for x in s if x))
    grp = pol.groupby("Account ID")
    paid = pol[pol["Blanket Premium"].fillna(0) != 0].groupby("Account ID")["Premium Currency"].agg(join)
    out = pd.DataFrame({"Policy Number(s)": grp["Policy Number"].agg(join), "Policy records": grp.size(), "Blanket Premium": prem})
    out["Premium Currency"] = paid.reindex(out.index).fillna(grp["Premium Currency"].agg(join))
    out.loc[out["Premium Currency"].str.contains(";", regex=False), "Blanket Premium"] = float("nan")      # different currencies are never added together
    return out


# ---------------------------------------------------------------------------------------------- one row per account number
def _main_cols(cols: list) -> list:
    return [c for c in cols if not L._AAL_COL.match(c).group("tag")]


def combine_numbers(df: pd.DataFrame, cols: list) -> pd.DataFrame:
    """RMS accounts with the same account number -> one row, when no AAL column has a loss in more than one of them (see the top of the file)."""
    df = df.assign(Note="").reset_index(drop=True)
    key = df["Account Number"].map(L.norm_number)
    dup = key.ne("") & df["Account ID"].ne("") & key.duplicated(keep=False)
    if not dup.any():
        return df
    recs, mains, groups, drop = df.to_dict("records"), _main_cols(cols), {}, set()       # plain records: thousands of small pandas slices are slow
    for i in df.index[dup]:
        groups.setdefault(key[i], []).append(i)

    def val(i, c):
        v = recs[i][c]
        return None if pd.isna(v) else float(v)
    for idx in groups.values():
        clash = [c for c in cols if sum(1 for i in idx if val(i, c)) > 1]
        ccy = len({recs[i]["Currency"] for i in idx} - {""}) > 1
        if clash or ccy:
            why = "analysed in different currencies" if ccy else f"more than one has a loss in {clash[0]}"
            for i in idx:
                recs[i]["Note"] = f"Same account number on {len(idx)} RMS accounts, kept apart: {why}"
            continue
        order = sorted(idx, key=lambda i: (any(val(i, c) for c in mains), val(i, "TIV") or 0.0), reverse=True)
        keep, notes = recs[order[0]], [f"{len(idx)} RMS accounts with this number put on one row"]
        for c, name in (("TIV", "TIV"), ("Blanket Premium", "premium")):
            v = [x for x in (val(i, c) for i in idx) if x is not None]
            if len(v) > 1 and max(v) - min(v) > max(1.0, 0.001 * abs(max(v))):
                notes.append(f"their {name} differs ({min(v):,.0f} to {max(v):,.0f})")
        for c in cols:
            v = [x for x in (val(i, c) for i in idx) if x is not None]
            keep[c] = sum(v) if v else float("nan")
        if not keep["Policy records"]:                                          # the chosen account has no policies: take them from the next one that has
            src = next((recs[i] for i in order if recs[i]["Policy records"]), keep)
            keep.update({c: src[c] for c in ("Policy Number(s)", "Policy records", "Blanket Premium", "Premium Currency")})
        for c in ("Account ID", "EDM Name"):
            keep[c] = "; ".join(dict.fromkeys(recs[i][c] for i in order))
        keep["Note"] = "; ".join(notes)
        drop.update(order[1:])
    return pd.DataFrame([r for i, r in enumerate(recs) if i not in drop], columns=df.columns)


def ratio_label(persp: str) -> str:
    return f"Total AAL % of premium ({persp})"


def add_premium_ratio(df: pd.DataFrame) -> tuple:
    """Total AAL / blanket premium, in %, per perspective. Blank where there is no premium or RMS says the premium is in another currency than the AAL."""
    prem = pd.to_numeric(df["Blanket Premium"], errors="coerce")
    other = df["Premium Currency"].ne("") & df["Currency"].ne("") & df["Premium Currency"].ne(df["Currency"].astype(str).str.upper())
    prem = prem.where((prem > 0) & ~other)
    new = {}
    for c in [c for c in df.columns if L.is_total(c)]:
        new[ratio_label(L._AAL_COL.match(c).group("persp"))] = pd.to_numeric(df[c], errors="coerce") / prem * 100.0
    return (pd.concat([df, pd.DataFrame(new, index=df.index)], axis=1) if new else df), int((other & df["Blanket Premium"].notna()).sum())


def account_aal(rd, requests_: list, progress: Optional[Callable[[float, str], None]] = None, premium_mode: str = "auto", include_sub: bool = True,
                combine: bool = True, with_portfolio: bool = False, refresh_locations: bool = False, check_totals: bool = True, tolerance_pct: float = L.DEFAULT_TOLERANCE_PCT) -> dict:
    """with_portfolio adds the Portfolio ID and Portfolio Name columns; it never changes the rows (an account in two portfolios lists both).
    -> {'df': one row per account, 'log', 'policies': the policy records of those accounts, 'made': what each Total AAL adds up, 'edms': one dict per EDM
    (premium rule, problems), 'locations': one row per location, 'unmatched': AAL rows with no account, 'other_currency': rows whose ratio was left blank}."""
    def say(f, t):
        if progress:
            progress(min(max(f, 0.0), 1.0), t)

    loc, log = L.location_aal_by_peril(rd, requests_, progress=lambda f, t: say(f * 0.8, t), with_details=True, refresh_locations=refresh_locations,
                                       join_on="id", check_totals=check_totals, tolerance_pct=tolerance_pct)
    cols = L.aal_columns(loc)
    shown = [c for c in ACCOUNT_COLUMNS if with_portfolio or c not in PORTFOLIO_COLUMNS]
    empty = {"df": pd.DataFrame(columns=shown + ["Note"]), "log": log, "policies": pd.DataFrame(columns=POLICY_COLUMNS), "made": {}, "edms": [], "locations": loc,
             "unmatched": 0, "other_currency": 0}
    if loc.empty:
        return empty
    for c in cols + ["TIV"]:
        loc[c] = pd.to_numeric(loc[c], errors="coerce")
    by = loc.groupby(["EDM Name", "Account ID"], sort=False, dropna=False)
    acc = pd.concat([by[cols].sum(min_count=1), by["TIV"].sum(min_count=1).rename("_loc_tiv"), by.size().rename("Locations with AAL"),
                     by[PORTFOLIO_COLUMNS].agg(lambda s: "; ".join(dict.fromkeys(x for x in s if x))), by["Currency"].first()], axis=1).reset_index()

    ids = {}
    if "EDM_ID" in log.columns:
        for name, e in zip(log["EDM Name"], log["EDM_ID"]):
            if isinstance(e, str) and e:
                ids.setdefault(name, set()).add(e)
    parts, pols, edms = [], [], []
    for k, (name, part) in enumerate(acc.groupby("EDM Name", sort=False)):
        part, found = part.copy(), ids.get(name, set())
        info = {"EDM Name": name, "Accounts": int(part["Account ID"].ne("").sum()), "Premium": "", "Look": False, "Premium problem": "", "Account problem": "", "Mode": ""}
        accounts, pol = {}, pd.DataFrame()
        if len(found) != 1:
            info["Premium problem"] = info["Account problem"] = "the EDM was not found" if not found else "two EDMs have this name, so they cannot be told apart"
        else:
            e = next(iter(found))
            say(0.80 + 0.18 * k / max(1, acc["EDM Name"].nunique()), f"{name}: reading the accounts")
            accounts, info["Account problem"] = rd.once(("accounts", e), lambda e=e: read_accounts(rd, e))
            say(0.85 + 0.13 * k / max(1, acc["EDM Name"].nunique()), f"{name}: reading the policies and premiums")
            pol, info["Premium problem"] = rd.once(("policies", e), lambda e=e: read_policies(rd, e))
            pol = pol.copy()
        a = part["Account ID"].map(lambda i: accounts.get(i, {}))
        part["Account Number"] = [d.get("number", "") if i else UNMATCHED for d, i in zip(a, part["Account ID"])]
        part["Account Name"] = [d.get("name", "") for d in a]
        part["Locations in RMS"] = pd.to_numeric(pd.Series([d.get("locations") for d in a], index=part.index, dtype="object"), errors="coerce")
        tiv = pd.to_numeric(pd.Series([d.get("tiv") for d in a], index=part.index, dtype="object"), errors="coerce")
        part["TIV"] = tiv.where(tiv > 0, part["_loc_tiv"])
        if len(pol):
            pol = pol[pol["Account ID"].isin(set(part["Account ID"]) - {""})]
        if len(pol):
            mode, info["Premium"], info["Look"] = choose_mode(premium_mode, premium_evidence(pol))
            info["Mode"] = mode
            part = part.merge(account_premiums(pol, mode), how="left", left_on="Account ID", right_index=True)
            pols.append(pol.assign(**{"EDM Name": name, "Account Number": pol["Account ID"].map(lambda i: accounts.get(i, {}).get("number", ""))}))
            if info["Premium problem"]:                                       # an incomplete list gives a premium that looks right and is not
                part["Blanket Premium"] = float("nan")
        else:
            part = part.assign(**{"Policy Number(s)": "", "Policy records": 0, "Blanket Premium": float("nan"), "Premium Currency": ""})
        part[["Policy Number(s)", "Premium Currency"]] = part[["Policy Number(s)", "Premium Currency"]].fillna("")
        part["Policy records"] = part["Policy records"].fillna(0).astype(int)
        parts.append(part)
        edms.append(info)
    df = pd.concat(parts, ignore_index=True)
    unmatched = int(df.loc[df["Account ID"].eq(""), "Locations with AAL"].sum())
    df = combine_numbers(df, cols) if combine else df.assign(Note="")
    df = df[shown + ["Note"] + cols]
    df, _filled = L.zero_fill_aal(df)
    df, made = L.add_total_aal(df, include_sub=include_sub)
    df, other = add_premium_ratio(df)
    first_total = next(iter(made), None)
    if first_total:
        df = df.sort_values(first_total, ascending=False, kind="mergesort").reset_index(drop=True)
    policies = pd.concat(pols, ignore_index=True)[POLICY_COLUMNS] if pols else empty["policies"]
    say(1.0, "Done")
    return {"df": df, "log": log, "policies": policies, "made": made, "edms": edms, "locations": loc, "unmatched": unmatched, "other_currency": other}


def account_totals(df: pd.DataFrame, made: dict) -> pd.DataFrame:
    return L.column_totals(df, made).rename(columns={"Locations": "Accounts", "Largest location AAL": "Largest account AAL"})


# ---------------------------------------------------------------------------------------------- the quick test
def diagnose_policies(rd, analysis_id) -> list:
    """Looks at a few accounts and policies of the first analysis's EDM and shows what RMS sends. -> [{'Step', 'OK', 'Detail'}]."""
    meta, why = rd.get_meta_ex(analysis_id)
    if not meta:
        return [{"Step": "1. Analysis", "OK": False, "Detail": why}]
    edm_id, how = rd.resolve_edm(meta)
    steps = [{"Step": "1. EDM", "OK": bool(edm_id), "Detail": f"{g(meta, 'exposureName')} (ID {edm_id}), {how}" if edm_id else how}]
    if not edm_id:
        return steps
    key = getattr(rd, "key", "")
    items, err = rd.paged(f"{rd.base}/exposures/{edm_id}/accounts", 5, 5)
    ok = any(L._text(L._ci(i, "accountNumber")) for i in items or [])
    steps.append({"Step": "2. Account numbers", "OK": ok, "Detail": "for example " + ", ".join(L._text(L._ci(i, "accountNumber")) or "(blank)" for i in items[:3])
                  if items else redact(err, key) or "no accounts returned"})
    items, err = rd.paged(f"{rd.base}/exposures/{edm_id}/policies", 100, 100)
    recs = [r for r in map(parse_policy, items or []) if r]
    linked, paid = sum(1 for r in recs if r["Account ID"]), sum(1 for r in recs if r["Blanket Premium"])
    fields = (" Fields returned: " + ", ".join(sorted(map(str, items[0]))) + ".")[:600] if items else ""
    steps.append({"Step": "3. Policies", "OK": bool(recs) and linked == len(recs),
                  "Detail": (f"{linked} of {len(recs)} sample policies carry an account ID." + ("" if linked == len(recs) else fields)) if recs else redact(err, key) or "no policies returned"})
    ex = next((r for r in recs if r["Blanket Premium"]), None)
    steps.append({"Step": "4. Blanket premium", "OK": bool(paid), "Detail": (f"{paid} of {len(recs)} sample policies have one, for example policy {ex['Policy Number'] or '(no number)'}, "
                  f"{ex['Peril'] or 'no peril'}: {ex['Blanket Premium']:,.0f} {ex['Premium Currency']}".rstrip() + ".") if ex else "no sample policy has a premium." + fields})
    return steps
