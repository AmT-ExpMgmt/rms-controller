"""Dynamic layer: take one account's event losses out of RMS once, then price any layer typed in ("15m xs 10m") without going back to RMS.

THE LOSS A LAYER SEES.  For every event:  layer loss = share x min( max( loss - deductible - excess, 0 ), limit ).  This is done on the event losses, never on the EP
curve or the AAL: a layer's average loss cannot be worked out from the average loss below it.

HD (PLT).   Every simulated event is a sampled loss, so the terms go straight onto it. A year's layer losses are added up and cut at the annual limit when there is one.
DLM (ELT).  An event's loss is a beta distribution (see tail.py), and its mean alone will not do: an event of 9m on average still reaches a 10m excess some of the time.
            So the expected layer loss of an event is taken over its whole distribution. Annual figures come from the compound Poisson distribution (by FFT, no simulation).

WHERE THE LOSS STARTS.  GU has no terms at all. The deductible typed in is ONE amount for the whole account per event; RMS's site deductibles (5% per building, say) are
not in it, because account-level losses no longer know which building they came from. For those, start from GR of an account set up in RMS with its site deductibles and
NO layer: then GR is the loss after deductibles, and the layer typed in goes on top of it.

EARTHQUAKE + FIRE FOLLOWING, WIND + SURGE.  Separate analyses of the same events. A layer sees their sum, so they are added event by event BEFORE the layer. Different
perils are different events: each is layered on its own, and only the average losses add up.

CHECKS: the event losses must add up to RMS's own location AAL for the account. An account with several policies can hold the same ground-up loss under each of them;
the location AAL decides whether they are added or counted once."""
from __future__ import annotations

import re
from dataclasses import dataclass, replace
from typing import Callable, Optional

import numpy as np
import pandas as pd

from . import locaal as L
from .accaal import account_aal
from .config import redact
from .levels import figures
from .riskdata import as_list, g, gobj
from .tail import ROUTES, EventCurve, Reader, tidy_elt, tidy_plt

RPS = [25, 50, 100, 250, 500, 1000]
CURVE_RPS = [2, 5, 10, 25, 50, 75, 100, 150, 200, 250, 350, 500, 750, 1000, 2000, 5000, 10000]
ALL = "All perils"
TIE_PCT, STEPS, FEW_YEARS = 2.0, 100, 20
MAX_LAYERS = 20


# ---------------------------------------------------------------------------------------------- what the underwriter types
@dataclass(frozen=True)
class Layer:
    limit: float
    excess: float = 0.0
    share: float = 1.0
    deductible: float = 0.0
    annual: Optional[float] = None                                            # most the layer pays in a year; None = no annual limit
    premium: Optional[float] = None                                           # for our share

    @property
    def name(self) -> str:
        return (f"{short(self.limit)} xs {short(self.excess)}" + (f", {self.share * 100:g}% line" if self.share != 1 else "") + (f", ded {short(self.deductible)}" if self.deductible else "")
                + (f", agg {short(self.annual)}" if self.annual else ""))


def short(v: float) -> str:
    for size, unit in ((1e9, "bn"), (1e6, "m"), (1e3, "k")):
        if v >= size:
            return f"{v / size:,.6g}{unit}"
    return f"{v:,.6g}"


_MONEY = r"([\d,]*\.?\d+)\s*(bn|b|mm|mn|million|m|k)?(?![\w%.])"
_UNITS = {"bn": 1e9, "b": 1e9, "mm": 1e6, "mn": 1e6, "million": 1e6, "m": 1e6, "k": 1e3}
_WORDS = {"deductible": r"(?:deductible|ded)", "annual": r"(?:annual limit|aggregate|annual|agg)", "premium": r"(?:premium|prem)"}


def _money(num: str, unit: Optional[str]) -> float:
    v = float(num.replace(",", ""))
    return v * _UNITS[unit] if unit else v * 1e6 if v < 1000 else v                    # a bare 15 means 15m; a bare 15000000 means what it says


