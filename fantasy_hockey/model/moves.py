"""Roster moves: free-agent targets, trade finder, trade analyzer
(methodology section 8). Every move is scored the same way: re-simulate the
affected rosters day by day over a schedule window and measure the change in
projected all-play strength, so lineup fit, positional crunch, schedule and
category needs are all accounted for, not approximated."""
from __future__ import annotations

import itertools
from datetime import timedelta

import numpy as np
import pandas as pd

from .engine import CIDX, Engine
from .inseason import current_opponent, week_projection


class MoveEvaluator:
    def __init__(self, eng: Engine, values: pd.DataFrame, horizon_days: int):
        self.eng, self.values = eng, values.set_index("player_key")
        self.ld = eng.ld
        self.start = self.ld.today
        self.end = min(self.start + timedelta(days=horizon_days - 1), self.ld.season_end())
        self.rosters = eng.rosters()
        self.n_cats = len(eng.cats)
        self.dists = {}
        for tk, keys in self.rosters.items():
            self.dists[tk] = self._dist(keys)

    def _dist(self, keys):
        tot, nd, _ = self.eng.simulate(keys, self.start, self.end, "ros")
        return self.eng.cat_dist(self.eng.weekly(tot, nd))

    def strength(self, tk, dist, override: dict | None = None) -> float:
        """Mean score vs every other team (cat wins/week if 'head')."""
        override = override or {}
        opps = [override.get(o, d) for o, d in self.dists.items() if o != tk]
        return float(self.eng.score_many(dist, opps).mean())

    def to_units(self, x: float) -> float:
        """Convert a score delta into category wins per week (head) or matchup wins/week."""
        if self.ld.settings.get("scoring_type", "head") == "headone":
            return x
        return x * self.n_cats


# ---------------------------------------------------------------- free agents
def roster_capacity(ld) -> int:
    rs = ld.settings["roster_slots"]
    return sum(int(v) for k, v in rs.items() if k not in ("IR", "IR+", "NA"))


def fa_targets(eng: Engine, values: pd.DataFrame, team_key: str | None = None, progress=None) -> pd.DataFrame:
    s = eng.settings["analysis"]
    ld = eng.ld
    team_key = team_key or ld.my_team
    ev = MoveEvaluator(eng, values, int(s["fa_horizon_days"]))
    V = ev.values
    mine = ev.rosters[team_key]
    ir_slot = set(V.loc[mine][V.loc[mine].selected_position.isin(["IR", "IR+"])].index)
    active_keys = [k for k in mine if k not in ir_slot]
    open_spots = roster_capacity(ld) - len(active_keys)
    drops = list(V.loc[active_keys].sort_values("vor_ros").head(int(s["drop_candidates"])).index)
    if open_spots > 0:
        drops = [None] + drops
    fa = V[V.owner.isna() & ~V.status.isin(["IR", "IR-LT", "NA", "SUSP", "O", "IR-NR"])]
    cand = list(fa.sort_values("vor_ros", ascending=False).head(int(s["fa_candidates"])).index)
    cand += [k for k in fa.sort_values("this_week_value", ascending=False).head(15).index if k not in cand]

    base_ros = ev.strength(team_key, ev.dists[team_key])
    week = int(ld.settings["current_week"])
    opp = current_opponent(ld, week, team_key)
    _, we = ld.week_dates(week)
    do_week = opp is not None and ld.today <= we
    if do_week:
        opp_wp = week_projection(eng, opp, week)["dist"]
        base_wk = eng.matchup_summary(eng.h2h(week_projection(eng, team_key, week)["dist"], opp_wp))
    rows = []
    total = len(cand) * len(drops)
    n = 0
    for add in cand:
        for drop in drops:
            n += 1
            if progress and n % 20 == 0:
                progress(n / total)
            new = [k for k in mine if k != drop] + [add]
            d = ev._dist([k for k in new])
            dr = ev.strength(team_key, d) - base_ros
            row = dict(add=add, drop=drop, d_ros=ev.to_units(dr))
            if do_week:
                wkp = week_projection(eng, team_key, week, roster=new)["dist"]
                sm = eng.matchup_summary(eng.h2h(wkp, opp_wp))
                row["d_week_win"] = sm["p_win"] - base_wk["p_win"]
                row["d_week_cats"] = sm["exp_cat_wins"] - base_wk["exp_cat_wins"]
            rows.append(row)
    R = pd.DataFrame(rows)
    if not len(R):
        return R
    R["add_name"] = R["add"].map(V.name)
    R["drop_name"] = R["drop"].map(lambda k: V.name.get(k, "(open spot)") if k else "(open spot)")
    R["add_pos"] = R["add"].map(lambda k: "/".join(V.positions[k]))
    R["add_team"] = R["add"].map(V.nhl_team)
    R["games_this_week"] = R["add"].map(V.games_this_week)
    R["add_vor_ros"] = R["add"].map(V.vor_ros)
    R["pct_owned"] = R["add"].map(V.pct_owned)
    R["form"] = R["add"].map(V.form) if "form" in V else np.nan
    R.attrs["base_ros"] = ev.to_units(base_ros)
    R.attrs["opp"] = opp
    if do_week:
        R.attrs["base_week"] = base_wk
    return R


