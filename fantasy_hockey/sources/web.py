"""Read a *publicly viewable* Yahoo league from its web pages, no API key needed.

Used while Yahoo's Fantasy API access is pending (or instead of it). Reads:
  league home      team list, standings extras, current week, matchups per week
  team pages       rosters, lineup slots, Yahoo position eligibility, injury tags
  matchup pages    weekly category totals and the week's dates
  player list      free agents (skaters and goalies)

Returns the same intermediate pieces the API path builds, so everything
downstream (NHL matching, projections, analysis) is shared. Requests are
spaced out and completed weeks are reused from the previous snapshot, so a
routine refresh reads ~25 pages.
"""
from __future__ import annotations

import html
import re
import time
from datetime import date

import numpy as np
import requests

from ..config import CAT_BY_ABBR

BASE = "https://hockey.fantasysports.yahoo.com/hockey"
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/130.0 Safari/537.36")
DAYS = r"(?:Mon|Tue|Wed|Thu|Fri|Sat|Sun)"


class WebLeagueError(RuntimeError):
    pass


def _text(s: str) -> str:
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", s))).strip()


def _cells(row: str) -> list[str]:
    return [_text(c) for c in re.findall(r"<t[dh][^>]*>(.*?)</t[dh]>", row, re.S)]


def _tables(page: str) -> list[str]:
    return re.findall(r"<table.*?</table>", page, re.S)


def _rows(table: str) -> list[str]:
    return re.findall(r"<tr[^>]*>.*?</tr>", table, re.S)


def _num(v: str):
    v = (v or "").strip()
    if v in ("", "-", "--"):
        return np.nan
    try:
        return float(v)
    except ValueError:
        return np.nan


class WebClient:
    def __init__(self, league_id: str, pause: float = 0.8, log=print):
        self.league_id, self.pause, self.log = str(league_id).strip(), pause, log
        self.session = requests.Session()
        self.session.headers.update({"User-Agent": UA, "Accept-Language": "en-US,en;q=0.9"})
        self.calls = 0

    def page(self, path: str = "") -> str:
        url = f"{BASE}/{self.league_id}/{path}".rstrip("/") if path else f"{BASE}/{self.league_id}/"
        for attempt in range(4):
            if self.calls:
                time.sleep(self.pause)
            self.calls += 1
            try:
                r = self.session.get(url, timeout=40)
            except requests.RequestException as e:
                if attempt == 3:
                    raise WebLeagueError(f"Could not reach Yahoo ({e})") from e
                time.sleep(2 * (attempt + 1))
                continue
            if "login.yahoo.com" in r.url:
                raise WebLeagueError(
                    f"League {self.league_id} isn't publicly viewable: Yahoo asks for a login. The commissioner "
                    "can make it public in the league settings, or use the Yahoo API once it's approved.")
            if r.status_code in (429, 500, 502, 503, 999):
                time.sleep(3 * (attempt + 1))
                continue
            if r.status_code != 200:
                raise WebLeagueError(f"Yahoo page {url} answered {r.status_code}")
            return r.text
        raise WebLeagueError(f"Yahoo kept refusing {url} (rate limited?). Try again in a few minutes.")


# ------------------------------------------------------------------ parsers
def parse_players(page: str) -> list[dict]:
    """Every player row on a team page or player-list page."""
    out = []
    for r in re.findall(r"<tr[^>]*>.*?</tr>", page, re.S):
        m = (re.search(r'class="[^"]*\bname\b[^"]*"[^>]*data-ys-playerid="(\d+)"[^>]*>([^<]+)</a>', r)
             or re.search(r'data-ys-playerid="(\d+)"[^>]*class="[^"]*\bname\b[^"]*"[^>]*>([^<]+)</a>', r))
        if not m:
            continue
        slot = re.search(r'class="pos-label[^"]*"[^>]*data-pos="([^"]+)"', r)
        tp = re.search(r'<span class="Fz-xxs">\s*([A-Za-z]{2,4})\s*-\s*([A-Za-z,+]+)\s*</span>', r)
        stat = re.search(r'class="ysf-player-status[^"]*F-injury[^"]*"[^>]*>(.*?)</span>\s*(?:</span>)?', r, re.S)
        pcts = re.findall(r">\s*(\d{1,3})%\s*<", r)
        elig = [p.strip() for p in (tp.group(2) if tp else "").split(",") if p.strip()]
        out.append(dict(
            player_key=f"y.{m.group(1)}", name=html.unescape(m.group(2)).strip(),
            yahoo_team=(tp.group(1) if tp else "").upper(), eligible=elig,
            position_type="G" if elig == ["G"] else "P",
            status=_text(stat.group(1)) if stat else "",
            selected_position=slot.group(1) if slot else "",
            pct_owned=float(pcts[-1]) if pcts else np.nan,
        ))
    return out