def parse_layer(text: str) -> Layer:
    """'15m xs 10m' and optionally, in any order: '25%', 'ded 2.5m', 'agg 15m', 'prem 400k'. Also '25m primary' and '7.5m po 15m xs 10m'. ValueError says what is wrong."""
    s = re.sub(r"[$£€]|\b(usd|gbp|eur)\b", " ", text.lower())
    # the layer first, so that its numbers cannot be taken for a deductible or a premium
    m = re.search(rf"(?:{_MONEY}\s*(?:po|p/o|part of)\s*)?{_MONEY}\s*(?:xs|xl|x/s|x|excess of|excess)\s*{_MONEY}", s)
    if m:
        part, limit, excess = _money(m[1], m[2]) if m[1] else None, _money(m[3], m[4]), _money(m[5], m[6])
    else:
        m = re.search(rf"{_MONEY}\s*(?:primary|xs nil|xs primary)\b|\b(?:primary|first)\s*{_MONEY}", s)
        if not m:
            raise ValueError("write it as limit xs excess, for example 15m xs 10m")
        part, limit, excess = None, _money(m[1] or m[3], m[2] if m[1] else m[4]), 0.0
    s = s[:m.start()] + " ; " + s[m.end():]
    share, found = 1.0, {}
    m = re.search(r"(?<![\d.])(\d*\.?\d+)\s*%", s)
    if m:
        share, s = float(m[1]) / 100, s[:m.start()] + " " + s[m.end():]
    for piece in s.split(";"):                                                # 'ded 2.5m agg 15m' or '2.5m ded 15m agg', whichever way round the piece starts
        first = re.match(rf"[\s,.:+()-]*(?:of\s+)?{_MONEY}", piece) is not None
        while True:
            hits = [(m, key) for key, word in _WORDS.items() for m in [re.search(rf"{_MONEY}\s*{word}\b" if first else rf"\b{word}\s*(?:of\s*)?[:=]?\s*{_MONEY}", piece)] if m]
            if not hits:
                break
            m, key = min(hits, key=lambda h: h[0].start())
            if key in found:
                raise ValueError(f"the {key} is given twice")
            found[key], piece = _money(m[1], m[2]), piece[:m.start()] + " " + piece[m.end():]
        rest = re.sub(r"\b(share|line|our|of|limit|layer|and|for|the)\b|[\s,:+()-]", "", piece)
        if rest:
            raise ValueError(f"did not understand '{rest}'")
    if part is not None:
        if share != 1:
            raise ValueError("give either a % share or 'part of', not both")
        share = part / limit if limit else 0
    if limit <= 0:
        raise ValueError("the limit must be more than 0")
    if not 0 < share <= 1:
        raise ValueError("the share must be more than 0% and at most 100%")
    if found.get("annual") is not None and found["annual"] < limit:
        raise ValueError("the annual limit is smaller than the limit for one event")
    return Layer(limit, excess, share, found.get("deductible", 0.0), found.get("annual"), found.get("premium") or None)


def amount(text: str) -> float:
    """What is typed in a money box -> the full number: 10M, $10m, 250k, 1.5bn, 10 million, 10,000,000. '' = 0. ValueError says what is wrong.
    A small number without a unit is not guessed at: 15 could mean 15 or 15 million."""
    s = re.sub(r"[$£€]|\b(usd|gbp|eur)\b", " ", (text or "").lower()).strip()
    if not s:
        return 0.0
    m = re.fullmatch(r"(\d+(?:\.\d+)?|\d{1,3}(?:,\d{3})+(?:\.\d+)?|\.\d+)\s*(bn|b|mm|mn|million|m|thousand|k)?", s)
    if not m:
        raise ValueError(f"'{text.strip()}' is not an amount. Type it like 10M, 250K or 10,000,000")
    v = float(m[1].replace(",", ""))
    if m[2]:
        return round(v * {**_UNITS, "thousand": 1e3}[m[2]], 2)
    if 0 < v < 1000:
        raise ValueError(f"did you mean {v:g}M or {v:g}K? Add the letter, or type the full number")
    return v


def percent(text: str) -> float:
    """What is typed in a % box -> the number: '40', '40%'. '' = 0."""
    s = (text or "").strip().rstrip("%").strip()
    if not s:
        return 0.0
    if not re.fullmatch(r"\d+(\.\d+)?|\.\d+", s) or float(s) > 100:
        raise ValueError(f"'{text.strip()}' is not a percentage from 0 to 100")
    return float(s)


def full(v: float) -> str:
    """The number as it is shown back in a box: 10,000,000."""
    return f"{v:,.2f}".rstrip("0").rstrip(".") if v else "0"


