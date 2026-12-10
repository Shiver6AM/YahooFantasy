"""Streamlit pages, laid out phone-first (single column, cards, short tables)."""
from __future__ import annotations

import numpy as np
import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from ..model.moves import best_per_add
from ..sources import live
from ..sources.yahoo import YahooAuthError, oauth_from_settings
from .common import (BLUE, GRAY, LIGHT_BLUE, RED, SEQ_BLUE, cache_key, card, cat_dec, cat_label, chips,
                     fa_results, pct, pos_str, refresh_now, settings, show_chart, signed, snapshot_age_hours,
                     stat_grid, tone, units_label, league_configured, my_team_view, yahoo_api_configured)


def _status(r) -> str:
    return r.status if isinstance(r.status, str) and r.status else ""


def _player_sub(A, r, owner=False) -> str:
    bits = [pos_str(r.positions), r.nhl_team]
    if owner:
        bits.append(A.ld.team_name(r.owner) if r.owner else "Free agent")
    bits.append(f"{int(r.games_this_week)} GP this wk")
    if pd.notna(getattr(r, "form", np.nan)) and getattr(r, "recent_gp", 0) >= 3:
        f = r.form
        if f >= 1.3:
            bits.append("🔥 hot")
        elif f <= 0.7:
            bits.append("🧊 cold")
    return " · ".join(bits)


# ======================================================================= home
def home(A):
    ld, me = A.ld, A.my_team
    st.markdown(f"## {ld.team_name(me)}")
    st.caption(f"{ld.settings['league_name']} · week {A.week} · {ld.settings['today']}"
               + (" · **DEMO DATA**" if ld.settings.get("source") == "demo" else ""))
    stn = A.hist["standings"].set_index("team_key")
    pw = A.power
    items = []
    if me in stn.index:
        r = stn.loc[me]
        items += [("Record", f"{r.W}-{r.L}-{r['T']}", f"#{list(stn.index).index(me) + 1} of {len(stn)}"),
                  ("All-play", pct(r.ap_pct), "vs every team, every week"),
                  ("Luck", f"{r.luck:+.1f}", "wins vs all-play expectation")]
    items.append(("Power rank", f"#{int(pw.loc[me, 'rank'])}", f"proj. strength {pct(pw.loc[me, 'proj_strength'])}"))
    stat_grid(items)

    opp, h, s = A.matchup()
    if opp is not None:
        st.markdown("#### This week")
        card(f"vs {ld.team_name(opp)}", f"Expected categories {s['exp_cat_wins']:.1f} – {len(h) - s['exp_cat_wins']:.1f}",
             pct(s["p_win"]), "win chance", tone="pos" if s["p_win"] >= 0.5 else "neg")
        swing = [cat_label(A, k) for k in h[h.swing].cat]
        if swing:
            st.caption("Swing categories — close enough to flip:")
            chips(swing)

    al = A.alerts()
    if al:
        st.markdown("#### Alerts")
        for sev, msg in al:
            {"error": st.error, "warning": st.warning}.get(sev, st.info)(msg)

    st.markdown("#### Best pickups")
    R = fa_results(A)
    if len(R):
        B = best_per_add(R, "d_ros").head(3)
        for r in B.itertuples():
            wk = f" · this wk {signed(r.d_week_cats, 1)} cats" if hasattr(r, "d_week_cats") and pd.notna(r.d_week_cats) else ""
            card(f"+ {r.add_name}", f"{r.add_pos} · {r.add_team} · drop {r.drop_name}{wk}",
                 signed(r.d_ros), units_label(A), tone=tone(r.d_ros))
        st.page_link(st.session_state["_pages"]["fa"], label="All free-agent targets →", icon="➕")

    st.markdown("#### Roster")
    for r in A.roster(me).itertuples():
        card(r.name, _player_sub(A, r), signed(r.vor_ros, 1), "value ROS", tone=tone(r.vor_ros), badge=_status(r))
    st.caption("Value ROS = projected category wins over a replacement-level free agent for the rest of the season.")


