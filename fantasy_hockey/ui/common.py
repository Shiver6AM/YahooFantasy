"""Shared Streamlit helpers: data loading (with auto-refresh), caching,
mobile-first building blocks (stat grid, cards), chart style."""
from __future__ import annotations

import hashlib
import html
import json
from datetime import datetime
from pathlib import Path

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from ..analysis import Analysis
from ..config import CAT_BY_KEY, load_settings
from ..sources import live
from ..sources.demo import build_demo

# Reference palette (dataviz skill): blue = favourable / series 1, red = unfavourable
BLUE, RED, GRAY = "#257de0", "#ec4647", "#9c9c9c"
LIGHT_BLUE = "#9dc8f7"
SEQ_BLUE = ["#cce3fd", "#9dc8f7", "#6aabf1", "#338ced", "#2370cd", "#1757ac", "#0e3d7e"]

CSS = """
<style>
/* Streamlit's top bar (on Streamlit Cloud: Share, GitHub, menu) floats over the page and is
   3.75rem tall: start the content below it, and let taps through its empty parts. */
header[data-testid="stHeader"] {background: transparent !important; pointer-events: none;}
header[data-testid="stHeader"] * {pointer-events: auto;}
.block-container {padding-top: 4.4rem; padding-bottom: 4rem; max-width: 900px;}
.st-key-navbar button {padding: 2px 10px !important; min-height: 2rem !important;}
.st-key-navbar button p {font-size: .9rem !important;}
@media (max-width: 640px) {
  .block-container {padding-left: .7rem; padding-right: .7rem; padding-top: 4.2rem;}
  .st-key-navbar button {padding: 1px 7px !important; min-height: 1.9rem !important;}
  .st-key-navbar button p {font-size: .8rem !important;}
  h1 {font-size: 1.6rem !important;}
  h2 {font-size: 1.3rem !important;}
  h3 {font-size: 1.1rem !important;}
}
.fh-grid {display: grid; grid-template-columns: repeat(2, 1fr); gap: 8px; margin: 4px 0 12px;}
@media (min-width: 700px) {.fh-grid {grid-template-columns: repeat(4, 1fr);}}
.fh-stat {border: 1px solid rgba(128,128,128,.25); border-radius: 12px; padding: 10px 12px;}
.fh-stat .l {font-size: .78rem; opacity: .7;}
.fh-stat .v {font-size: 1.45rem; font-weight: 650; line-height: 1.25;}
.fh-stat .s {font-size: .75rem; opacity: .65;}
.fh-card {display: flex; justify-content: space-between; align-items: center; gap: 10px;
  border: 1px solid rgba(128,128,128,.25); border-radius: 12px; padding: 9px 12px; margin-bottom: 7px;}
.fh-card .t {font-weight: 600; font-size: .98rem;}
.fh-card .sub {font-size: .8rem; opacity: .7; margin-top: 1px;}
.fh-card .r {text-align: right; white-space: nowrap;}
.fh-card .n {font-weight: 650; font-size: 1.05rem;}
.fh-card .nl {font-size: .7rem; opacity: .65;}
.fh-pos {color: #1b64be;} .fh-neg {color: #dc3c3d;}
.fh-chip {display: inline-block; padding: 2px 9px; border-radius: 999px; font-size: .8rem; margin: 2px 3px 2px 0;
  background: rgba(37,125,224,.12); color: #1b64be;}
.fh-badge {display: inline-block; padding: 0 6px; border-radius: 6px; font-size: .7rem; font-weight: 600;
  background: rgba(220,60,61,.12); color: #dc3c3d; margin-left: 4px;}
</style>
"""


def inject_css():
    st.markdown(CSS, unsafe_allow_html=True)


def esc(x) -> str:
    return html.escape(str(x))


def stat_grid(items: list[tuple]):
    """items: (label, value[, sub])"""
    cells = []
    for it in items:
        sub = f'<div class="s">{esc(it[2])}</div>' if len(it) > 2 and it[2] else ""
        cells.append(f'<div class="fh-stat"><div class="l">{esc(it[0])}</div><div class="v">{esc(it[1])}</div>{sub}</div>')
    st.markdown(f'<div class="fh-grid">{"".join(cells)}</div>', unsafe_allow_html=True)


def card(title: str, sub: str = "", right: str = "", right_label: str = "", tone: str = "", badge: str = ""):
    cls = {"pos": "fh-pos", "neg": "fh-neg"}.get(tone, "")
    b = f'<span class="fh-badge">{esc(badge)}</span>' if badge else ""
    r = (f'<div class="r"><div class="n {cls}">{esc(right)}</div><div class="nl">{esc(right_label)}</div></div>'
         if right != "" else "")
    st.markdown(f'<div class="fh-card"><div><div class="t">{esc(title)}{b}</div>'
                f'<div class="sub">{esc(sub)}</div></div>{r}</div>', unsafe_allow_html=True)


def chips(labels: list[str]):
    st.markdown("".join(f'<span class="fh-chip">{esc(l)}</span>' for l in labels), unsafe_allow_html=True)


def signed(x: float, nd: int = 2) -> str:
    return f"{x:+.{nd}f}"


def tone(x: float) -> str:
    return "pos" if x > 0 else ("neg" if x < 0 else "")


# ---------------------------------------------------------------- data
def settings() -> dict:
    return load_settings()


def _settings_hash(s: dict) -> str:
    return hashlib.md5(json.dumps(s, sort_keys=True, default=str).encode()).hexdigest()


def league_configured(s: dict | None = None) -> bool:
    """A league id is set: data can come from the Yahoo API or the league's public pages."""
    s = s or settings()
    return bool(s["league"]["league_id"])