def typed(limit: float, attachment: float, line_pct: float, annual: float = 0, premium: float = 0) -> tuple:
    """The boxes on the screen, as full numbers and a % -> (Layer or None, what is wrong)."""
    if limit <= 0:
        return None, "Type a limit of more than 0."
    if not 0 < line_pct <= 100:
        return None, "The line size must be more than 0% and at most 100%."
    if annual and annual < limit:
        return None, "The annual limit is smaller than the limit for one event."
    if premium > limit * line_pct / 100:
        return None, f"The premium ({full(premium)}) is more than your line can ever pay in one event ({full(limit * line_pct / 100)}). Check both."
    return Layer(limit, attachment, line_pct / 100, 0.0, annual or None, premium or None), ""


def parse_layers(text: str) -> tuple:
    """One layer per line -> ([Layer], [problem text])."""
    out, bad = [], []
    for line in (x.strip() for x in (text or "").splitlines()):
        if line:
            try:
                out.append(parse_layer(line))
            except ValueError as exc:
                bad.append(f"'{line}': {exc}")
    if len(out) > MAX_LAYERS:
        out, _ = out[:MAX_LAYERS], bad.append(f"only the first {MAX_LAYERS} layers are used")
    return out, bad


# ---------------------------------------------------------------------------------------------- the sums
def empty_result(rps) -> dict:
    return {"aal": 0.0, "sd": 0.0, "attach": 0.0, "exhaust": 0.0, "oep": dict.fromkeys(rps, 0.0), "aep": dict.fromkeys(rps, 0.0), "events": pd.DataFrame(), "thin": False,
            "beyond": np.zeros(STEPS + 1)}                                    # chance a year that the largest event costs the layer more than j steps


def steps_at(often: np.ndarray, rp: float) -> float:
    """Where a falling frequency on a grid crosses 1-in-rp, in steps: between two points a straight line in log frequency."""
    want = -np.log1p(-1 / rp)
    k = int((often > want).sum())
    if k in (0, len(often)):
        return 0.0 if k == 0 else float(len(often) - 1)
    return k - 1 + float(np.log(often[k - 1] / want) / np.log(often[k - 1] / max(often[k], want * 1e-9)))


def together(chances: list) -> np.ndarray:
    """Chance of at least one, for perils that have nothing to do with each other."""
    return 1 - np.prod([1 - np.minimum(c, 1 - 1e-12) for c in chances], axis=0)


def account_ep(losses: list, rps=CURVE_RPS) -> list:
    """The largest event of the year for a whole account, before any layer, over one or several independent perils. -> the loss at each return period."""
    most = max((x.most for x in losses), default=0.0)
    if most <= 0:
        return [0.0 for _ in rps]
    xs = np.geomspace(most * 1e-5, most, 100)
    often = -np.log1p(-together([x.exceed(xs) for x in losses]))
    at = [steps_at(often, r) for r in rps]
    return [float(np.exp(np.interp(x, np.arange(len(xs)), np.log(xs)))) if x else 0.0 for x in at]


def whole_year(out: dict, mass: np.ndarray, h: float, t: Layer, rps, average: float) -> None:
    """Fills in aal, sd and aep. mass[j] = how often a year an event costs the layer j steps of h; Poisson numbers of events are added up by FFT."""
    many = float(mass.sum())
    n = 2 ** int(np.ceil(np.log2(STEPS * (many + 10 * np.sqrt(many) + 10))))
    prob = np.clip(np.fft.irfft(np.exp(np.fft.rfft(mass, n) - many), n), 0, None)
    year = np.arange(n) * h
    if t.annual:
        year = np.minimum(year, t.annual)
    mean = float((prob * year).sum())
    out["aal"] = t.share * (mean if t.annual else average)
    out["sd"] = t.share * float(np.sqrt(max((prob * year ** 2).sum() - mean ** 2, 0)))
    above = 1 - np.cumsum(prob)                                                                 # P(year > j steps), falling
    for r in rps:
        k = int(np.argmax(above <= 1 / r))
        steps = k - 1 + (above[k - 1] - 1 / r) / max(above[k - 1] - above[k], 1e-300) if k else 0.0
        out["aep"][r] = max(t.share * min(float(steps) * h, t.annual or np.inf), out["oep"][r])


