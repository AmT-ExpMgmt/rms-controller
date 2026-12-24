"""Hexagons and accumulation, checked against brute force."""
import numpy as np
import pandas as pd
import pytest

from rmsc import hexmap as H

COL = "Total AAL (GR)"


def book(n=1500, seed=1):
    g = np.random.default_rng(seed)
    c = g.integers(0, 6, n)
    return pd.DataFrame({"Latitude": np.array([25.8, 29.8, 34, 40.7, 61.2, 47.6])[c] + g.normal(0, .02, n), "Longitude": np.array([-80.2, -95.4, -118.2, -74, -149.9, -122.3])[c] + g.normal(0, .02, n),
                         "TIV": g.lognormal(14, 1, n), "Geo Resolution Code": g.choice(["1", "2", "5"], n), "EDM Name": "E", "Account ID": g.integers(1, 50, n).astype(str), "City": "C" + pd.Series(c).astype(str),
                         "State": "S", COL: g.lognormal(6, 1, n)})


def test_hexagons_keep_every_dollar():
    d = H.located(book(), [COL])
    for res in H.H3_RES:
        h = H.hexagons(d, [COL], res)
        assert h["TIV"].sum() == pytest.approx(d["TIV"].sum()) and h[COL].sum() == pytest.approx(d[COL].sum()) and h["Locations"].sum() == len(d) and h["Hexagon"].is_unique
    assert H.auto_res(d["lat"], d["lon"]) == 4
    assert H.cell_ids([37.7752702151959], [-122.418307270836], 9)[0] == "8928308280fffff"            # the cell in Uber's own documentation


@pytest.mark.parametrize("radius", [0.25, 1.0, 5.0])
def test_circles_match_brute_force_and_do_not_overlap(radius):
    d = H.located(book(), [COL])
    xyz = H._unit(d["lat"], d["lon"])
    dist = np.sqrt(((xyz[:, None] - xyz[None]) ** 2).sum(-1))
    near = dist <= H._chord(radius)
    assert H._circle_sums(xyz, d["TIV"].to_numpy(), radius)[0] == pytest.approx(near @ d["TIV"].to_numpy())
    a = H.accumulate(d, radius, COL)
    assert a["TIV"].iloc[0] == pytest.approx((near @ d["TIV"].to_numpy()).max()) and a["TIV"].is_monotonic_decreasing
    c = H._unit(a["lat"], a["lon"])
    gap = np.sqrt(((c[:, None] - c[None]) ** 2).sum(-1)) + np.eye(len(c)) * 9
    assert gap.min() >= H._chord(2 * radius) - 1e-12


def test_thinned_search_is_close_and_never_too_big():
    d = H.located(book(), [COL])
    xyz, w = H._unit(d["lat"], d["lon"]), d["TIV"].to_numpy()
    full, a = H._circle_sums(xyz, w, 5.0)
    few, b = H._circle_sums(xyz, w, 5.0, max_pairs=1)
    assert not a and b and (few >= 0).sum() < len(d) and few[few >= 0] == pytest.approx(full[few >= 0]) and few.max() > 0.97 * full.max()


def test_bad_coordinates_and_coarse_points():
    b = book(6).astype({"Latitude": object})
    b.loc[0, ["Latitude", "Longitude"]] = 0
    b.loc[1, "Latitude"] = ""
    d = H.located(b, [COL])
    assert len(d) == 4 and (H.accumulate(d, 1, COL, exclude_coarse=True)["% coarse geocode"] == 0).all()
    assert H.accumulate(d.iloc[:0], 1, COL).empty and H.hexagons(d.iloc[:0], [COL], 6).empty


def test_stacked_buildings_are_one_site():
    d = H.located(pd.concat([book(3)] * 4), [COL])
    a = H.accumulate(d, 0.2, COL)
    assert a["Locations"].sum() == 12 and a["TIV"].sum() == pytest.approx(d["TIV"].sum())


def test_screen():
    from pathlib import Path

    from streamlit.testing.v1 import AppTest
    here = Path(__file__).resolve().parent
    at = AppTest.from_string(f"""
import sys
sys.path[:0] = [{str(here.parent)!r}, {str(here)!r}]
import test_report as T
from rmsc.ui import p_hexmap
class Conn:
    host, risk_key, li_key = "h", "k" * 20, ""
    def risk(self): return T.rms()
p_hexmap.render(Conn(), ["1", "2"])
""", default_timeout=60).run()
    at.button(key="lhx_go").click().run()
    assert not at.exception and not at.error, at.exception
    at.selectbox(key="lhx_metric").select("Loss rate % TIV").run()
    at.select_slider(key="lhx_res").set_value(7).run()
    at.selectbox(key="lhx_radius").select("5 miles").run()
    at.checkbox(key="lhx_skip").check().run()
    assert not at.exception and not at.error, at.exception
