"""Exercise the Yahoo/NHL assembly code against mocked API responses shaped
like Yahoo's JSON (list-of-dicts records, count-indexed collections)."""
from datetime import date, timedelta

import pandas as pd
import pytest

from fantasy_hockey.config import load_settings
from fantasy_hockey.sources import live


def coll(name, recs):
    d = {str(i): {name: r} for i, r in enumerate(recs)}
    d["count"] = len(recs)
    return d


def yplayer(key, name, team, elig, ptype="P", status=None, sel=None, pct=None, stats=None):
    meta = [{"player_key": key}, {"player_id": key.split(".")[-1]}, {"name": {"full": name}},
            {"editorial_team_abbr": team}, {"display_position": ",".join(elig)},
            {"eligible_positions": [{"position": p} for p in elig + (["Util"] if ptype == "P" else [])]},
            {"position_type": ptype}]
    if status:
        meta.append({"status": status})
    rec = [meta]
    if sel:
        rec.append({"selected_position": [{"coverage_type": "date"}, {"position": sel}]})
    if pct is not None:
        rec.append({"percent_owned": [{"coverage_type": "week"}, {"value": pct}]})
    return rec


def yteam(key, name, mine=False, stats=None):
    rec = [[{"team_key": key}, {"name": name}, {"is_owned_by_current_login": 1 if mine else 0},
            {"waiver_priority": 3}, {"number_of_moves": "5"}, {"number_of_trades": 0},
            {"managers": [{"manager": {"nickname": "mgr " + name}}]}]]
    if stats:
        rec.append({"team_stats": {"stats": [{"stat": {"stat_id": k, "value": v}} for k, v in stats.items()]}})
    return rec


TODAY = date.today()
WEEKS = [{"week": str(i + 1), "start": (TODAY - timedelta(days=14 - 7 * i)).isoformat(),
          "end": (TODAY - timedelta(days=8 - 7 * i)).isoformat()} for i in range(4)]
STAT_CATS = [("1", "G", "1", "P"), ("2", "A", "1", "P"), ("31", "HIT", "1", "P"),
             ("19", "W", "1", "G"), ("23", "GAA", "0", "G"), ("25", "SV", "1", "G"), ("26", "SV%", "1", "G")]


class FakeYahoo:
    def __init__(self, *a, **k):
        pass

    def get(self, path):
        if path == "game/nhl":
            return {"game": [{"game_key": "465", "season": "2026", "code": "nhl"}]}
        if path.endswith("/settings"):
            return {"league": [{"name": "Test League", "num_teams": "2", "current_week": "3", "start_week": "1",
                                "end_week": "4", "season": "2026", "scoring_type": "head"},
                               {"settings": [{"stat_categories": {"stats": [
                                   {"stat": {"stat_id": int(i), "enabled": "1", "display_name": a, "sort_order": so,
                                             "position_type": pt}} for i, a, so, pt in STAT_CATS] + [
                                   {"stat": {"stat_id": 0, "display_name": "GP", "is_only_display_stat": "1"}}]},
                                   "roster_positions": [{"roster_position": {"position": p, "count": n}} for p, n in
                                                        (("C", 1), ("LW", 1), ("D", 1), ("Util", 1), ("G", 1), ("BN", 1), ("IR+", 1))],
                                   "max_weekly_adds": "4"}]}]}
        if path.endswith("/game_weeks"):
            return {"game": [{"game_key": "465"}, {"game_weeks": coll("game_week", WEEKS)}]}
        if path.endswith("/teams"):
            return {"league": [{}, {"teams": coll("team", [yteam("465.l.1.t.1", "Mine", True), yteam("465.l.1.t.2", "Them")])}]}
        if "/roster;" in path:
            if "t.1" in path:
                ps = [yplayer("465.p.1", "Connor McTest", "EDM", ["C"], sel="C"),
                      yplayer("465.p.2", "Jóhn Défense", "NJ", ["D"], sel="D"),
                      yplayer("465.p.3", "Gary Goalie", "TB", ["G"], ptype="G", sel="G")]
            else:
                ps = [yplayer("465.p.4", "Wing Man", "LA", ["LW", "RW"], sel="LW", status="DTD"),
                      yplayer("465.p.5", "Unknown Rookie", "SJ", ["C"], sel="BN")]
            return {"team": [[{"team_key": "x"}], {"roster": {"coverage_type": "date", "0": {"players": coll("player", ps)}}}]}
        if "players;status=A" in path:
            if "start=0" in path and "position=G" not in path:
                return {"league": [{}, {"players": coll("player", [yplayer("465.p.6", "Free Agent", "TOR", ["RW"], pct="12")])}]}
            return {"league": [{}, {"players": []}]}
        if "scoreboard;week=" in path:
            wk = int(path.split("=")[-1])
            status = "postevent" if wk < 3 else ("midevent" if wk == 3 else "preevent")
            t1 = yteam("465.l.1.t.1", "Mine", stats={"1": "5", "2": "8", "31": "20", "19": "2", "23": "2.10", "25": "80", "26": ".920"})
            t2 = yteam("465.l.1.t.2", "Them", stats={"1": "4", "2": "9", "31": "20", "19": "1", "23": "3.00", "25": "60", "26": "-"})
            return {"league": [{}, {"scoreboard": {"week": wk, "0": {"matchups": coll("matchup", [
                {"week": str(wk), "status": status, "0": {"teams": coll("team", [t1, t2])}}])}}}]}
        raise AssertionError(path)


