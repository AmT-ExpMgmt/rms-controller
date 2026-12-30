"""The look of the app: one stylesheet, in one place. Colours and shapes are the variables at the top; motion is at the bottom and is switched off for anyone who asks
their computer for less of it. It is plain CSS on Streamlit's own elements, so a rule that a newer Streamlit no longer matches simply does nothing."""

# the menu: group -> (name, module in rmsc/ui). One row, every screen one click away; the group names stand above it
MENU = (("Data", (("Geocoder", "p_geocode"), ("Hazards", "p_hazard"), ("Import", "p_import"), ("EDMs and analyses", "p_lists"), ("Bulk delete", "p_delete"), ("SQL", "p_sql"))),
        ("Run", (("Running Analysis", "p_run"),)),
        ("Losses", (("Losses", "p_losses"), ("Results", "p_results"), ("Exposure report", "p_report"))),
        ("Files", (("PLT, ELT, Remetica", "p_plt"), ("Saved files", "p_saved"))))
SCREENS = tuple(module for _group, screens in MENU for _label, module in screens)

BASE = """
/* One navy for brand, text and actions; slate for secondary text; pale blue-grey surfaces. Colour otherwise only means status. */
:root { --navy:#00183E; --navy2:#0B2C5F; --steel:#384B68; --slate:#5C6B83; --haze:#BAC8D6; --rule:#E3E9EF; --mist:#EEF2F7; --paper:#F6F8FB;
         --ok:#2E7D5B; --warn:#B7791F; --bad:#B23A48; --r:10px; --ease:cubic-bezier(.2,.7,.2,1);
         --lift:0 1px 2px rgba(0,24,62,.05); --lift2:0 1px 2px rgba(0,24,62,.05), 0 10px 28px -14px rgba(0,24,62,.28);
         --font:"Söhne","Soehne Buch","Segoe UI Variable Text","Segoe UI",-apple-system,"Helvetica Neue",Arial,sans-serif; }
.stApp { color:var(--navy); background:linear-gradient(180deg,#F3F6FA 0,#FFFFFF 300px) no-repeat #fff; }
.stApp p, .stApp label, .stApp input, .stApp textarea, .stApp button, .stApp li, .stApp td, .stApp th, .stApp h1, .stApp h2, .stApp h3, .stApp h4,
.mast, .pg-title, .pg-sub, .h-sec, .kpi, .trk, [data-testid="stPopoverBody"], .legend, .sel, .key-ready, .dl-top, .dl-title, .dl-hint, .dl-name, .empty { font-family: var(--font); }
#MainMenu, footer, [data-testid="stDecoration"], [data-testid="stToolbar"] { display:none !important; }
[data-testid="stStatusWidget"] { visibility:hidden; }
header[data-testid="stHeader"] { background: transparent; height: 0; }
[data-testid="stSidebar"], [data-testid="stSidebarCollapsedControl"], [data-testid="stExpandSidebarButton"] { display:none !important; }
.block-container { max-width: 1320px; padding: .9rem 2.4rem 5rem; }
h1, h2, h3, h4 { font-weight: 400; letter-spacing: -.01em; color: var(--navy); }
[data-testid="stWidgetLabel"] p { font-size: .82rem; font-weight: 500; color: var(--steel); }
[data-testid="stCaptionContainer"] { opacity: 1 !important; }
[data-testid="stCaptionContainer"] p, .stApp small { color: var(--slate) !important; }
:focus-visible { outline: 2px solid #527699 !important; outline-offset: 2px; }

/* Header, then the screens; the row of screens stays in view while the page scrolls */
.mast { display:flex; align-items:center; gap: 24px; flex-wrap: wrap; padding: 8px 2px 10px; }
.mast .wm { font-size: 1.5rem; font-weight: 300; letter-spacing: -.02em; color: var(--navy); line-height: 1.1; white-space: nowrap; }
.mast .wm b { font-weight: 600; }
.mast .sp { flex: 1; }
.mast .st { display:flex; gap: 8px; flex-wrap: wrap; align-items:center; font-size: .78rem; color: var(--slate); }
.mast .st span { display:inline-flex; align-items:center; gap: 7px; white-space: nowrap; }
.mast .st > span:not(.ver) { background: rgba(255,255,255,.8); border: 1px solid var(--rule); border-radius: 999px; padding: 4px 11px; }
.mast .st b { font-weight: 500; color: var(--navy); }
.lamp { display:inline-block; width: 7px; height: 7px; border-radius: 50%; background: var(--haze); flex: none; }
.lamp.on { background: var(--ok); } .lamp.off { background: var(--warn); }
.mast .ver { color: var(--slate); font-variant-numeric: tabular-nums; margin-left: 4px; }
.st-key-page { position: sticky; top: 0; z-index: 90; width: 100% !important; background: rgba(244,247,251,.95); box-shadow: 0 0 0 100vmax rgba(244,247,251,.95); clip-path: inset(0 -100vmax); backdrop-filter: blur(10px); -webkit-backdrop-filter: blur(10px); }
.st-key-page [data-testid="stButtonGroup"] { border-bottom: 1px solid var(--rule); width: 100%; }
.st-key-page [role="radiogroup"] { gap: 0 !important; flex-wrap: wrap; }
.st-key-page button { position: relative; background: transparent !important; border: none !important; border-radius: 0 !important; box-shadow: none !important; padding: 28px 10px 10px !important; min-height: 0 !important; height: auto !important; max-height: none !important; margin-bottom: -1px; }
.st-key-page button::after { content:""; position:absolute; left:10px; right:10px; bottom:0; height:2px; border-radius:2px; background: var(--navy); transform: scaleX(0); transform-origin: left; transition: transform .28s var(--ease); }
.st-key-page button p { color: var(--slate) !important; font-size: .85rem; font-weight: 400; transition: color .15s; }
.st-key-page button:hover p { color: var(--navy) !important; }
.st-key-page button:hover::after { transform: scaleX(.35); }
.st-key-page button[aria-checked="true"]::after, .st-key-page [data-testid="stBaseButton-segmented_controlActive"]::after { transform: scaleX(1); }
.st-key-page button[aria-checked="true"] p, .st-key-page [data-testid="stBaseButton-segmented_controlActive"] p { color: var(--navy) !important; font-weight: 600; }

/* Titles */
.pg-title { font-size: 2.1rem; font-weight: 300; letter-spacing: -.028em; line-height: 1.15; color: var(--navy); margin: 14px 0 4px; }
.pg-sub { font-size: .98rem; color: var(--slate); margin-bottom: 10px; max-width: 95ch; line-height: 1.5; }
.h-sec { font-size: 1.22rem; font-weight: 500; letter-spacing: -.012em; color: var(--navy); margin: 22px 0 6px; }

/* Buttons */
.stApp button[kind="primary"], [data-testid^="stBaseButton-primary"] { background: linear-gradient(180deg, var(--navy2), var(--navy)); border: 1px solid var(--navy); border-radius: 8px; box-shadow: 0 1px 2px rgba(0,24,62,.25), inset 0 1px 0 rgba(255,255,255,.12); }
[data-testid^="stBaseButton-primary"] p, [data-testid^="stBaseButton-primary"] span { color: #fff !important; font-weight: 500; }
[data-testid^="stBaseButton-primary"]:hover:not(:disabled) { box-shadow: 0 8px 20px -8px rgba(0,24,62,.55), inset 0 1px 0 rgba(255,255,255,.16); transform: translateY(-1px); }
[data-testid^="stBaseButton-primary"]:disabled { background: var(--haze); border-color: var(--haze); box-shadow: none; }
[data-testid^="stBaseButton-secondary"], [data-testid="stPopoverButton"] { background: #fff !important; border-radius: 8px !important; border: 1px solid #CBD5E0 !important; box-shadow: var(--lift); }
[data-testid^="stBaseButton-secondary"] p { color: var(--navy); }
[data-testid^="stBaseButton-secondary"]:hover:not(:disabled), [data-testid="stPopoverButton"]:hover { border-color: var(--navy) !important; }
.stApp button { transition: transform .16s var(--ease), box-shadow .2s var(--ease), border-color .15s, background-color .15s; }
[data-testid="stPopoverBody"] { border-radius: 14px !important; border: 1px solid var(--rule); box-shadow: 0 24px 60px -20px rgba(0,24,62,.35), 0 2px 6px rgba(0,24,62,.06) !important; }
[data-testid^="stBaseButton-"]:active:not(:disabled) { transform: scale(.985); }

/* Boxes to type and choose in */
[data-testid="stTextInputRootElement"], [data-testid="stNumberInputContainer"], [data-testid="stTextAreaRootElement"], [data-baseweb="input"], [data-baseweb="textarea"], [data-baseweb="select"] > div, [data-testid="stSelectbox"] [role="group"], [data-testid="stMultiSelect"] [role="group"] { border-radius: 8px !important; border-color: #CBD5E0 !important; background: #fff !important;
    transition: border-color .15s, box-shadow .2s var(--ease); }
[data-testid="stTextInputRootElement"]:focus-within, [data-testid="stNumberInputContainer"]:focus-within, [data-testid="stTextAreaRootElement"]:focus-within, [data-baseweb="input"]:focus-within, [data-baseweb="textarea"]:focus-within { border-color: var(--navy) !important; box-shadow: 0 0 0 3px rgba(0,24,62,.10); }
.stApp [data-baseweb="tag"], .stApp [data-tag] { background: var(--mist) !important; border: 1px solid var(--rule); border-radius: 6px !important; }
.stApp [data-baseweb="tag"] span, .stApp [data-baseweb="tag"] svg, .stApp [data-tag], .stApp [data-tag] * { color: var(--navy) !important; fill: var(--navy) !important; }
[data-testid="stFileUploaderDropzone"] { background: #fff; border: 1.5px dashed #B4C2D2; border-radius: 12px; padding: 22px 20px; transition: border-color .15s, background-color .2s; }
[data-testid="stFileUploaderDropzone"]:hover { border-color: var(--navy); background: var(--paper); }

/* A row of choices is one control: pills in a track */
[data-testid="stRadio"] [role="radiogroup"][aria-orientation="horizontal"], [data-testid="stRadio"] [role="radiogroup"]:not([aria-orientation]) { display: inline-flex; flex-wrap: wrap; gap: 3px; background: var(--mist); border-radius: 11px; padding: 3px; width: fit-content; }
[data-testid="stRadio"] [role="radiogroup"] label { margin: 0 !important; padding: 6px 11px !important; border-radius: 8px; min-height: 0; cursor: pointer; transition: background-color .2s var(--ease), box-shadow .2s var(--ease); }
[data-testid="stRadio"] [role="radiogroup"] label div:has(+ [data-testid="stMarkdownContainer"]), [data-testid="stRadio"] label[data-baseweb="radio"] > div:first-child { display: none !important; }
[data-testid="stRadio"] [role="radiogroup"] label p { font-size: .86rem; color: var(--steel); transition: color .15s; }
[data-testid="stRadio"] [role="radiogroup"] label:hover p { color: var(--navy); }
[data-testid="stRadio"] [role="radiogroup"] label:has(input:checked) { background: #fff; box-shadow: 0 1px 3px rgba(0,24,62,.16), 0 0 0 .5px rgba(0,24,62,.06); }
[data-testid="stRadio"] [role="radiogroup"] label:has(input:checked) p { color: var(--navy); font-weight: 600; }
[data-testid="stRadio"] [role="radiogroup"] label:has(input:focus-visible) { outline: 2px solid #527699; outline-offset: 1px; }

/* Surfaces */
div[data-testid="stExpander"] details { border: 1px solid var(--rule); border-radius: var(--r); background: #fff; box-shadow: var(--lift); }
div[data-testid="stExpander"] summary p { font-weight: 500; font-size: .9rem; color: var(--navy); }
[data-testid="stDataFrame"], [data-testid="stTable"] { font-variant-numeric: tabular-nums; border-radius: var(--r); box-shadow: var(--lift); }
[data-testid="stVegaLiteChart"] { background: #fff; border: 1px solid var(--rule); border-radius: 12px; box-shadow: var(--lift); padding: 10px 8px 4px; box-sizing: border-box; overflow: hidden; }
.kpis { display:grid; grid-template-columns: repeat(auto-fit, minmax(170px, 1fr)); gap: 12px; margin: 8px 0 12px; }
.kpi { background: #fff; border: 1px solid var(--rule); border-radius: 12px; padding: 15px 18px 14px; box-shadow: var(--lift); transition: transform .22s var(--ease), box-shadow .22s var(--ease); }
.kpi:hover { transform: translateY(-2px); box-shadow: var(--lift2); }
.kpi .kl { display:flex; align-items:center; gap: 7px; font-size: .8rem; font-weight: 500; color: var(--slate); }
.kpi .kv { font-size: 1.8rem; font-weight: 300; letter-spacing: -.03em; line-height: 1.2; margin: 5px 0 2px; color: var(--navy); font-variant-numeric: tabular-nums; }
.kpi .kc { font-size: .78rem; color: var(--slate); }
[data-testid="stTabs"] [role="tab"] p { font-size: .92rem; }
.sel { display:inline-flex; align-items:center; gap:7px; font-size:.82rem; font-weight:500; color:var(--navy); background:#E6EEF8; border-radius:999px; padding:4px 12px; }
.empty { text-align:center; padding: 26px 16px 12px; } .empty b { display:block; font-size: 1.08rem; font-weight: 500; color: var(--navy); margin-bottom: 4px; } .empty span { color: var(--slate); font-size: .92rem; }
[class*="_emptybox"] { background: #fff; border: 1px solid var(--rule); border-radius: 14px; box-shadow: var(--lift); padding: 6px 20px 24px; }

/* Messages: quiet, with the colour in the text and a dot, not in a slab */
[data-testid="stAlertContainer"] { border-radius: var(--r) !important; padding: 11px 15px !important; border: 1px solid transparent; }
[data-testid="stAlertContainer"] p { font-size: .92rem; }
[data-testid="stAlertContainer"]:has([data-testid="stAlertContentInfo"]) { background: #F1F5FA !important; border-color: #DCE5EF; color: var(--steel) !important; }
[data-testid="stAlertContainer"]:has([data-testid="stAlertContentWarning"]) { background: #FFF9EB !important; border-color: #F3E2B8; color: #6E4A05 !important; }
[data-testid="stAlertContainer"]:has([data-testid="stAlertContentError"]) { background: #FDF3F3 !important; border-color: #F2D3D6; color: #8E2A36 !important; }
[data-testid="stAlertContainer"]:has([data-testid="stAlertContentSuccess"]) { background: #F0F8F4 !important; border-color: #CFE6DA; color: #1F5D42 !important; }

/* Step tracker (import, running analysis) */
.trk { background: #fff; border: 1px solid var(--rule); border-radius: 12px; padding: 4px 20px; margin: 8px 0 14px; box-shadow: var(--lift); }
.trk-row { display:flex; align-items:center; gap:14px; padding: 12px 0; border-bottom: 1px solid var(--mist); }
.trk-row:last-child { border-bottom: none; }
.trk-row .dot { width: 12px; height: 12px; border-radius: 50%; border: 2px solid var(--haze); flex: none; transition: background-color .3s, border-color .3s; }
.trk-row .lbl { font-weight: 500; min-width: 230px; color: var(--navy); } .trk-row .det { font-size: .85rem; color: var(--slate); }
.trk-row.done .dot { background: var(--ok); border-color: var(--ok); } .trk-row.fail .dot { background: var(--bad); border-color: var(--bad); }
.trk-row.act .dot { border-color: var(--navy); animation: pulse 1.6s infinite; } .trk-row.pend .lbl { color: var(--slate); font-weight: 400; }
.legend { font-size:.82rem; color: var(--slate); margin: 4px 0 10px; }
.legend span { display:inline-block; width:10px; height:10px; border-radius:50%; margin: 0 5px 0 14px; vertical-align:-1px; }

/* A key that is already set: same label as the input boxes, then where it came from */
.key-ready { margin: 2px 0 10px; } .key-ready .kr-l { font-size: .82rem; font-weight: 500; color: var(--steel); margin-bottom: 8px; }
.key-ready .kr-v { display:flex; align-items:center; gap: 8px; font-size: .9rem; color: var(--slate); min-height: 40px; padding: 0 12px;
                   background: var(--paper); border: 1px solid var(--rule); border-radius: 8px; box-sizing: border-box; max-width: 100%; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.key-ready .kr-v b { color: var(--ok); font-weight: 500; }
.key-ready .lamp { background: var(--ok); }
"""