def best_per_add(R: pd.DataFrame, col: str = "d_ros") -> pd.DataFrame:
    if not len(R):
        return R
    return R.sort_values(col, ascending=False).drop_duplicates("add").reset_index(drop=True)


# ---------------------------------------------------------------- trades
def _marginals(ev: MoveEvaluator, tk: str, incoming: list[str]) -> tuple[pd.Series, pd.Series]:
    """Exact single-player effects for team tk: loss from removing each of its
    own players, gain from adding each incoming player (roster briefly oversize).
    Used only to shortlist trades; the shortlist is then scored exactly."""
    base = ev.strength(tk, ev.dists[tk])
    own = ev.rosters[tk]
    loss = {k: base - ev.strength(tk, ev._dist([x for x in own if x != k])) for k in own}
    gain = {k: ev.strength(tk, ev._dist(own + [k])) - base for k in incoming}
    return pd.Series(loss, dtype=float), pd.Series(gain, dtype=float)


def _s(x):
    return x if isinstance(x, str) and x else None


def _legal(ld, keys, V) -> bool:
    cap = roster_capacity(ld)
    non_ir = [k for k in keys if V.selected_position.get(k, "") not in ("IR", "IR+")]
    return len(non_ir) <= cap


def evaluate_trade(ev: MoveEvaluator, me: str, other: str, give: list, get: list,
                   drop_me=None, drop_other=None, add_me=None, add_other=None) -> dict:
    new_me = [k for k in ev.rosters[me] if k not in give and k != drop_me] + list(get) + ([add_me] if add_me else [])
    new_ot = [k for k in ev.rosters[other] if k not in get and k != drop_other] + list(give) + ([add_other] if add_other else [])
    d_me, d_ot = ev._dist(new_me), ev._dist(new_ot)
    base_me = ev.strength(me, ev.dists[me])
    base_ot = ev.strength(other, ev.dists[other])
    s_me = ev.strength(me, d_me, override={other: d_ot})
    s_ot = ev.strength(other, d_ot, override={me: d_me})
    return dict(d_me=ev.to_units(s_me - base_me), d_other=ev.to_units(s_ot - base_ot),
                dist_me=d_me, dist_other=d_ot, legal=_legal(ev.ld, new_me, ev.values) and _legal(ev.ld, new_ot, ev.values))


