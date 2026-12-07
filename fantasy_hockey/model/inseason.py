"""In-season team tracking (methodology section 8): standings, all-play,
luck, category ranks, power rankings, matchup preview."""
from __future__ import annotations

import math
from datetime import timedelta

import numpy as np
import pandas as pd

from ..data import LeagueData
from .engine import CIDX, COMPONENTS, Engine


def _cmp(cats, a: pd.Series, b: pd.Series) -> tuple[int, int, int]:
    w = l = t = 0
    for c in cats:
        k = c["key"]
        va, vb = a.get(k, np.nan), b.get(k, np.nan)
        na, nb = pd.isna(va), pd.isna(vb)
        if na or nb:
            if na and nb:
                t += 1
            elif na:
                l += 1
            else:
                w += 1
            continue
        if abs(va - vb) < 1e-9:
            t += 1
        elif (va > vb) == c["higher"]:
            w += 1
        else:
            l += 1
    return w, l, t


def history_tables(ld: LeagueData) -> dict:
    cats = ld.cats
    headone = ld.settings.get("scoring_type", "head") == "headone"
    W = ld.weekly[ld.weekly.complete] if len(ld.weekly) else ld.weekly
    M = ld.matchups[ld.matchups.complete] if len(ld.matchups) else ld.matchups
    teams = list(ld.teams.team_key)
    # actual record
    rec = []
    for tk in teams:
        m = M[M.team_key == tk]
        if headone:
            w = int((m.wins > m.losses).sum()); l = int((m.wins < m.losses).sum()); t = int((m.wins == m.losses).sum())
        else:
            w, l, t = int(m.wins.sum()), int(m.losses.sum()), int(m.ties.sum())
        rec.append(dict(team_key=tk, W=w, L=l, T=t))
    rec = pd.DataFrame(rec)
    rec["pct"] = (rec.W + 0.5 * rec["T"]) / (rec.W + rec.L + rec["T"]).replace(0, np.nan)
    # all-play per week
    ap_rows = []
    for wk, grp in W.groupby("week"):
        g = grp.set_index("team_key")
        for a in g.index:
            tw = tl = tt = 0
            mw = 0.0
            for b in g.index:
                if a == b:
                    continue
                w, l, t = _cmp(cats, g.loc[a], g.loc[b])
                tw, tl, tt = tw + w, tl + l, tt + t
                mw += 1.0 if w > l else (0.5 if w == l else 0.0)
            n_opp = len(g) - 1
            ap_rows.append(dict(week=wk, team_key=a, ap_w=tw, ap_l=tl, ap_t=tt,
                                ap_pct=(tw + 0.5 * tt) / max(tw + tl + tt, 1),
                                ap_match_pct=mw / max(n_opp, 1)))
    AP = pd.DataFrame(ap_rows)
    if len(AP):
        unit = "ap_match_pct" if headone else "ap_pct"
        season_ap = AP.groupby("team_key").agg(ap_pct=(unit, "mean"), weeks=("week", "nunique"))
    else:
        season_ap = pd.DataFrame(columns=["ap_pct", "weeks"])
    st = rec.merge(season_ap, left_on="team_key", right_index=True, how="left")
    n_units = (st.W + st.L + st["T"])
    st["exp_W"] = st.ap_pct * n_units
    st["luck"] = (st.W + 0.5 * st["T"]) - st.exp_W
    st["name"] = st.team_key.map(ld.teams.set_index("team_key").name)
    st = st.sort_values(["pct", "ap_pct"], ascending=False).reset_index(drop=True)
    st.index += 1
    # category ranks per week (1 = best)
    ranks = []
    for wk, grp in W.groupby("week"):
        for c in cats:
            r = grp[c["key"]].rank(ascending=not c["higher"], method="average")
            for tk, v in zip(grp.team_key, r):
                ranks.append(dict(week=wk, team_key=tk, cat=c["key"], rank=v))
    R = pd.DataFrame(ranks)
    cat_rank = R.pivot_table(index="team_key", columns="cat", values="rank", aggfunc="mean") if len(R) else pd.DataFrame()
    if len(cat_rank):
        cat_rank = cat_rank[[c["key"] for c in cats if c["key"] in cat_rank.columns]]
    return dict(standings=st, allplay_weekly=AP, cat_rank=cat_rank, cat_rank_weekly=R)


