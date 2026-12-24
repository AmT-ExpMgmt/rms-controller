"""Which accounts drive the 1-in-250?  The portfolio's 250-year loss, and the average loss beyond it (TVaR), shared out over the accounts.

THE IDEA.  An account's own 250-year loss says nothing about the portfolio's: they come from different events. Here the events (or simulated years) that make up the
PORTFOLIO's 1-in-250 are found first, and then each account's loss in exactly those is measured. The shares add up to the portfolio figure.

    Contribution to PML     each account's share of the loss in the events AROUND the 250, scaled to the PML. A single event or year would be a lottery, so the
                            band from 0.75 to 1.25 times the exceedance probability is used (for 250: the 200 to 333 year losses).
    Contribution to TVaR    each account's average loss in everything BEYOND the 250. Steadier, and the usual basis for allocating capital.

HD (PLT).   Years are ranked by the portfolio's loss: the largest event of the year (OEP) or the whole year (AEP). The tail is the worst 1/250 of all simulated years.
DLM (ELT).  RMS's own form: each event's loss is a beta distribution (mean, sdI + sdC, exposed value) and events are Poisson with their rates, so an event below the
            250 on average can still exceed it. The part of each event that lies in the tail is shared over the accounts in proportion to their mean loss in that event.
            Occurrence (OEP) only: the aggregate curve needs a simulation.

BY POLICY.  The same sums on each policy's own event losses, when RMS holds them by policy: an account's policies add up to the account. If RMS only holds them by
account, the account's row is shown with its policy numbers - the loss is never split by premium or limit. A policy's own TVaR (standalone) comes from its own worst
events, so own TVaRs add up to more than the portfolio's; the difference is the diversification.

CHECKS, because a wrong answer here looks just like a right one:
    * the 250 worked out here is compared with RMS's own EP curve;
    * the account reads must differ between accounts and must not be the portfolio's (see levels.py), or the route is not used;
    * the accounts read must not add up to more than the portfolio; what they leave uncovered is shown;
    * an account that could not be read is blank, never zero.
Ground up (GU) and gross (GR) only: after treaties an account's share is not a sum over accounts."""
from __future__ import annotations

import math
import threading
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Callable, Optional

import numpy as np
import pandas as pd

from . import locaal as L
from .accaal import account_aal
from .config import redact
from .levels import YES, figures, judge
from .riskdata import as_list, fetch_pages, g, gobj

BAND = (0.75, 1.25)
TIE_PCT, TIE_BETWEEN_PCT, OVER_PCT = 2.0, 5.0, 2.0                # between two points of RMS's curve its own figure is a reading, so more slack
MIN_RP, MAX_RP, FEW_YEARS = 2, 10_000, 20
PAGE, MAX_ACCOUNT_ROWS, MAX_PORTFOLIO_ROWS = 1000, 1_000_000, 5_000_000
RESULT_COLUMNS = ["Rank", "Account Number", "Account Name"]
POLICY_TAG = "_policy"


# ---------------------------------------------------------------------------------------------- the beta distribution (numpy only)
_lgamma = np.vectorize(math.lgamma, otypes=[float])


def betainc(a, b, x, ln_beta=None):
    """The regularised incomplete beta function I_x(a, b) for arrays (continued fraction, Lentz)."""
    a, b, x = np.broadcast_arrays(np.asarray(a, float), np.asarray(b, float), np.clip(np.asarray(x, float), 0.0, 1.0))
    lb = _lgamma(a) + _lgamma(b) - _lgamma(a + b) if ln_beta is None else ln_beta
    out = np.where(x >= 1.0, 1.0, 0.0)
    m = (x > 0) & (x < 1)
    if not m.any():
        return out
    swap = x[m] > (a[m] + 1) / (a[m] + b[m] + 2)
    aa, bb, xx = np.where(swap, b[m], a[m]), np.where(swap, a[m], b[m]), np.where(swap, 1 - x[m], x[m])
    front = np.exp(aa * np.log(xx) + bb * np.log1p(-xx) - lb[m]) / aa
    tiny = 1e-300

    def safe(v):
        return np.where(np.abs(v) < tiny, tiny, v)
    c, d = np.ones_like(xx), 1 / safe(1 - (aa + bb) * xx / (aa + 1))
    h = d.copy()
    for k in range(1, 2000):
        n = k * (bb - k) * xx / ((aa + 2 * k - 1) * (aa + 2 * k))
        d, c = 1 / safe(1 + n * d), safe(1 + n / c)
        h *= d * c
        n = -(aa + k) * (aa + bb + k) * xx / ((aa + 2 * k) * (aa + 2 * k + 1))
        d, c = 1 / safe(1 + n * d), safe(1 + n / c)
        step = d * c
        h *= step
        if np.max(np.abs(step - 1)) < 1e-10:
            break
    out[m] = np.where(swap, 1 - front * h, front * h)
    return out