# ======================================================================= matchup
def matchup(A):
    ld = A.ld
    st.markdown("## Matchup")
    teams = list(ld.teams.team_key)
    wk_opts = [w for w in (A.week, A.week + 1) if w <= int(ld.settings["end_week"])]
    week = st.segmented_control("Week", wk_opts, default=A.week,
                                format_func=lambda w: f"Week {w}" + (" (now)" if w == A.week else " (next)")) or A.week
    with st.expander("Other team"):
        team = st.selectbox("Team", teams, index=teams.index(A.my_team), format_func=ld.team_name, label_visibility="collapsed")
    team = team if "team" in dir() else A.my_team
    opp, h, s = A.matchup(team, week)
    if opp is None:
        st.info("No opponent scheduled.")
        return
    st.markdown(f"**{ld.team_name(team)}** vs **{ld.team_name(opp)}**")
    stat_grid([("Win", pct(s["p_win"])), ("Tie", pct(s["p_tie"])),
               ("Exp. cats", f"{s['exp_cat_wins']:.1f}–{len(h) - s['exp_cat_wins']:.1f}")])
    h = h.copy()
    h["Category"] = h.cat.map(lambda k: cat_label(A, k))
    share = h.p_win + 0.5 * h.p_tie
    st.caption("Expected share of each category (win + ½ tie). Blue = you're favoured.")
    fig = go.Figure(go.Bar(x=share, y=h.Category, orientation="h",
                           marker_color=[BLUE if v >= 0.5 else RED for v in share],
                           text=[pct(v) for v in share], textposition="outside",
                           customdata=np.stack([h.p_win, h.p_tie, h.p_loss], axis=1),
                           hovertemplate="%{y}<br>win %{customdata[0]:.0%} · tie %{customdata[1]:.0%} · loss %{customdata[2]:.0%}<extra></extra>"))
    fig.add_vline(x=0.5, line_dash="dot", line_color=GRAY)
    fig.update_layout(xaxis=dict(range=[0, 1.15], tickformat=".0%"), yaxis=dict(autorange="reversed"), bargap=0.25)
    show_chart(fig, 30 * len(h) + 40)
    dec = {c["key"]: cat_dec(c) for c in ld.cats}
    st.dataframe(pd.DataFrame({
        "Cat": h.Category,
        "You": [round(m, dec[k]) for m, k in zip(h.mean_a, h.cat)],
        "Opp": [round(m, dec[k]) for m, k in zip(h.mean_b, h.cat)],
        "Win": h.p_win.map(pct), "⚡": h.swing.map({True: "⚡", False: ""}),
    }), width="stretch", hide_index=True)
    st.caption("Projected final totals = banked so far + remaining games with optimal daily lineups. ⚡ = swing category.")

    with st.expander("All matchups this week"):
        seen = set()
        for tk in teams:
            if tk in seen:
                continue
            o, hh, ss = A.matchup(tk, week)
            if o is None:
                continue
            seen |= {tk, o}
            card(f"{ld.team_name(tk)} vs {ld.team_name(o)}",
                 f"exp. cats {ss['exp_cat_wins']:.1f}–{len(hh) - ss['exp_cat_wins']:.1f}", pct(ss["p_win"]), "first team wins")