def normalized_history(ld: LeagueData) -> pd.DataFrame:
    """Completed weeks with counting categories scaled to a 7-day week (week 1
    and holiday weeks are longer than seven days)."""
    W = ld.weekly[ld.weekly.complete].copy() if len(ld.weekly) else pd.DataFrame()
    if not len(W):
        return W
    for wk in W.week.unique():
        s, e = ld.week_dates(int(wk))
        f = 7.0 / ((e - s).days + 1)
        for c in ld.cats:
            if c["kind"] == "count":
                W.loc[W.week == wk, c["key"]] *= f
    return W


def power_rankings(ld: LeagueData, hist: dict, proj_allplay: pd.DataFrame, prior_weeks: float) -> pd.DataFrame:
    st = hist["standings"].set_index("team_key")
    proj = proj_allplay.mean(axis=1)
    weeks = float(st.weeks.max()) if "weeks" in st and st.weeks.notna().any() else 0.0
    w_real = weeks / (weeks + prior_weeks) if weeks else 0.0
    out = pd.DataFrame({"name": ld.teams.set_index("team_key").name, "proj_strength": proj})
    out["realized"] = st.ap_pct.reindex(out.index)
    out["power"] = w_real * out.realized.fillna(out.proj_strength) + (1 - w_real) * out.proj_strength
    out["record"] = st.apply(lambda r: f"{r.W}-{r.L}-{r['T']}", axis=1).reindex(out.index)
    out["luck"] = st.luck.reindex(out.index)
    out = out.sort_values("power", ascending=False)
    out["rank"] = range(1, len(out) + 1)
    out.attrs["w_real"] = w_real
    return out


# ---------------- current-week matchup preview ----------------
def accumulated(ld: LeagueData, week: int, team_key: str) -> np.ndarray:
    """Component totals already banked this week, reconstructed from the
    category totals Yahoo reports (ratios are rebuilt from SV, SV%, GAA)."""
    acc = np.zeros(len(COMPONENTS))
    W = ld.weekly
    row = W[(W.week == week) & (W.team_key == team_key)]
    if not len(row):
        return acc
    r = row.iloc[0]
    for c in ld.cats:
        k = c["key"]
        if c["kind"] == "count" and k in CIDX and pd.notna(r.get(k)):
            acc[CIDX[k]] = float(r[k])
    sv = acc[CIDX["sv"]]
    svp = r.get("svpct", np.nan)
    gaa = r.get("gaa", np.nan)
    if sv > 0 and pd.notna(svp) and svp > 0:
        sa = sv / svp
        acc[CIDX["sa"]] = sa
        ga = sa - sv
        acc[CIDX["ga"]] = ga
        if pd.notna(gaa) and gaa > 0:
            acc[CIDX["toi_min"]] = ga * 60 / gaa
        else:
            acc[CIDX["toi_min"]] = 0.0
    return acc


def week_projection(eng: Engine, team_key: str, week: int, roster=None) -> dict:
    ld = eng.ld
    ws, we = ld.week_dates(week)
    start = max(ld.today, ws)
    roster = roster if roster is not None else eng.rosters()[team_key]
    rem, nd, starts = eng.simulate(roster, start, we, "week")
    acc = accumulated(ld, week, team_key) if ld.today > ws else np.zeros(len(COMPONENTS))
    total = acc + rem
    d_tot = eng.cat_dist(total)
    d_rem = eng.cat_dist(rem)
    out = {}
    for c in eng.cats:
        k = c["key"]
        m, v, integer = d_tot[k]
        if c["kind"] == "count":
            v = d_rem[k][1] if rem[CIDX[k]] > 0 else 0.01
        else:
            base = "sa" if k == "svpct" else "toi_min"
            frac = rem[CIDX[base]] / total[CIDX[base]] if total[CIDX[base]] > 0 else 1.0
            v = d_tot[k][1] * max(frac, 0.02)
        out[k] = (m, max(v, 1e-6), integer)
    return dict(dist=out, starts=starts, acc=acc, rem=rem, days=nd)


def matchup_preview(eng: Engine, week: int, team_key: str, opp_key: str) -> tuple[pd.DataFrame, dict]:
    a = week_projection(eng, team_key, week)
    b = week_projection(eng, opp_key, week)
    h = eng.h2h(a["dist"], b["dist"])
    h["swing"] = (h.p_win - 0.5).abs() < 0.15
    s = eng.matchup_summary(h)
    return h, s


def current_opponent(ld: LeagueData, week: int, team_key: str):
    m = ld.matchups[(ld.matchups.week == week) & (ld.matchups.team_key == team_key)]
    return m.opp_key.iloc[0] if len(m) else None