class DlmLosses:
    """One account's (or several analyses' added) ELT. rows: eventId, rate, mean, sd, exposed."""
    kind = "DLM"

    def __init__(self, elt: pd.DataFrame):
        self.elt = elt[elt["rate"] > 0].reset_index(drop=True)
        self.curve = EventCurve(self.elt)
        self.aal = float((self.elt["rate"] * self.elt["mean"]).sum())
        self.most = float(self.curve.top.max()) if len(self.elt) else 0.0

    def exceed(self, xs) -> np.ndarray:
        """Chance a year that the largest event is more than each x."""
        return -np.expm1(-np.array([float((self.curve.rate * self.curve.above(x)).sum()) for x in xs]))

    def beyond(self, x: float, cv: EventCurve) -> np.ndarray:
        """E[max(loss - x, 0)] for each event."""
        return np.maximum(cv.loss_above(x) - x * cv.above(x), 0) if x > 0 else cv.mean

    def layer(self, t: Layer, rps=RPS) -> dict:
        a, top = t.deductible + t.excess, t.deductible + t.excess + t.limit
        near = self.elt[np.maximum(self.elt["exposed"], self.elt["mean"]) > a]
        out = empty_result(rps)
        if near.empty:
            return out
        cv = EventCurve(near.reset_index(drop=True))
        low = self.beyond(a, cv)
        each = low - self.beyond(top, cv)
        hit = float((cv.rate * cv.above(a)).sum())
        if hit <= 0:
            return out
        out["attach"], out["exhaust"] = -np.expm1(-hit), -np.expm1(-float((cv.rate * cv.above(top * (1 - 1e-9))).sum()))
        # on a grid of loss sizes through the layer: how often each is exceeded, and the expected loss below it
        h, often, paid = t.limit / STEPS, [hit], [0.0]
        for j in range(1, STEPS + 1):
            x = a + j * h
            p = cv.above(x)
            often.append(float((cv.rate * p).sum()))
            paid.append(float((cv.rate * (low - np.maximum(cv.loss_above(x) - x * p, 0))).sum()))
        often = np.minimum.accumulate(np.array(often))
        out["oep"], out["beyond"] = {r: t.share * steps_at(often, r) * h for r in rps}, np.append(-np.expm1(-often[:-1]), out["exhaust"])
        # the year as a whole: event losses put on that grid in a way that keeps their mean, then the compound Poisson distribution
        paid = np.array([*paid, paid[-1]])
        mass = np.append(0.0, np.clip((2 * paid[1:-1] - paid[:-2] - paid[2:]) / h, 0, None))
        whole_year(out, mass, h, t, rps, float((cv.rate * each).sum()))
        out["events"] = pd.DataFrame({"Event ID": near["eventId"].astype("int64").to_numpy(), "Annual rate": cv.rate, "Loss before the layer (mean)": cv.mean, "Expected layer loss": t.share * each})
        return out


class HdLosses:
    """One account's PLT. rows: period, eventId, loss. weight = 1 / simulated years."""
    kind = "HD"

    def __init__(self, plt: pd.DataFrame, weight: float):
        self.plt, self.weight, self.aal = plt, weight, float(plt["loss"].sum() * weight)
        self.years = np.sort(plt.groupby("period")["loss"].max().to_numpy(float))
        self.most = float(self.years[-1]) if len(self.years) else 0.0

    def exceed(self, xs) -> np.ndarray:
        return (len(self.years) - np.searchsorted(self.years, xs, side="right")) * self.weight

    def _at(self, years: np.ndarray, rp: float) -> float:
        k = int(round(1 / rp / self.weight, 9))
        return float(years[k - 1]) if 1 <= k <= len(years) else 0.0

    def layer(self, t: Layer, rps=RPS) -> dict:
        paid = np.clip(self.plt["loss"] - t.deductible - t.excess, 0, t.limit)
        d = self.plt.assign(paid=paid)[paid > 0]
        years = d.groupby("period")["paid"].agg(["max", "sum"])
        total = np.minimum(years["sum"], t.annual) if t.annual else years["sum"]
        big, tot = np.sort(years["max"].to_numpy())[::-1] * t.share, np.sort(total.to_numpy(float))[::-1] * t.share
        aal = float(tot.sum() * self.weight)
        full = int((years["max"] >= t.limit * (1 - 1e-9)).sum())
        beyond = (len(big) - np.searchsorted(np.sort(years["max"].to_numpy()), np.arange(STEPS) * t.limit / STEPS, side="right")) * self.weight
        ev = d.groupby("eventId").agg(n=("paid", "size"), loss=("loss", "mean"), paid=("paid", "mean")).reset_index()
        return {"aal": aal, "sd": float(np.sqrt(max((tot ** 2).sum() * self.weight - aal ** 2, 0))), "attach": len(years) * self.weight, "exhaust": full * self.weight, "beyond": np.append(beyond, full * self.weight),
                "oep": {r: self._at(big, r) for r in rps}, "aep": {r: self._at(tot, r) for r in rps}, "thin": 0 < len(years) < FEW_YEARS,
                "events": pd.DataFrame({"Event ID": ev["eventId"].astype("int64"), "Annual rate": ev["n"] * self.weight, "Loss before the layer (mean)": ev["loss"], "Expected layer loss": ev["paid"] * t.share})}


