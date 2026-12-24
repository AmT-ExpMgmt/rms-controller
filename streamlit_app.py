#!/usr/bin/env python
"""RMS Controller - geocode, hazard, import, list, delete, results and ELT for the RMS / Intelligent Risk Platform, in one app.

Keys come from environment variables (Posit Connect: the Vars tab):  LI_API_KEY, RISKDATA_API_KEY  (and optionally RMS_HOST,
RC_SAVE_DIR, RC_VERIFY_SSL). No key is shown, logged, saved or exported.

Each screen lives in rmsc/ui/p_*.py and is imported on its own, so a problem in one screen never takes down the others.
"""
import html
import importlib
import sys
import traceback
from pathlib import Path

ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import streamlit as st  # noqa: E402

from rmsc import APP_NAME, APP_VERSION  # noqa: E402
from rmsc.ui.style import CSS  # noqa: E402

st.set_page_config(page_title=APP_NAME, page_icon=":material/travel_explore:", layout="wide", initial_sidebar_state="collapsed")

st.markdown(f"<style>{CSS}</style>", unsafe_allow_html=True)

PAGES = [
    ("1  Geocoder", "p_geocode"),
    ("2  Hazards", "p_hazard"),
    ("3  Import", "p_import"),
    ("4  EDMs and analyses", "p_lists"),
    ("5  Bulk delete", "p_delete"),
    ("6  Losses", "p_losses"),
    ("7  Results", "p_results"),
    ("8  PLT, ELT, Remetica", "p_plt"),
    ("9  Saved files", "p_saved"),
    ("10  Running Analysis", "p_run"),
    ("11  Exposure report", "p_report"),
]
LABELS = [p[0] for p in PAGES]
ss = st.session_state

top = st.empty()


def masthead(conn=None) -> None:
    """The header: the wordmark, then the host and whether each key is ready (read from the connection panel below it)."""
    def lamp(name, key):
        state = ("on", "ready") if key else ("off", "not set")
        return f'<span><i class="lamp {state[0]}"></i>{name} <b>{state[1]}</b></span>'
    status = ""
    if conn is not None:
        status = (lamp("Location Intelligence", conn.li_key) + lamp("Risk Data", conn.risk_key)
                  + f'<span><b>{html.escape(conn.host or "no host set")}</b></span>')
    top.markdown(f'<div class="mast"><div class="wm"><b>RMS</b> Controller</div><div class="sp"></div><div class="st">{status}'
                 f'<span class="ver">v{APP_VERSION}</span></div></div>', unsafe_allow_html=True)


masthead()

try:
    from rmsc.ui import common as C
    conn = C.connection_panel()
    masthead(conn)
except Exception as exc:                                                      # noqa: BLE001
    if exc.__class__.__module__.startswith("streamlit"):
        raise
    st.error("The app could not start its connection panel.")
    st.code("".join(traceback.format_exception_only(type(exc), exc)) + "\n" + "".join(traceback.format_exc().splitlines(True)[-6:]), language=None)
    st.stop()

if hasattr(st, "segmented_control"):
    pick = st.segmented_control("Screen", LABELS, default=LABELS[0], key="page", label_visibility="collapsed")
else:
    pick = st.radio("Screen", LABELS, horizontal=True, key="page", label_visibility="collapsed")
if pick is None:                                   # clicking the active segment clears it - go back to the last one
    pick = ss.get("_last_page", LABELS[0])
ss["_last_page"] = pick
module = dict(PAGES)[pick]

try:
    mod = importlib.import_module(f"rmsc.ui.{module}")
except Exception:                                                             # noqa: BLE001
    st.error(f"The '{pick.strip()}' screen could not be loaded; the other screens are unaffected.")
    st.code("".join(traceback.format_exc().splitlines(True)[-8:]), language=None)
    st.stop()

try:
    with st.container(key=f"scr_{module}"):                                   # its name is what the change-of-screen movement hangs on (style.py)
        mod.render(conn)
except Exception as exc:                                                      # noqa: BLE001
    if exc.__class__.__module__.startswith("streamlit"):
        raise                                                                 # Streamlit's own reruns / stops
    st.error(f"The '{pick.strip()}' screen hit an error. Your inputs are still on screen; nothing was changed in RMS by this error.")
    st.code("".join(traceback.format_exception_only(type(exc), exc)) + "\n" + "".join(traceback.format_exc().splitlines(True)[-10:]), language=None)
