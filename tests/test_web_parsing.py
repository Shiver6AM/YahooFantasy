"""The public-pages reader, on small hand-written pages shaped like Yahoo's."""
from datetime import date

import numpy as np

from fantasy_hockey.config import load_settings
from fantasy_hockey.sources import web


def _player(pid, name, team, elig, slot=None, status=None, pct=None):
    s = f'<span class="pos-label Block" data-pos="{slot}">{slot}</span>' if slot else ""
    st = (f'<span class="ysf-player-status Nowrap F-injury Fz-xxs"><span>{status}</span></span>' if status else "")
    p = f"<td><div>{pct}%</div></td>" if pct is not None else ""
    return (f'<tr><td>{s}</td><td><a class="Nowrap name F-link playernote" href="#" data-ys-playerid="{pid}">{name}</a>'
            f'{st}<span class="D-b"><span class="Fz-xxs">{team} - {elig}</span> </span></td>{p}</tr>')


def _team_page(rows):
    return "<html><table>" + "".join(rows) + "</table></html>"


HOME = """<html><title>Test Cup | Fantasy Hockey | Yahoo! Sports</title>
<section id="matchupweek"><span class='flyout-title'> Week 2 </span>
<option value='?matchup_week=1&module=matchups'>Week 1</option><option value='?matchup_week=2&module=matchups'>Week 2</option>
<option value='?matchup_week=3&module=matchups'>Week 3</option>
<a href="/hockey/99/matchup?week=2&mid1=1&mid2=2">View</a></section>
<table><tr><th>Rank</th><th>Team</th><th>W-L-T</th><th>Waiver</th><th>Moves</th></tr>
<tr><td>1</td><td><a href="/hockey/99/1">Alpha</a></td><td>2-1-0</td><td>2</td><td>5</td></tr>
<tr><td>2</td><td><a href="/hockey/99/2">Beta</a></td><td>1-2-0</td><td>1</td><td>3</td></tr></table></html>"""


def _matchup(a_vals, b_vals, a_won, b_won, days="Mon 10/5 Tue 10/6 Sun 10/11"):
    head = "<tr><th>Team</th>" + "".join(f"<th>{c}</th>" for c in ["G", "A", "GA*", "GAA", "SV%"]) + "<th></th></tr>"
    def row(name, vals, won):
        cells = "".join(f'<td class="{"Bg-selected" if w else ""}"><div>{v}</div></td>' for v, w in zip(vals, won))
        return f"<tr><td><a>{name}</a></td>{cells}<td>0</td></tr>"
    return f"<html><div>{days}</div><table>{head}{row('Alpha', a_vals, a_won)}{row('Beta', b_vals, b_won)}</table></html>"


PAGES = {
    "": HOME,
    "1": _team_page([_player(1, "Connor McDavid", "EDM", "C", "C", pct=100),
                     _player(2, "Juuse Saros", "NSH", "G", "G", status="DTD")]),
    "2": _team_page([_player(3, "Nathan MacKinnon", "COL", "C", "C"),
                     _player(4, "M. Brandsegg-Nygard", "DET", "LW,RW", "IR+", status="IR")]),
    "players?status=A&pos=P&sort=AR&sdir=1&count=0": _team_page([_player(5, "Free Guy", "BOS", "C,LW", pct=7)]),
    "players?status=A&pos=G&sort=AR&sdir=1&count=0": _team_page([_player(6, "Spare Goalie", "BOS", "G")]),
    "?matchup_week=1&module=matchups&lhst=matchups": '<a href="/hockey/99/matchup?week=1&mid1=1&mid2=2">x</a>',
    "?matchup_week=3&module=matchups&lhst=matchups": '<a href="/hockey/99/matchup?week=3&mid1=2&mid2=1">x</a>',
    # week 1: Beta wins GAA and SV% only because Alpha missed the goalie minimum (Yahoo's verdict)
    "matchup?week=1&mid1=1&mid2=2": _matchup(["3", "5", "4", "1.50", ".950"], ["2", "5", "9", "3.00", ".880"],
                                             [True, False, False, False, False], [False, False, False, True, True],
                                             days="Tue 9/29 Sun 10/4"),
    "matchup?week=2&mid1=1&mid2=2": _matchup(["1", "2", "3", "2.00", ".900"], ["1", "1", "3", "2.50", ".890"],
                                             [False, True, False, True, True], [False, False, False, False, False]),
}


class FakeWeb:
    def __init__(self, league_id, pause=0, log=None):
        self.calls = 0

    def page(self, path=""):
        self.calls += 1
        return PAGES[path]


def test_parsers():
    P = web.parse_players(PAGES["2"])
    assert [p["name"] for p in P] == ["Nathan MacKinnon", "M. Brandsegg-Nygard"]
    assert P[1]["eligible"] == ["LW", "RW"] and P[1]["status"] == "IR" and P[1]["selected_position"] == "IR+"
    assert web.parse_players(PAGES["1"])[0]["pct_owned"] == 100
    assert web.parse_players(PAGES["1"])[1]["position_type"] == "G"
    assert web.team_links(HOME, "99") == {1: "Alpha", 2: "Beta"}
    assert web.current_week(HOME) == 2 and web.week_options(HOME) == [1, 2, 3]
    assert web.standings_extras(HOME)["Beta"] == {"waiver_priority": 1.0, "moves": 3.0}
    assert web.week_dates(PAGES["matchup?week=2&mid1=1&mid2=2"], 2026) == ("2026-10-05", "2026-10-11")


def test_fetch_league(monkeypatch):
    monkeypatch.setattr(web, "WebClient", FakeWeb)
    s = load_settings()
    s["league"]["league_id"] = "99"
    info = web.fetch_league(s, log=lambda *_: None, today=date(2026, 10, 7))
    assert info["league_name"] == "Test Cup" and info["current_week"] == 2 and info["end_week"] == 3
    assert [c["abbr"] for c in info["categories"]] == ["G", "A", "GAA", "SV%"]   # GA* is display-only
    owners = {p["name"]: p["owner"] for p in info["players"]}
    assert owners["Free Guy"] is None and owners["Juuse Saros"] == "web.l.99.t.1"
    M = {(m["week"], m["team_key"]): m for m in info["match_rows"]}
    a1 = M[(1, "web.l.99.t.1")]
    assert (a1["wins"], a1["losses"], a1["ties"]) == (1, 2, 1)        # Yahoo's highlighted winners
    a2 = M[(2, "web.l.99.t.1")]
    assert (a2["wins"], a2["ties"], a2["complete"]) == (3, 1, False)  # in-progress week
    assert (3, "web.l.99.t.2") in M                                    # next week's pairing
    W = {(r["week"], r["team_key"]): r for r in info["weekly_rows"]}
    assert W[(1, "web.l.99.t.2")]["gaa"] == 3.0 and np.isclose(W[(1, "web.l.99.t.1")]["svpct"], 0.95)
    weeks = {w["week"]: (w["start"], w["end"]) for w in info["weeks"]}
    assert weeks[1] == ("2026-09-29", "2026-10-04") and weeks[3] == ("2026-10-12", "2026-10-18")
