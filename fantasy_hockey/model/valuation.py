"""Player value over replacement (methodology section 5), in-season flavour.

Unit: category wins added per week ("CW/wk") over a replacement player. In a
'head' (each category counts) league that is directly standings currency; in
a 'headone' league it converts to matchup wins via the pivot probability.

Replacement level: in-season the free-agent pool *is* replacement, so it's the
mean value of the top-N healthy free agents at each position, blended toward
the position-agnostic level (cap 0.6, as the doc recommends). Each player is
measured against the cheapest-to-fill position he's eligible for.

Rankings exposed side by side: WAR-style (VOR), plain z-score, and a hybrid.
"""
from __future__ import annotations

from datetime import timedelta

import numpy as np
import pandas as pd

from ..config import SKATER_POS
from .engine import CIDX, COMPONENTS, Engine


def value_players(eng: Engine) -> pd.DataFrame:
    ld, P, s = eng.ld, eng.proj, eng.settings
    today = ld.today
    end = ld.season_end()
    days_left = max((end - today).days + 1, 1)
    weeks_left = days_left / 7.0
    ros_games = eng.games_in_window(P.player_key, today, end)
    wk_start, wk_end = ld.week_dates(int(ld.settings["current_week"]))
    this_week = eng.games_in_window(P.player_key, max(today, wk_start), wk_end)
    nxt = int(ld.settings["current_week"]) + 1
    try:
        n_start, n_end = ld.week_dates(nxt)
        next_week = eng.games_in_window(P.player_key, n_start, n_end)
    except KeyError:
        next_week = np.zeros(len(P))

    pgv = eng.per_game_value()
    gpw = ros_games * eng.avail_ros / weeks_left  # expected games per week (goalie share is inside C)
    out = P[["player_key", "name", "nhl_team", "positions", "is_goalie", "status", "owner",
             "selected_position", "pct_owned", "age", "group", "avail_hist", "sample_gp", "override_note"]].copy()
    out["ros_team_games"] = ros_games
    out["games_this_week"] = this_week
    out["games_next_week"] = next_week
    out["gp_per_week"] = gpw
    out["value_per_game"] = pgv
    out["raw_week"] = pgv * gpw

    # per-category weekly value (explains where a player's value comes from)
    for c in eng.cats:
        k, sl = c["key"], eng.slope[c["key"]]
        if c["kind"] == "count":
            col = eng.C[:, CIDX[k]] if k in CIDX else np.zeros(len(P))
            out["v_" + k] = (1 if c["higher"] else -1) * sl * col * gpw
            out["p_" + k] = col * gpw  # projected weekly amount
        elif k == "svpct":
            sa, sv = eng.C[:, CIDX["sa"]], eng.C[:, CIDX["sv"]]
            out["v_" + k] = sl * (sv - eng.base["svpct"] * sa) / eng.base["sa"] * gpw
            out["p_" + k] = np.where(sa > 0, sv / np.maximum(sa, 1e-9), np.nan)
        elif k == "gaa":
            ga, toi = eng.C[:, CIDX["ga"]], eng.C[:, CIDX["toi_min"]]
            out["v_" + k] = sl * (eng.base["gaa"] * toi / 60 - ga) * 60 / eng.base["toi"] * gpw
            out["p_" + k] = np.where(toi > 0, ga * 60 / np.maximum(toi, 1e-9), np.nan)

    # ---- replacement level from the actual free-agent pool ----
    vs = s["valuation"]
    depth, blend = int(vs["replacement_depth"]), min(float(vs["agnostic_blend"]), 0.6)
    fa = out[out.owner.isna() & (eng.avail_week > 0)]
    repl = {}
    sk_fa = fa[~fa.is_goalie].raw_week.sort_values(ascending=False)
    agnostic = sk_fa.head(depth).mean() if len(sk_fa) else 0.0
    slot_pos = [p for p in SKATER_POS if p in ld.settings["roster_slots"]] or list(SKATER_POS)
    for pos in slot_pos:
        v = fa[fa.positions.apply(lambda ps: pos in ps)].raw_week.sort_values(ascending=False).head(depth)
        specific = v.mean() if len(v) else agnostic
        repl[pos] = (1 - blend) * specific + blend * agnostic
    gv = fa[fa.is_goalie].raw_week.sort_values(ascending=False).head(depth)
    repl["G"] = gv.mean() if len(gv) else 0.0

    def repl_for(row):
        if row.is_goalie:
            return repl["G"]
        opts = [repl[p] for p in row.positions if p in repl]
        return min(opts) if opts else agnostic
    out["replacement"] = out.apply(repl_for, axis=1)
    out["vor_week"] = out.raw_week - out.replacement
    out["vor_ros"] = out.vor_week * weeks_left
    out["this_week_value"] = pgv * this_week * eng.avail_week

    # ---- z-scores (same projections, equal category weights) ----
    out["z"] = 0.0
    for grp_goalie in (False, True):
        m = out.is_goalie == grp_goalie
        pool = out[m].nlargest(300 if not grp_goalie else 70, "raw_week")
        for c in eng.cats:
            if c["goalie"] != grp_goalie:
                continue
            col = "v_" + c["key"]
            sl = eng.slope[c["key"]] or 1
            vals = out.loc[m, col] / sl  # undo slope -> equal weighting
            pv = pool[col] / sl
            sd = pv.std() or 1
            out.loc[m, "z"] += (vals - pv.mean()) / sd
    num = out.select_dtypes("number").columns
    out[num] = out[num].replace([np.inf, -np.inf], np.nan)
    for c in ("raw_week", "vor_week", "vor_ros", "z", "this_week_value"):
        out[c] = out[c].fillna(out[c].min() if out[c].notna().any() else 0.0)
    # ---- rankings ----
    out["rank_vor"] = out.vor_ros.rank(ascending=False, method="min").astype(int)
    out["pct_vor"] = out.vor_ros.rank(pct=True)
    out["pct_z"] = out.groupby("is_goalie").z.rank(pct=True)
    w = float(vs["hybrid_weight_war"])
    out["hybrid"] = w * out.pct_vor + (1 - w) * out.pct_z
    out["rank_z"] = out.z.rank(ascending=False, method="min").astype(int)
    out["rank_hybrid"] = out.hybrid.rank(ascending=False, method="min").astype(int)
    out = out.join(_recent_form(eng), on="player_key")
    out.attrs["replacement"] = repl
    out.attrs["weeks_left"] = weeks_left
    return out