class FakeNHL:
    def schedule(self, start, end):
        rows = []
        d = start
        while d <= end:
            rows += [(d.isoformat(), "EDM", "TOR"), (d.isoformat(), "TOR", "EDM"), (d.isoformat(), "NJD", "TBL"),
                     (d.isoformat(), "TBL", "NJD"), (d.isoformat(), "LAK", "SJS"), (d.isoformat(), "SJS", "LAK")]
            d += timedelta(days=2)
        return pd.DataFrame(rows, columns=["date", "team", "opp"])

    def season_stats(self, yr):
        S = pd.DataFrame([dict(nhl_id=10, name="Connor McTest", teams="EDM", pos="C", gp=20, g=10, a=15, sog=60, hit=10, toi_pg=20),
                          dict(nhl_id=11, name="John Defense", teams="NJD", pos="D", gp=20, g=1, a=8, sog=30, hit=40, toi_pg=22),
                          dict(nhl_id=12, name="Wing Man", teams="LAK", pos="L", gp=18, g=6, a=5, sog=40, hit=25, toi_pg=16),
                          dict(nhl_id=13, name="Free Agent", teams="TOR", pos="R", gp=15, g=2, a=3, sog=20, hit=5, toi_pg=12)])
        S["season"] = yr
        G = pd.DataFrame([dict(nhl_id=20, name="Gary Goalie", teams="TBL", pos="G", gp=15, gs=15, w=9, l=6, ga=35, sa=420,
                               sv=385, sho=1, toi_min=890, toi_pg=59.3, season=yr)])
        return S, G

    def range_stats(self, a, b):
        S, G = self.season_stats(2026)
        return S.drop(columns="season"), G.drop(columns="season")

    def bios(self, yr):
        return pd.DataFrame({"nhl_id": [10, 11, 20], "birth_date": ["1997-01-13", "1990-05-05", "1995-03-03"]})


@pytest.fixture(autouse=True)
def _isolated_home(monkeypatch, tmp_path):
    monkeypatch.setattr(live, "DATA_DIR", tmp_path / "data")


def test_fetch_with_mocks(monkeypatch):
    monkeypatch.setattr(live, "oauth_from_settings", lambda *a, **k: None)
    monkeypatch.setattr(live, "YahooClient", FakeYahoo)
    monkeypatch.setattr(live, "NHLClient", FakeNHL)
    s = load_settings()
    s["league"]["league_id"] = "1"
    s["league"]["source"] = "api"
    ld = live.fetch(s, log=lambda *_: None)
    assert ld.settings["league_key"] == "465.l.1"
    assert [c["key"] for c in ld.cats] == ["g", "a", "hit", "w", "gaa", "sv", "svpct"]
    assert ld.cats[4]["higher"] is False
    assert ld.settings["roster_slots"]["IR+"] == 1
    P = ld.players.set_index("player_key")
    assert P.loc["465.p.2", "nhl_id"] == 11            # accent + team code (NJ -> NJD) matched
    assert P.loc["465.p.4", "positions"] == ["LW", "RW"]
    assert P.loc["465.p.4", "status"] == "DTD"
    assert P.loc["465.p.5", "nhl_id"] < 0               # unmatched -> peer projection
    assert P.loc["465.p.6", "owner"] is None and P.loc["465.p.6", "pct_owned"] == 12
    assert P.loc["465.p.3", "is_goalie"]
    assert ld.my_team == "465.l.1.t.1"
    W = ld.weekly
    assert set(W.week) == {1, 2, 3} and W[W.week == 3].complete.sum() == 0
    m = ld.matchups[(ld.matchups.week == 1) & (ld.matchups.team_key == "465.l.1.t.1")].iloc[0]
    # G win, A loss, HIT tie, W win, GAA win, SV win, SV% win (opponent had none)
    assert (m.wins, m.losses, m.ties) == (5, 1, 1)
    assert 4 in set(ld.matchups.week)  # next week's pairing present for previews


def test_full_pipeline_on_mocked_league(monkeypatch, tmp_path):
    monkeypatch.setattr(live, "oauth_from_settings", lambda *a, **k: None)
    monkeypatch.setattr(live, "YahooClient", FakeYahoo)
    monkeypatch.setattr(live, "NHLClient", FakeNHL)
    s = load_settings()
    s["league"]["league_id"] = "1"
    s["league"]["source"] = "api"
    ld = live.fetch(s, log=lambda *_: None)
    ld.save(tmp_path / "snap")
    from fantasy_hockey.data import LeagueData
    from fantasy_hockey.analysis import Analysis
    ld2 = LeagueData.load(tmp_path / "snap")
    A = Analysis(ld2, s)
    assert len(A.values) == len(ld2.players)
    opp, h, summ = A.matchup()
    assert opp == "465.l.1.t.2" and 0 <= summ["p_win"] <= 1
