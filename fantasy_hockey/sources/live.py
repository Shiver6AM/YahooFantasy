"""Build a LeagueData snapshot from Yahoo (league, rosters, matchups) and the
NHL APIs (schedule, player stats). Players are matched by name + team."""
from __future__ import annotations

import re
import unicodedata
from datetime import date, datetime, timedelta
from pathlib import Path

import numpy as np
import pandas as pd

from ..config import CAT_BY_ABBR, DATA_DIR, GOALIE_STATS, SKATER_STATS, YAHOO_TO_NHL_TEAM
from ..data import LeagueData
from .nhl import NHLClient
from .yahoo import YahooClient, flat, items, oauth_from_settings, parse_player, parse_team

REAL_POS = ("C", "LW", "RW", "D", "G")


def _norm(name: str) -> str:
    s = unicodedata.normalize("NFKD", str(name)).encode("ascii", "ignore").decode().lower()
    s = re.sub(r"\b(jr|sr|ii|iii)\b\.?", "", s)
    return re.sub(r"[^a-z]", "", s)


def _initial_match(name: str, team: str, ident: pd.DataFrame):
    """Match 'F. Lastname' by first initial + last name (+ team if ambiguous)."""
    m = re.match(r"^\s*([A-Za-z])\.\s+(.+)$", unicodedata.normalize("NFKD", str(name)))
    if not m:
        return None
    ini, last = m.group(1).lower(), _norm(m.group(2))
    first = ident.name.astype(str).map(lambda s: _norm(s.split(" ")[0])[:1])
    lasts = ident.name.astype(str).map(lambda s: _norm(" ".join(s.split(" ")[1:])))
    cand = ident[(first == ini) & (lasts == last)]
    if len(cand) > 1:
        cand = cand[cand.team == team] if (cand.team == team).any() else cand
    return int(cand.nhl_id.iloc[0]) if len(cand) else None


def _num(v):
    try:
        if v in ("", "-", None):
            return np.nan
        return float(v)
    except (TypeError, ValueError):
        return np.nan


def _league_part(fc: dict, name: str):
    """fc['league'] is [meta, {name: ...}]; return the {name} payload."""
    for part in fc.get("league", [])[1:]:
        if isinstance(part, dict) and name in part:
            return part[name]
    raise KeyError(name)


def _find_players(node):
    """Depth-first search for the first {'players': collection} inside node."""
    if isinstance(node, dict):
        if "players" in node and isinstance(node["players"], dict):
            return node["players"]
        for v in node.values():
            r = _find_players(v)
            if r is not None:
                return r
    elif isinstance(node, list):
        for v in node:
            r = _find_players(v)
            if r is not None:
                return r
    return None


def _source_mode(settings: dict) -> str:
    """'api', 'web' or 'auto' (API when a Yahoo login exists, falling back to public pages)."""
    m = str(settings["league"].get("source", "auto") or "auto").strip().lower()
    return m if m in ("api", "web", "auto") else "auto"


def _api_ready(settings: dict) -> bool:
    from .yahoo import YahooAuthError
    try:
        return oauth_from_settings(settings).authorized
    except YahooAuthError:
        return False


def fetch(settings: dict, log=print, prev: LeagueData | None = None, raw_dir: Path | None = None) -> LeagueData:
    from . import web
    today = date.today()
    mode = _source_mode(settings)
    info = None
    if mode == "api" or (mode == "auto" and _api_ready(settings)):
        try:
            info = _api_league(settings, log, prev, raw_dir, today)
        except Exception as e:
            if mode == "api":
                raise
            why = "not approved yet (403)" if "403" in str(e) else str(e)[:120]
            log(f"Yahoo API unavailable ({why}); reading the league's public pages instead")
    if info is None:
        info = web.fetch_league(settings, log=log, prev=prev, today=today)
    return _assemble(settings, info, log, today)