# ======================================================================= free agents
def free_agents(A):
    ld = A.ld
    st.markdown("## Free agents")
    R = fa_results(A)
    if not len(R):
        st.warning("No candidates found.")
        return
    has_week = "d_week_cats" in R
    mode = st.segmented_control("Optimize for", ["Rest of season", "This week"] if has_week else ["Rest of season"],
                                default="Rest of season") or "Rest of season"
    col = "d_ros" if mode == "Rest of season" else "d_week_cats"
    pos = st.pills("Position", ["C", "LW", "RW", "D", "G"], selection_mode="multi")
    B = best_per_add(R, col)
    if pos:
        B = B[B.add_pos.apply(lambda p: any(x in p.split("/") for x in pos))]
    st.caption(f"Each add/drop re-simulates your lineup night by night. "
               + ("Number = change in your projected category wins per week vs an average opponent (next "
                  f"{A.settings['analysis']['fa_horizon_days']} days)." if col == "d_ros" else
                  "Number = change in expected categories won in this week's matchup."))
    for r in B.head(25).itertuples():
        main = r.d_ros if col == "d_ros" else r.d_week_cats
        extra = []
        if has_week:
            extra.append(f"this wk {signed(r.d_week_win * 100, 0)}% win")
        if col != "d_ros":
            extra.append(f"ROS {signed(r.d_ros)}")
        extra.append(f"{int(r.games_this_week)} GP")
        if pd.notna(r.pct_owned):
            extra.append(f"{r.pct_owned:.0f}% owned")
        card(f"+ {r.add_name}", f"drop {r.drop_name} · {r.add_pos} · {r.add_team} · " + " · ".join(extra),
             signed(main), "ROS cats/wk" if col == "d_ros" else "cats this wk", tone=tone(main))
    if ld.settings.get("max_weekly_adds"):
        st.caption(f"Weekly add limit: {ld.settings['max_weekly_adds']}. Check waiver status before you move.")

    st.markdown("#### Open lineup slots this week")
    keys, starts, daily = A.week_lineup()
    n_slots = len(A.eng.slots)
    st.dataframe(pd.DataFrame([{"Day": pd.Timestamp(d).strftime("%a %d"), "Open": n_slots - len(lu),
                                "NHL games": int(A.eng.games_per_date[A.eng.dix[d]])} for d, lu in daily]),
                 width="stretch", hide_index=True)
    st.caption("Light nights (few NHL games) are where a streamer actually gets into your lineup.")


# ======================================================================= trades
def trades(A):
    ld = A.ld
    st.markdown("## Trades")
    tab1, tab2 = st.tabs(["Finder", "Analyzer"])
    partners = [t for t in ld.teams.team_key if t != A.my_team]
    with tab1:
        st.caption("Searches 1-for-1 to 2-for-2 deals with every team and keeps only trades that make **both** teams "
                   "better (re-simulating both rosters night by night). Ranked by your gain × how fair it is.")
        with st.expander("Options"):
            sel = st.multiselect("Partners", partners, default=partners, format_func=ld.team_name)
            size = st.segmented_control("Max players per side", [1, 2], default=2) or 2
            max_per = st.slider("Ideas per partner", 1, 10, 3)
        key = f"tr|{cache_key(A)}|{','.join(sel)}|{size}"
        if key not in st.session_state:
            if st.button("Find trades", type="primary", width="stretch"):
                bar = st.progress(0.0, "Searching…")
                st.session_state[key] = A.trades(progress=lambda x: bar.progress(min(x, 1.0)), partners=sel, max_size=size)
                bar.empty()
            else:
                st.caption("Takes a few seconds.")
        T = st.session_state.get(key)
        if T is not None:
            if not len(T):
                st.info("No trades found that help both sides.")
            for r in T.groupby("partner").head(max_per).head(30).itertuples():
                st.markdown(
                    f'<div class="fh-card"><div><div class="t">{r.partner}</div>'
                    f'<div class="sub">Give: <b>{r.give_names}</b><br>Get: <b>{r.get_names}</b>'
                    + (f"<br><i>{r.notes}</i>" if r.notes else "") +
                    f'</div></div><div class="r"><div class="n fh-pos">{signed(r.d_me)}</div><div class="nl">you</div>'
                    f'<div class="n" style="font-size:.9rem">{signed(r.d_other)}</div><div class="nl">them · fair {r.fairness:.0%}</div></div></div>',
                    unsafe_allow_html=True)
    with tab2:
        other = st.selectbox("Trade with", partners, format_func=ld.team_name, key="ta_other")
        V = A.values.set_index("player_key")
        lab = lambda k: f"{V.name[k]} ({pos_str(V.positions[k])}, {V.vor_ros[k]:+.1f})"
        mine = A.roster(A.my_team).player_key.tolist()
        theirs = A.roster(other).player_key.tolist()
        give = st.multiselect("You give", mine, format_func=lab)
        get = st.multiselect("You get", theirs, format_func=lab)
        if give and get and st.button("Analyze trade", type="primary", width="stretch"):
            res = A.analyze_trade(other, give, get)
            stat_grid([("You", signed(res["d_me"], 3), units_label(A)),
                       (ld.team_name(other)[:18], signed(res["d_other"], 3), units_label(A))])
            verdict = ("✅ Helps both teams" if res["d_me"] > 0 and res["d_other"] > 0 else
                       "⚠️ Helps you, hurts them — a hard sell" if res["d_me"] > 0 else
                       "❌ Hurts you" + (" (helps them)" if res["d_other"] > 0 else ""))
            st.markdown(f"**{verdict}**")
            notes = [f"you drop {V.name[res['drop_me']]}" if res.get("drop_me") else "",
                     f"they drop {V.name[res['drop_other']]}" if res.get("drop_other") else ""]
            if any(notes):
                st.caption("Assumes: " + "; ".join(n for n in notes if n))
            cdf = res["cats"]
            dec = {c["key"]: cat_dec(c) for c in ld.cats}
            st.dataframe(pd.DataFrame({
                "Cat": cdf.cat.map(lambda k: cat_label(A, k)),
                "You now": [round(v, dec[k]) for v, k in zip(cdf.me_before, cdf.cat)],
                "You after": [round(v, dec[k]) for v, k in zip(cdf.me_after, cdf.cat)],
                "Them after": [round(v, dec[k]) for v, k in zip(cdf.other_after, cdf.cat)],
            }), width="stretch", hide_index=True)
            st.caption("Projected weekly totals with optimal daily lineups.")


