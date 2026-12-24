"""The faster paths give the same answers: Excel files, reading several analyses at once, shared reads."""
import io
import threading
import time

import numpy as np
import pandas as pd
import pytest
from test_accaal import EQWS, FakeHttp, edm, pol

from rmsc import exports
from rmsc import locaal as L
from rmsc.riskdata import LOCATIONS, RiskData


def table(n):
    g = np.random.default_rng(1)
    return pd.DataFrame({"Name": [f"A&B <{i}> \u00e9 'x'" for i in range(n)], "Formula": ["=1+1", "-2", None, "ok"] * (n // 4), "Loss": np.where(np.arange(n) % 7, g.normal(size=n) * 1e6, np.nan),
                         "Count": np.arange(n), "Flag": np.arange(n) % 2 == 0, "Mixed": [1, "two", None, 3.5] * (n // 4), "Odd": ["a\x01b", " lead", "line\nbreak", ""] * (n // 4)})


@pytest.mark.parametrize("n", [8, 4000])
def test_excel_holds_what_the_table_holds(n):
    d = table(n)
    data = exports.xlsx_bytes({"Main": d, "None": None, "Main2": d.head(4), "Dates": pd.DataFrame({"When": pd.to_datetime(["2026-12-24 10:00", None])}), "Blank": pd.DataFrame(columns=["x"])})
    got = pd.read_excel(io.BytesIO(data), sheet_name=None)
    assert list(got) == ["Main", "Main2", "Dates", "Blank"] and len(got["Main"]) == n and list(got["Main"].columns) == list(d.columns)
    m = got["Main"]
    assert m["Name"].tolist() == d["Name"].tolist() and np.allclose(m["Loss"], d["Loss"], equal_nan=True) and m["Count"].tolist() == d["Count"].tolist() and m["Flag"].tolist() == d["Flag"].tolist()
    assert m["Formula"].head(4).tolist()[:2] == ["'=1+1", "'-2"] and pd.isna(m["Formula"][2]) and m["Mixed"].head(4).tolist()[:2] == [1, "two"] and m["Odd"][1:3].tolist() == [" lead", "line\nbreak"]
    assert got["Dates"]["When"][0] == pd.Timestamp("2026-12-24 10:00")


def test_the_quick_and_the_plain_writer_agree(monkeypatch):
    d = table(3000)
    fast = pd.read_excel(io.BytesIO(exports.xlsx_bytes({"a": d})))
    monkeypatch.setattr(exports, "BIG_TABLE", 10 ** 9)
    d["Odd"] = d["Odd"].str.replace("\x01", "")
    pd.testing.assert_frame_equal(fast, pd.read_excel(io.BytesIO(exports.xlsx_bytes({"a": d}))))


def test_once_runs_once():
    rd, n = RiskData(FakeHttp({}, {}), "h", "k" * 20, "rg"), []

    def slow():
        n.append(1)
        time.sleep(.05)
        return 7
    got = []
    ts = [threading.Thread(target=lambda: got.append(rd.once(("a",), slow))) for _ in range(8)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert got == [7] * 8 and len(n) == 1


def test_reading_ahead_changes_nothing():
    def go(ahead):
        LOCATIONS.forget()
        rd = RiskData(FakeHttp(EQWS, {"1": edm([pol(1, 10, "POL-7", "EQ", 60)])}), "h", "k" * 20, "rg")
        if not ahead:
            rd.look_ahead = lambda *a: None
        df, log = L.location_aal_by_peril(rd, [{"analysis_id": a, "perspectives": ["GR"]} for a in ("1", "2")])
        assert not rd._ahead
        return df, log.drop(columns=["Seconds"])
    for a, b in zip(go(True), go(False)):
        pd.testing.assert_frame_equal(a, b)