def roster_slots(page: str) -> dict:
    """Count lineup slots on a team page (filled or empty)."""
    counts: dict[str, int] = {}
    for s in re.findall(r'class="pos-label[^"]*"[^>]*data-pos="([^"]+)"', page):
        counts[s] = counts.get(s, 0) + 1
    return counts


def team_links(page: str, league_id: str) -> dict[int, str]:
    """{team number: team name} from the standings table on the league home page."""
    teams = {}
    for m in re.finditer(rf'href="(?:https://hockey\.fantasysports\.yahoo\.com)?/hockey/{league_id}/(\d+)"[^>]*>(.*?)</a>',
                         page, re.S):
        name = _text(m.group(2))
        if name and int(m.group(1)) not in teams:
            teams[int(m.group(1))] = name
    return teams


def standings_extras(page: str) -> dict[str, dict]:
    """Team name -> waiver priority and moves, from the home-page standings table."""
    out = {}
    for tb in _tables(page):
        rows = _rows(tb)
        if not rows:
            continue
        head = _cells(rows[0])
        if "Team" not in head or "Moves" not in head:
            continue
        ti, wi, mi = head.index("Team"), head.index("Waiver") if "Waiver" in head else None, head.index("Moves")
        for r in rows[1:]:
            c = _cells(r)
            if len(c) <= mi:
                continue
            out[c[ti]] = dict(waiver_priority=_num(c[wi]) if wi is not None else np.nan, moves=_num(c[mi]))
    return out


def current_week(page: str) -> int | None:
    sec = page[page.find('id="matchupweek"'):] if 'id="matchupweek"' in page else page
    m = re.search(r"flyout-title'?\"?>\s*Week\s+(\d+)", sec)
    return int(m.group(1)) if m else None


def week_options(page: str) -> list[int]:
    return sorted({int(w) for w in re.findall(r"matchup_week=(\d+)&", page)})


def matchup_links(page: str, week: int) -> list[tuple[int, int]]:
    pairs = re.findall(rf"/matchup\?week={week}&(?:amp;)?mid1=(\d+)&(?:amp;)?mid2=(\d+)", page)
    seen, out = set(), []
    for a, b in pairs:
        k = tuple(sorted((int(a), int(b))))
        if k not in seen:
            seen.add(k)
            out.append((int(a), int(b)))
    return out


def matchup_totals(page: str) -> tuple[list[str], list[tuple[str, list[str], list[bool]]]]:
    """(category abbrs incl. display-only ones marked *, [(team name, values, won-cell flags)]).
    Yahoo highlights the winning cell of each category (Bg-selected), which already
    applies league rules such as the minimum goalie games."""
    for tb in _tables(page):
        rows = _rows(tb)
        if len(rows) < 3:
            continue
        head = _cells(rows[0])
        if not head or head[0] != "Team" or "G" not in head:
            continue
        cats = head[1:]
        teams = []
        for r in rows[1:3]:
            tds = re.findall(r"<td([^>]*)>(.*?)</td>", r, re.S)
            vals = [_text(v) for _, v in tds]
            won = ["Bg-selected" in a for a, _ in tds]
            teams.append((vals[0], vals[1:1 + len(cats)], won[1:1 + len(cats)]))
        return cats, teams
    raise WebLeagueError("No category totals table on the matchup page (Yahoo may have changed its layout)")


def week_dates(page: str, season: int) -> tuple[str, str] | None:
    days = re.findall(rf"{DAYS}\s+(\d{{1,2}})/(\d{{1,2}})", _text(page))
    if not days:
        return None
    ds = sorted(date(season if int(mo) >= 8 else season + 1, int(mo), int(d)) for mo, d in days)
    return ds[0].isoformat(), ds[-1].isoformat()