def _api_league(settings: dict, log, prev, raw_dir, today: date) -> dict:
    oauth = oauth_from_settings(settings)
    y = YahooClient(oauth, raw_dir=raw_dir)

    # ---------------- league & settings ----------------
    league_id = str(settings["league"]["league_id"]).strip()
    if not league_id:
        raise ValueError("Set league.league_id in settings.toml (the number in your Yahoo league URL)")
    gk = settings["league"].get("game_key") or "nhl"
    game = flat(y.get(f"game/{gk}")["game"])
    game_key = str(game["game_key"])
    league_key = f"{game_key}.l.{league_id}"
    log(f"League {league_key}")
    fc = y.get(f"league/{league_key}/settings")
    meta = flat(fc["league"][0])
    st = flat(_league_part(fc, "settings"))
    stat_map, cats, unknown = {}, [], []
    for s in st.get("stat_categories", {}).get("stats", []):
        s = s.get("stat", s)
        if str(s.get("is_only_display_stat", "0")) == "1" or str(s.get("enabled", "1")) == "0":
            continue
        abbr = s.get("display_name") or s.get("abbr") or s.get("name")
        cd = CAT_BY_ABBR.get(abbr)
        if cd is None:
            unknown.append(abbr)
            continue
        stat_map[str(s["stat_id"])] = cd.key
        higher = str(s.get("sort_order", "1")) == "1"
        cats.append(dict(key=cd.key, abbr=abbr, higher=higher, goalie=cd.goalie, kind=cd.kind))
    roster_slots = {}
    for rp in st.get("roster_positions", []):
        rp = rp.get("roster_position", rp)
        roster_slots[rp["position"]] = int(rp.get("count", 0))
    gw = y.get(f"game/{game_key}/game_weeks")["game"]
    weeks_raw = items(flat(gw[1:]).get("game_weeks", {}) if isinstance(gw, list) else {}, "game_week")
    weeks = [dict(week=int(w["week"]), start=w["start"], end=w["end"]) for w in weeks_raw]
    start_week, end_week = int(meta.get("start_week", 1)), int(meta.get("end_week", len(weeks)))
    current_week = int(meta.get("current_week", 1))
    season = int(meta.get("season", game.get("season", today.year)))

    # ---------------- teams & rosters ----------------
    teams = [parse_team(t) for t in items(_league_part(y.get(f"league/{league_key}/teams"), "teams"), "team")]
    T = pd.DataFrame(teams)
    yplayers = []
    for t in teams:
        log(f"Roster: {t['name']}")
        node = y.get(f"team/{t['team_key']}/roster;date={today.isoformat()}/players")
        for p in items(_find_players(node) or {}, "player"):
            d = parse_player(p)
            d["owner"] = t["team_key"]
            yplayers.append(d)
    # free agents (skaters by rank, plus goalies explicitly)
    pool = int(settings["projection"]["fa_pool_size"])
    seen = {p["player_key"] for p in yplayers}
    for pos_filter, n in (("", pool), (";position=G", 50)):
        for start in range(0, n, 25):
            log(f"Free agents {pos_filter or 'all'} {start}-{start + 25}")
            path = f"league/{league_key}/players;status=A{pos_filter};sort=AR;sort_type=season;start={start};count=25"
            try:
                node = y.get(path + "/percent_owned")
            except RuntimeError:
                node = y.get(path)
            batch = items(_find_players(node) or {}, "player")
            for p in batch:
                d = parse_player(p)
                if d["player_key"] not in seen:
                    d["owner"] = None
                    seen.add(d["player_key"])
                    yplayers.append(d)
            if len(batch) < 25:
                break
    Y = pd.DataFrame(yplayers)

    # ---------------- matchups / weekly category totals ----------------
    weekly_rows, match_rows = [], []
    cached = set()
    if prev is not None and prev.settings.get("league_key") == league_key and len(prev.weekly):
        done = prev.weekly[prev.weekly.complete]
        weekly_rows += done.to_dict("records")
        cached = set(done.week.unique())
        match_rows += prev.matchups[prev.matchups.week.isin(cached)].to_dict("records")
    cat_by_key = {c["key"]: c for c in cats}
    for wk in range(start_week, min(end_week, current_week + 1) + 1):
        if wk in cached:
            continue
        log(f"Scoreboard week {wk}")
        sb = _league_part(y.get(f"league/{league_key}/scoreboard;week={wk}"), "scoreboard")
        mcoll = sb.get("0", {}).get("matchups", {}) if isinstance(sb, dict) else {}
        for m in items(mcoll, "matchup"):
            complete = m.get("status") == "postevent"
            tlist = [parse_team(t) for t in items(m.get("0", {}).get("teams", {}), "team")]
            if len(tlist) != 2:
                continue
            vals = []
            for t in tlist:
                v = {k: np.nan for k in cat_by_key}
                for sid, val in (t.get("stats") or {}).items():
                    if str(sid) in stat_map:
                        v[stat_map[str(sid)]] = _num(val)
                vals.append(v)
                if m.get("status") in ("postevent", "midevent"):
                    weekly_rows.append(dict(week=wk, team_key=t["team_key"], complete=complete, **v))
            for i in (0, 1):
                a, b = vals[i], vals[1 - i]
                w = l = ti = 0
                for k, c in cat_by_key.items():
                    va, vb = a[k], b[k]
                    if pd.isna(va) and pd.isna(vb) or (pd.notna(va) and pd.notna(vb) and abs(va - vb) < 1e-9):
                        ti += 1
                    elif pd.isna(vb) or (pd.notna(va) and ((va > vb) == c["higher"])):
                        w += 1
                    else:
                        l += 1
                match_rows.append(dict(week=wk, team_key=tlist[i]["team_key"], opp_key=tlist[1 - i]["team_key"],
                                       wins=w, losses=l, ties=ti, complete=complete))

    return dict(
        league_key=league_key, league_name=meta.get("name", "Yahoo league"), season=season,
        scoring_type=meta.get("scoring_type", "head"), num_teams=int(meta.get("num_teams", len(T))),
        current_week=current_week, start_week=start_week, end_week=end_week, categories=cats,
        roster_slots=roster_slots, weeks=weeks, max_weekly_adds=st.get("max_weekly_adds"), unknown=unknown,
        teams=T.to_dict("records"), players=yplayers, weekly_rows=weekly_rows, match_rows=match_rows,
        source="yahoo",
    )


