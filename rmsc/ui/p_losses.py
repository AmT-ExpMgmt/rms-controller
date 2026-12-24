"""6 - Losses: every view of the same losses, on one screen with one choice of analyses."""
from __future__ import annotations

from functools import partial

import streamlit as st

from . import common as C
from . import p_accaal, p_hexmap, p_insight, p_layer, p_locaal, p_tail

# view: (what draws it, what it shows, how to read it)
VIEWS = {
    "AAL by location": (p_locaal.render, "The average loss per year at every location, with its address and TIV.",
                        "AAL is the long-run average cost per year. Sort by loss rate (AAL / TIV) to find locations that are risky for their size, and by AAL to find the ones that cost the most."),
    "Hexagon map": (p_hexmap.render, "AAL, TIV and loss rate on Uber H3 hexagons, and the largest accumulations within a radius.",
                    "Colour by AAL to see where the losses are, or by loss rate to see where the risk is high for the money insured. Accumulation finds the most TIV one event could hit at once."),
    "AAL by policy / account": (p_accaal.render, "The same AAL added up per account, with its policy numbers and blanket premium.",
                                "AAL % of premium is the part of the premium the average cat loss uses up. Pick every peril first: the premium covers them all."),
    "PML by account": (partial(p_tail.render, by="account"), "How much each account adds to the portfolio's loss at the return period you type.",
                       "An account can have a small AAL and still drive the 1-in-250, because its loss comes in the same events as everyone else's. The contributions add up; standalone PMLs do not."),
    "TVaR by policy": (partial(p_tail.render, by="policy"), "How much each policy adds to the average loss beyond the return period you type.",
                       "TVaR looks at the whole tail, not one point, so it is the steadier basis for capital. Low diversification means the policy's bad years are also the portfolio's bad years."),
    "Dynamic layer": (p_layer.render, "Type any layer, such as 15m xs 10m, and see what one account would cost it.",
                      "The account's ground-up losses are read from RMS once, event by event. Layers are then applied here, so changing one is instant and needs no new RMS run."),
    "EP by state": (p_insight.state, "Loss at each return period for every state, with its AAL and TIV.",
                    "Shows which states drive the big losses, not just the average ones. State PMLs do not add up to the portfolio's, because a bad year in Florida is rarely a bad year in California."),
    "Rate adequacy": (p_insight.rate, "The premium each account should pay for its cat risk, against what it does pay.",
                      "Technical premium = AAL plus a load for volatility, grossed up for expenses, other losses and margin. Below 100% of technical means the premium does not cover the risk at your loads."),
    "Data quality": (p_insight.quality, "How much of the AAL rests on poor location data.",
                     "Counts AAL, not just locations: ten vague addresses with a big AAL matter more than a thousand with none. Unknown data makes RMS use averages, so the AAL there can be too high or too low."),
    "Change": (p_insight.change, "What moved the AAL between two analyses, such as Q2 and Q3.",
               "Splits the change into lost accounts, new accounts, exposure (TIV growth) and risk and rate (everything else: location mix, policy terms, better data or a new model version)."),
}


def render(conn: C.Conn) -> None:
    C.title("Losses", "Pick analyses once, then look at them in different ways.")
    ids = C.pick_analyses(conn, "ls")
    view = st.radio("Show", list(VIEWS), horizontal=True, key="ls_view")
    draw, what, how = VIEWS[view]
    C.section(view)
    st.markdown(f"**{what}** {how}")
    draw(conn, ids)