MOTION = """
/* The app is working: a thin line across the top, and a moving sheen on progress bars */
.stApp::before { content:""; position: fixed; top:0; left:0; right:0; height:3px; z-index: 1000; pointer-events:none; opacity:0; background: linear-gradient(90deg, transparent 0, var(--navy2) 35%, #6EA3DA 50%, var(--navy2) 65%, transparent 100%) 0 0/45% 100% no-repeat; transition: opacity .25s; }
.stApp[data-test-script-state="running"]::before { opacity:1; transition-delay:.35s; animation: sweep 1.25s linear infinite; }
[data-testid="stProgressBarTrack"] { background-color: var(--mist) !important; border-radius: 99px; overflow: hidden; }
[data-testid="stProgressBarTrack"] > div { position: relative; overflow:hidden; background: linear-gradient(90deg, var(--navy), #2F6DB5) !important; border-radius: 99px; transition: width .35s var(--ease), transform .35s var(--ease); }
[data-testid="stProgressBarTrack"] > div::after { content:""; position:absolute; inset:0; background: linear-gradient(90deg, transparent, rgba(255,255,255,.5), transparent); animation: sheen 1.5s ease-in-out infinite; }
/* Arriving: figures step in one after another, curves are drawn from left to right, a new tab fades in */
.kpi { animation: rise .42s var(--ease) backwards; } .kpi:nth-child(2) { animation-delay:.05s; } .kpi:nth-child(3) { animation-delay:.1s; } .kpi:nth-child(4) { animation-delay:.15s; } .kpi:nth-child(n+5) { animation-delay:.2s; }
[data-testid="stVegaLiteChart"] canvas, [data-testid="stVegaLiteChart"] svg.marks { animation: draw .85s var(--ease) backwards; }
[data-testid="stPopoverBody"] { animation: fade .16s ease-out backwards; }
[data-testid="stTabs"] [role="tabpanel"] { animation: fade .3s ease-out backwards; }
[data-testid="stAlert"], .sel { animation: fade .25s ease-out backwards; }
/* the row of screens is clear at the top of the page and turns solid once the page moves under it */
@supports (animation-timeline: scroll()) { .st-key-page { animation: solid linear both; animation-timeline: scroll(nearest); animation-range: 0 120px; } }
@keyframes solid { from { background: rgba(244,247,251,0); box-shadow: 0 0 0 100vmax rgba(244,247,251,0); backdrop-filter: none; } }
@keyframes pulse { 0%{box-shadow:0 0 0 0 rgba(0,24,62,.4);} 70%{box-shadow:0 0 0 8px rgba(0,24,62,0);} 100%{box-shadow:0 0 0 0 rgba(0,24,62,0);} }
@keyframes sweep { from{background-position:-90% 0;} to{background-position:190% 0;} }
@keyframes sheen { from{transform:translateX(-100%);} to{transform:translateX(100%);} }
@keyframes rise { from{opacity:0; transform:translateY(10px);} }
@keyframes fade { from{opacity:0;} }
@keyframes draw { from{clip-path:inset(0 100% 0 0);} to{clip-path:inset(0 0 0 0);} }
"""