class EventCurve:
    """The occurrence curve of an ELT with secondary uncertainty. elt columns: eventId, rate, mean, sd, exposed."""

    def __init__(self, elt: pd.DataFrame):
        self.rate, self.mean = elt["rate"].to_numpy(float), elt["mean"].to_numpy(float)
        self.top = np.maximum(elt["exposed"].to_numpy(float), self.mean)
        r = np.clip(self.mean / self.top, 1e-12, 1.0)
        cv = np.minimum(elt["sd"].to_numpy(float) / self.mean, np.sqrt((1 - r) / r) * 0.999)
        self.fixed = (cv < 1e-3) | (r > 1 - 1e-9)                                          # no uncertainty: the event's loss is its mean
        cv = np.where(self.fixed, 1.0, cv)
        r = np.where(self.fixed, 0.25, r)
        self.a = (1 - r) / cv ** 2 - r
        self.b = self.a * (1 - r) / r
        self.lb = _lgamma(self.a) + _lgamma(self.b) - _lgamma(self.a + self.b)
        self.lb1 = self.lb + np.log(self.a / (self.a + self.b))

    def above(self, x: float) -> np.ndarray:
        """P(loss > x) for each event."""
        return np.where(self.fixed, self.mean > x, 1 - betainc(self.a, self.b, x / self.top, self.lb))

    def loss_above(self, x: float) -> np.ndarray:
        """E[loss, where loss > x] for each event."""
        return np.where(self.fixed, self.mean * (self.mean > x), self.mean * (1 - betainc(self.a + 1, self.b, x / self.top, self.lb1)))

    def loss_at(self, prob: float) -> float:
        """The loss whose annual occurrence exceedance probability is prob (0 when even the smallest loss is rarer)."""
        want = -math.log1p(-prob)
        lo, hi = 0.0, float(self.top.max())
        if float((self.rate * self.above(0.0)).sum()) < want:
            return 0.0
        for _ in range(60):
            mid = (lo + hi) / 2
            if float((self.rate * self.above(mid)).sum()) > want:
                lo = mid
            else:
                hi = mid
            if hi - lo <= 1e-7 * hi:
                break
        return (lo + hi) / 2


# ---------------------------------------------------------------------------------------------- loss tables in one form
def _col(df: pd.DataFrame, *names):
    low = {str(c).lower(): c for c in df.columns}
    return next((df[low[n.lower()]] for n in names if n.lower() in low), None)


def _nums(s, index=None):
    return pd.to_numeric(s, errors="coerce") if s is not None else pd.Series(np.nan, index=index)


def tidy_elt(df: pd.DataFrame) -> pd.DataFrame:
    """Any RMS ELT -> eventId, rate, mean, sd, exposed. Several rows for one event (an account's policies) are added the way RMS does: means, sdC and exposed value
    add up, sdI adds as squares."""
    if df is None or df.empty:
        return pd.DataFrame(columns=["eventId", "rate", "mean", "sd", "exposed"])
    d = pd.DataFrame({"eventId": _nums(_col(df, "eventId"), df.index), "rate": _nums(_col(df, "rate"), df.index), "mean": _nums(_col(df, "positionValue", "perspvalue"), df.index),
                      "sdi": _nums(_col(df, "stdDevI"), df.index).fillna(0), "sdc": _nums(_col(df, "stdDevC"), df.index).fillna(0),
                      "exposed": _nums(_col(df, "expValue"), df.index).fillna(0)})
    d = d[d["eventId"].notna() & (d["mean"] > 0)].assign(sdi2=lambda x: x["sdi"] ** 2)
    k = d.groupby("eventId").agg(rate=("rate", "max"), mean=("mean", "sum"), sdi2=("sdi2", "sum"), sdc=("sdc", "sum"), exposed=("exposed", "sum")).reset_index()
    k["sd"] = np.sqrt(k["sdi2"]) + k["sdc"]
    return k[["eventId", "rate", "mean", "sd", "exposed"]]