# ======================================================================= standings
def standings(A):
    ld = A.ld
    st.markdown("## Standings")
    s = A.hist["standings"]
    st.dataframe(pd.DataFrame({"Team": s.name, "Rec": s.apply(lambda r: f"{r.W}-{r.L}-{r['T']}", axis=1),
                               "All-play": s.ap_pct.map(pct), "Luck": s.luck.round(1)}),
                 width="stretch", hide_index=True)
    st.caption("All-play = record vs every team every week (de-noised strength). Luck = actual − all-play expected wins.")
    st.markdown("#### Power rankings")
    P = A.power
    fig = go.Figure(go.Bar(x=P.power[::-1], y=P.name[::-1], orientation="h",
                           marker_color=[BLUE if k == A.my_team else LIGHT_BLUE for k in P.index[::-1]],
                           text=[f"{v:.2f}" for v in P.power[::-1]], textposition="outside",
                           hovertemplate="%{y}<br>power %{x:.3f}<extra></extra>"))
    fig.add_vline(x=0.5, line_dash="dot", line_color=GRAY)
    fig.update_layout(xaxis=dict(range=[0, max(0.8, P.power.max() + 0.1)]))
    show_chart(fig, 32 * len(P) + 30)
    st.caption(f"Projected strength (next {A.settings['analysis']['trade_horizon_days']} days) blended with realized "
               f"all-play (weight {P.attrs.get('w_real', 0):.0%}). 0.5 = average.")
    cr = A.hist["cat_rank"]
    if len(cr) and A.my_team in cr.index:
        st.markdown("#### Your category ranks")
        mine = cr.loc[A.my_team]
        n = len(cr)
        fig = go.Figure(go.Bar(x=[cat_label(A, k) for k in mine.index], y=n + 1 - mine.values,
                               marker_color=[BLUE if v <= (n + 1) / 2 else RED for v in mine.values],
                               customdata=mine.values, hovertemplate="%{x}: avg rank %{customdata:.1f}<extra></extra>"))
        fig.update_yaxes(range=[0, n], tickvals=[1, n], ticktext=["worst", "best"])
        show_chart(fig, 240)
        with st.expander("Whole league heatmap"):
            c2 = cr.rename(index=ld.team_name, columns=lambda k: cat_label(A, k))
            fig = go.Figure(go.Heatmap(z=c2.values, x=list(c2.columns), y=list(c2.index),
                                       colorscale=[[0, SEQ_BLUE[-1]], [1, SEQ_BLUE[0]]], showscale=False,
                                       text=c2.round(0).values, texttemplate="%{text}",
                                       hovertemplate="%{y}<br>%{x}: avg rank %{z:.1f}<extra></extra>"))
            show_chart(fig, 40 * len(c2) + 40)


