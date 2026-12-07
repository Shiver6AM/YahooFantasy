"""Team-week simulation engine.

Turns rosters + the real NHL schedule into projected weekly category
distributions, assuming every manager sets an optimal lineup every day
(section 6 assignment, run per day against who actually plays that night).
Those distributions drive matchup previews, all-play strength, free-agent and
trade evaluation, so every team-level number shares one model.

Category model (methodology section 3)
  For each category, sigma_D = sd of (team A weekly total - team B weekly
  total) for two random teams. The value of one more unit of a category is
  phi(0)/sigma_D category wins. sigma_D comes from this projection model and,
  as matchups complete, is shrunk toward the league's own observed spread with
  weight n/(n+150).
"""
from __future__ import annotations

import math
from datetime import date, timedelta

import numpy as np
import pandas as pd

from ..config import CAT_BY_KEY, GOALIE_STATS, SKATER_STATS
from ..data import LeagueData
from .lineup import active_slots, assign

COMPONENTS = SKATER_STATS + GOALIE_STATS
CIDX = {c: i for i, c in enumerate(COMPONENTS)}
PHI0 = 1 / math.sqrt(2 * math.pi)


def _erf(x):
    # Abramowitz-Stegun 7.1.26 (|error| < 1.5e-7), vectorized
    x = np.asarray(x, dtype=float)
    s = np.sign(x)
    a = np.abs(x)
    t = 1.0 / (1.0 + 0.3275911 * a)
    y = 1.0 - (((((1.061405429 * t - 1.453152027) * t) + 1.421413741) * t - 0.284496736) * t + 0.254829592) * t * np.exp(-a * a)
    return s * y


def norm_cdf(x):
    return 0.5 * (1 + _erf(np.asarray(x, dtype=float) / math.sqrt(2)))


def daterange(a: date, b: date):
    d = a
    while d <= b:
        yield d
        d += timedelta(days=1)