def tidy_plt(df: pd.DataFrame) -> pd.DataFrame:
    """Any RMS PLT -> period, eventId, loss, weight (NaN when RMS gave none); one row per period and event."""
    if df is None or df.empty:
        return pd.DataFrame(columns=["period", "eventId", "loss", "weight"])
    d = pd.DataFrame({"period": _nums(_col(df, "periodId"), df.index), "eventId": _nums(_col(df, "eventId"), df.index),
                      "loss": _nums(_col(df, "positionValue", "perspvalue"), df.index), "weight": _nums(_col(df, "weight"), df.index)})
    d = d[d["period"].notna() & d["eventId"].notna() & (d["loss"] > 0)]
    return d.groupby(["period", "eventId"], as_index=False).agg(loss=("loss", "sum"), weight=("weight", "max"))


# ---------------------------------------------------------------------------------------------- the two tails
class DlmTail:
    """The portfolio's tail from its ELT, as a share-out factor per event."""

    def __init__(self, elt: pd.DataFrame, rp: float):
        self.rp, p = rp, 1.0 / rp
        elt = elt[elt["rate"] > 0].reset_index(drop=True)
        if elt.empty:
            raise ValueError("the portfolio's event loss table has no event with a rate and a loss")
        cv = EventCurve(elt)
        self.pml = cv.loss_at(p)
        if self.pml <= 0:
            raise ValueError(f"the portfolio has a loss less often than once in {rp:g} years")
        beyond = cv.rate * cv.loss_above(self.pml)
        self.tvar = float(beyond.sum() / (cv.rate * cv.above(self.pml)).sum())
        # the band around the PML; the further end first
        inner = cv.rate * (cv.loss_above(cv.loss_at(min(p * BAND[1], 0.999))) - cv.loss_above(cv.loss_at(p * BAND[0])))
        inner = np.clip(inner, 0, None)
        ids = elt["eventId"]
        self.for_tvar = pd.Series(beyond / beyond.sum() * self.tvar / cv.mean, index=ids)       # money per unit of an account's mean loss in the event
        self.for_pml = pd.Series(inner / inner.sum() * self.pml / cv.mean, index=ids) if inner.sum() > 0 else self.for_tvar * self.pml / self.tvar
        self.aal, self.size = float((cv.rate * cv.mean).sum()), f"{int((cv.rate * cv.above(self.pml) > 0).sum()):,} events can exceed it"
        self.rates = pd.Series(cv.rate, index=ids)

    def _alone(self, own: pd.DataFrame) -> tuple:
        """-> (its own loss at the return period, its own TVaR). When it has a loss less often than the return period, the TVaR counts the loss-free years as zero."""
        if own.empty:
            return 0.0, 0.0
        cv, want = EventCurve(own), -math.log1p(-1 / self.rp)
        x = cv.loss_at(1 / self.rp)
        return x, float((cv.rate * cv.loss_above(x)).sum() / (cv.rate * cv.above(x)).sum() if x > 0 else (cv.rate * cv.mean).sum() / want)

    def share(self, raw: pd.DataFrame) -> dict:
        d = tidy_elt(raw)
        known = d["eventId"].isin(self.rates.index)
        own = d.assign(rate=d["eventId"].map(self.rates).fillna(d["rate"]))
        own = own[own["rate"] > 0].reset_index(drop=True)
        alone, alone_tvar = self._alone(own)
        return {"pml": float((d["mean"] * d["eventId"].map(self.for_pml).fillna(0)).sum()), "tvar": float((d["mean"] * d["eventId"].map(self.for_tvar).fillna(0)).sum()),
                "alone": alone, "alone_tvar": alone_tvar, "aal": float((own["rate"] * own["mean"]).sum()), "stray": float(d.loc[~known, "mean"].sum() / d["mean"].sum()) if len(d) else 0.0}