def yahoo_api_configured(s: dict | None = None) -> bool:
    s = s or settings()
    return bool(s["yahoo"]["client_id"] and s["yahoo"]["client_secret"])


@st.cache_resource(show_spinner="Crunching projections and simulating every team's week…")
def _analysis(source: str, stamp: str, shash: str, my: str = "") -> Analysis:
    s = load_settings()
    ld = build_demo() if source == "demo" else live.load_latest()
    if source != "demo":
        live.apply_my_team(ld, my)
    p = Path.cwd() / "overrides.csv"
    return Analysis(ld, s, overrides=p if p.exists() else None)


def current_source() -> str:
    if "source" not in st.session_state:
        st.session_state.source = "yahoo" if (league_configured() or live.load_latest() is not None) else "demo"
    return st.session_state.source


def snapshot_age_hours(ld) -> float | None:
    f = (ld.meta or {}).get("fetched") if ld is not None else None
    if not f:
        return None
    return (datetime.now() - datetime.fromisoformat(f)).total_seconds() / 3600


def refresh_now(log=None) -> bool:
    s = settings()
    try:
        prev = live.load_latest()
        ld = live.fetch(s, log=log or (lambda *_: None), prev=prev)
        live.save_snapshot(ld)
        st.cache_resource.clear()
        return True
    except Exception as e:  # surfaced to the user by the caller
        st.session_state["refresh_error"] = f"{type(e).__name__}: {e}"
        return False


def handle_oauth_redirect() -> bool:
    """If Yahoo just redirected back here (redirect URI = this app's URL),
    exchange the ?code= for tokens. Returns True when a login happened."""
    code = st.query_params.get("code")
    if not code or st.session_state.get("_oauth_code") == code:
        return False
    st.session_state["_oauth_code"] = code
    from ..sources.yahoo import YahooAuthError, oauth_from_settings
    try:
        tok = oauth_from_settings(settings()).exchange(code)
        st.session_state["new_refresh_token"] = tok.get("refresh_token")
        st.session_state.pop("auto_refresh_tried", None)
        st.session_state.source = "yahoo"
        ok = True
    except YahooAuthError as e:
        st.session_state["refresh_error"] = f"Yahoo login failed: {e}"
        ok = False
    st.query_params.clear()
    return ok


def ensure_fresh():
    """Auto-refresh the Yahoo snapshot when it's missing or stale (cloud use)."""
    if current_source() != "yahoo" or not league_configured():
        return
    s = settings()
    hours = float(s["app"].get("auto_refresh_hours", 6) or 0)
    ld = live.load_latest()
    age = snapshot_age_hours(ld)
    stale = ld is None or (hours > 0 and (age is None or age > hours))
    if stale and not st.session_state.get("auto_refresh_tried"):
        st.session_state["auto_refresh_tried"] = True
        with st.status("Pulling the latest from Yahoo and the NHL…", expanded=False) as status:
            ok = refresh_now(log=st.write)
            status.update(label="Up to date" if ok else "Refresh failed (see ⚙️ Setup)",
                          state="complete" if ok else "error")


def get_analysis() -> Analysis | None:
    src = current_source()
    if src == "yahoo":
        ld = live.load_latest()
        if ld is None:
            return None
        stamp = ld.meta.get("fetched", "")
    else:
        stamp = "demo"
    return _analysis(src, stamp, _settings_hash(settings()), my_team_view() if src == "yahoo" else "")


def my_team_view() -> str:
    """The team this viewer is looking from: their own pick this visit, else the app's default."""
    return st.session_state.get("my_team") or live.my_team_choice(settings())


def cache_key(A: Analysis) -> str:
    return f"{A.ld.settings.get('league_key')}|{A.ld.meta.get('fetched', 'demo')}|{A.ld.settings['today']}|{A.my_team}"


@st.cache_data(show_spinner=False, max_entries=8)
def _fa_cached(key: str, _A: Analysis):
    return _A.fa_targets()


def fa_results(A: Analysis) -> pd.DataFrame:
    return _fa_cached(cache_key(A), A)


# ---------------------------------------------------------------- formatting
def cat_label(A: Analysis, key: str) -> str:
    for c in A.ld.cats:
        if c["key"] == key:
            return c["abbr"]
    return CAT_BY_KEY[key].abbrs[0] if key in CAT_BY_KEY else key


def cat_dec(c: dict) -> int:
    return 3 if c["key"] == "svpct" else (2 if c["kind"] == "ratio" else 1)


def pos_str(p) -> str:
    return "/".join(p) if isinstance(p, (list, tuple)) else str(p)


def style_fig(fig: go.Figure, height: int = 320) -> go.Figure:
    fig.update_layout(template="plotly_white", height=height, margin=dict(l=4, r=4, t=8, b=4),
                      font=dict(size=12, color="#191919"), hoverlabel=dict(bgcolor="white"),
                      legend=dict(orientation="h", yanchor="bottom", y=1.02, x=0), dragmode=False)
    fig.update_xaxes(gridcolor="#efefef", zeroline=False, fixedrange=True)
    fig.update_yaxes(gridcolor="#efefef", zeroline=False, fixedrange=True)
    return fig


CHART_CFG = {"displayModeBar": False, "scrollZoom": False}


def show_chart(fig, height=320):
    st.plotly_chart(style_fig(fig, height), width="stretch", config=CHART_CFG)


def pct(x) -> str:
    return "—" if pd.isna(x) else f"{100 * x:.0f}%"


def units_label(A: Analysis) -> str:
    return "matchup wins/wk" if A.ld.settings.get("scoring_type") == "headone" else "cat wins/wk"
