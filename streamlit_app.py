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

st.set_page_config(page_title=APP_NAME, page_icon=":material/travel_explore:", layout="wide", initial_sidebar_state="collapsed")

APP_CSS = """
/* Tokens: navy for actions and structure, gold only for the wordmark and the active tab, green / amber / red only for status. */
.stApp { --ink:#1B2633; --navy:#14304D; --night:#0E2236; --gold:#B7791F; --mist:#F2F4F7; --rule:#D9DEE5; --muted:#5B6676;
         --ok:#2E7D5B; --warn:#B7791F; --bad:#B23A48; }
.stApp, .stApp p, .stApp label, .stApp input, .stApp textarea, .stApp button, .stApp li, .stApp td, .stApp th,
.stApp h1, .stApp h2, .stApp h3, .stApp h4 { font-family: "Segoe UI Variable Text", "Segoe UI", -apple-system, "Helvetica Neue", Arial, sans-serif; }
#MainMenu, footer, [data-testid="stDecoration"], [data-testid="stStatusWidget"], [data-testid="stToolbar"] { display:none !important; }
header[data-testid="stHeader"] { background: transparent; height: 0; }
[data-testid="stSidebar"], [data-testid="stSidebarCollapsedControl"], [data-testid="stExpandSidebarButton"] { display:none !important; }
.block-container { max-width: 1320px; padding-top: 1.25rem; padding-bottom: 5rem; }
h1, h2, h3, h4 { letter-spacing: -0.01em; font-weight: 650; color: var(--ink); }
[data-testid="stWidgetLabel"] p { font-size: .82rem; font-weight: 600; color: var(--ink); }
:focus-visible { outline: 2px solid var(--gold) !important; outline-offset: 2px; }

/* Buttons: navy is the only action colour */
[data-testid^="stBaseButton-primary"] { background: var(--navy); border: 1px solid var(--navy); border-radius: 6px; }
[data-testid^="stBaseButton-primary"] p, [data-testid^="stBaseButton-primary"] span { color: #fff !important; font-weight: 600; }
[data-testid^="stBaseButton-primary"]:hover { background: #1F4A75; border-color: #1F4A75; }
[data-testid^="stBaseButton-primary"]:disabled { background: rgba(20,48,77,.35); border-color: transparent; }
[data-testid^="stBaseButton-secondary"] { border-radius: 6px; border: 1px solid var(--rule); }
[data-testid^="stBaseButton-secondary"]:hover { border-color: var(--navy); color: var(--navy); }
div[data-testid="stExpander"] { border: 1px solid var(--rule); border-radius: 6px; }
div[data-testid="stExpander"] details { border: none; }
div[data-testid="stExpander"] summary p { font-weight: 600; font-size: .9rem; }

/* The control strip: what the app is connected to, always in view */
.strip { display:flex; align-items:center; gap: 28px; flex-wrap: wrap; background: var(--night); color: #E8EDF3;
         border-radius: 8px; padding: 14px 22px; margin-bottom: 12px; }
.strip .wm { font-size: 1.3rem; font-weight: 750; letter-spacing: .01em; color: #fff; white-space: nowrap; }
.strip .wm i { font-style: normal; color: var(--gold); }
.strip .st { display:flex; gap: 22px; flex-wrap: wrap; flex: 1; font-size: .82rem; }
.strip .st span { display:inline-flex; align-items:center; gap: 7px; white-space: nowrap; color: #B9C4D1; }
.strip .st b { font-weight: 600; color: #fff; }
.strip .lamp { width: 8px; height: 8px; border-radius: 50%; background: #6B7A8C; }
.strip .lamp.on { background: #4CC38A; box-shadow: 0 0 0 3px rgba(76,195,138,.18); }
.strip .lamp.off { background: #E0A23A; box-shadow: 0 0 0 3px rgba(224,162,58,.18); }
.strip .ver { font-size: .75rem; color: #8293A6; font-variant-numeric: tabular-nums; }

/* Screen tabs: one row, the active screen underlined in gold (scoped to the screen picker only) */
.st-key-page { width: 100% !important; }
.st-key-page [data-testid="stButtonGroup"] { border-bottom: 1px solid var(--rule); margin: 4px 0 2px; width: 100%; }
.st-key-page [role="radiogroup"] { gap: 0 !important; flex-wrap: wrap; }
.st-key-page button { background: transparent !important; border: none !important; border-radius: 0 !important; box-shadow: none !important;
    padding: 10px 11px 8px !important; min-height: 0 !important; border-bottom: 3px solid transparent !important; margin-bottom: -1px; }
.st-key-page button p { color: var(--muted) !important; font-size: .86rem; font-weight: 500; }
.st-key-page button:hover p { color: var(--navy) !important; }
.st-key-page button[aria-checked="true"], .st-key-page [data-testid="stBaseButton-segmented_controlActive"] { border-bottom-color: var(--gold) !important; }
.st-key-page button[aria-checked="true"] p, .st-key-page [data-testid="stBaseButton-segmented_controlActive"] p { color: var(--navy) !important; font-weight: 700; }

/* Page furniture */
.pg-title { font-size: 1.75rem; font-weight: 700; letter-spacing: -.02em; color: var(--ink); margin: 18px 0 4px; }
.pg-sub { font-size: .95rem; color: var(--muted); margin-bottom: 18px; max-width: 96ch; line-height: 1.5; }
.h-sec { font-size: 1.02rem; font-weight: 650; color: var(--ink); margin: 26px 0 10px; padding-bottom: 6px; border-bottom: 1px solid var(--rule); }
.kpis { display:flex; gap:12px; flex-wrap:wrap; margin: 8px 0 14px; }
.kpi { flex: 1 1 150px; background: var(--mist); border-left: 3px solid var(--navy); border-radius: 4px; padding: 10px 14px; }
.kpi .kl { font-size: .8rem; font-weight: 600; color: var(--muted); }
.kpi .kv { font-size: 1.45rem; font-weight: 700; line-height: 1.25; color: var(--ink); font-variant-numeric: tabular-nums; }
.kpi .kc { font-size: .76rem; color: var(--muted); }
[data-testid="stDataFrame"], [data-testid="stTable"] { font-variant-numeric: tabular-nums; }

/* Step tracker (import, running analysis) */
.trk { border: 1px solid var(--rule); border-radius: 8px; padding: 6px 18px; margin: 8px 0 12px; }
.trk-row { display:flex; align-items:center; gap:14px; padding: 10px 0; border-bottom: 1px solid #EEF1F4; }
.trk-row:last-child { border-bottom: none; }
.trk-row .dot { width: 14px; height: 14px; border-radius: 50%; border: 2px solid #B8C1CC; flex: none; }
.trk-row .lbl { font-weight: 600; min-width: 230px; } .trk-row .det { font-size: .84rem; color: var(--muted); }
.trk-row.done .dot { background: var(--ok); border-color: var(--ok); } .trk-row.fail .dot { background: var(--bad); border-color: var(--bad); }
.trk-row.act .dot { border-color:#1F4A75; animation: pulse 1.6s infinite; } .trk-row.pend .lbl { opacity: .5; }
@keyframes pulse { 0%{box-shadow:0 0 0 0 rgba(31,74,117,.5);} 70%{box-shadow:0 0 0 9px rgba(31,74,117,0);} 100%{box-shadow:0 0 0 0 rgba(31,74,117,0);} }
@media (prefers-reduced-motion: reduce) { .trk-row.act .dot { animation: none; background: #1F4A75; } }
.legend { font-size:.8rem; color: var(--muted); margin: 4px 0 10px; }
.legend span { display:inline-block; width:10px; height:10px; border-radius:50%; margin: 0 5px 0 14px; vertical-align:-1px; }
[data-testid="stProgressBarTrack"] { background-color: #E4E8EE !important; border-radius: 4px; }
[data-testid="stProgressBarTrack"] > div { background-color: var(--navy) !important; border-radius: 4px; }
.key-ready { margin: 2px 0 10px; } .key-ready .kr-l { font-size: .875rem; font-weight: 600; margin-bottom: 8px; }
.key-ready .kr-v { display:flex; align-items:center; gap: 8px; font-size: .92rem; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; color: var(--muted); min-height: 40px; padding: 0 12px;
                   background: var(--mist); border-radius: 8px; }
.key-ready .kr-v b { color: var(--ok); font-weight: 650; }
.key-ready .lamp { width: 8px; height: 8px; border-radius: 50%; background: var(--ok); flex: none; }
@media (max-width: 760px) { .strip { flex-direction: column; align-items: flex-start; gap: 8px; padding: 14px 16px; }
                            .strip .st { flex-direction: column; gap: 6px; } .strip .ver { display: none; } .trk-row .lbl { min-width: 0; } }
"""
st.markdown(f"<style>{APP_CSS}</style>", unsafe_allow_html=True)

