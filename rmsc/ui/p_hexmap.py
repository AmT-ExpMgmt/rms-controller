"""Hexagon map and accumulation (a view of the Losses screen)."""
from __future__ import annotations

import html

import numpy as np
import pandas as pd
import streamlit as st

from .. import exports
from .. import hexmap as H
from .. import locaal as L
from ..charts import fmt_money
from . import common as C
from .p_insight import _bad, _start, _table

ss = st.session_state
RAMP = ["#9dc8f7", "#6aabf1", "#338ced", "#2370cd", "#1757ac", "#0e3d7e"]                   # light to dark, one blue: the EDW dashboard's


def _colours(v: pd.Series, scale: str) -> list:
    v = pd.to_numeric(v, errors="coerce").clip(lower=0).fillna(0)
    t = (v.rank(pct=True) if scale == "Rank" else np.sqrt(v / (float(v.max()) or 1.0))).to_numpy()
    stops = np.array([[int(h[i:i + 2], 16) for i in (1, 3, 5)] for h in RAMP], float)
    rgb = np.stack([np.interp(t, np.linspace(0, 1, len(stops)), stops[:, k]) for k in range(3)], axis=1)
    return [[*map(int, r), 215] for r in rgb]


def _deck(layers: list, d: pd.DataFrame, tip: str) -> None:
    import pydeck as pdk
    lat, lon = d["lat"], d["lon"]
    view = pdk.ViewState(latitude=float((lat.quantile(.03) + lat.quantile(.97)) / 2), longitude=float((lon.quantile(.03) + lon.quantile(.97)) / 2),
                         zoom=float(np.clip(np.log2(360 / max(lon.quantile(.97) - lon.quantile(.03), (lat.quantile(.97) - lat.quantile(.03)) * 1.6, .02)) - .3, 2.5, 14)))
    st.pydeck_chart(pdk.Deck(layers=layers, initial_view_state=view, map_provider="carto", map_style="light", tooltip={"html": tip, "style": {"backgroundColor": "#00183E", "color": "white"}}), height=560)


def render(conn: C.Conn, ids: list) -> None:
    persp = st.columns([1, 3])[0].selectbox("Perspective", ["GR", "GU"], key="lhx_persp")
    if _start(conn, ids, "Draw the map", "lhx_go"):
        bar = st.progress(0.0, text="Starting...")
        loc, log = L.location_aal_by_peril(conn.risk(), [{"analysis_id": i, "perspectives": [persp]} for i in ids], progress=lambda f, t: bar.progress(min(f, 1.0), text=t))
        bar.empty()
        loc, _n = L.zero_fill_aal(loc)
        loc, _made = L.add_total_aal(loc)
        cols = L.aal_columns(loc) + ([L.total_label(persp)] if L.total_label(persp) in loc else [])
        ss["lhx_result"] = {"d": H.located(loc, cols) if len(loc) else pd.DataFrame(), "n": len(loc), "cols": cols, "log": log, "ids": ids}
    held = ss.get("lhx_result")
    if not held:
        return
    _bad(held["log"])
    d, cols = held["d"], held["cols"]
    if d.empty:
        st.info("No location with an AAL has usable coordinates, so there is nothing to map.")
        return
    if len(d) < held["n"]:
        st.caption(f"{held['n'] - len(d):,} of {held['n']:,} locations have no usable coordinates and are not shown.")
    total = cols[-1]
    hexes, circles = st.tabs(["Hexagons", "Accumulation"])
    with hexes:
        h = _hexagons(d, cols, total)
    with circles:
        acc, radius = _circles(d, total)
    key = (id(held), len(h) if h is not None else 0, h.columns.size if h is not None else 0, str(h["Hexagon"].iloc[0]) if h is not None and len(h) else "", radius, len(acc))
    if ss.get("lhx_files_key") != key:                                                       # built once per result and setting, not on every click
        ss["lhx_files_key"], ss["lhx_files"] = key, {f"hexagons_and_accumulation_{exports.stamp()}.xlsx": exports.xlsx_bytes({"Hexagons": h, f"Accumulation {radius}": acc})}
    C.downloads("Hexagon map", "map", ss["lhx_files"], {"analyses": held["ids"]}, key="lhx_dl")