class HdTail:
    """The portfolio's tail from its PLT: which simulated years count, and by how much."""

    def __init__(self, plt: pd.DataFrame, rp: float, basis: str, periods: Optional[int]):
        self.rp, self.basis, p = rp, basis, 1.0 / rp
        if plt.empty:
            raise ValueError("the portfolio's period loss table has no losses")
        if periods:
            self.weight = 1.0 / periods
        else:
            w = plt["weight"].dropna()
            if w.empty or not 0 < w.iloc[0] < 0.1 or w.max() - w.min() > 1e-6 * w.max():
                raise ValueError("RMS gave neither the number of simulated years nor one weight per year, so a return period cannot be worked out")
            self.weight = float(w.iloc[0])
        self.years_in_tail = p / self.weight
        self.size = f"worst {p / self.weight:,.0f} of {1 / self.weight:,.0f} simulated years"
        if p * BAND[0] < self.weight:
            raise ValueError(f"there are only {1 / self.weight:,.0f} simulated years, too few for a 1-in-{rp:g}")
        years, self.biggest = self._years(plt)
        self.pml = self._loss_at(years, p)
        if self.pml <= 0:
            raise ValueError(f"the portfolio has a loss in fewer than 1 in {rp:g} simulated years")
        spread = 1.96 * math.sqrt(p * (1 - p) * self.weight)
        self.range = (self._loss_at(years, p + spread), self._loss_at(years, max(p - spread, self.weight)))       # 95% sampling range of the PML
        self.for_tvar = self._slice(years, 0.0, p)
        self.tvar = float((years * self.for_tvar).sum())
        band = self._slice(years, p * BAND[0], p * BAND[1])
        self.for_pml = band * self.pml / float((years * band).sum())
        self.aal = float(plt["loss"].sum() * self.weight)
        self.keys = pd.MultiIndex.from_frame(plt[["period", "eventId"]])

    def _years(self, plt):
        if self.basis == "AEP":
            return plt.groupby("period")["loss"].sum().sort_values(ascending=False, kind="mergesort"), None
        top = plt.loc[plt.groupby("period")["loss"].idxmax()].sort_values("loss", ascending=False, kind="mergesort")
        return top.set_index("period")["loss"], top.set_index("period")["eventId"]

    def _loss_at(self, years: pd.Series, prob: float) -> float:
        k = int(round(prob / self.weight, 9))                                                  # the k-th largest year is exceeded (or met) with probability k / N
        return float(years.iloc[k - 1]) if 1 <= k <= len(years) else 0.0

    def _slice(self, years: pd.Series, lo: float, hi: float) -> pd.Series:
        """Averaging weights for the years ranked between two exceedance probabilities; a year on the edge counts in part."""
        start = np.arange(len(years)) * self.weight
        inside = np.clip(np.minimum(start + self.weight, hi) - np.maximum(start, lo), 0, None)
        return pd.Series(inside / (hi - lo), index=years.index)

    def share(self, raw: pd.DataFrame) -> dict:
        d = tidy_plt(raw)
        if d.empty:
            return dict.fromkeys(("pml", "tvar", "alone", "alone_tvar", "aal", "stray"), 0.0)
        used = d if self.biggest is None else d[d["eventId"].eq(d["period"].map(self.biggest))]
        known = pd.MultiIndex.from_frame(d[["period", "eventId"]]).isin(self.keys)
        years = self._years(d)[0]
        return {"pml": float((used["loss"] * used["period"].map(self.for_pml).fillna(0)).sum()), "tvar": float((used["loss"] * used["period"].map(self.for_tvar).fillna(0)).sum()),
                "alone": self._loss_at(years, 1 / self.rp), "alone_tvar": float((years * self._slice(years, 0.0, 1 / self.rp)).sum()), "aal": float(d["loss"].sum() * self.weight), "stray": float(d.loc[~known, "loss"].sum() / d["loss"].sum())}


# ---------------------------------------------------------------------------------------------- reading an account's event losses
ROUTES = {"account": "by account", "policy_acc": "by policy, asked for by account", "policy": "by policy, added up per account"}


class Reader:
    """Reads the event losses of one account at whichever level this analysis holds them."""

    def __init__(self, rd, aid: str, hd: bool, perspective: str, policies: dict):
        self.rd, self.aid, self.table, self.persp, self.policies, self.route = rd, aid, "plt" if hd else "elt", perspective, policies, ""

    def targets(self, route: str, acc: str) -> list:
        return [("ACCOUNT", acc)] if route == "account" else [("POLICY", acc)] if route == "policy_acc" else [("POLICY", p) for p in self.policies.get(acc, [])]

    def _url(self, level, rid):
        return (f"{self.rd.base}/analyses/{self.aid}/{self.table}?perspectiveCode={self.persp}&exposureResourceType={level}&exposureResourceId={rid}")

    def _first(self, route, acc, portfolio) -> tuple:
        """The first rows of an account -> (verdict, reason, figures)."""
        best = ("", "the account has no policies", ())
        for level, rid in self.targets(route, acc)[:8]:
            r = self.rd.http.get(f"{self._url(level, rid)}&limit=5&offset=0", self.rd.key)
            v, why = judge("events", level, r, portfolio)
            if v == YES:
                return v, why, figures("events", [x for x in as_list(r.json()) if isinstance(x, dict)])
            best = (v, why, ())
        return best

    def choose(self, accounts: list, portfolio: tuple, by_policy: bool = False) -> str:
        """Finds the level that works, on the accounts with the largest AAL (policy levels first when by_policy). -> '' or why none does."""
        said = []
        for route in (reversed(ROUTES) if by_policy else ROUTES):
            tries = [(a, *self._first(route, a, portfolio)) for a in accounts[:3]]
            good = [t for t in tries if t[1] == YES]
            if good and len(accounts) > 1 and len(good) > 1 and len({t[3] for t in good}) == 1:
                said.append(f"{ROUTES[route]}: RMS sent the same losses for different accounts")
            elif good:
                self.route = route
                return ""
            else:
                said.append(f"{ROUTES[route]}: {tries[0][2]}")
        return redact("; ".join(said), self.rd.key)

    def read(self, acc: str) -> tuple:
        """-> (all rows of the account, error text)."""
        rows = []
        for level, rid in self.targets(self.route, acc):
            def page(offset, size, url=self._url(level, rid)):
                r = self.rd.http.get(f"{url}&limit={size}&offset={offset}", self.rd.key)
                if r.status in (204, 404):
                    return 200, [], ""
                return r.status, (as_list(r.json()) if r.status == 200 else []), r.text
            got, err, cut = fetch_pages(page, PAGE, MAX_ACCOUNT_ROWS, 3)
            if err or cut:
                return pd.DataFrame(), redact(err, self.rd.key)[:160] or f"more than {MAX_ACCOUNT_ROWS:,} rows"
            rows += [{**x, POLICY_TAG: rid if self.route == "policy" else L._text(L._ci(x, "exposureResourceId")) if self.route == "policy_acc" else ""} for x in got]
        return pd.DataFrame(rows), ""

    def split(self, acc: str, rows: pd.DataFrame) -> dict:
        """{policy ID: its rows}; {"": all rows} when RMS did not say which of the account's policies they belong to."""
        ids = set(rows[POLICY_TAG]) if len(rows) else {""}
        if not ids <= set(self.policies.get(acc, [])):
            return {"": rows}
        return {p: part for p, part in rows.groupby(POLICY_TAG, sort=False)}


