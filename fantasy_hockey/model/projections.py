"""Per-game rate projections (methodology doc section 4, adapted for in-season use).

Skaters
  rate = (sum_s w_s * age_adj_s * stat_s + k * peer_mean) / (sum_s w_s * gp_s + k)
  - seasons: current-to-date, last year, two years back, weights 1.0/0.7/0.45
    (the current season is just the most recent sample, which is what the
    doc's "rest-of-season re-projection" amounts to)
  - peer group = F/D x ice-time tercile
  - k = per-game variance / between-player variance, estimated from the data by
    method of moments (Poisson per-game variance, since game logs aren't pulled)
  - age_adj: empirical age curve fit on year-over-year changes, separately for
    an offensive and a physical family
Goalies
  start share, and per-start W, L, SHO, SA shrunk toward the goalie pool; SV%
  shrunk with a binomial constant estimated from the pool.
Availability
  share of team games played, shrunk toward the group norm, minus an age>32
  penalty; status multipliers are applied later (they depend on the horizon).
Overrides
  overrides.csv (player_key or name, avail, rate_mult, start_share, note).
"""
from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd

from ..config import GOALIE_STATS, PHYSICAL_STATS, SKATER_STATS
from ..data import LeagueData

OFFENSIVE = [s for s in SKATER_STATS if s not in PHYSICAL_STATS and s != "pm"]


def _group(positions: list[str], is_goalie: bool) -> str:
    if is_goalie:
        return "G"
    return "D" if positions and positions[0] == "D" else "F"


def fit_age_curves(stats: pd.DataFrame, players: pd.DataFrame, current_season: int) -> dict[str, tuple[float, float]]:
    """Return {family: (b0, b1)} where yearly log-change at age a = b0 + b1*a."""
    ages = players.set_index("nhl_id").age
    sk = stats[stats.gp >= 20].copy()
    sk["age"] = sk.nhl_id.map(ages) - (current_season - sk.season)
    sk = sk.dropna(subset=["age"])
    out = {}
    for fam, cols in (("off", OFFENSIVE), ("phys", [c for c in SKATER_STATS if c in PHYSICAL_STATS])):
        cols = [c for c in cols if c in sk.columns]
        means = (sk[cols].sum() / sk.gp.sum()).replace(0, np.nan)
        idx = (sk[cols].div(sk.gp, axis=0) / means).mean(axis=1)
        sk["idx_" + fam] = idx
        nxt = sk[["nhl_id", "season", "age", "gp", "idx_" + fam]].copy()
        nxt["season"] -= 1
        pair = sk.merge(nxt, on=["nhl_id", "season"], suffixes=("", "_n"))
        # exclude the partial current season from curve fitting
        pair = pair[(pair.season + 1) < current_season]
        pair = pair[(pair["idx_" + fam] > 0.05) & (pair["idx_" + fam + "_n"] > 0.05)]
        if len(pair) < 40:
            out[fam] = (0.0, 0.0)
            continue
        y = np.log(pair["idx_" + fam + "_n"] / pair["idx_" + fam])
        wt = 1 / (1 / pair.gp + 1 / pair.gp_n)
        A = np.vstack([np.ones(len(pair)), pair.age.values]).T
        W = np.sqrt(wt.values)
        b, *_ = np.linalg.lstsq(A * W[:, None], y.values * W, rcond=None)
        out[fam] = (float(b[0]), float(b[1]))
    return out


def _age_factor(curve: tuple[float, float], age_then: float, age_now: float) -> float:
    b0, b1 = curve
    total = 0.0
    a = age_then
    while a < age_now - 1e-9:
        total += float(np.clip(b0 + b1 * a, -0.15, 0.10))
        a += 1
    return float(np.exp(total))


def _mom_k(num: np.ndarray, den: np.ndarray, min_n: float = 10) -> tuple[float, float]:
    """Return (pool mean, k) for Poisson-ish rates by method of moments."""
    m = den >= min_n
    if m.sum() < 8 or den[m].sum() <= 0:
        mu = num.sum() / max(den.sum(), 1)
        return mu, 30.0
    mu = num[m].sum() / den[m].sum()
    r = num[m] / den[m]
    tau2 = np.average((r - mu) ** 2 - mu / den[m], weights=den[m])
    if mu <= 0:
        return 0.0, 30.0
    tau2 = max(tau2, (0.05 * mu) ** 2)
    return mu, float(np.clip(mu / tau2, 3, 400))