def _assemble(settings: dict, info: dict, log, today: date) -> LeagueData:
    nhl = NHLClient()
    season, weeks = info["season"], info["weeks"]
    start_week, end_week = info["start_week"], info["end_week"]
    cats, league_key = info["categories"], info["league_key"]
    T, Y = pd.DataFrame(info["teams"]), pd.DataFrame(info["players"])
    weekly_rows, match_rows = info["weekly_rows"], info["match_rows"]

    # ---------------- NHL schedule & stats ----------------
    wk_dates = {w["week"]: w for w in weeks}
    s_start = date.fromisoformat(wk_dates.get(start_week, weeks[0])["start"])
    s_end = date.fromisoformat(wk_dates.get(end_week, weeks[-1])["end"])
    log("NHL schedule")
    sched = nhl.schedule(s_start, s_end)
    frames_s, frames_g = [], []
    cache = DATA_DIR / "nhl_cache"
    for yr in (season, season - 1, season - 2):
        cs, cg = cache / f"skaters_{yr}.csv", cache / f"goalies_{yr}.csv"
        if yr < season and cs.exists() and cg.exists():   # finished seasons never change
            S, G = pd.read_csv(cs), pd.read_csv(cg)
        else:
            log(f"NHL stats {yr}-{yr + 1}")
            S, G = nhl.season_stats(yr)
            if yr < season and len(S):
                cache.mkdir(parents=True, exist_ok=True)
                S.to_csv(cs, index=False)
                G.to_csv(cg, index=False)
        frames_s.append(S)
        frames_g.append(G)
    log("NHL last-14-day stats")
    try:
        RS, RG = nhl.range_stats(today - timedelta(days=14), today - timedelta(days=1))
    except Exception as e:  # date-range queries are best-effort
        log(f"  (skipped: {e})")
        RS, RG = pd.DataFrame(), pd.DataFrame()
    bios = nhl.bios(season)

    allS = pd.concat([f for f in frames_s if len(f)], ignore_index=True)
    allG = pd.concat([f for f in frames_g if len(f)], ignore_index=True)
    stats = pd.concat([allS, allG], ignore_index=True)
    for c in SKATER_STATS + GOALIE_STATS + ["gp", "toi_pg"]:
        if c not in stats:
            stats[c] = 0.0
    stats = stats[["nhl_id", "season", "gp", "toi_pg"] + SKATER_STATS + GOALIE_STATS].fillna(0)
    recent = pd.concat([RS, RG], ignore_index=True) if len(RS) or len(RG) else pd.DataFrame(columns=["nhl_id", "gp"])
    recent = recent.drop(columns=[c for c in ("name", "teams", "pos", "season") if c in recent], errors="ignore").fillna(0)

    # ---------------- match Yahoo -> NHL ----------------
    ident = pd.concat([allS[["nhl_id", "name", "teams", "pos", "season"]], allG[["nhl_id", "name", "teams", "pos", "season"]]])
    ident = ident.sort_values("season", ascending=False).drop_duplicates("nhl_id")
    ident["key"] = ident.name.map(_norm)
    ident["team"] = ident.teams.fillna("").astype(str).str.split(",").str[-1].str.strip()
    ident["grp"] = np.where(ident.pos == "G", "G", np.where(ident.pos == "D", "D", "F"))
    manual = {}
    mp = Path.cwd() / "player_map.csv"
    if mp.exists():
        manual = pd.read_csv(mp).set_index("player_key").nhl_id.to_dict()
    nhl_ids, teams_nhl, unmatched = [], [], []
    by_name = ident.groupby("key")
    for r in Y.itertuples():
        nt = YAHOO_TO_NHL_TEAM.get(r.yahoo_team, r.yahoo_team)
        teams_nhl.append(nt)
        if r.player_key in manual:
            nhl_ids.append(int(manual[r.player_key]))
            continue
        k = _norm(r.name)
        grp = "G" if r.position_type == "G" else ("D" if "D" in r.eligible and not any(p in r.eligible for p in ("C", "LW", "RW")) else "F")
        if k in by_name.groups:
            cand = by_name.get_group(k)
            pick = cand[cand.team == nt]
            if len(pick) != 1:
                pick = cand[cand.grp == grp]
            if len(pick) != 1:
                pick = cand
            nhl_ids.append(int(pick.nhl_id.iloc[0]))
        elif (ab := _initial_match(r.name, nt, ident)) is not None:
            nhl_ids.append(ab)   # web pages shorten long first names: "M. Brandsegg-Nygard"
        else:
            nhl_ids.append(-(abs(hash(r.player_key)) % 10**9) - 1)  # no NHL match: peer-group projection
            unmatched.append(r.name)
    Y["nhl_id"] = nhl_ids
    Y["nhl_team"] = teams_nhl
    bd = bios.dropna().drop_duplicates("nhl_id").set_index("nhl_id").birth_date
    def age_of(nid):
        b = bd.get(nid)
        if not b:
            return 27.0
        bdt = datetime.fromisoformat(str(b)[:10]).date()
        return (date(season, 10, 1) - bdt).days / 365.25
    players = pd.DataFrame({
        "player_key": Y.player_key, "nhl_id": Y.nhl_id, "name": Y.name, "nhl_team": Y.nhl_team,
        "positions": Y.eligible.apply(lambda e: [p for p in e if p in REAL_POS] or ["C"]),
        "is_goalie": Y.position_type == "G", "status": Y.status.fillna(""), "owner": Y.owner,
        "selected_position": Y.get("selected_position", pd.Series([""] * len(Y))).fillna(""),
        "pct_owned": Y.get("pct_owned", pd.Series([np.nan] * len(Y))),
        "age": [round(age_of(n), 1) for n in Y.nhl_id],
    })
    players["owner"] = players.owner.astype(object).where(players.owner.notna(), None)

    played = sched[sched.date < today.isoformat()]
    team_games = pd.concat([
        played.groupby("team").size().rename("games_played").reset_index().assign(season=season),
        pd.DataFrame({"team": sorted(sched.team.unique()), "games_played": 82, "season": season - 1}),
        pd.DataFrame({"team": sorted(sched.team.unique()), "games_played": 82, "season": season - 2}),
    ], ignore_index=True)

    for col, dflt in (("manager", ""), ("waiver_priority", np.nan), ("moves", 0), ("trades", 0)):
        if col not in T:
            T[col] = dflt
    src = info.get("source", "web")
    settings_out = dict(
        league_name=info["league_name"], league_key=league_key, season=season,
        scoring_type=info["scoring_type"], num_teams=info["num_teams"],
        current_week=info["current_week"], start_week=start_week, end_week=end_week, today=today.isoformat(),
        categories=cats, roster_slots=info["roster_slots"], weeks=weeks,
        max_weekly_adds=info.get("max_weekly_adds"), source=src, unknown_categories=info.get("unknown", []),
    )
    W = pd.DataFrame(weekly_rows)
    M = pd.DataFrame(match_rows)
    if not len(W):
        W = pd.DataFrame(columns=["week", "team_key", "complete"] + [c["key"] for c in cats])
    if not len(M):
        M = pd.DataFrame(columns=["week", "team_key", "opp_key", "wins", "losses", "ties", "complete"])
    return LeagueData(settings=settings_out,
                      teams=T[["team_key", "name", "manager", "is_mine", "waiver_priority", "moves", "trades"]
                              + (["adds_this_week"] if "adds_this_week" in T else [])],
                      players=players, stats=stats, recent=recent, team_games=team_games,
                      weekly=W, matchups=M, schedule=sched,
                      meta={"source": src, "fetched": datetime.now().isoformat(timespec="seconds"),
                            "unmatched_players": unmatched})