class Engine:
    def __init__(self, ld: LeagueData, proj: pd.DataFrame, settings: dict):
        self.ld, self.proj, self.settings = ld, proj.reset_index(drop=True), settings
        self.cats = ld.cats
        self.slots = active_slots(ld.settings["roster_slots"])
        self.od = float(settings["projection"]["overdispersion"])
        P = self.proj
        self.keys = list(P.player_key)
        self.idx = {k: i for i, k in enumerate(self.keys)}
        self.N = len(P)
        # per-game expected components if the player is in the lineup that night
        C = np.zeros((self.N, len(COMPONENTS)))
        sk = ~P.is_goalie.values
        for c in SKATER_STATS:
            C[sk, CIDX[c]] = P.loc[sk, "rate_" + c].values
        g = P.is_goalie.values
        for c in GOALIE_STATS:
            C[g, CIDX[c]] = P.loc[g, "share"].values * P.loc[g, "ps_" + c].values
        self.C = C
        self.pos = list(P.positions)
        self.is_g = P.is_goalie.values
        av = settings["availability"]
        self.avail_hist = P.avail_hist.values
        self.avail_week = np.array([av["week"].get(s, 1.0) for s in P.status]) * np.minimum(1, P.avail_hist.values + 0.08)
        self.avail_ros = np.array([av["ros"].get(s, 1.0) for s in P.status]) * P.avail_hist.values
        # schedule matrix
        S = ld.schedule
        self.teams_nhl = sorted(set(S.team) | set(P.nhl_team.dropna()))
        tix = {t: i for i, t in enumerate(self.teams_nhl)}
        self.dates = sorted(S.date.unique())
        dix = {d: i for i, d in enumerate(self.dates)}
        self.dix = dix
        self.G = np.zeros((len(self.teams_nhl), len(self.dates)), dtype=bool)
        self.G[S.team.map(tix).values, S.date.map(dix).values] = True
        self.pteam = np.array([tix.get(t, 0) for t in P.nhl_team])
        self.games_per_date = self.G.sum(axis=0)
        # value weights: start equal-ish, refined by calibrate()
        self.slope = {c["key"]: 1.0 for c in self.cats}
        self.base = dict(sa=150.0, toi=480.0, svpct=0.905, gaa=2.8)
        self.cal = {c["key"]: 1.0 for c in self.cats}
        self.w = self._equal_weights()

    # ---------------- per-game value used to pick daily lineups -------------
    def _equal_weights(self) -> np.ndarray:
        w = np.zeros(self.N)
        for c in self.cats:
            k = c["key"]
            if c["kind"] == "count" and k in CIDX:
                col = self.C[:, CIDX[k]]
                pool = col[(col > 0) & (self.is_g == c["goalie"])]
                m = pool.mean() if len(pool) else 1
                w += (1 if c["higher"] else -0.3) * col / max(m, 1e-9)
        return w

    def per_game_value(self, rows: np.ndarray | None = None) -> np.ndarray:
        """Category wins added per game started (before replacement)."""
        C = self.C if rows is None else self.C[rows]
        v = np.zeros(len(C))
        for c in self.cats:
            k, s = c["key"], self.slope[c["key"]]
            if c["kind"] == "count":
                if k in CIDX:
                    v += (1 if c["higher"] else -1) * s * C[:, CIDX[k]]
            elif k == "svpct":
                sa, sv = C[:, CIDX["sa"]], C[:, CIDX["sv"]]
                v += s * (sv - self.base["svpct"] * sa) / self.base["sa"]
            elif k == "gaa":
                ga, toi = C[:, CIDX["ga"]], C[:, CIDX["toi_min"]]
                v += s * (self.base["gaa"] * toi / 60 - ga) * 60 / self.base["toi"]
        return v

    def refresh_weights(self):
        self.w = self.per_game_value()

    # ---------------- schedule helpers ----------------
    def date_window(self, start: date, end: date) -> list[int]:
        return [self.dix[d.isoformat()] for d in daterange(start, end) if d.isoformat() in self.dix]

    def games_in_window(self, keys, start: date, end: date) -> np.ndarray:
        cols = self.date_window(start, end)
        rows = [self.idx[k] for k in keys]
        if not cols:
            return np.zeros(len(rows))
        return self.G[np.ix_(self.pteam[rows], cols)].sum(axis=1)

    # ---------------- team simulation ----------------
    def simulate(self, keys, start: date, end: date, horizon: str = "ros", detail: bool = False,
                 extra_avail: dict | None = None):
        """Expected component totals over [start, end] with optimal daily lineups.

        Returns (totals K-vector over the window, n_days, starts per player key [, daily lineups]).
        """
        rows = [self.idx[k] for k in keys if k in self.idx]
        cols = self.date_window(start, end)
        avail = self.avail_week if horizon == "week" else self.avail_ros
        tot = np.zeros(len(COMPONENTS))
        starts = {self.keys[r]: 0.0 for r in rows}
        daily = []
        if not rows or not cols:
            return (tot, len(cols), starts, daily) if detail else (tot, len(cols), starts)
        rows_a = np.array(rows)
        plays = self.G[np.ix_(self.pteam[rows_a], cols)]
        av = avail[rows_a].copy()
        if extra_avail:
            for k, v in extra_avail.items():
                if k in self.idx and self.idx[k] in rows:
                    av[rows.index(self.idx[k])] = v
        cand_static = [(r, self.pos[r], bool(self.is_g[r])) for r in rows]
        pos_of = {r: i for i, r in enumerate(rows)}
        for j, col in enumerate(cols):
            on = np.nonzero(plays[:, j] & (av > 0))[0]
            if len(on) == 0:
                if detail:
                    daily.append((self.dates[col], {}))
                continue
            cands = [(cand_static[i][0], cand_static[i][1], cand_static[i][2], self.w[cand_static[i][0]] * av[i]) for i in on]
            seated = assign(cands, self.slots)
            for r in seated:
                a = av[pos_of[r]]
                tot += self.C[r] * a
                starts[self.keys[r]] += a
            if detail:
                daily.append((self.dates[col], {self.keys[r]: s for r, s in seated.items()}))
        if detail:
            return tot, len(cols), starts, daily
        return tot, len(cols), starts

    def weekly(self, tot: np.ndarray, n_days: int) -> np.ndarray:
        return tot * (7.0 / max(n_days, 1))

    # ---------------- category distributions ----------------
    def cat_dist(self, tot: np.ndarray, scale_var: float = 1.0) -> dict:
        """Mean and variance of each category for a component total."""
        out = {}
        for c in self.cats:
            k = c["key"]
            cal = self.cal.get(k, 1.0) * scale_var
            if c["kind"] == "count":
                m = float(tot[CIDX[k]]) if k in CIDX else 0.0
                out[k] = (m, max(m * self.od, 0.25) * cal, True)
            elif k == "svpct":
                sa, sv = tot[CIDX["sa"]], tot[CIDX["sv"]]
                if sa < 1:
                    out[k] = (float("nan"), 1.0, False)
                else:
                    p = sv / sa
                    out[k] = (float(p), float(p * (1 - p) / sa * self.od * 1.4 * cal), False)
            elif k == "gaa":
                ga, toi = tot[CIDX["ga"]], tot[CIDX["toi_min"]]
                if toi < 1:
                    out[k] = (float("nan"), 1.0, False)
                else:
                    out[k] = (float(ga * 60 / toi), float(max(ga, 1) * self.od * (60 / toi) ** 2 * cal), False)
        return out

    def h2h(self, da: dict, db: dict) -> pd.DataFrame:
        """Per-category P(win/tie/loss) for team A vs team B."""
        rows = []
        for c in self.cats:
            k = c["key"]
            ma, va, integer = da[k]
            mb, vb, _ = db[k]
            if math.isnan(ma) or math.isnan(mb):
                pw = 0.0 if math.isnan(ma) and not math.isnan(mb) else (1.0 if not math.isnan(ma) and math.isnan(mb) else 0.0)
                pt = 1.0 if math.isnan(ma) and math.isnan(mb) else 0.0
                rows.append((k, ma, mb, pw, pt, 1 - pw - pt))
                continue
            d = (ma - mb) * (1 if c["higher"] else -1)
            s = math.sqrt(max(va + vb, 1e-12))
            if integer:
                pw = float(norm_cdf((d - 0.5) / s))
                pl = float(norm_cdf((-d - 0.5) / s))
                pt = max(0.0, 1 - pw - pl)
            else:
                pw = float(norm_cdf(d / s))
                pt, pl = 0.0, 1 - pw
            rows.append((k, ma, mb, pw, pt, pl))
        return pd.DataFrame(rows, columns=["cat", "mean_a", "mean_b", "p_win", "p_tie", "p_loss"])

    # ---- fast path: arrays instead of DataFrames (used by move search) ----
    def dist_arrays(self, d: dict):
        m = np.array([d[c["key"]][0] for c in self.cats], dtype=float)
        v = np.array([d[c["key"]][1] for c in self.cats], dtype=float)
        return m, v

    def score_many(self, da: dict, dbs: list[dict]) -> np.ndarray:
        """Score of team A against each team in dbs (vectorized h2h)."""
        if not dbs:
            return np.zeros(0)
        ma, va = self.dist_arrays(da)
        mb = np.array([self.dist_arrays(d)[0] for d in dbs])
        vb = np.array([self.dist_arrays(d)[1] for d in dbs])
        sign = np.array([1.0 if c["higher"] else -1.0 for c in self.cats])
        integer = np.array([c["kind"] == "count" for c in self.cats])
        nan_a, nan_b = np.isnan(ma)[None, :] & np.ones_like(mb, bool), np.isnan(mb)
        d = (ma[None, :] - mb) * sign
        sd = np.sqrt(np.maximum(va[None, :] + vb, 1e-12))
        cc = np.where(integer, 0.5, 0.0)
        pw = norm_cdf((d - cc) / sd)
        pl = norm_cdf((-d - cc) / sd)
        pt = np.clip(1 - pw - pl, 0, 1)
        both = nan_a & nan_b
        only_a = nan_a & ~nan_b
        only_b = nan_b & ~nan_a
        pw = np.where(both | only_a, 0.0, np.where(only_b, 1.0, pw))
        pl = np.where(both | only_b, 0.0, np.where(only_a, 1.0, pl))
        pt = np.where(both, 1.0, np.where(only_a | only_b, 0.0, pt))
        if self.ld.settings.get("scoring_type", "head") != "headone":
            return (pw + 0.5 * pt).mean(axis=1)
        out = []
        n = len(self.cats)
        for i in range(len(dbs)):
            dist = np.zeros(2 * n + 1)
            dist[n] = 1.0
            for j in range(n):
                new = np.zeros_like(dist)
                new[1:] += dist[:-1] * pw[i, j]
                new[:-1] += dist[1:] * pl[i, j]
                new += dist * pt[i, j]
                dist = new
            out.append(dist[n + 1:].sum() + 0.5 * dist[n])
        return np.array(out)

    def matchup_summary(self, h: pd.DataFrame) -> dict:
        """Distribution of category W-L across categories (independent cats)."""
        n = len(h)
        dist = np.zeros(2 * n + 1)
        dist[n] = 1.0
        for r in h.itertuples():
            new = np.zeros_like(dist)
            new[1:] += dist[:-1] * r.p_win
            new[:-1] += dist[1:] * r.p_loss
            new += dist * r.p_tie
            dist = new
        p_win = dist[n + 1:].sum()
        p_tie = dist[n]
        exp_cats = float((h.p_win + 0.5 * h.p_tie).sum())
        return dict(p_win=float(p_win), p_tie=float(p_tie), p_loss=float(1 - p_win - p_tie),
                    exp_cat_wins=exp_cats, exp_cat_share=exp_cats / n)

    def score(self, h: pd.DataFrame) -> float:
        """The league's scoring unit: category share ('head') or matchup win prob ('headone')."""
        s = self.matchup_summary(h)
        if self.ld.settings.get("scoring_type", "head") == "headone":
            return s["p_win"] + 0.5 * s["p_tie"]
        return s["exp_cat_share"]

    # ---------------- league-wide ----------------
    def rosters(self) -> dict[str, list[str]]:
        P = self.proj
        return {tk: list(P.loc[P.owner == tk, "player_key"]) for tk in self.ld.teams.team_key}

    def team_dists(self, start: date, end: date, horizon: str = "ros", rosters=None):
        rosters = rosters or self.rosters()
        out, tots = {}, {}
        for tk, keys in rosters.items():
            tot, nd, _ = self.simulate(keys, start, end, horizon)
            wk = self.weekly(tot, nd)
            tots[tk] = wk
            out[tk] = self.cat_dist(wk)
        return out, tots

    def all_play(self, dists: dict) -> pd.DataFrame:
        keys = list(dists)
        M = pd.DataFrame(index=keys, columns=keys, dtype=float)
        for a in keys:
            for b in keys:
                if a != b:
                    M.loc[a, b] = self.score(self.h2h(dists[a], dists[b]))
        return M

    # ---------------- calibration (section 3) ----------------
    def calibrate(self, start: date, end: date, history: pd.DataFrame | None = None, n_matchups: int = 0):
        """Two passes: project with current weights, derive sigma_D per category
        (blended with real history), set slopes and ratio baselines, re-weight."""
        k_shrink = float(self.settings["valuation"]["history_shrink_k"])
        wgt = n_matchups / (n_matchups + k_shrink) if n_matchups else 0.0
        info = {}
        for _ in range(2):
            dists, tots = self.team_dists(start, end, "ros")
            T = np.array(list(tots.values()))
            sa, toi = T[:, CIDX["sa"]].mean(), T[:, CIDX["toi_min"]].mean()
            self.base = dict(sa=max(sa, 1), toi=max(toi, 1),
                             svpct=float(T[:, CIDX["sv"]].sum() / max(T[:, CIDX["sa"]].sum(), 1)),
                             gaa=float(T[:, CIDX["ga"]].sum() * 60 / max(T[:, CIDX["toi_min"]].sum(), 1)))
            # base calibration = 1 when estimating sim spread
            self.cal = {c["key"]: 1.0 for c in self.cats}
            dists = {tk: self.cat_dist(t) for tk, t in tots.items()}
            for c in self.cats:
                k = c["key"]
                means = np.array([d[k][0] for d in dists.values()])
                vars_ = np.array([d[k][1] for d in dists.values()])
                means_ok = means[~np.isnan(means)]
                within_sim = float(np.sqrt(np.nanmean(vars_)))
                between_sim = float(np.std(means_ok)) if len(means_ok) > 1 else 0.0
                if not np.isfinite(within_sim):
                    within_sim = 1.0
                sig_sim = math.sqrt(2 * within_sim ** 2 + 2 * between_sim ** 2)
                sig = sig_sim
                within_real = between_real = sig_real = None
                if history is not None and k in history.columns and wgt > 0:
                    h = history[["week", "team_key", k]].dropna()
                    if h.week.nunique() >= 2:
                        pairs = []
                        for _, grp in h.groupby("week"):
                            v = grp[k].values
                            pairs.extend((v[:, None] - v[None, :])[np.triu_indices(len(v), 1)])
                        sig_real = float(np.std(pairs))
                        tm = h.groupby("team_key")[k]
                        within_real = float(np.sqrt(tm.var().mean()))
                        between_real = float(tm.mean().std())
                        if np.isfinite(sig_real) and sig_real > 0:
                            sig = wgt * sig_real + (1 - wgt) * sig_sim
                        if within_sim > 0 and np.isfinite(within_real) and within_real > 0:
                            self.cal[k] = wgt * (within_real / within_sim) ** 2 + (1 - wgt)
                        else:
                            within_real = None
                if not np.isfinite(sig) or sig <= 0:
                    sig = 1.0
                self.slope[k] = PHI0 / max(sig, 1e-9)
                wr = within_real if within_real else within_sim
                br = between_real if between_real is not None else between_sim
                info[k] = dict(sigma_sim=sig_sim, sigma_real=sig_real, sigma=sig, slope=self.slope[k],
                               within_sd=wr, between_sd=br, snr=br / wr if wr else float("nan"),
                               history_weight=wgt)
            self.refresh_weights()
        self.cat_info = pd.DataFrame(info).T
        return self.cat_info