# ---------------------------------------------------------------------------------------------- one analysis
def rms_curve_value(curves: dict, rp: float, *names) -> Optional[float]:
    """RMS's own loss at a return period, from its EP curve (between two points: a straight line in log return period)."""
    pts = next((v for k, v in (curves or {}).items() if k.upper().replace("_", "-") in names), None)
    pts = sorted((float(k), float(v)) for k, v in (pts or {}).items() if L._num(v) is not None and float(k) > 0)
    if not pts or not pts[0][0] <= rp <= pts[-1][0]:
        return None
    return float(np.interp(math.log(rp), [math.log(k) for k, _v in pts], [v for _k, v in pts]))


def on_curve(curves: dict, rp: float, name: str) -> bool:
    """Is this return period one of the points of RMS's curve?"""
    return any(float(k) == rp for c, v in (curves or {}).items() if c.upper().replace("_", "-") == name for k in v)


def band_text(rp: float) -> str:
    return f"{rp / BAND[1]:,.0f} to {rp / BAND[0]:,.0f} year"


def labels(rp: float) -> dict:
    n = f"{rp:g}"
    return {"pml": f"Contribution to 1-in-{n}", "pml%": f"% of 1-in-{n}", "cum": "Cumulative %", "tvar": f"Contribution to TVaR {n}", "tvar%": f"% of TVaR {n}",
            "alone": f"Own 1-in-{n} (standalone)", "ratio": f"% of 1-in-{n} / % of AAL",
            "alone_tvar": f"Own TVaR {n} (standalone)", "div": "Diversification %", "tratio": f"% of TVaR {n} / % of AAL", "prem": f"Contribution to TVaR {n} % of premium"}


def account_table(pick, res, failed, tail, rp, perspective, total_aal) -> tuple:
    """-> (one row per account, largest contribution to the PML first; (% of PML, % of TVaR) covered)."""
    lb, aal_col = labels(rp), L.total_label(perspective)
    d = pick.copy()
    for key in ("pml", "tvar", "alone"):
        d[lb[key]] = [(res.get(a) or {}).get(key, float("nan")) for a in d["Account ID"]]
    d[lb["pml%"]], d[lb["tvar%"]] = d[lb["pml"]] / tail.pml * 100, d[lb["tvar"]] / tail.tvar * 100
    d = d.rename(columns={aal_col: f"AAL ({perspective})"})
    d["% of AAL"] = d[f"AAL ({perspective})"] / total_aal * 100
    d[lb["ratio"]] = d[lb["pml%"]] / d["% of AAL"]
    d = d.sort_values(lb["pml"], ascending=False, na_position="last", kind="mergesort").reset_index(drop=True)
    d[lb["cum"]] = d[lb["pml%"]].cumsum()
    d["Rank"] = range(1, len(d) + 1)
    d["Note"] = [("Not read: " + failed[a]) if a in failed else "" for a in d["Account ID"]]
    out = d[RESULT_COLUMNS + [lb[k] for k in ("pml", "pml%", "cum", "tvar", "tvar%", "alone")] + [f"AAL ({perspective})", "% of AAL", lb["ratio"], "Policy Number(s)", "Blanket Premium",
                                                                                                           "Premium Currency", "TIV", "Account ID", "Note"]]
    return out, (float(d[lb["pml%"]].sum()), float(d[lb["tvar%"]].sum()))