def project(ld: LeagueData, settings: dict, overrides_path: Path | None = None) -> pd.DataFrame:
    season = int(ld.settings["season"])
    sw = settings["projection"]["season_weights"]
    weights = {season: sw[0], season - 1: sw[1], season - 2: sw[2]}
    P = ld.players.copy()
    P["group"] = [_group(p, g) for p, g in zip(P.positions, P.is_goalie)]
    S = ld.stats[ld.stats.season.isin(weights)].copy()
    S["_wt"] = S.season.map(weights)
    tg = ld.team_games.set_index(["season", "team"]).games_played if len(ld.team_games) else pd.Series(dtype=float)
    team_now = P.set_index("nhl_id").nhl_team
    curves = fit_age_curves(ld.stats, P, season)
    age_now = P.set_index("nhl_id").age

    # ---- tiers from most recent meaningful ice time ----
    latest = S[S.gp >= 5].sort_values("season").groupby("nhl_id").toi_pg.last()
    P["toi_pg"] = P.nhl_id.map(latest)
    P["tier"] = 2
    for grp in ("F", "D"):
        m = (P.group == grp) & P.toi_pg.notna()
        if m.sum() >= 6:
            q = P.loc[m, "toi_pg"].quantile([1 / 3, 2 / 3]).values
            P.loc[m, "tier"] = np.where(P.loc[m, "toi_pg"] >= q[1], 0, np.where(P.loc[m, "toi_pg"] >= q[0], 1, 2))
    P.loc[P.group == "G", "tier"] = 0

    # ---- skaters ----
    sk_ids = set(P.loc[P.group != "G", "nhl_id"])
    SS = S[S.nhl_id.isin(sk_ids)].copy()
    for c in SKATER_STATS:
        if c not in SS.columns:
            SS[c] = 0.0
    SS["age_then"] = SS.nhl_id.map(age_now) - (season - SS.season)
    adj_off = [_age_factor(curves["off"], a, a + (season - s)) if pd.notna(a) else 1.0 for a, s in zip(SS.age_then, SS.season)]
    adj_phys = [_age_factor(curves["phys"], a, a + (season - s)) if pd.notna(a) else 1.0 for a, s in zip(SS.age_then, SS.season)]
    SS["adj_off"], SS["adj_phys"] = adj_off, adj_phys
    agg = {"den": (SS._wt * SS.gp).groupby(SS.nhl_id).sum()}
    for c in SKATER_STATS:
        adj = SS.adj_phys if c in PHYSICAL_STATS else SS.adj_off
        agg[c] = (SS._wt * SS[c] * (1 if c == "pm" else adj)).groupby(SS.nhl_id).sum()
    A = pd.DataFrame(agg)
    sk = P[P.group != "G"][["player_key", "nhl_id", "group", "tier"]].join(A, on="nhl_id").fillna({"den": 0})
    for c in SKATER_STATS:
        sk[c] = sk[c].fillna(0.0)
    ks = {}
    for (grp, tier), idx in sk.groupby(["group", "tier"]).groups.items():
        sub = sk.loc[idx]
        for c in SKATER_STATS:
            if c == "pm":
                mu = sub[c].sum() / max(sub.den.sum(), 1)
                k = 60.0
            else:
                mu, k = _mom_k(sub[c].values, sub.den.values)
            sk.loc[idx, "rate_" + c] = (sub[c] + k * mu) / (sub.den + k)
            ks[(grp, tier, c)] = k
    sk["sample_gp"] = sk.den

    # ---- availability (share of team games played) ----
    def team_gp(row):
        try:
            return tg.loc[(row.season, team_now.get(row.nhl_id, ""))]
        except KeyError:
            return 82 if row.season < season else max(row.gp, 1)
    S["team_gp"] = [team_gp(r) for r in S.itertuples()]
    S["team_gp"] = np.maximum(S.team_gp, S.gp)
    av_num = (S._wt * S.gp).groupby(S.nhl_id).sum()
    av_den = (S._wt * S.team_gp).groupby(S.nhl_id).sum()
    av_prior, av_k = 0.88, 40.0
    avail = (av_num + av_k * av_prior) / (av_den + av_k)
    P["avail_hist"] = P.nhl_id.map(avail).fillna(av_prior)
    P["avail_hist"] -= 0.01 * np.clip(P.age.fillna(27) - 32, 0, None)
    P.loc[P.group == "G", "avail_hist"] = 1.0  # goalie volume lives in start share
    P["avail_hist"] = P.avail_hist.clip(0.3, 1.0)

    # ---- goalies ----
    gid = set(P.loc[P.group == "G", "nhl_id"])
    GS = S[S.nhl_id.isin(gid)].copy()
    for c in GOALIE_STATS:
        if c not in GS.columns:
            GS[c] = 0.0
    gw = {season: 1.0, season - 1: 0.35, season - 2: 0.15}
    GS["ws"] = GS.season.map(gw)
    share = ((GS.ws * GS.gs).groupby(GS.nhl_id).sum() + 10 * 0.3) / ((GS.ws * GS.team_gp).groupby(GS.nhl_id).sum() + 10)
    gagg = pd.DataFrame({c: (GS._wt * GS[c]).groupby(GS.nhl_id).sum() for c in GOALIE_STATS})
    g = P[P.group == "G"][["player_key", "nhl_id", "group", "tier"]].join(gagg, on="nhl_id").fillna(0.0)
    g["share"] = g.nhl_id.map(share).fillna(0.1)
    pool_gs = max(g.gs.sum(), 1)
    for c, k in (("w", 25), ("l", 25), ("sho", 80), ("sa", 15)):
        mu = g[c].sum() / pool_gs
        g["ps_" + c] = (g[c] + k * mu) / (g.gs + k)
    p_sv = g.sv.sum() / max(g.sa.sum(), 1)
    m = g.sa >= 300
    if m.sum() >= 6:
        r = g.sv[m] / g.sa[m]
        tau2 = np.average((r - p_sv) ** 2 - p_sv * (1 - p_sv) / g.sa[m], weights=g.sa[m])
        k_sv = float(np.clip(p_sv * (1 - p_sv) / max(tau2, 1e-6), 500, 5000))
    else:
        k_sv = 2000.0
    g["svpct"] = (g.sv + k_sv * p_sv) / (g.sa + k_sv)
    g["ps_sv"] = g.ps_sa * g.svpct
    g["ps_ga"] = g.ps_sa - g.ps_sv
    toi_ps = settings["projection"]["goalie_minutes_per_start"]
    g["ps_toi_min"] = toi_ps
    g["ps_gs"] = 1.0
    g["sample_gp"] = g.gs

    out = P[["player_key", "nhl_id", "name", "nhl_team", "positions", "is_goalie", "status", "owner",
             "selected_position", "pct_owned", "age", "group", "tier", "toi_pg", "avail_hist"]].copy()
    sk_cols = ["rate_" + c for c in SKATER_STATS]
    g_cols = ["share", "svpct"] + ["ps_" + c for c in GOALIE_STATS]
    out = out.merge(sk[["player_key", "sample_gp"] + sk_cols], on="player_key", how="left")
    out = out.merge(g[["player_key"] + g_cols].rename(columns={}), on="player_key", how="left")
    gs_sample = g.set_index("player_key").sample_gp
    out["sample_gp"] = out.sample_gp.fillna(out.player_key.map(gs_sample)).fillna(0)
    out[sk_cols + g_cols] = out[sk_cols + g_cols].fillna(0.0)
    out["rate_mult"] = 1.0
    out["override_note"] = ""

    if overrides_path and Path(overrides_path).exists():
        ov = pd.read_csv(overrides_path)
        for r in ov.itertuples():
            key = getattr(r, "player_key", None)
            m = (out.player_key == key) if isinstance(key, str) and key else (out.name.str.lower() == str(getattr(r, "name", "")).lower())
            if not m.any():
                continue
            for col in ("avail", "rate_mult", "start_share"):
                v = getattr(r, col, np.nan)
                if pd.notna(v) and v != "":
                    tgt = {"avail": "avail_hist", "start_share": "share"}.get(col, col)
                    out.loc[m, tgt] = float(v)
            out.loc[m, "override_note"] = str(getattr(r, "note", "override"))
        out.loc[:, sk_cols] = out[sk_cols].mul(out.rate_mult, axis=0)
    out.attrs["age_curves"] = curves
    out.attrs["k_sv"] = k_sv
    out.attrs["shrink_k"] = {f"{a}{b}:{c}": v for (a, b, c), v in ks.items()}
    return out
