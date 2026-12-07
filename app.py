"""Fantasy hockey tracker — run with:  streamlit run app.py"""
import streamlit as st

from fantasy_hockey.ui import pages
from fantasy_hockey.ui.common import ensure_fresh, get_analysis, handle_oauth_redirect, inject_css

st.set_page_config(page_title="Fantasy Hockey", page_icon="🏒", layout="centered",
                   initial_sidebar_state="collapsed")
inject_css()


MAIN = [("home", "Home"), ("matchup", "Matchup"), ("fa", "Free agents"), ("trades", "Trades"), ("more", "More ▾")]
MORE = [("players", "🏒 Players"), ("standings", "📊 Standings"), ("teams", "👥 Teams"),
        ("lineup", "📅 Lineup"), ("model", "🧪 Model"), ("setup", "⚙️ Setup")]


def nav_bar(current: str):
    """Thumb-friendly navigation: one row of pills (+ a second row under More)."""
    in_more = current in dict(MORE)
    main_labels = [l for _, l in MAIN]
    sel_main = dict(MAIN)["more"] if in_more or st.session_state.get("_show_more") else dict(MAIN).get(current)

    def go_main():
        v = st.session_state.get(f"nav_main_{current}")
        key = next((k for k, l in MAIN if l == v), None)
        if key == "more":
            st.session_state["_show_more"] = True
        elif key:
            st.session_state["_show_more"] = False
            st.session_state["_goto"] = key

    def go_more():
        v = st.session_state.get(f"nav_more_{current}")
        key = next((k for k, l in MORE if l == v), None)
        if key:
            st.session_state["_goto"] = key

    box = st.container(key="navbar")
    box.pills("Navigate", main_labels, default=sel_main, key=f"nav_main_{current}", on_change=go_main,
             label_visibility="collapsed")
    if in_more or st.session_state.get("_show_more"):
        box.pills("More pages", [l for _, l in MORE], default=dict(MORE).get(current), key=f"nav_more_{current}",
                 on_change=go_more, label_visibility="collapsed")


def _wrap(fn, key, needs_data=True):
    def run():
        goto = st.session_state.pop("_goto", None)
        if goto and goto != key:
            st.switch_page(P[goto])
        nav_bar(key)
        ensure_fresh()
        A = get_analysis()
        if A is None and needs_data:
            st.warning("No league data yet. Open ⚙️ Setup.")
            return
        fn(A)
    run.__name__ = fn.__name__
    return run


P = {
    "home": st.Page(_wrap(pages.home, "home"), title="Home", icon="🏠", default=True),
    "matchup": st.Page(_wrap(pages.matchup, "matchup"), title="Matchup", icon="⚔️", url_path="matchup"),
    "fa": st.Page(_wrap(pages.free_agents, "fa"), title="Free agents", icon="➕", url_path="free-agents"),
    "trades": st.Page(_wrap(pages.trades, "trades"), title="Trades", icon="🔁", url_path="trades"),
    "players": st.Page(_wrap(pages.players, "players"), title="Players", icon="🏒", url_path="players"),
    "standings": st.Page(_wrap(pages.standings, "standings"), title="Standings", icon="📊", url_path="standings"),
    "teams": st.Page(_wrap(pages.teams, "teams"), title="Teams", icon="👥", url_path="teams"),
    "lineup": st.Page(_wrap(pages.lineup, "lineup"), title="Lineup", icon="📅", url_path="lineup"),
    "model": st.Page(_wrap(pages.model, "model"), title="Model", icon="🧪", url_path="model"),
    "setup": st.Page(_wrap(pages.setup, "setup", needs_data=False), title="Setup", icon="⚙️", url_path="setup"),
}
st.session_state["_pages"] = P
if "code" in st.query_params:  # back from Yahoo's login page
    handle_oauth_redirect()
    st.switch_page(P["setup"])
nav = st.navigation({
    "": [P["home"], P["matchup"], P["fa"], P["trades"]],
    "More": [P["players"], P["standings"], P["teams"], P["lineup"], P["model"], P["setup"]],
}, position="hidden")
nav.run()