# ======================================================================= teams
def teams(A):
    ld = A.ld
    st.markdown("## Teams")
    keys = list(ld.teams.team_key)
    tk = st.selectbox("Team", keys, index=keys.index(A.my_team), format_func=ld.team_name)
    R = A.roster(tk)
    pw = A.power.loc[tk]
    n_act = len(A.eng.slots)
    stat_grid([("Power", f"#{int(pw['rank'])}"), ("Strength", pct(pw.proj_strength)),
               ("Record", pw.record if isinstance(pw.record, str) else "—"),
               ("Top-%d value" % n_act, f"{R.nlargest(n_act, 'vor_ros').vor_ros.sum():+.1f}")])
    rows = []
    for c in ld.cats:
        k = c["key"]
        vals = np.array([d[k][0] for d in A.ros_dists.values()], dtype=float)
        mine = A.ros_dists[tk][k][0]
        sd = np.nanstd(vals) or 1
        rows.append(dict(cat=cat_label(A, k), z=(mine - np.nanmean(vals)) / sd * (1 if c["higher"] else -1),
                         mine=mine, avg=np.nanmean(vals)))
    prof = pd.DataFrame(rows)
    st.caption("Projected weekly strength by category vs league average (SDs). Blue = above average.")
    fig = go.Figure(go.Bar(x=prof.z, y=prof.cat, orientation="h", marker_color=[BLUE if z >= 0 else RED for z in prof.z],
                           customdata=np.stack([prof.mine, prof.avg], axis=1),
                           hovertemplate="%{y}<br>%{customdata[0]:.2f}/wk vs avg %{customdata[1]:.2f}<extra></extra>"))
    fig.update_layout(yaxis=dict(autorange="reversed"))
    show_chart(fig, 26 * len(prof) + 40)
    if tk != A.my_team:
        h = A.eng.h2h(A.ros_dists[A.my_team], A.ros_dists[tk])
        sm = A.eng.matchup_summary(h)
        card("You vs them in a typical week", f"expected cats {sm['exp_cat_wins']:.1f}–{len(h) - sm['exp_cat_wins']:.1f}",
             pct(sm["p_win"]), "you win", tone="pos" if sm["p_win"] >= .5 else "neg")
    st.markdown("#### Roster")
    for r in R.itertuples():
        card(r.name, _player_sub(A, r), signed(r.vor_ros, 1), "value ROS", tone=tone(r.vor_ros), badge=_status(r))