def once_in(p: float) -> float:
    return 1 / p if p > 0 else float("nan")


def separate(groups: list) -> bool:
    """Is every group a different peril? Only then can they be put together into 'All perils'."""
    codes = [grp["reads"][0]["code"] or grp["name"] for grp in groups]
    return len(set(codes)) == len(codes)


def ep_frames(before: list, after: Optional[list] = None) -> dict:
    """{peril: frame} of the account's own EP curve, ground up and (when there are terms) after deductibles and sublimits."""
    out = {}
    for name, pick in [*(((ALL, slice(None)),) if len(before) > 1 and separate(before) else ()), *((grp["name"], slice(k, k + 1)) for k, grp in enumerate(before))]:
        curves = {"Before terms": before, **({"After terms": after} if after else {})}
        out[name] = pd.concat([pd.DataFrame({"Return period": CURVE_RPS, "Curve": c, "Loss": account_ep([x["losses"] for x in v[pick]])}) for c, v in curves.items()], ignore_index=True)
    return out


def results(groups: list, layers: list, done: Optional[dict] = None, before: Optional[dict] = None) -> dict:
    """Every layer on every group of losses; done = a dict that remembers what was worked out before; before = the results of the same call without deductibles and
    sublimits, to show beside them. 'All perils' comes first when the groups are different perils: averages add up, and the chance of a loss is that of any of them.
    -> {'table', 'curves': {peril: Return period, Layer, Curve, Loss}, 'events', 'thin': [text]}. No RMS call."""
    rows, curves, events, thin, whole = [], {}, [], [], len(groups) > 1 and separate(groups)
    done = {} if done is None else done

    def add(t, name, r):
        rows.append({"Layer": t.name, "Peril": name, "Average loss": r["aal"], "Rate on line %": r["aal"] / (t.limit * t.share) * 100, "Loss ratio %": r["aal"] / t.premium * 100 if t.premium else np.nan,
                     "Hit, once in (yrs)": once_in(r["attach"]), "Full loss, once in (yrs)": once_in(r["exhaust"]), **{f"1-in-{k}": r["oep"][k] for k in RPS}, "1-in-250 (AEP)": r["aep"].get(250, np.nan), "Volatility (SD)": r["sd"]})
        for c, v in (("OEP", r["oep"]), ("AEP", r["aep"])):
            if v:
                curves.setdefault(name, []).append(pd.DataFrame({"Return period": CURVE_RPS, "Layer": t.name, "Curve": c, "Loss": [v[k] for k in CURVE_RPS]}))
    for t in layers:
        got = []
        for grp in groups:
            key = (grp["name"], replace(t, premium=None))
            if key not in done:
                done[key] = grp["losses"].layer(t, CURVE_RPS)
            got.append(done[key])
        if whole:
            often = -np.log1p(-together([r["beyond"] for r in got]))
            add(t, ALL, {"aal": sum(r["aal"] for r in got), "sd": float(np.sqrt(sum(r["sd"] ** 2 for r in got))), "attach": float(together([r["attach"] for r in got])), "exhaust": float(together([r["exhaust"] for r in got])),
                         "oep": {k: t.share * steps_at(often, k) * t.limit / STEPS for k in CURVE_RPS}, "aep": {}})
        for grp, r in zip(groups, got):
            add(t, grp["name"], r)
            if len(r["events"]):
                e = r["events"].assign(year=lambda x: x["Annual rate"] * x["Expected layer loss"]).sort_values("year", ascending=False).drop(columns="year").head(200)
                e.insert(0, "Layer", t.name)
                e.insert(1, "Peril", grp["name"])
                events.append(e)
            if r["thin"]:
                thin.append(f"{t.name} ({grp['name']}): fewer than {FEW_YEARS} simulated years reach it, so treat as a rough guide.")
    table = pd.DataFrame(rows)
    if not any(t.premium for t in layers):
        table = table.drop(columns="Loss ratio %")
    if before is not None:
        table.insert(3, "Average loss, no terms", before["table"]["Average loss"].to_numpy())
    return {"table": table, "curves": {k: pd.concat(v, ignore_index=True) for k, v in curves.items()}, "events": pd.concat(events, ignore_index=True) if events else pd.DataFrame(), "thin": thin}