# ------------------------------------------------------------------ fetch
def fetch_league(settings: dict, log=print, prev=None, today: date | None = None) -> dict:
    from ..config import CAT_BY_KEY
    today = today or date.today()
    league_id = str(settings["league"]["league_id"]).strip()
    if not league_id:
        raise ValueError("Set league.league_id (the number in your Yahoo league URL)")
    season = today.year if today.month >= 8 else today.year - 1
    league_key = f"web.l.{league_id}"
    w = WebClient(league_id, log=log)

    log("League home")
    home = w.page()
    tm = re.search(r"<title>(.*?)</title>", home, re.S)
    league_name = _text(tm.group(1)).split("|")[0].strip() if tm else f"League {league_id}"
    names = team_links(home, league_id)
    if not names:
        raise WebLeagueError("Couldn't find the league's teams on its home page")
    cur = current_week(home) or 1
    all_weeks = week_options(home) or list(range(1, cur + 1))
    extras = standings_extras(home)
    tkey = {n: f"{league_key}.t.{n}" for n in names}
    key_by_name = {v: tkey[k] for k, v in names.items()}

    # ---- rosters
    yplayers, slot_counts = [], []
    for n, name in sorted(names.items()):
        log(f"Roster: {name}")
        pg = w.page(str(n))
        slot_counts.append(roster_slots(pg))
        for p in parse_players(pg):
            p["owner"] = tkey[n]
            yplayers.append(p)
    # pages only label filled slots: the most common count per slot is the league's setting
    from collections import Counter
    slots = {k: Counter(c.get(k, 0) for c in slot_counts).most_common(1)[0][0]
             for k in {k for c in slot_counts for k in c}}
    slots = {k: v for k, v in slots.items() if v}
    seen = {p["player_key"] for p in yplayers}

    # ---- free agents (status=A covers free agents and waivers)
    pool = min(int(settings["projection"].get("fa_pool_size", 400)), 250)
    for pos, n in (("P", pool), ("G", 50)):
        for start in range(0, n, 25):
            log(f"Free agents {'skaters' if pos == 'P' else 'goalies'} {start}-{start + 25}")
            batch = parse_players(w.page(f"players?status=A&pos={pos}&sort=AR&sdir=1&count={start}"))
            for p in batch:
                if p["player_key"] not in seen:
                    p["owner"], p["selected_position"] = None, ""
                    seen.add(p["player_key"])
                    yplayers.append(p)
            if len(batch) < 25:
                break

    # ---- weekly results (completed weeks come from the previous snapshot)
    weekly_rows, match_rows, cats, dates = [], [], None, {}
    cached = set()
    if prev is not None and prev.settings.get("league_key") == league_key and len(prev.weekly):
        done = prev.weekly[prev.weekly.complete.astype(bool)]
        weekly_rows += done.to_dict("records")
        cached = set(int(x) for x in done.week.unique())
        match_rows += prev.matchups[prev.matchups.week.isin(cached)].to_dict("records")
        cats = prev.settings.get("categories")
        dates = {int(x["week"]): (x["start"], x["end"]) for x in prev.settings.get("weeks", [])
                 if int(x["week"]) in cached}
    for wk in range(1, cur + 1):
        if wk in cached:
            continue
        log(f"Week {wk} results")
        wpage = home if wk == cur else w.page(f"?matchup_week={wk}&module=matchups&lhst=matchups")
        pairs = matchup_links(wpage, wk)
        complete = wk < cur
        for a, b in pairs:
            mp = w.page(f"matchup?week={wk}&mid1={a}&mid2={b}")
            if wk not in dates:
                d = week_dates(mp, season)
                if d:
                    dates[wk] = d
            abbrs, totals = matchup_totals(mp)
            if cats is None:
                cats = []
                for ab in abbrs:
                    cd = CAT_BY_ABBR.get(ab)
                    if ab.endswith("*") or cd is None:
                        continue
                    cats.append(dict(key=cd.key, abbr=ab, higher=cd.higher, goalie=cd.goalie, kind=cd.kind))
            idx = {ab: i for i, ab in enumerate(abbrs)}
            vals, keys, wons = [], [], []
            for tname, v, won in totals:
                tk = key_by_name.get(tname) or tkey.get(a if not keys else b)
                keys.append(tk)
                row = {c["key"]: _num(v[idx[c["abbr"]]]) if idx[c["abbr"]] < len(v) else np.nan for c in cats}
                vals.append(row)
                wons.append({c["key"]: idx[c["abbr"]] < len(won) and won[idx[c["abbr"]]] for c in cats})
                weekly_rows.append(dict(week=wk, team_key=tk, complete=complete, **row))
            marked = any(any(x.values()) for x in wons)
            for i in (0, 1):
                wn = l = t = 0
                for c in cats:
                    if marked:   # Yahoo's own verdict per category
                        mine, theirs = wons[i][c["key"]], wons[1 - i][c["key"]]
                        wn, l, t = wn + (mine and not theirs), l + (theirs and not mine), t + (mine == theirs)
                        continue
                    va, vb = vals[i][c["key"]], vals[1 - i][c["key"]]
                    if (np.isnan(va) and np.isnan(vb)) or (not np.isnan(va) and not np.isnan(vb) and abs(va - vb) < 1e-9):
                        t += 1
                    elif np.isnan(vb) or (not np.isnan(va) and ((va > vb) == c["higher"])):
                        wn += 1
                    else:
                        l += 1
                match_rows.append(dict(week=wk, team_key=keys[i], opp_key=keys[1 - i],
                                       wins=wn, losses=l, ties=t, complete=complete))
    # next week's pairings, for previews
    if cur + 1 in all_weeks and cats is not None:
        log(f"Week {cur + 1} pairings")
        for a, b in matchup_links(w.page(f"?matchup_week={cur + 1}&module=matchups&lhst=matchups"), cur + 1):
            for x, y in ((a, b), (b, a)):
                match_rows.append(dict(week=cur + 1, team_key=tkey[x], opp_key=tkey[y],
                                       wins=0, losses=0, ties=len(cats), complete=False))
    if cats is None:
        cats = [dict(key=k, abbr=a, higher=CAT_BY_KEY[k].higher, goalie=CAT_BY_KEY[k].goalie, kind=CAT_BY_KEY[k].kind)
                for k, a in (("g", "G"), ("a", "A"), ("ppp", "PPP"), ("shp", "SHP"), ("gwg", "GWG"), ("sog", "SOG"),
                             ("fow", "FW"), ("hit", "HIT"), ("blk", "BLK"), ("w", "W"), ("gaa", "GAA"), ("sv", "SV"),
                             ("svpct", "SV%"), ("sho", "SHO"))]

    # ---- week calendar: known weeks from the pages, the rest are Mon-Sun steps
    from datetime import timedelta
    weeks = []
    known = sorted(dates)
    if not known:
        mon = today - timedelta(days=today.weekday())
        dates[cur] = (mon.isoformat(), (mon + timedelta(days=6)).isoformat())
        known = [cur]
    for wk in range(1, max(all_weeks + [cur]) + 1):
        if wk in dates:
            s, e = dates[wk]
        else:
            ref = max([k for k in known if k < wk], default=None)
            if ref is not None:
                s0 = date.fromisoformat(dates[ref][1]) + timedelta(days=1 + 7 * (wk - ref - 1))
            else:
                nxt = min(k for k in known if k > wk)
                s0 = date.fromisoformat(dates[nxt][0]) - timedelta(days=7 * (nxt - wk))
            s, e = s0.isoformat(), (s0 + timedelta(days=6)).isoformat()
        weeks.append(dict(week=wk, start=s, end=e))

    teams = []
    for n, name in sorted(names.items()):
        ex = extras.get(name, {})
        teams.append(dict(team_key=tkey[n], name=name, manager="", is_mine=False,
                          waiver_priority=ex.get("waiver_priority", np.nan), moves=ex.get("moves", 0), trades=0,
                          team_number=n))
    log(f"Read {w.calls} Yahoo pages")
    return dict(
        league_key=league_key, league_name=league_name, season=season, scoring_type="head",
        num_teams=len(teams), current_week=cur, start_week=1, end_week=max(all_weeks + [cur]),
        categories=cats, roster_slots=slots, weeks=weeks, max_weekly_adds=None, unknown=[],
        teams=teams, players=yplayers, weekly_rows=weekly_rows, match_rows=match_rows,
    )
