import itertools
import random
from datetime import timedelta

import numpy as np
import pytest

from fantasy_hockey.analysis import Analysis
from fantasy_hockey.config import load_settings
from fantasy_hockey.model.lineup import active_slots, assign, slot_accepts
from fantasy_hockey.sources.demo import build_demo


def brute_best(cands, slots):
    best = 0.0
    # exhaustive via assignment of each candidate to a slot index or none
    def rec(i, used, total):
        nonlocal best
        if i == len(cands):
            best = max(best, total)
            return
        rec(i + 1, used, total)
        cid, pos, g, w = cands[i]
        if w <= 0:
            return
        for j, s in enumerate(slots):
            if j not in used and slot_accepts(s, pos, g):
                rec(i + 1, used | {j}, total + w)
    rec(0, frozenset(), 0.0)
    return best


def test_assign_is_optimal_random():
    rng = random.Random(1)
    slots = active_slots({"C": 1, "LW": 1, "RW": 1, "D": 2, "Util": 1, "G": 1, "BN": 3})
    pos_choices = [["C"], ["LW"], ["RW"], ["D"], ["C", "LW"], ["LW", "RW"], ["C", "RW"], ["D", "LW"], ["G"]]
    for _ in range(150):
        cands = [(i, rng.choice(pos_choices), False, round(rng.random(), 3)) for i in range(rng.randint(3, 9))]
        cands = [(i, p, p == ["G"], w) for i, p, _, w in cands]
        got = assign(cands, slots)
        wsum = sum(w for i, p, g, w in cands if i in got)
        assert abs(wsum - brute_best(cands, slots)) < 1e-9
        for i, s in got.items():
            p, g = next((p, g) for j, p, g, _ in cands if j == i)
            assert slot_accepts(s, p, g)


def test_dual_eligible_not_stranded():
    slots = active_slots({"C": 1, "LW": 1})
    got = assign([("dual", ["C", "LW"], False, 9), ("c", ["C"], False, 5)], slots)
    assert got == {"dual": "LW", "c": "C"}


@pytest.fixture(scope="module")
def A():
    return Analysis(build_demo(), load_settings())


def test_pipeline_sane(A):
    v = A.values
    assert v.vor_ros.notna().all()
    # projections: top scorers project higher than the median skater
    sk = A.proj[~A.proj.is_goalie]
    assert sk.rate_g.quantile(0.95) > 2 * sk.rate_g.median()
    g = A.proj[A.proj.is_goalie & (A.proj.share > 0.4)]
    assert 0.88 < g.svpct.mean() < 0.93 and 0.3 < g.ps_w.mean() < 0.7
    # all-play matrix: complementary probabilities in a 'head' league
    M = A.allplay_proj
    a, b = M.index[0], M.index[1]
    assert abs(M.loc[a, b] + M.loc[b, a] - 1) < 1e-6
    # luck is zero-sum
    assert abs(A.hist["standings"].luck.sum()) < 1e-6
    # slopes positive and finite
    assert np.isfinite(A.cat_info.slope.astype(float)).all() and (A.cat_info.slope > 0).all()


def test_matchup_probabilities(A):
    opp, h, s = A.matchup()
    assert opp is not None
    assert np.allclose(h.p_win + h.p_tie + h.p_loss, 1)
    assert abs(s["p_win"] + s["p_tie"] + s["p_loss"] - 1) < 1e-9


def test_trades_help_both(A):
    T = A.trades(partners=[t for t in A.ld.teams.team_key if t != A.my_team][:3])
    if len(T):
        assert (T.d_me > 0).all() and (T.d_other > 0).all()
        r = T.iloc[0]
        res = A.analyze_trade(r["other"], r["give"], r["get"])
        assert res["d_me"] > 0 and res["d_other"] > 0


def test_fa_targets(A):
    R = A.fa_targets()
    assert len(R) and {"d_ros", "add_name", "drop_name"} <= set(R.columns)
    # the best move should not be worse than doing nothing by much
    assert R.d_ros.max() > -0.05


def test_save_load_roundtrip(tmp_path):
    ld = build_demo()
    ld.save(tmp_path)
    from fantasy_hockey.data import LeagueData
    ld2 = LeagueData.load(tmp_path)
    assert ld2.players.positions.iloc[0] == ld.players.positions.iloc[0]
    assert ld2.players.owner.isna().sum() == ld.players.owner.isna().sum()
    A2 = Analysis(ld2, load_settings())
    assert len(A2.values) == len(ld.players)