# ======================================================================= players
def players(A):
    ld = A.ld
    st.markdown("## Players")
    V = A.values
    q = st.text_input("Search", placeholder="Player name")
    who = st.segmented_control("Show", ["Free agents", "All", "Mine"], default="Free agents") or "Free agents"
    with st.expander("Filters & ranking"):
        pos = st.pills("Position", ["C", "LW", "RW", "D", "G"], selection_mode="multi", key="pl_pos")
        sort = st.selectbox("Rank by", ["Value (ROS)", "Hybrid", "z-score", "This week", "Hot (14 days)"])
    d = V
    if q:
        d = d[d.name.str.contains(q, case=False, na=False)]
    if who == "Free agents":
        d = d[d.owner.isna()]
    elif who == "Mine":
        d = d[d.owner == A.my_team]
    if pos:
        d = d[d.positions.apply(lambda p: any(x in p for x in pos))]
    col = {"Value (ROS)": "vor_ros", "Hybrid": "hybrid", "z-score": "z", "This week": "this_week_value",
           "Hot (14 days)": "form"}[sort]
    if col == "form":
        d = d[d.recent_gp >= 4]
    d = d.sort_values(col, ascending=False).head(200)
    t = pd.DataFrame({"Player": d.name, "Pos": d.positions.apply(pos_str),
                      "Owner": d.owner.apply(lambda k: "FA" if not k else ld.team_name(k)[:12]),
                      "Value": d.vor_ros.round(1), "Rk": d.rank_hybrid, "GP": d.games_this_week.astype(int)})
    if who != "All":
        t = t.drop(columns="Owner")
    st.dataframe(t, width="stretch", hide_index=True, height=380)
    st.caption("Value = category wins over replacement, rest of season. Rk = hybrid rank (50/50 value and z-score). "
               "GP = games this week.")
    pick = st.selectbox("Player details", list(range(len(d))), index=None, placeholder="Pick a player…",
                        format_func=lambda i: d.name.iloc[i])
    if pick is not None:
        r = d.iloc[pick]
        st.markdown(f"#### {r['name']}")
        stat_grid([("Value ROS", f"{r.vor_ros:+.1f}"), ("Rank value / z / hybrid", f"{r.rank_vor} / {r.rank_z} / {r.rank_hybrid}"),
                   ("Games this / next wk", f"{int(r.games_this_week)} / {int(r.games_next_week)}"),
                   ("14-day form", "—" if pd.isna(r.form) else f"{r.form:.2f}×")])
        st.caption(f"{pos_str(r.positions)} · {r.nhl_team} · {ld.team_name(r.owner) if r.owner else 'Free agent'}"
                   + (f" · status {r.status}" if r.status else "") + (f" · override: {r.override_note}" if r.override_note else ""))
        rows = [{"Cat": c["abbr"], "Proj/wk": round(r["p_" + c["key"]], cat_dec(c)) if pd.notna(r["p_" + c["key"]]) else None,
                 "Value/wk": round(r["v_" + c["key"]], 3)} for c in ld.cats if (c["goalie"] == bool(r.is_goalie))]
        st.dataframe(pd.DataFrame(rows), width="stretch", hide_index=True)


# ======================================================================= lineup
def lineup(A):
    ld = A.ld
    st.markdown("## Lineup")
    keys, starts, daily = A.week_lineup()
    V = A.values.set_index("player_key")
    if not daily:
        st.info("No games left this week.")
    else:
        labels = [pd.Timestamp(d).strftime("%a %d") for d, _ in daily]
        pick = st.segmented_control("Day", labels, default=labels[0]) or labels[0]
        d, lu = daily[labels.index(pick)]
        order = {s: i for i, s in enumerate(["C", "LW", "RW", "F", "W", "D", "Util", "G"])}
        st.caption(f"{int(A.eng.games_per_date[A.eng.dix[d]])} NHL games · {len(lu)} of {len(A.eng.slots)} slots filled")
        for k, slot in sorted(lu.items(), key=lambda kv: order.get(kv[1], 99)):
            card(f"{slot} · {V.name[k]}", f"{pos_str(V.positions[k])} · {V.nhl_team[k]}", badge=V.status[k] or "")
        bench = [k for k in keys if k not in lu and A.eng.G[A.eng.pteam[A.eng.idx[k]], A.eng.dix[d]]]
        if bench:
            st.caption("Playing but benched: " + ", ".join(V.name[k] for k in bench))
        st.caption("Optimal multi-position lineup for that night (provably best given the projections).")
    st.markdown("#### Games per NHL team")
    wk = A.week
    rows = {}
    for w in [w for w in (wk, wk + 1) if w <= int(ld.settings["end_week"])]:
        s, e = ld.week_dates(w)
        lo = max(s, ld.today) if w == wk else s
        sub = ld.schedule[(ld.schedule.date >= lo.isoformat()) & (ld.schedule.date <= e.isoformat())]
        light = sub.groupby("date").team.transform("count") <= 16
        rows["This wk" if w == wk else "Next wk"] = sub.groupby("team").size()
        rows[("This" if w == wk else "Next") + " light"] = sub[light].groupby("team").size()
    T = pd.DataFrame(rows).fillna(0).astype(int).sort_values(list(rows)[0], ascending=False)
    T.index.name = "Team"
    st.dataframe(T, width="stretch")
    st.caption("Light = games on nights with ≤ 8 NHL games, when fringe skaters can actually get into lineups.")