# ---------------------------------------------------------------------------------------------- reading the account
def _same(parts: list, value: str) -> bool:
    """Do all the policies hold (nearly) the same losses?"""
    keys = [c for c in ("period", "eventId") if c in parts[0].columns]
    s = [p.set_index(keys)[value] for p in parts]
    return all(len(x) == len(s[0]) and x.index.isin(s[0].index).all() and np.allclose(x.sort_index(), s[0].sort_index(), rtol=0.01) for x in s[1:])


def _aal(d: pd.DataFrame, hd: bool, weight: float) -> float:
    return float(d["loss"].sum() * weight if hd else (d["rate"] * d["mean"]).sum())


def merge(parts: list, hd: bool) -> pd.DataFrame:
    """Losses in the same event added up, the way RMS adds them (sd as fully dependent: the careful side for a layer)."""
    d = pd.concat(parts, ignore_index=True)
    if hd:
        return d.groupby(["period", "eventId"], as_index=False).agg(loss=("loss", "sum"), weight=("weight", "max"))
    return d.groupby("eventId", as_index=False).agg(rate=("rate", "max"), mean=("mean", "sum"), sd=("sd", "sum"), exposed=("exposed", "sum"))


def find_account(df: pd.DataFrame, text: str) -> tuple:
    """-> (rows of the account typed in, '' or what to say). Account number first, then the exact name."""
    want = " ".join(text.split()).casefold()
    for col in ("Account Number", "Account Name"):
        hit = df[df[col].astype(str).str.split().str.join(" ").str.casefold() == want]
        if len(hit):
            return hit, ""
    near = df[df["Account Number"].astype(str).str.casefold().str.contains(want, regex=False) | df["Account Name"].astype(str).str.casefold().str.contains(want, regex=False)]["Account Number"].astype(str)
    return df.iloc[0:0], f"account '{text}' has no loss in this analysis" + (f". Did you mean {', '.join(list(dict.fromkeys(near))[:5])}?" if len(near) else "")


def not_read(analysis_id, why: str) -> dict:
    """What read_one returns, for an analysis that could not be read."""
    return {"Analysis ID": str(analysis_id), "Analysis Name": "", "Peril": "", "Engine": "", "Currency": "", "code": "", "tag": "", "hd": False, "problem": why, "notes": [], "rows": pd.DataFrame(), "weight": 0.0, "aal": None,
            "loc_aal": None, "gross_aal": None, "tiv": None, "route": "", "number": "", "name": "", "sites": pd.DataFrame(), "site_rows": pd.DataFrame(), "site_why": ""}