def _recent_form(eng: Engine) -> pd.DataFrame:
    """Last-14-day value per game vs projected value per game (display only:
    recent form is mostly noise and is deliberately not fed into projections)."""
    ld, P = eng.ld, eng.proj
    R = ld.recent
    if R is None or not len(R):
        return pd.DataFrame(columns=["recent_gp", "form"])
    R = R.set_index("nhl_id")
    rows = []
    for i, r in P.iterrows():
        nid = r.nhl_id
        if nid not in R.index:
            continue
        rr = R.loc[nid]
        gp = float(rr.get("gp", 0) or 0)
        if gp <= 0:
            continue
        comp = np.zeros(len(COMPONENTS))
        if r.is_goalie:
            gs = float(rr.get("gs", 0) or 0)
            if gs <= 0:
                continue
            for c in ("gs", "w", "l", "ga", "sa", "sv", "sho", "toi_min"):
                comp[CIDX[c]] = float(rr.get(c, 0) or 0) / gs * r.share
            gp = gs
        else:
            for c in COMPONENTS:
                if c in rr.index and c in CIDX and c not in ("gs", "w", "l", "ga", "sa", "sv", "sho", "toi_min"):
                    comp[CIDX[c]] = float(rr.get(c, 0) or 0) / gp
        save = eng.C[i].copy()
        eng.C[i] = comp
        v_recent = eng.per_game_value(np.array([i]))[0]
        eng.C[i] = save
        v_proj = eng.per_game_value(np.array([i]))[0]
        rows.append((r.player_key, gp, v_recent / v_proj if abs(v_proj) > 1e-6 else np.nan))
    return pd.DataFrame(rows, columns=["player_key", "recent_gp", "form"]).set_index("player_key")