def trade_finder(eng: Engine, values: pd.DataFrame, team_key: str | None = None, progress=None,
                 max_size: int = 2, partners: list | None = None) -> pd.DataFrame:
    s = eng.settings["analysis"]
    ld = eng.ld
    me = team_key or ld.my_team
    ev = MoveEvaluator(eng, values, int(s["trade_horizon_days"]))
    V = ev.values
    # Uneven trades: the side receiving more players drops its lowest-value
    # player; the side receiving fewer gets an open roster spot that is NOT
    # credited (it could add a free agent with or without the trade).
    tradeable = lambda tk: [k for k in ev.rosters[tk] if V.selected_position.get(k, "") not in ("IR", "IR+")]
    partners = partners or [t for t in ev.rosters if t != me]
    others_players = [k for t in partners for k in tradeable(t)]
    lm, gm_ = _marginals(ev, me, others_players)
    loss_me, gain_me = lm.to_dict(), gm_.to_dict()
    vor = V.vor_ros.to_dict()
    cands = []
    for pi, ot in enumerate(partners):
        if progress:
            progress(0.4 * pi / len(partners))
        mine, theirs = tradeable(me), tradeable(ot)
        lo, go_ = _marginals(ev, ot, mine)
        loss_ot, gain_ot = lo.to_dict(), go_.to_dict()
        worst_me = min(mine, key=lambda k: vor[k])
        worst_ot = min(theirs, key=lambda k: vor[k])
        my_short = sorted(mine, key=lambda k: -(gain_ot[k] - loss_me[k]))[:10]
        th_short = sorted(theirs, key=lambda k: -(gain_me[k] - loss_ot[k]))[:10]
        for gsz in range(1, max_size + 1):
            for tsz in range(1, max_size + 1):
                gpool = mine if gsz == 1 else my_short
                tpool = theirs if tsz == 1 else th_short
                for give in itertools.combinations(gpool, gsz):
                    lg = sum(loss_me[k] for k in give)
                    gg = sum(gain_ot[k] for k in give)
                    for get in itertools.combinations(tpool, tsz):
                        gm = sum(gain_me[k] for k in get) - lg
                        go = gg - sum(loss_ot[k] for k in get)
                        drop_me = drop_ot = None
                        if tsz > gsz:
                            drop_me = worst_me if worst_me not in give else None
                            gm -= loss_me[drop_me] if drop_me else 0
                        elif gsz > tsz:
                            drop_ot = worst_ot if worst_ot not in get else None
                            go -= loss_ot[drop_ot] if drop_ot else 0
                        if gm > 0 and go > -0.005:
                            cands.append((ot, give, get, drop_me, drop_ot, None, None, gm, go))
    if not cands:
        return pd.DataFrame()
    C = pd.DataFrame(cands, columns=["other", "give", "get", "drop_me", "drop_other", "add_me", "add_other", "a_me", "a_other"])
    C["a_score"] = C.a_me * np.clip(C.a_other / C.a_me.clip(lower=1e-6), 0, 1).pow(0.5)
    # keep the per-partner best plus the global best so every team gets a look
    k = int(s["trade_exact_evals"])
    per = max(5, k // (2 * max(len(partners), 1)))
    top = pd.concat([C.sort_values("a_score", ascending=False).head(k // 2),
                     C.sort_values("a_score", ascending=False).groupby("other").head(per)]).drop_duplicates(subset=["other", "give", "get"])
    rows = []
    for i, r in enumerate(top.itertuples()):
        if progress and i % 10 == 0:
            progress(0.4 + 0.6 * i / len(top))
        dm, do, am, ao = _s(r.drop_me), _s(r.drop_other), _s(r.add_me), _s(r.add_other)
        res = evaluate_trade(ev, me, r.other, list(r.give), list(r.get), dm, do, am, ao)
        if not res["legal"]:
            continue
        rows.append(dict(other=r.other, give=list(r.give), get=list(r.get), drop_me=dm, drop_other=do,
                         add_me=am, add_other=ao, d_me=res["d_me"], d_other=res["d_other"]))
    R = pd.DataFrame(rows)
    if not len(R):
        return R
    R = R[(R.d_me > 0) & (R.d_other > 0)].copy()
    if not len(R):
        return R
    R["fairness"] = np.minimum(R.d_me, R.d_other) / np.maximum(R.d_me, R.d_other)
    R["score"] = R.d_me * np.sqrt(R.fairness)
    nm = V.name
    R["give_names"] = R["give"].apply(lambda ks: ", ".join(nm[k] for k in ks))
    R["get_names"] = R["get"].apply(lambda ks: ", ".join(nm[k] for k in ks))
    R["partner"] = R.other.map(lambda t: ld.team_name(t))
    R["notes"] = [
        "; ".join(x for x in [
            f"you drop {nm[r.drop_me]}" if _s(r.drop_me) else "",
            f"they drop {nm[r.drop_other]}" if _s(r.drop_other) else "",
            f"you add FA {nm[r.add_me]}" if _s(r.add_me) else "",
            f"they add FA {nm[r.add_other]}" if _s(r.add_other) else ""] if x)
        for r in R.itertuples()]
    return R.sort_values("score", ascending=False).reset_index(drop=True)


def analyze_trade(eng: Engine, values: pd.DataFrame, me: str, other: str, give: list, get: list) -> dict:
    s = eng.settings["analysis"]
    ev = MoveEvaluator(eng, values, int(s["trade_horizon_days"]))
    V = ev.values
    drop_me = drop_ot = add_me = add_ot = None
    fa = V[V.owner.isna() & (V.status == "")]
    best_fa = fa.vor_ros.idxmax() if len(fa) else None
    if len(get) > len(give):
        n = len(get) - len(give)
        pool = [k for k in ev.rosters[me] if k not in give and V.selected_position.get(k, "") not in ("IR", "IR+")]
        if n == 1 and len(pool) + len(get) > roster_capacity(eng.ld):
            drop_me = V.loc[pool].vor_ros.idxmin()
        add_ot = best_fa if n == 1 else None
    elif len(give) > len(get):
        pool = [k for k in ev.rosters[other] if k not in get and V.selected_position.get(k, "") not in ("IR", "IR+")]
        if len(give) - len(get) == 1 and len(pool) + len(give) > roster_capacity(eng.ld):
            drop_ot = V.loc[pool].vor_ros.idxmin()
        add_me = best_fa if len(give) - len(get) == 1 else None
    res = evaluate_trade(ev, me, other, give, get, drop_me, drop_ot, add_me, add_ot)
    cats = []
    for c in eng.cats:
        k = c["key"]
        cats.append(dict(cat=k, me_before=ev.dists[me][k][0], me_after=res["dist_me"][k][0],
                         other_before=ev.dists[other][k][0], other_after=res["dist_other"][k][0]))
    res["cats"] = pd.DataFrame(cats)
    res.update(drop_me=drop_me, drop_other=drop_ot, add_me=add_me, add_other=add_ot)
    return res