def policy_table(pick, pol, res, failed, tail, rp, perspective, currency) -> tuple:
    """-> (one row per policy with a loss, largest contribution to TVaR first; (% of PML, % of TVaR) covered; accounts RMS did not split by policy)."""
    lb, aal, rows, whole = labels(rp), f"AAL ({perspective})", [], 0
    recs = {} if pol.empty else pol.drop_duplicates(["Account ID", "Policy ID"]).set_index(["Account ID", "Policy ID"]).to_dict("index")
    nan = float("nan")
    for a in pick.to_dict("records"):
        acc, parts = a["Account ID"], res.get(a["Account ID"])
        if parts is None:
            parts = {"": dict.fromkeys(("pml", "tvar", "alone_tvar", "aal"), nan)}
        for pid, v in parts.items():
            if v["aal"] == 0:                                                       # a policy for another peril, or never hit
                continue
            split, whole = recs.get((acc, pid)) if pid else None, whole + (pid == "" and acc not in failed)
            src = split or a
            rows.append({"Policy Number": split["Policy Number"] if split else a["Policy Number(s)"], "Policy Peril": split["Peril"] if split else "", "Account Number": a["Account Number"],
                         "Account Name": a["Account Name"], "_pml": v["pml"], lb["tvar"]: v["tvar"], lb["alone_tvar"]: v["alone_tvar"], aal: v["aal"], "Blanket Premium": src["Blanket Premium"],
                         "Premium Currency": src["Premium Currency"], "Blanket Limit": split["Blanket Limit"] if split else nan, "Policy ID": pid, "Account ID": acc,
                         "Note": "Not read: " + failed[acc] if acc in failed else "" if split else "Whole account: RMS did not split it by policy"})
    order = ["Rank", "Policy Number", "Policy Peril", "Account Number", "Account Name", lb["tvar"], lb["tvar%"], lb["cum"], lb["alone_tvar"], lb["div"], aal, "% of AAL", lb["tratio"],
             "Blanket Premium", "Premium Currency", lb["prem"], "Blanket Limit", "Policy ID", "Account ID", "Note"]
    if not rows:
        return pd.DataFrame(columns=order), (0.0, 0.0), whole
    d = pd.DataFrame(rows).sort_values(lb["tvar"], ascending=False, na_position="last", kind="mergesort").reset_index(drop=True)
    d["Rank"] = range(1, len(d) + 1)
    d[lb["tvar%"]] = d[lb["tvar"]] / tail.tvar * 100
    d[lb["cum"]] = d[lb["tvar%"]].cumsum()
    d[lb["div"]] = (1 - d[lb["tvar"]] / d[lb["alone_tvar"]].where(d[lb["alone_tvar"]] > 0)) * 100
    d["% of AAL"] = d[aal] / tail.aal * 100
    d[lb["tratio"]] = d[lb["tvar%"]] / d["% of AAL"]
    prem = pd.to_numeric(d["Blanket Premium"], errors="coerce")
    same = d["Premium Currency"].isin(["", (currency or "").upper()]) | (not currency)
    d[lb["prem"]] = d[lb["tvar"]] / prem.where((prem > 0) & same) * 100
    return d[order], (float(d["_pml"].sum() / tail.pml * 100), float(d[lb["tvar%"]].sum())), whole