PAGES = [
    ("1  Geocoder", "p_geocode"),
    ("2  Hazards", "p_hazard"),
    ("3  Import", "p_import"),
    ("4  EDMs and analyses", "p_lists"),
    ("5  Bulk delete", "p_delete"),
    ("6  Location AAL", "p_locaal"),
    ("7  Results", "p_results"),
    ("8  PLT, ELT, Remetica", "p_plt"),
    ("9  Saved files", "p_saved"),
    ("10  Running Analysis", "p_run"),
]
LABELS = [p[0] for p in PAGES]
ss = st.session_state

top = st.empty()


def strip(conn=None) -> None:
    """The control strip: the wordmark, then the host and whether each key is ready (read from the connection panel below it)."""
    def lamp(name, key):
        state = ("on", "ready") if key else ("off", "not set")
        return f'<span><i class="lamp {state[0]}"></i>{name} <b>{state[1]}</b></span>'
    status = ""
    if conn is not None:
        status = (f'<span>Host <b>{html.escape(conn.host or "not set")}</b></span>'
                  + lamp("Location Intelligence", conn.li_key) + lamp("Risk Data", conn.risk_key))
    top.markdown(f'<div class="strip"><div class="wm">RMS<i>.</i>Controller</div><div class="st">{status}</div>'
                 f'<div class="ver">v{APP_VERSION}</div></div>', unsafe_allow_html=True)


strip()

try:
    from rmsc.ui import common as C
    conn = C.connection_panel()
    strip(conn)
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
    mod.render(conn)
except Exception as exc:                                                      # noqa: BLE001
    if exc.__class__.__module__.startswith("streamlit"):
        raise                                                                 # Streamlit's own reruns / stops
    st.error(f"The '{pick.strip()}' screen hit an error. Your inputs are still on screen; nothing was changed in RMS by this error.")
    st.code("".join(traceback.format_exception_only(type(exc), exc)) + "\n" + "".join(traceback.format_exc().splitlines(True)[-10:]), language=None)