def read_one(rd, analysis_id, account: str, perspective: str = "GU", say: Callable = lambda f, t: None, by_site: bool = True) -> dict:
    """One analysis -> {'Analysis ID', 'Analysis Name', 'Peril', 'code', 'tag', 'hd', 'Currency', 'problem', 'notes', 'rows', 'weight', 'aal', 'loc_aal', 'gross_aal', 'tiv', 'route', 'number', 'name',
    'sites': the account's locations, 'site_rows': their event losses (empty when RMS has none), 'site_why': why it is empty}."""
    say(0.0, f"Analysis {analysis_id}: reading it")
    meta, why = rd.get_meta_ex(analysis_id)
    out = {"Analysis ID": str(analysis_id), "Analysis Name": g(meta, "analysisName"), "Peril": g(meta, "peril"), "Engine": g(meta, "engineType"), "Currency": g(gobj(meta, "currency"), "currencyCode"), "code": "", "tag": "",
           "hd": False, "problem": "", "notes": [], "rows": pd.DataFrame(), "weight": 0.0, "aal": None, "loc_aal": None, "gross_aal": None, "tiv": None, "route": "", "number": "", "name": "",
           "sites": pd.DataFrame(), "site_rows": pd.DataFrame(), "site_why": ""}

    def stop(text):
        out["problem"] = redact(text, rd.key)
        return out
    if not meta:
        return stop(why)
    if g(meta, "isGroup").lower() == "true" or "group" in out["Engine"].lower():
        return stop("this is a grouped analysis; pick the analyses inside it")
    aid, hd = g(meta, "analysisId") or str(analysis_id), "HD" in out["Engine"].upper()
    out["hd"], out["code"] = hd, L.main_peril_code(meta)
    edm, _how = rd.resolve_edm(meta)
    out["tag"] = L.sub_peril(meta, L.portfolio_of(meta, edm, {}, rd)[0])[0]

    # 1. who the account is, its policies, and RMS's own AAL for it
    persps = list(dict.fromkeys([perspective, "GR"]))
    r = account_aal(rd, [{"analysis_id": aid, "perspectives": persps}], progress=lambda f, t: say(0.6 * f, t), combine=False, check_totals=False)
    acc, col = r["df"], L.total_label(perspective)
    if len(acc) == 0 or col not in acc.columns:
        return stop("there is no location AAL to find the account with" + (f" ({r['log']['Status'].iloc[0]})" if len(r["log"]) else ""))
    acc = acc[acc["Account ID"].ne("") & (acc[col] > 0)]
    mine, said = find_account(acc, account)
    if mine.empty:
        return stop(said)
    out.update(number=str(mine["Account Number"].iloc[0]), name=str(mine["Account Name"].iloc[0]), loc_aal=float(mine[col].sum()), tiv=float(pd.to_numeric(mine["TIV"], errors="coerce").sum()))
    if L.total_label("GR") in mine.columns:
        v = pd.to_numeric(mine[L.total_label("GR")], errors="coerce")
        out["gross_aal"] = float(v.sum()) if v.notna().any() else None
    pol = r["policies"]
    policies = pol[pol["Policy ID"].ne("")].groupby("Account ID")["Policy ID"].agg(list).to_dict() if len(pol) else {}

    # 2. its event losses
    say(0.65, f"Analysis {aid}: finding the account's event losses")
    reader, ids = Reader(rd, aid, hd, perspective, policies), list(mine["Account ID"])
    rtype, rid = rd.exposure_resource(meta)
    ref = rd.http.get(f"{reader._url(rtype, rid)}&limit=5&offset=0", rd.key)
    ref_fig = figures("events", [x for x in as_list(ref.json()) if isinstance(x, dict)]) if ref.status == 200 else ()
    why = reader.choose((ids[:1] + [a for a in acc["Account ID"] if a not in ids])[:3], ref_fig)
    if why:
        return stop(f"no event losses by account or policy. Rerun it with an output profile that saves policy-level loss tables. RMS answered - {why}")
    out["route"], tidy, parts = ROUTES[reader.route], tidy_plt if hd else tidy_elt, []
    for a in ids:
        rows, err = reader.read(a)
        if err:
            return stop(f"the account's event losses could not be read in full ({err})")
        parts += [t for t in (tidy(x) for x in reader.split(a, rows).values()) if len(t)] if len(rows) else []
    if not parts:
        return stop("RMS sent no event losses for this account")

    # 3. simulated years, then: are several policies' losses to be added, or the same loss held several times?
    if hd:
        w = pd.concat(parts)["weight"].dropna()
        if len(w) and 0 < w.iloc[0] < 0.1 and w.max() - w.min() <= 1e-6 * w.max():
            out["weight"] = float(w.iloc[0])
        else:
            years = rd.plt(g(meta, "appAnalysisId") or aid, perspective, max_rows=1000)["simulation_periods"]
            if not years:
                return stop("RMS gave neither the number of simulated years nor one weight per year, so nothing can be put on a yearly basis")
            out["weight"] = 1.0 / years
    rows, loc = merge(parts, hd), out["loc_aal"]
    if len(parts) > 1 and _same(parts, "loss" if hd else "mean") and (perspective == "GU" or abs(_aal(parts[0], hd, out["weight"]) - loc) < abs(_aal(rows, hd, out["weight"]) - loc)):
        rows = parts[0]
        out["notes"].append(f"RMS holds the same loss under each of the account's {len(parts)} policies, so it was counted once.")
    elif len(parts) > 1:
        out["notes"].append(f"{len(parts)} policies added up. If they are layers on the same buildings, the loss is counted twice.")
    out["rows"], out["aal"] = rows, _aal(rows, hd, out["weight"])
    if loc and abs(out["aal"] / loc - 1) * 100 > TIE_PCT:
        out["notes"].append(f"The event losses average {out['aal']:,.0f} a year, but RMS's location AAL for this account is {loc:,.0f}. Check why before using these figures.")

    # 4. the sites, for deductibles in % of a site's value and sublimits by state
    from .terms import read_sites, site_table                                 # terms.py builds on this file
    out["sites"], out["site_why"] = site_table(r["locations"], ids, L.aal_columns(r["locations"][[c for c in r["locations"].columns if not c.endswith("AAL (GR)") or perspective == "GR"]])), "the losses by site were not read"
    if by_site and len(out["sites"]) > 1:
        out["site_rows"], out["site_why"] = read_sites(rd, reader, out["sites"], hd, ref_fig, out["aal"], out["weight"], lambda f, t: say(0.7 + 0.3 * f, f"Analysis {aid}: {t}"))
    say(1.0, f"Analysis {aid}: done")
    return out


