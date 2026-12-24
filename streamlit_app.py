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
/* ANV style: one navy for brand, text and actions; slate for secondary text; pale blue-grey surfaces. Colour otherwise only means status. */
.stApp { --navy:#00183E; --steel:#384B68; --slate:#5C6B83; --haze:#BAC8D6; --rule:#E3E9EF; --mist:#EEF2F7; --paper:#F6F8FB;
         --ok:#2E7D5B; --warn:#B7791F; --bad:#B23A48; }
.stApp, .stApp p, .stApp label, .stApp input, .stApp textarea, .stApp button, .stApp li, .stApp td, .stApp th, .stApp h1, .stApp h2, .stApp h3, .stApp h4 {
    font-family: "Söhne", "Soehne Buch", "Segoe UI Variable Text", "Segoe UI", -apple-system, "Helvetica Neue", Arial, sans-serif; }
.stApp { color: var(--navy); }
#MainMenu, footer, [data-testid="stDecoration"], [data-testid="stStatusWidget"], [data-testid="stToolbar"] { display:none !important; }
header[data-testid="stHeader"] { background: transparent; height: 0; }
[data-testid="stSidebar"], [data-testid="stSidebarCollapsedControl"], [data-testid="stExpandSidebarButton"] { display:none !important; }
.block-container { max-width: 1320px; padding-top: 1rem; padding-bottom: 5rem; }
h1, h2, h3, h4 { font-weight: 400; letter-spacing: -.01em; color: var(--navy); }
[data-testid="stWidgetLabel"] p { font-size: .84rem; font-weight: 500; color: var(--steel); }
[data-testid="stCaptionContainer"], .stApp small { color: var(--slate); }
:focus-visible { outline: 2px solid #527699 !important; outline-offset: 2px; }

/* Buttons: navy fill for the main action, white with a hairline for the rest; small corners as on the site */
.stApp button[kind="primary"], [data-testid^="stBaseButton-primary"] { background: var(--navy); border: 1px solid var(--navy); border-radius: 4px; }
[data-testid^="stBaseButton-primary"] p, [data-testid^="stBaseButton-primary"] span { color: #fff !important; font-weight: 500; }
[data-testid^="stBaseButton-primary"]:hover { background: var(--steel); border-color: var(--steel); }
[data-testid^="stBaseButton-primary"]:disabled { background: var(--haze); border-color: var(--haze); }
[data-testid^="stBaseButton-secondary"] { background: #fff; border-radius: 4px; border: 1px solid var(--haze); }
[data-testid^="stBaseButton-secondary"] p { color: var(--navy); }
[data-testid^="stBaseButton-secondary"]:hover { border-color: var(--navy); }
[data-baseweb="input"], [data-baseweb="select"] > div, [data-baseweb="textarea"] { border-color: var(--rule) !important; border-radius: 4px !important; }
div[data-testid="stExpander"] { border: 1px solid var(--rule); border-radius: 8px; background: #fff; }
div[data-testid="stExpander"] details { border: none; }
div[data-testid="stExpander"] summary p { font-weight: 500; font-size: .92rem; color: var(--navy); }
[data-testid="stAlert"] > div { border-radius: 6px; }
.stApp [data-baseweb="tag"], .stApp [data-tag] { background: var(--mist) !important; border: 1px solid var(--rule); border-radius: 4px !important; }
.stApp [data-baseweb="tag"] span, .stApp [data-baseweb="tag"] svg, .stApp [data-tag], .stApp [data-tag] * { color: var(--navy) !important; fill: var(--navy) !important; }

/* Header: light bar, wordmark left, connection state right */
.mast { display:flex; align-items:center; gap: 24px; flex-wrap: wrap; padding: 10px 2px 16px; margin-bottom: 14px; border-bottom: 1px solid var(--rule); }
.mast .wm { font-size: 1.6rem; font-weight: 300; letter-spacing: -.015em; color: var(--navy); line-height: 1.1; white-space: nowrap; }
.mast .wm b { font-weight: 600; }
.mast .sp { flex: 1; }
.mast .st { display:flex; gap: 20px; flex-wrap: wrap; align-items:center; font-size: .82rem; color: var(--slate); }
.mast .st span { display:inline-flex; align-items:center; gap: 7px; white-space: nowrap; }
.mast .st b { font-weight: 500; color: var(--navy); }
.lamp { display:inline-block; width: 7px; height: 7px; border-radius: 50%; background: var(--haze); flex: none; }
.lamp.on { background: var(--ok); } .lamp.off { background: var(--warn); }
.mast .ver { color: var(--haze); font-variant-numeric: tabular-nums; }

/* Screen tabs: quiet text, the active screen in navy with a navy rule under it (scoped to the screen picker only) */
.st-key-page { width: 100% !important; }
.st-key-page [data-testid="stButtonGroup"] { border-bottom: 1px solid var(--rule); margin: 6px 0 2px; width: 100%; }
.st-key-page [role="radiogroup"] { gap: 0 !important; flex-wrap: wrap; }
.st-key-page button { background: transparent !important; border: none !important; border-radius: 0 !important; box-shadow: none !important;
    padding: 10px 11px 9px !important; min-height: 0 !important; border-bottom: 2px solid transparent !important; margin-bottom: -1px; }
.st-key-page button p { color: var(--slate) !important; font-size: .88rem; font-weight: 400; }
.st-key-page button:hover p { color: var(--navy) !important; }
.st-key-page button[aria-checked="true"], .st-key-page [data-testid="stBaseButton-segmented_controlActive"] { border-bottom-color: var(--navy) !important; }
.st-key-page button[aria-checked="true"] p, .st-key-page [data-testid="stBaseButton-segmented_controlActive"] p { color: var(--navy) !important; font-weight: 500; }

/* Page furniture: light, large titles as on the site */
.pg-title { font-size: 2.4rem; font-weight: 300; letter-spacing: -.025em; line-height: 1.15; color: var(--navy); margin: 26px 0 6px; }
.pg-sub { font-size: 1rem; color: var(--slate); margin-bottom: 22px; max-width: 80ch; line-height: 1.55; }
.h-sec { font-size: 1.2rem; font-weight: 400; color: var(--navy); margin: 30px 0 12px; }
.kpis { display:grid; grid-template-columns: repeat(auto-fit, minmax(170px, 1fr)); gap: 12px; margin: 8px 0 16px; }
.kpi { background: #fff; border: 1px solid var(--rule); border-radius: 8px; padding: 14px 16px; }
.kpi .kl { display:flex; align-items:center; gap: 7px; font-size: .82rem; color: var(--slate); }
.kpi .kv { font-size: 1.75rem; font-weight: 300; letter-spacing: -.02em; line-height: 1.2; margin: 4px 0 2px; color: var(--navy); font-variant-numeric: tabular-nums; }
.kpi .kc { font-size: .78rem; color: var(--slate); }
[data-testid="stDataFrame"], [data-testid="stTable"] { font-variant-numeric: tabular-nums; }

/* Step tracker (import, running analysis) */
.trk { background: #fff; border: 1px solid var(--rule); border-radius: 8px; padding: 4px 20px; margin: 8px 0 14px; }
.trk-row { display:flex; align-items:center; gap:14px; padding: 12px 0; border-bottom: 1px solid var(--mist); }
.trk-row:last-child { border-bottom: none; }
.trk-row .dot { width: 12px; height: 12px; border-radius: 50%; border: 2px solid var(--haze); flex: none; }
.trk-row .lbl { font-weight: 500; min-width: 230px; color: var(--navy); } .trk-row .det { font-size: .85rem; color: var(--slate); }
.trk-row.done .dot { background: var(--ok); border-color: var(--ok); } .trk-row.fail .dot { background: var(--bad); border-color: var(--bad); }
.trk-row.act .dot { border-color: var(--navy); animation: pulse 1.6s infinite; } .trk-row.pend .lbl { color: var(--haze); }
@keyframes pulse { 0%{box-shadow:0 0 0 0 rgba(0,24,62,.4);} 70%{box-shadow:0 0 0 8px rgba(0,24,62,0);} 100%{box-shadow:0 0 0 0 rgba(0,24,62,0);} }
@media (prefers-reduced-motion: reduce) { .trk-row.act .dot { animation: none; background: var(--navy); } }
.legend { font-size:.82rem; color: var(--slate); margin: 4px 0 10px; }
.legend span { display:inline-block; width:10px; height:10px; border-radius:50%; margin: 0 5px 0 14px; vertical-align:-1px; }
[data-testid="stProgressBarTrack"] { background-color: var(--mist) !important; border-radius: 4px; }
[data-testid="stProgressBarTrack"] > div { background-color: var(--navy) !important; border-radius: 4px; }

/* A key that is already set: same label as the input boxes, then where it came from */
.key-ready { margin: 2px 0 10px; } .key-ready .kr-l { font-size: .9rem; font-weight: 500; color: var(--steel); margin-bottom: 8px; }
.key-ready .kr-v { display:flex; align-items:center; gap: 8px; font-size: .9rem; color: var(--slate); min-height: 40px; padding: 0 12px;
                   background: var(--paper); border: 1px solid var(--rule); border-radius: 4px; box-sizing: border-box; max-width: 100%; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.key-ready .kr-v b { color: var(--ok); font-weight: 500; }
.key-ready .lamp { background: var(--ok); }
@media (max-width: 760px) { .mast { flex-direction: column; align-items: flex-start; gap: 8px; } .mast .st { flex-direction: column; align-items: flex-start; gap: 6px; }
                            .pg-title { font-size: 1.9rem; } .mast .ver { display: none; } .trk-row .lbl { min-width: 0; } }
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
    ("11  Account AAL", "p_accaal"),
    ("12  1-in-250 drivers", "p_tail"),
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
    mod.render(conn)
except Exception as exc:                                                      # noqa: BLE001
    if exc.__class__.__module__.startswith("streamlit"):
        raise                                                                 # Streamlit's own reruns / stops
    st.error(f"The '{pick.strip()}' screen hit an error. Your inputs are still on screen; nothing was changed in RMS by this error.")
    st.code("".join(traceback.format_exception_only(type(exc), exc)) + "\n" + "".join(traceback.format_exc().splitlines(True)[-10:]), language=None)