# a change of screen: each has its own copy of the movement, because a browser replays one only when its name changes - so a click inside a screen never does
ENTER = "\n".join(f'.st-key-scr_{s} {{ animation: enter_{s} .38s var(--ease) backwards; }}\n@keyframes enter_{s} {{ from {{ opacity:0; transform:translateY(8px); }} }}' for s in SCREENS)



def _groups() -> str:
    """The group names, drawn above the first screen of each group, with a hairline between the groups."""
    out, at = ['.st-key-page [role="radiogroup"] button::before { position:absolute; top:8px; left:10px; font: 600 .64rem/1 var(--font); letter-spacing:.09em; text-transform:uppercase; color:#6B7A92; white-space:nowrap; }'], 1
    for k, (name, screens) in enumerate(MENU):
        first = f'.st-key-page [role="radiogroup"] button:nth-of-type({at})'
        out.append(f'{first}::before {{ content:"{name}"; }}' + (f'\n{first} {{ margin-left: 10px !important; padding-left: 20px !important; box-shadow: -11px 0 0 -10px var(--haze) !important; }}\n{first}::before, {first}::after {{ left: 20px; }}' if k else ""))
        at += len(screens)
    # no room for one row: plain names, no captions or hairlines (they would land anywhere)
    out.append('@media (max-width: 1240px) { .st-key-page [role="radiogroup"] button::before { display:none; } .st-key-page [role="radiogroup"] button:nth-of-type(n) { margin-left:0 !important; padding:9px !important; box-shadow:none !important; } .st-key-page [role="radiogroup"] button:nth-of-type(n)::after { left:9px; right:9px; } }')
    return "\n".join(out)


LAST = """
@media (prefers-reduced-motion: reduce) { .stApp *, .stApp *::before, .stApp *::after, .stApp::before { animation: none !important; transition: none !important; } .trk-row.act .dot { background: var(--navy); }
    .stApp[data-test-script-state="running"]::before { background: var(--navy2); } }
@media (max-width: 760px) { .block-container { padding-left: 1rem; padding-right: 1rem; } .mast { flex-direction: column; align-items: flex-start; gap: 8px; } .pg-title { font-size: 1.8rem; } .mast .ver { display: none; } .trk-row .lbl { min-width: 0; } .st-key-page { position: static; } }
@media print { .stApp::before, .st-key-page, .mast .st { display: none !important; } }
"""

CSS = BASE + _groups() + MOTION + ENTER + LAST