def group(reads: list, together: bool = True) -> tuple:
    """Fire following joins its earthquake, surge its windstorm, event by event. -> ([{'name', 'losses', 'reads'}], [note])."""
    good, notes, out, used = [r for r in reads if not r["problem"]], [], [], set()
    for sub in [r for r in good if r["tag"]] if together else []:
        main = [r for r in good if not r["tag"] and r["code"] == sub["code"]]
        what = L.SUBPERILS[sub["tag"]]
        if len(main) != 1:
            notes.append(f"{what} ({sub['Analysis ID']}) is shown on its own, because " + (f"{len(main)} main analyses were picked and it is not clear which it belongs to." if main else "its main analysis was not picked or not read."))
            continue
        m = main[0]
        if m["hd"] != sub["hd"] or m["Currency"] != sub["Currency"] or abs(m["weight"] - sub["weight"]) > 1e-9:
            notes.append(f"{what} ({sub['Analysis ID']}) has a different engine, currency or number of simulated years from {m['Analysis ID']}, so it could not be added to it.")
            continue
        key = ["period", "eventId"] if m["hd"] else ["eventId"]
        known = pd.MultiIndex.from_frame(sub["rows"][key]).isin(pd.MultiIndex.from_frame(m["rows"][key]))
        size = sub["rows"]["loss" if m["hd"] else "mean"]
        if size[known].sum() < 0.5 * size.sum():
            notes.append(f"Less than half of the {what} loss ({sub['Analysis ID']}) is in events {m['Analysis ID']} has. Check they come from the same event set.")
        m.setdefault("with", []).append(sub)
        used.add(id(sub))
    for r in good:
        if id(r) not in used:
            subs = r.pop("with", [])
            rows = merge([r["rows"], *(s["rows"] for s in subs)], r["hd"]) if subs else r["rows"]
            label = " + ".join([r["Peril"] or f"Analysis {r['Analysis ID']}", *(L.SUBPERILS[s["tag"]] for s in subs)]) + (f" ({L.SUBPERILS[r['tag']]} only)" if r["tag"] else "")
            if any(o["name"] == label for o in out) or sum((x["Peril"], x["tag"]) == (r["Peril"], r["tag"]) for x in good) > 1:
                label += f" {r['Analysis ID']}"
            out.append({"name": label, "losses": HdLosses(rows, r["weight"]) if r["hd"] else DlmLosses(rows), "reads": [r, *subs]})
    return out, notes


def checks_frame(reads: list, perspective: str) -> pd.DataFrame:
    return pd.DataFrame([{"Analysis ID": r["Analysis ID"], "Analysis Name": r["Analysis Name"], "Peril": " ".join(x for x in (r["Peril"], r["tag"]) if x), "Engine": r["Engine"], "Currency": r["Currency"],
                          f"AAL from the events ({perspective})": r["aal"], f"RMS location AAL ({perspective})": r["loc_aal"], "RMS gross AAL (policy as it is in RMS)": r["gross_aal"],
                          "Events": len(r["rows"]) if len(r["rows"]) else None, "Read": r["route"], "Notes": " ".join([r["problem"]] * bool(r["problem"]) + r["notes"])} for r in reads])