# ======================================================================= model
def model(A):
    st.markdown("## Model")
    ci = A.cat_info.copy()
    ci.index = [cat_label(A, k) for k in ci.index]
    st.markdown("#### What each category is worth here")
    st.dataframe(pd.DataFrame({"Cat": ci.index, "Wins per unit": ci.slope.astype(float).round(4),
                               "σ used": ci.sigma.astype(float).round(2), "Signal/noise": ci.snr.astype(float).round(2)}),
                 width="stretch", hide_index=True)
    st.caption(f"One unit of a category = φ(0)/σ category wins (σ = spread of the weekly difference between two teams). "
               f"σ blends the model with your league's history: {A.n_matchups} completed matchups → "
               f"{float(ci.history_weight.iloc[0]):.0%} history weight. Low signal/noise = close to a coin flip each week.")
    st.markdown("#### Replacement level (top free agents)")
    st.dataframe(pd.Series(A.values.attrs["replacement"], name="cat wins/wk").round(3).to_frame(), width="stretch")
    with st.expander("How it works"):
        from pathlib import Path
        st.markdown((Path(__file__).resolve().parents[2] / "METHODOLOGY.md").read_text())


# ======================================================================= setup
def setup(A):
    s = settings()
    st.markdown("## Setup")
    latest = live.load_latest()
    opts = ["yahoo", "demo"] if (latest is not None or league_configured(s)) else ["demo"]
    cur = st.session_state.get("source", opts[0])
    choice = st.segmented_control("League shown", opts, default=cur if cur in opts else opts[0],
                                  format_func={"yahoo": "My Yahoo league", "demo": "Demo"}.get)
    if choice and choice != cur:
        st.session_state.source = choice
        st.rerun()
    if st.session_state.get("refresh_error"):
        st.error("Last refresh failed: " + st.session_state["refresh_error"])

    if not league_configured(s):
        st.markdown("#### Connect your league")
        st.markdown("""
Add your league id (the number in your Yahoo league's web address, e.g. `.../hockey/12345`) to the app's
**Secrets** (Streamlit Cloud: app ⋮ → Settings → Secrets) or to `settings.toml` locally, then reload:
```toml
[league]
league_id = "12345"
```
If the league is publicly viewable on Yahoo, that's all that's needed. A private league needs the
Yahoo API (see below).""")
    else:
        if latest is not None:
            age = snapshot_age_hours(latest)
            how = "Yahoo API" if latest.meta.get("source") == "yahoo" else "league's public pages"
            st.caption(f"**{latest.settings.get('league_name')}**, read from the {how} at {latest.meta.get('fetched')}"
                       + (f" ({age:.1f} h ago)" if age is not None else "")
                       + f". Refreshes itself after {s['app']['auto_refresh_hours']} h.")
            if latest.meta.get("unmatched_players"):
                st.caption("No NHL match (projected from peers): " + ", ".join(latest.meta["unmatched_players"]))
        if st.button("Refresh now", type="primary", width="stretch"):
            with st.status("Reading Yahoo and the NHL (first time ~3 min)…", expanded=True) as status:
                ok = refresh_now(log=st.write)
                status.update(label="Done" if ok else "Failed", state="complete" if ok else "error")
            if ok:
                st.session_state.source = "yahoo"
                st.session_state.pop("refresh_error", None)
                st.rerun()
        if latest is not None:
            _my_team_picker(s, latest)

    with st.expander("Yahoo API (optional: private leagues, or once Yahoo approves your app)"):
        _yahoo_api_setup(s)


