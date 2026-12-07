"""Synthetic league in exactly the shape the real Yahoo + NHL sources produce.

Used to run and test the whole app without credentials or network access.
Numbers are plausible, not real: no strategic conclusion should be drawn from
the demo league.
"""
from __future__ import annotations

from datetime import date, timedelta

import numpy as np
import pandas as pd

from ..config import GOALIE_STATS, SKATER_STATS
from ..data import LeagueData

NHL_TEAMS = ["ANA", "BOS", "BUF", "CGY", "CAR", "CHI", "COL", "CBJ", "DAL", "DET", "EDM",
             "FLA", "LAK", "MIN", "MTL", "NSH", "NJD", "NYI", "NYR", "OTT", "PHI", "PIT",
             "SJS", "SEA", "STL", "TBL", "TOR", "UTA", "VAN", "VGK", "WSH", "WPG"]
FIRST = ["Alex", "Ben", "Carl", "Dmitri", "Erik", "Felix", "Gabe", "Henrik", "Ivan", "Jack",
         "Kyle", "Liam", "Mats", "Nico", "Owen", "Pavel", "Quinn", "Ryan", "Sami", "Tyler",
         "Ulf", "Victor", "Wyatt", "Xavier", "Yanni", "Zach", "Anton", "Brady", "Cole", "Dylan",
         "Elias", "Filip", "Gus", "Hugo", "Isak", "Jonas", "Kasper", "Lukas", "Mikko", "Noah"]
LAST = ["Anders", "Bergman", "Carlsson", "Duval", "Eklund", "Fortin", "Gauthier", "Hall",
        "Ivanov", "Jarvis", "Koivu", "Lindqvist", "Morin", "Nylund", "Olsen", "Petrov",
        "Quist", "Roy", "Sato", "Tremblay", "Urban", "Volkov", "Walsh", "Young", "Zetter",
        "Ahl", "Brodeur", "Cyr", "Dahl", "Elliot", "Fisher", "Gagne", "Heed", "Lund", "Marsh",
        "Novak", "Orr", "Pike", "Ritter", "Stone", "Toft", "Vail", "Weiss", "Kane", "Boyd"]
FANTASY_NAMES = ["Puck Dynasty", "Top Shelf Tacos", "Five Hole Heroes", "Biscuit Bandits",
                 "Zamboni Drivers", "Glove Side Gang", "Bar Down Bros", "Neutral Zone Trap",
                 "Sin Bin Society", "Hat Trick Swayze"]

CATS = [("g", "G"), ("a", "A"), ("ppp", "PPP"), ("shp", "SHP"), ("gwg", "GWG"),
        ("sog", "SOG"), ("fow", "FW"), ("hit", "HIT"), ("blk", "BLK"),
        ("w", "W"), ("gaa", "GAA"), ("sv", "SV"), ("svpct", "SV%"), ("sho", "SHO")]
ROSTER = {"C": 3, "LW": 3, "RW": 3, "D": 4, "Util": 2, "G": 2, "BN": 4, "IR+": 2}

# per-game base rates by (group, tier); tier 0 = top role
BASE = {
    ("F", 0): dict(g=.36, a=.48, ppp=.28, shp=.020, sog=2.9, fow=7.0, hit=1.1, blk=.45, pm=.1, pim=.4),
    ("F", 1): dict(g=.20, a=.28, ppp=.09, shp=.015, sog=1.9, fow=4.5, hit=1.5, blk=.50, pm=0, pim=.5),
    ("F", 2): dict(g=.10, a=.14, ppp=.02, shp=.010, sog=1.2, fow=3.0, hit=1.9, blk=.55, pm=-.05, pim=.6),
    ("D", 0): dict(g=.11, a=.46, ppp=.22, shp=.008, sog=2.1, fow=0, hit=1.3, blk=1.9, pm=.1, pim=.4),
    ("D", 1): dict(g=.06, a=.24, ppp=.05, shp=.006, sog=1.4, fow=0, hit=1.7, blk=1.7, pm=0, pim=.5),
    ("D", 2): dict(g=.03, a=.12, ppp=.01, shp=.004, sog=0.9, fow=0, hit=2.0, blk=1.5, pm=-.05, pim=.6),
}
TOI = {("F", 0): 18.5, ("F", 1): 15.0, ("F", 2): 12.0, ("D", 0): 23.0, ("D", 1): 19.5, ("D", 2): 16.5}