def _hexagons(d: pd.DataFrame, cols: list, total: str):
    if not H.HAS_H3:
        st.error("The h3 package is not installed on this server, so hexagons cannot be drawn. It is in requirements.txt; redeploy to install it. Accumulation works without it.")
        return None
    a, b, c = st.columns([1.4, 1.4, 1.2])
    metric = a.selectbox("Colour by", [total, "TIV", "Loss rate % TIV", "Locations", "% coarse geocode", *[x for x in cols if x != total]], key="lhx_metric")
    auto = H.auto_res(d["lat"], d["lon"])
    res = b.select_slider("Hexagon size", options=[0, *H.H3_RES], value=0, key="lhx_res", format_func=lambda r: f"Auto, {H.H3_RES[auto]}" if r == 0 else f"H{r}, {H.H3_RES[r]}") or auto
    scale = c.selectbox("Shading", ["Rank", "Size"], key="lhx_scale", help="Rank: each shade holds the same number of hexagons, so small ones still show. Size: shade follows the amount.")
    h = H.hexagons(d, cols, res)
    import pydeck as pdk
    show = pd.DataFrame({"hex": h["Hexagon"], "colour": _colours(h[metric], scale), "place": h["Place"].map(html.escape), "tiv": h["TIV"].map(fmt_money), "aal": h[total].map(fmt_money),
                         "rate": h["Loss rate % TIV"].map(lambda v: f"{v:.3f}%" if v == v else "-"), "n": h["Locations"].map("{:,}".format), "acc": h["Accounts"].map("{:,}".format)})
    _deck([pdk.Layer("H3HexagonLayer", show, get_hexagon="hex", get_fill_color="colour", extruded=False, stroked=True, get_line_color=[255, 255, 255, 160], line_width_min_pixels=0.5, pickable=True,
                     auto_highlight=True)], d, "<b>{place}</b><br/>AAL {aal}, loss rate {rate}<br/>TIV {tiv}<br/>{n} locations, {acc} accounts")
    st.caption(f"{len(h):,} Uber H3 hexagons at H{res} ({H.H3_RES[res]}), coloured by {metric}, light to dark. Point at one for its figures.")
    _table(h.sort_values(metric, ascending=False, kind="mergesort"), height=320)
    return h


def _circles(d: pd.DataFrame, total: str) -> tuple:
    a, b = st.columns([1, 2])
    radius = a.selectbox("Radius", list(H.RADII), index=1, key="lhx_radius")
    skip = b.checkbox("Leave out locations geocoded only to an area (postcode, city or worse)", key="lhx_skip", help="Many addresses placed on one postcode centre look like an accumulation and are not.")
    held = ss["lhx_result"].setdefault("circles", {})                                        # each radius is worked out once per result
    if (radius, skip) not in held:
        with st.spinner("Finding the largest accumulations..."):
            held[radius, skip] = H.accumulate(d, H.RADII[radius], total, 20, skip)
    acc = held[radius, skip]
    if acc.empty:
        st.info("No location is left to add up.")
        return acc, radius
    import pydeck as pdk
    show = pd.DataFrame({"lat": acc["lat"], "lon": acc["lon"], "place": acc["Place"].map(html.escape), "rank": acc["Rank"].astype(str), "tiv": acc["TIV"].map(fmt_money), "n": acc["Locations"].map("{:,}".format)})
    _deck([pdk.Layer("ScatterplotLayer", show, get_position="[lon, lat]", get_radius=H.RADII[radius] * 1000, radius_min_pixels=7, get_fill_color=[23, 87, 172, 120], stroked=True,
                     get_line_color=[14, 61, 126], line_width_min_pixels=1.5, pickable=True)], acc if len(acc) > 1 else d, "<b>{rank}. {place}</b><br/>TIV {tiv}<br/>{n} locations")
    st.caption(f"The 20 largest circles of {radius} that do not overlap, each centred on a location. A high '% coarse geocode' means the accumulation may not be real."
               + (" There are too many buildings close together to try each one as a centre, so a circle can be off by up to a twentieth of the radius." if acc.attrs.get("thinned") else ""))
    _table(acc.drop(columns=["lat", "lon"]))
    return acc, radius