MY_TEAM_FILE = DATA_DIR / "my_team.txt"


def my_team_choice(settings: dict) -> str:
    """The user's team: settings league.my_team, else the choice saved from the Setup page."""
    v = str(settings["league"].get("my_team", "") or "").strip()
    if not v and MY_TEAM_FILE.exists():
        v = MY_TEAM_FILE.read_text().strip()
    return v


def save_my_team(team_key: str) -> None:
    MY_TEAM_FILE.parent.mkdir(parents=True, exist_ok=True)
    MY_TEAM_FILE.write_text(team_key)


def resolve_team(teams: pd.DataFrame, choice: str) -> str | None:
    """Team key for a choice given as team key, team number or team name."""
    c = (choice or "").strip().lower()
    if not c:
        return None
    k = teams.team_key.astype(str)
    hit = (k.str.lower() == c) | (k.str.split(".").str[-1] == c) | (teams.name.astype(str).str.strip().str.lower() == c)
    return k[hit].iloc[0] if hit.any() else None


def apply_my_team(ld: LeagueData, choice: str) -> bool:
    """Mark the chosen team as mine. Returns True if it matched."""
    key = resolve_team(ld.teams, choice)
    if key is None:
        return False
    ld.teams = ld.teams.assign(is_mine=(ld.teams.team_key.astype(str) == key).values)
    return True


def snapshot_dir(league_key: str) -> Path:
    return DATA_DIR / league_key.replace(".", "_")


def save_snapshot(ld: LeagueData) -> Path:
    base = snapshot_dir(ld.settings["league_key"])
    stamp = datetime.now().strftime("%Y%m%d_%H%M")
    ld.save(base / stamp)
    (base / "LATEST").write_text(stamp)
    return base / stamp


def load_latest(league_key: str | None = None) -> LeagueData | None:
    if not DATA_DIR.exists():
        return None
    bases = [snapshot_dir(league_key)] if league_key else [p for p in DATA_DIR.iterdir() if p.is_dir()]
    best = None
    for b in bases:
        lf = b / "LATEST"
        if lf.exists():
            p = b / lf.read_text().strip()
            if p.exists() and (best is None or p.stat().st_mtime > best.stat().st_mtime):
                best = p
    return LeagueData.load(best) if best else None