def _my_team_picker(s, ld):
    st.markdown("#### Your team")
    keys = ld.teams.team_key.tolist()
    names = dict(zip(ld.teams.team_key, ld.teams.name))
    cur_key = live.resolve_team(ld.teams, my_team_view())
    if cur_key is None and ld.teams.is_mine.any():
        cur_key = ld.my_team
    pick = st.selectbox("Which team is yours?", [None] + keys, index=(keys.index(cur_key) + 1) if cur_key in keys else 0,
                        format_func=lambda k: "Choose…" if k is None else names[k])
    if pick is None:
        st.warning("Pick your team so the matchup, free agent and trade pages are about you.")
        return
    if pick != cur_key:
        st.session_state["my_team"] = pick   # this viewer only; others keep their own choice
        st.rerun()
    num = str(pick).split(".")[-1]
    default = str(s["league"].get("my_team", "")).strip()
    if default != num:
        st.caption("This only changes your view, for this visit. To make it the app's default for everyone "
                   "(and after restarts), set this in Secrets under [league]:")
        st.code(f'my_team = "{num}"', language="toml")


def _yahoo_api_setup(s):
    if not yahoo_api_configured(s):
        st.markdown("""
1. Create an app at **developer.yahoo.com/apps/create**: *Confidential Client*, redirect URI
   `https://localhost:8080`, permission *Fantasy Sports: Read*. Yahoo also has to approve the app
   for Fantasy data.
2. Add to **Secrets**:
```toml
[yahoo]
client_id = "..."
client_secret = "..."
redirect_uri = "https://localhost:8080"
```""")
        return
    try:
        oauth = oauth_from_settings(s)
    except YahooAuthError as e:
        st.error(str(e))
        return
    if oauth.authorized:
        st.success("Yahoo API login saved ✓ (used automatically; falls back to the public pages if Yahoo refuses)")
        if st.button("Log out of Yahoo", width="stretch"):
            oauth.logout()
            st.session_state.pop("new_refresh_token", None)
            st.cache_resource.clear(); st.cache_data.clear()
            st.rerun()
        if s["yahoo"].get("refresh_token"):
            st.caption("A refresh_token is saved in Secrets, so the app logs back in with it. "
                       "To start a fresh login, set refresh_token = \"\" in Secrets and reboot the app.")
    else:
        auto = str(s["yahoo"].get("redirect_uri", "oob")).startswith("https://") and "localhost" not in s["yahoo"]["redirect_uri"]
        if auto:
            st.link_button("Log in with Yahoo", oauth.authorize_url(), type="primary", width="stretch")
            st.caption("Approve on Yahoo and you'll be sent straight back here.")
        else:
            cid = oauth.client_id
            st.caption(f"Sending Yahoo: Client ID `{cid[:6]}…{cid[-4:]}` ({len(cid)} characters), "
                       f"redirect URI `{oauth.redirect_uri}`. Both must match your Yahoo app exactly.")
            st.markdown(f"1. [Open Yahoo authorization]({oauth.authorize_url()}) and approve.\n"
                        "2. Copy the whole address the browser lands on and paste it here.")
            code = st.text_input("Code (or the full redirect URL)")
            if code and st.button("Connect", type="primary"):
                try:
                    tok = oauth.exchange(code)
                    st.session_state["new_refresh_token"] = tok.get("refresh_token")
                    st.rerun()
                except YahooAuthError as e:
                    st.error(str(e))
    if st.session_state.get("new_refresh_token"):
        st.warning("Connected. On Streamlit Cloud the login is forgotten when the app restarts, so save this in "
                   "Secrets under [yahoo] to stay logged in:")
        st.code(f'refresh_token = "{st.session_state["new_refresh_token"]}"', language="toml")