def tail_drivers(rd, analysis_id, perspective: str = "GR", rp: float = 250.0, basis: str = "OEP", top_n: int = 50,
                 progress: Optional[Callable[[float, str], None]] = None, by: str = "account") -> dict:
    """by = 'account' (sorted on the PML) or 'policy' (sorted on the TVaR, one row per policy record where RMS holds the losses by policy).
    -> {'Analysis ID', 'Analysis Name', 'Peril', 'Engine', 'basis', 'problem', 'notes': [text], 'df', and pml, tvar, rms_pml, rms_tvar, tail, route, accounts, read,
    covered_pml, covered_tvar (in %)}. problem = nothing could be worked out; notes = things to look at."""
    def say(f, t):
        if progress:
            progress(min(max(f, 0.0), 1.0), t)

    say(0.0, f"Analysis {analysis_id}: reading it")
    meta, why = rd.get_meta_ex(analysis_id)
    out = {"Analysis ID": str(analysis_id), "Analysis Name": g(meta, "analysisName"), "Peril": g(meta, "peril"), "Engine": g(meta, "engineType"), "Currency": g(gobj(meta, "currency"), "currencyCode"),
           "basis": basis, "problem": "", "notes": [], "df": pd.DataFrame()}

    def stop(text):
        out["problem"] = redact(text, rd.key)
        return out
    if not meta:
        return stop(why)
    if g(meta, "isGroup").lower() == "true" or "group" in out["Engine"].lower():
        return stop("this is a grouped analysis; pick the analyses inside it")
    if not MIN_RP <= rp <= MAX_RP:
        return stop(f"the return period must be between {MIN_RP} and {MAX_RP:,} years")
    if perspective not in ("GU", "GR"):
        return stop("only ground up (GU) and gross (GR) losses can be shared over accounts")
    aid, hd = g(meta, "analysisId") or str(analysis_id), "HD" in out["Engine"].upper()
    if not hd and basis != "OEP":
        out["basis"], _ = "OEP", out["notes"].append("DLM analysis: the occurrence (OEP) curve was used, because the aggregate curve needs a simulation.")

    # 1. the accounts, largest AAL first
    r = account_aal(rd, [{"analysis_id": aid, "perspectives": [perspective]}], progress=lambda f, t: say(0.35 * f, t), combine=False, check_totals=False)
    acc = r["df"][r["df"]["Account ID"].ne("")] if len(r["df"]) else r["df"]
    aal_col = L.total_label(perspective)
    if acc.empty or aal_col not in acc.columns:
        return stop("there is no location AAL to list the accounts from" + (f" ({r['log']['Status'].iloc[0]})" if len(r["log"]) else ""))
    acc = acc[acc[aal_col] > 0]
    pick = acc.head(int(top_n)) if top_n else acc
    if pick.empty:
        return stop("no account has a loss")
    pol = r["policies"]
    policies = pol[pol["Policy ID"].ne("")].groupby("Account ID")["Policy ID"].agg(list).to_dict() if len(pol) else {}

    # 2. is there anything below portfolio level? (asked before the big portfolio table is read)
    rtype, rid = rd.exposure_resource(meta)
    reader = Reader(rd, aid, hd, perspective, policies)
    ref = rd.http.get(f"{reader._url(rtype, rid)}&limit=5&offset=0", rd.key)
    ref_fig = figures("events", [x for x in as_list(ref.json()) if isinstance(x, dict)]) if ref.status == 200 else ()
    why = reader.choose(list(pick["Account ID"]), ref_fig, by == "policy")
    if why:
        return stop(f"RMS holds no event losses by account or policy for this analysis, so the 1-in-{rp:g} cannot be shared out. It needs a rerun with an output profile that saves "
                    f"policy-level loss tables. RMS answered - {why}")

    # 3. the portfolio's tail
    def rows_read(n):
        say(0.4, f"Analysis {aid}: {n:,} portfolio event losses read")
    try:
        if hd:
            got = rd.plt(g(meta, "appAnalysisId") or aid, perspective, max_rows=MAX_PORTFOLIO_ROWS, progress=rows_read)
            table, err, cut, years = got["df"], got["error"], got["truncated"], got["simulation_periods"]
            if table.empty:
                def page(offset, size):
                    q = rd.http.get(f"{reader._url(rtype, rid)}&limit={size}&offset={offset}", rd.key)
                    return q.status, (as_list(q.json()) if q.status == 200 else []), q.text
                rows, err, cut = fetch_pages(page, PAGE, MAX_PORTFOLIO_ROWS, 6, rows_read)
                table = pd.DataFrame(rows)
            if err or cut or table.empty:
                return stop(f"the portfolio's period loss table could not be read in full ({err[:200] or 'too many rows' if err or cut else 'no rows'})")
            tail = HdTail(tidy_plt(table), rp, out["basis"], years)
        else:
            table, note = rd.elt(aid, meta, perspective, max_rows=MAX_PORTFOLIO_ROWS, progress=rows_read)
            if table.empty or (note and not note.startswith("read through")):
                return stop(f"the portfolio's event loss table could not be read in full ({note[:200]})")
            tail = DlmTail(tidy_elt(table), rp)
    except ValueError as exc:
        return stop(str(exc))
    curves, _err = rd.ep(aid, meta, perspective)
    rms_pml, rms_tvar = rms_curve_value(curves, rp, out["basis"]), rms_curve_value(curves, rp, f"TCE-{out['basis']}")
    exact = on_curve(curves, rp, out["basis"])
    out["tolerance"] = TIE_PCT if exact else TIE_BETWEEN_PCT

    # 4. every account's part in it
    res, failed, n = {}, {}, len(pick)
    pool, sums = ThreadPoolExecutor(max_workers=5), threading.Lock()

    def one(a):
        rows, err = reader.read(a)
        if err:
            return None, err
        with sums:                                                                # the accounts are read side by side, but pandas cannot look things up in one shared table from several threads at once
            return ({p: tail.share(x) for p, x in reader.split(a, rows).items()} if by == "policy" else tail.share(rows)), ""
    try:
        futs = {pool.submit(one, a): a for a in pick["Account ID"]}
        for k, f in enumerate(as_completed(futs), 1):
            res[futs[f]], err = f.result()
            if err:
                failed[futs[f]] = err
            say(0.45 + 0.55 * k / n, f"Analysis {aid}: {k:,} of {n:,} accounts read")
    finally:
        pool.shutdown(wait=False, cancel_futures=True)

    if by == "policy":
        out["df"], covered, whole = policy_table(pick, pol, res, failed, tail, rp, perspective, out["Currency"])
        if whole:
            out["notes"].append(f"RMS did not say which policy the losses belong to for {whole:,} account(s). Those have one row for the whole account, with its policy numbers.")
        stray = max((x["stray"] for v in res.values() if v for x in v.values()), default=0.0)
    else:
        out["df"], covered = account_table(pick, res, failed, tail, rp, perspective, float(acc[aal_col].sum()))
        stray = max((v["stray"] for v in res.values() if v), default=0.0)
    out["range"] = getattr(tail, "range", None)
    out.update(pml=tail.pml, tvar=tail.tvar, rms_pml=rms_pml, rms_tvar=rms_tvar, tail=tail.size, route=ROUTES[reader.route], accounts=len(acc), read=n - len(failed),
               covered_pml=covered[0], covered_tvar=covered[1])
    if rms_tvar and abs(tail.tvar / rms_tvar - 1) * 100 > out["tolerance"]:
        out["notes"].append(f"The TVaR worked out here ({tail.tvar:,.0f}) differs from RMS's own ({rms_tvar:,.0f}) by more than {out['tolerance']:g}%. Find out why before using the shares.")
    if rms_pml is None:
        out["notes"].append(f"RMS gave no {out['basis']} curve at 1-in-{rp:g}, so the portfolio figure could not be checked against it.")
    elif abs(tail.pml / rms_pml - 1) * 100 > out["tolerance"] if rms_pml else True:
        out["notes"].append(f"The 1-in-{rp:g} worked out here ({tail.pml:,.0f}) differs from RMS's own ({rms_pml:,.0f}" + ("" if exact else ", read between two points of its curve")
                            + f") by more than {out['tolerance']:g}%. Find out why before using the shares.")
    if hd and tail.years_in_tail < FEW_YEARS:
        out["notes"].append(f"Only {tail.years_in_tail:.0f} simulated years lie beyond 1-in-{rp:g}, so the shares can change a lot from one model run to the next. A shorter return period is steadier.")
    if max(covered) > 100 + OVER_PCT:
        out["notes"].append(f"The accounts add up to {max(covered):.0f}% of the portfolio, which cannot be right: some losses are counted twice. Do not use these shares.")
    if stray > 0.01:
        out["notes"].append(f"Up to {stray:.0%} of an account's loss is in events the portfolio does not have, so the account and portfolio losses may not be on the same basis.")
    if failed:
        out["notes"].append(f"{len(failed):,} account(s) could not be read; they are blank and at the bottom.")
    say(1.0, "Done")
    return out


def summary_frame(results: list, rp: float) -> pd.DataFrame:
    return pd.DataFrame([{"Analysis ID": r["Analysis ID"], "Analysis Name": r["Analysis Name"], "Peril": r["Peril"], "Engine": r["Engine"], "Curve": r["basis"], "Currency": r["Currency"],
                          f"1-in-{rp:g}": r.get("pml"), f"RMS 1-in-{rp:g}": r.get("rms_pml"), f"TVaR {rp:g}": r.get("tvar"), f"RMS TVaR {rp:g}": r.get("rms_tvar"),
                          "Accounts with a loss": r.get("accounts"), "Accounts read": r.get("read"), f"% of 1-in-{rp:g} covered": r.get("covered_pml"),
                          f"% of TVaR {rp:g} covered": r.get("covered_tvar"), "Event losses read": r.get("route", ""), "Tail": r.get("tail", ""),
                          "Notes": " ".join([r["problem"]] * bool(r["problem"]) + r["notes"])} for r in results])