def _age_mult(age: float, physical: bool) -> float:
    peak = 25.0 if physical else 26.5
    return float(np.exp(-0.0045 * (age - peak) ** 2)) / np.exp(-0.0045 * 9)


def _make_schedule(rng, start: date, end: date) -> pd.DataFrame:
    gp = {t: 0 for t in NHL_TEAMS}
    rows, d = [], start
    total_days = (end - start).days
    while d <= end:
        wd = d.weekday()  # Mon=0
        heavy = wd in (1, 3, 5)
        n = rng.integers(9, 14) if heavy else rng.integers(2, 7)
        days_left = max((end - d).days, 1)
        need = [t for t in NHL_TEAMS if gp[t] < 82]
        # catch-up pressure so everyone reaches 82
        pressure = sum(82 - gp[t] for t in need) / (2 * days_left * 7.5) if days_left < total_days else 1
        n = int(min(len(need) // 2, max(n * max(pressure, 0.6), 1)))
        pool = sorted(need, key=lambda t: (gp[t] + rng.random() * 3))
        played = pool[: 2 * n]
        rng.shuffle(played)
        for i in range(0, len(played) - 1, 2):
            a, b = played[i], played[i + 1]
            rows.append((d.isoformat(), a, b))
            rows.append((d.isoformat(), b, a))
            gp[a] += 1
            gp[b] += 1
        d += timedelta(days=1)
    return pd.DataFrame(rows, columns=["date", "team", "opp"])


def _weeks(season_start: date, n_weeks: int) -> list[dict]:
    # week 1 runs from opening night to the second Sunday (Yahoo-style long week)
    first_sun = season_start + timedelta(days=(6 - season_start.weekday()) % 7)
    weeks = [{"week": 1, "start": season_start.isoformat(), "end": (first_sun + timedelta(days=7)).isoformat()}]
    s = first_sun + timedelta(days=8)
    for w in range(2, n_weeks + 1):
        weeks.append({"week": w, "start": s.isoformat(), "end": (s + timedelta(days=6)).isoformat()})
        s += timedelta(days=7)
    return weeks


def build_demo(seed: int = 7, today: date = date(2026, 12, 7)) -> LeagueData:
    rng = np.random.default_rng(seed)
    season = 2026
    season_start, season_end = date(2026, 10, 7), date(2027, 4, 15)
    weeks = _weeks(season_start, 25)
    sched = _make_schedule(rng, season_start, season_end)

    # ---------------- players & true talent ----------------
    players, talent, gtalent = [], {}, {}
    pid = 8470000
    used_names = set()
    for team in NHL_TEAMS:
        roles = ([("C", "F")] * 4 + [("LW", "F")] * 4 + [("RW", "F")] * 4 + [("D", "D")] * 7 + [("G", "G")] * 3)
        for i, (pos, grp) in enumerate(roles):
            pid += 1
            while True:
                name = f"{rng.choice(FIRST)} {rng.choice(LAST)}"
                if name not in used_names:
                    used_names.add(name)
                    break
            age = int(np.clip(rng.normal(27, 4), 19, 39))
            if grp == "G":
                share = [0.64, 0.31, 0.05][i - 19]
                gtalent[pid] = dict(share=share, svpct=float(np.clip(rng.normal(.903, .007) + (.004 if i == 19 else 0), .88, .93)))
                positions = ["G"]
            else:
                idx = i if grp == "F" else i - 12
                tier = 0 if idx % 4 < 1 or (grp == "D" and idx < 2) else (1 if idx % 4 < 3 else 2)
                if grp == "F":
                    tier = [0, 0, 1, 2][idx // 3] if idx < 12 else 2
                base = BASE[(grp, tier)]
                t = {}
                phys = rng.normal(0, .35)
                for k, v in base.items():
                    if k == "pm":
                        t[k] = v + rng.normal(0, .12)
                        continue
                    sd = .3 if k not in ("hit", "blk") else .45
                    mult = np.exp(rng.normal(0, sd) + (phys if k in ("hit", "blk", "pim") else 0))
                    t[k] = v * mult
                if pos != "C":
                    t["fow"] = t["fow"] * (0.08 if grp == "F" else 0)
                t["toi"] = TOI[(grp, tier)] + rng.normal(0, 1)
                talent[pid] = t
                positions = [pos]
                if grp == "F" and rng.random() < 0.28:
                    positions.append(rng.choice([p for p in ("C", "LW", "RW") if p != pos]))
                if grp == "D" and rng.random() < 0.02:
                    positions.append("LW")
            players.append(dict(nhl_id=pid, name=name, nhl_team=team, positions=positions,
                                is_goalie=grp == "G", age=age))
    P = pd.DataFrame(players)

    # ---------------- stats: two prior seasons + current to date ----------------
    def season_rows(year: int, games: dict[str, int], age_shift: int):
        rows = []
        for p in players:
            age = p["age"] - age_shift
            team_gp = games[p["nhl_team"]]
            if p["is_goalie"]:
                g = gtalent[p["nhl_id"]]
                gs = rng.binomial(team_gp, g["share"])
                gp_ = gs + rng.binomial(max(team_gp - gs, 0), 0.04)
                sa = rng.poisson(28.5, gs).sum()
                svp = g["svpct"] + rng.normal(0, .002) - 0.0004 * max(age - 31, 0)
                sv = rng.binomial(sa, np.clip(svp, .85, .95))
                ga = sa - sv
                w = rng.binomial(gs, np.clip(.5 + (svp - .903) * 9, .2, .8))
                sho = rng.binomial(gs, np.clip(.06 + (svp - .903) * 2, .01, .15))
                rows.append(dict(nhl_id=p["nhl_id"], season=year, gp=gp_, toi_pg=59.0 if gp_ else 0,
                                 gs=gs, w=w, l=gs - w, ga=ga, sa=sa, sv=sv, sho=sho, toi_min=gs * 59.2))
            else:
                t = talent[p["nhl_id"]]
                avail = np.clip(rng.beta(9, 1.2), .2, 1)
                gp_ = rng.binomial(team_gp, avail)
                r = {}
                for k in ("g", "a", "ppp", "shp", "sog", "fow", "hit", "blk", "pim"):
                    m = _age_mult(age, k in ("hit", "blk", "fow", "pim")) / _age_mult(p["age"], k in ("hit", "blk", "fow", "pim"))
                    r[k] = int(rng.poisson(t[k] * m * gp_))
                r["pts"] = r["g"] + r["a"]
                r["ppg"] = int(rng.binomial(r["ppp"], .35))
                r["ppa"] = r["ppp"] - r["ppg"]
                r["shg"] = int(rng.binomial(r["shp"], .45))
                r["gwg"] = int(rng.binomial(r["g"], .17))
                r["pm"] = int(round(rng.normal(t["pm"] * gp_, np.sqrt(gp_ + 1) * 1.1)))
                rows.append(dict(nhl_id=p["nhl_id"], season=year, gp=gp_, toi_pg=round(t["toi"], 2), **r))
        return rows

    full = {t: 82 for t in NHL_TEAMS}
    stats_rows = season_rows(2024, full, 2) + season_rows(2025, full, 1)

    # current season: game-by-game so weekly fantasy totals are consistent
    played = sched[sched.date < today.isoformat()]
    team_dates = played.groupby("team").date.apply(list).to_dict()
    game_rows = []
    for p in players:
        dates = team_dates.get(p["nhl_team"], [])
        if not dates:
            continue
        n = len(dates)
        if p["is_goalie"]:
            g = gtalent[p["nhl_id"]]
            starts = rng.random(n) < g["share"]
            for d, s in zip(dates, starts):
                if not s:
                    continue
                sa = rng.poisson(28.5)
                sv = rng.binomial(sa, g["svpct"])
                ga = sa - sv
                w = int(rng.random() < np.clip(.5 + (g["svpct"] - .903) * 9 - (ga - 2.7) * .12, .05, .95))
                game_rows.append(dict(nhl_id=p["nhl_id"], date=d, gs=1, w=w, l=1 - w, ga=ga, sa=sa, sv=sv,
                                      sho=int(ga == 0), toi_min=60.0))
        else:
            t = talent[p["nhl_id"]]
            plays = rng.random(n) < np.clip(rng.beta(12, 1), .5, 1)
            for d, pl in zip(dates, plays):
                if not pl:
                    continue
                g_ = rng.poisson(t["g"])
                a_ = rng.poisson(t["a"])
                ppp_ = min(rng.poisson(t["ppp"]), g_ + a_)
                shp_ = min(rng.poisson(t["shp"]), g_ + a_ - ppp_)
                game_rows.append(dict(nhl_id=p["nhl_id"], date=d, g=g_, a=a_, pts=g_ + a_, ppp=ppp_,
                                      ppg=min(ppp_, g_), ppa=ppp_ - min(ppp_, g_), shp=shp_, shg=min(shp_, g_ - min(ppp_, g_)),
                                      gwg=int(g_ > 0 and rng.random() < .17), sog=max(rng.poisson(t["sog"]), g_),
                                      fow=rng.poisson(t["fow"]), hit=rng.poisson(t["hit"]), blk=rng.poisson(t["blk"]),
                                      pim=2 * rng.poisson(t["pim"] / 2), pm=int(np.clip(round(rng.normal(t["pm"], 1.1)), -4, 4)),
                                      toi=t["toi"]))
    GL = pd.DataFrame(game_rows).fillna(0)
    cur = GL.groupby("nhl_id").agg({**{k: "sum" for k in SKATER_STATS + GOALIE_STATS if k in GL.columns},
                                    "date": "count"}).rename(columns={"date": "gp"}).reset_index()
    toi_pg = GL[GL.toi > 0].groupby("nhl_id").toi.mean()
    cur["toi_pg"] = cur.nhl_id.map(toi_pg).fillna(59.0).round(2)
    cur["season"] = season
    stats = pd.concat([pd.DataFrame(stats_rows), cur], ignore_index=True).fillna(0)

    cutoff = (today - timedelta(days=14)).isoformat()
    rec = GL[GL.date >= cutoff].copy()
    recent = rec.groupby("nhl_id").agg({**{k: "sum" for k in SKATER_STATS + GOALIE_STATS if k in rec.columns},
                                        "date": "count"}).rename(columns={"date": "gp"}).reset_index()

    team_games = pd.concat([
        pd.DataFrame({"season": 2024, "team": NHL_TEAMS, "games_played": 82}),
        pd.DataFrame({"season": 2025, "team": NHL_TEAMS, "games_played": 82}),
        played.groupby("team").size().rename("games_played").reset_index().assign(season=season),
    ], ignore_index=True)

    # ---------------- injuries ----------------
    status = np.array([""] * len(P), dtype=object)
    r = rng.random(len(P))
    status[r < .025] = "IR"
    status[(r >= .025) & (r < .04)] = "O"
    status[(r >= .04) & (r < .07)] = "DTD"
    status[(r >= .07) & (r < .075)] = "IR-LT"
    P["status"] = status

    # ---------------- fantasy league: draft ----------------
    teams = pd.DataFrame({
        "team_key": [f"demo.l.1.t.{i+1}" for i in range(10)],
        "name": FANTASY_NAMES,
        "manager": [f"Manager {i+1}" for i in range(10)],
        "is_mine": [i == 3 for i in range(10)],
        "waiver_priority": list(rng.permutation(10) + 1),
        "moves": list(rng.integers(3, 30, 10)),
        "trades": list(rng.integers(0, 3, 10)),
    })
    # draft value: rough fantasy value with noise
    def draft_val(row):
        if row.is_goalie:
            g = gtalent[row.nhl_id]
            return g["share"] * 6 + (g["svpct"] - .9) * 150
        t = talent[row.nhl_id]
        return (t["g"] * 6 + t["a"] * 4 + t["ppp"] * 4 + t["sog"] * .45 + t["hit"] * .3 + t["blk"] * .35
                + t["fow"] * .05 + t.get("shp", 0) * 10)
    P["dv"] = P.apply(draft_val, axis=1) * np.exp(rng.normal(0, .18, len(P)))
    P["owner"] = None
    need = {tk: {"F": 9, "D": 4, "G": 3, "X": 6} for tk in teams.team_key}
    order = list(teams.team_key)
    pool = P.sort_values("dv", ascending=False).index.tolist()
    for rnd in range(22):
        seq = order if rnd % 2 == 0 else order[::-1]
        for tk in seq:
            nd = need[tk]
            for idx in pool:
                row = P.loc[idx]
                grp = "G" if row.is_goalie else ("D" if row.positions[0] == "D" else "F")
                if nd[grp] > 0:
                    nd[grp] -= 1
                elif nd["X"] > 0 and grp != "G":
                    nd["X"] -= 1
                else:
                    continue
                P.at[idx, "owner"] = tk
                pool.remove(idx)
                break
    P = P.drop(columns="dv")
    P["player_key"] = "demo.p." + P.nhl_id.astype(str)
    P["pct_owned"] = np.where(P.owner.notna(), rng.integers(60, 100, len(P)), rng.integers(0, 40, len(P)))
    P["selected_position"] = ""

    # ---------------- weekly fantasy results ----------------
    cur_week = next(int(w["week"]) for w in weeks if w["start"] <= today.isoformat() <= w["end"])
    sched_pairs = _round_robin(list(teams.team_key), 25, rng)
    GLi = GL.set_index(["nhl_id", "date"]).sort_index()
    weekly_rows, match_rows = [], []
    by_owner = P[P.owner.notna()].groupby("owner")
    for w in weeks:
        wk = int(w["week"])
        if wk > cur_week:
            break
        ws, we = w["start"], min(w["end"], (today - timedelta(days=1)).isoformat())
        days = sched[(sched.date >= ws) & (sched.date <= we)]
        totals = {}
        for tk, roster in by_owner:
            tot = {k: 0.0 for k, _ in CATS}
            tot.update(sa=0.0, ga=0.0, toi=0.0)
            for d, dteams in days.groupby("date").team:
                playing = roster[roster.nhl_team.isin(set(dteams))]
                active = _demo_lineup(playing, talent, gtalent)
                for nid in active:
                    if (nid, d) not in GLi.index:
                        continue
                    row = GLi.loc[(nid, d)]
                    for k, _ in CATS:
                        if k in ("gaa", "svpct"):
                            continue
                        tot[k] += float(row.get(k, 0) or 0)
                    tot["sa"] += float(row.get("sa", 0) or 0)
                    tot["ga"] += float(row.get("ga", 0) or 0)
                    tot["toi"] += float(row.get("toi_min", 0) or 0)
            tot["gaa"] = round(tot["ga"] * 60 / tot["toi"], 3) if tot["toi"] else float("nan")
            tot["svpct"] = round(tot["sv"] / tot["sa"], 3) if tot["sa"] else float("nan")
            totals[tk] = tot
            weekly_rows.append(dict(week=wk, team_key=tk, complete=wk < cur_week,
                                    **{k: tot[k] for k, _ in CATS}))
        for a, b in sched_pairs[wk - 1]:
            wa = la = ti = 0
            for k, _ in CATS:
                higher = k != "gaa"
                va, vb = totals[a][k], totals[b][k]
                if np.isnan(va) or np.isnan(vb):
                    if np.isnan(va) and np.isnan(vb):
                        ti += 1
                    elif np.isnan(va):
                        la += 1
                    else:
                        wa += 1
                elif va == vb:
                    ti += 1
                elif (va > vb) == higher:
                    wa += 1
                else:
                    la += 1
            match_rows.append(dict(week=wk, team_key=a, opp_key=b, wins=wa, losses=la, ties=ti, complete=wk < cur_week))
            match_rows.append(dict(week=wk, team_key=b, opp_key=a, wins=la, losses=wa, ties=ti, complete=wk < cur_week))
    # future pairings (needed for the upcoming-matchup preview)
    for wk in range(cur_week + 1, 26):
        for a, b in sched_pairs[wk - 1]:
            match_rows.append(dict(week=wk, team_key=a, opp_key=b, wins=0, losses=0, ties=0, complete=False))
            match_rows.append(dict(week=wk, team_key=b, opp_key=a, wins=0, losses=0, ties=0, complete=False))

    # current lineup slots (so the "injured player in active slot" alert has something to find)
    for tk, roster in P[P.owner.notna()].groupby("owner"):
        ir = roster[roster.status.isin(["IR", "IR-LT", "O"])].index[:2]
        P.loc[ir, "selected_position"] = "IR+"
        P.loc[roster.index.difference(ir), "selected_position"] = "BN"

    settings = dict(
        league_name="Demo Hockey League", league_key="demo.l.1", season=season, scoring_type="head",
        num_teams=10, current_week=cur_week, start_week=1, end_week=25, today=today.isoformat(),
        categories=[dict(key=k, abbr=a, higher=k != "gaa", goalie=k in ("w", "gaa", "sv", "svpct", "sho"),
                         kind="ratio" if k in ("gaa", "svpct") else "count") for k, a in CATS],
        roster_slots=ROSTER, weeks=weeks, max_weekly_adds=4, source="demo",
    )
    P = P[["player_key", "nhl_id", "name", "nhl_team", "positions", "is_goalie", "status", "owner",
           "selected_position", "pct_owned", "age"]]
    return LeagueData(settings=settings, teams=teams, players=P, stats=stats, recent=recent,
                      team_games=team_games, weekly=pd.DataFrame(weekly_rows),
                      matchups=pd.DataFrame(match_rows), schedule=sched,
                      meta={"source": "demo", "seed": seed})


def _round_robin(keys: list[str], n_weeks: int, rng) -> list[list[tuple[str, str]]]:
    k = keys[:]
    rng.shuffle(k)
    rounds = []
    for _ in range(n_weeks):
        rounds.append([(k[i], k[-1 - i]) for i in range(len(k) // 2)])
        k = [k[0]] + [k[-1]] + k[1:-1]
    return rounds


def _demo_lineup(playing: pd.DataFrame, talent, gtalent) -> list[int]:
    """Simple daily lineup used only to generate demo history."""
    slots = dict(C=3, LW=3, RW=3, D=4, Util=2, G=2)
    out = []
    def val(r):
        if r.is_goalie:
            return gtalent[r.nhl_id]["share"] * 10
        t = talent[r.nhl_id]
        return t["g"] * 6 + t["a"] * 4 + t["sog"] * .5 + t["hit"] * .3 + t["blk"] * .3
    rows = sorted(playing.itertuples(), key=lambda r: (len(r.positions), -val(r)))
    for r in rows:
        if r.status in ("IR", "IR-LT", "O"):
            continue
        for p in list(r.positions) + (["Util"] if not r.is_goalie else []):
            if slots.get(p, 0) > 0:
                slots[p] -= 1
                out.append(r.nhl_id)
                break
    return out
