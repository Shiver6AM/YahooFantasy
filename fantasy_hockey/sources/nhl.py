"""NHL public APIs (no key needed): schedule and player stats.

  api-web.nhle.com/v1/schedule/{date}          one week of games per call
  api.nhle.com/stats/rest/en/{skater|goalie}/{report}
        summary / realtime / faceoffwins / bios, by season or date range
"""
from __future__ import annotations

import json
import time
from datetime import date, timedelta

import pandas as pd
import requests

WEB = "https://api-web.nhle.com/v1"
STATS = "https://api.nhle.com/stats/rest/en"
HEADERS = {"User-Agent": "fantasy-hockey-tracker/1.0"}


class NHLClient:
    def __init__(self, pause: float = 0.15):
        self.s = requests.Session()
        self.s.headers.update(HEADERS)
        self.pause = pause

    def _get(self, url: str, params: dict | None = None) -> dict:
        for attempt in range(4):
            try:
                r = self.s.get(url, params=params, timeout=40)
                if r.status_code == 200:
                    time.sleep(self.pause)
                    return r.json()
                if r.status_code in (429, 500, 502, 503, 504):
                    time.sleep(2 * (attempt + 1))
                    continue
                raise RuntimeError(f"NHL API {r.status_code}: {url} {r.text[:200]}")
            except requests.ConnectionError:
                time.sleep(2 * (attempt + 1))
        raise RuntimeError(f"NHL API kept failing: {url}")

    # ---------------- schedule ----------------
    def schedule(self, start: date, end: date) -> pd.DataFrame:
        rows, d, seen = [], start, set()
        while d <= end:
            data = self._get(f"{WEB}/schedule/{d.isoformat()}")
            for day in data.get("gameWeek", []):
                for g in day.get("games", []):
                    if int(g.get("gameType", 0)) != 2 or g["id"] in seen:
                        continue
                    seen.add(g["id"])
                    a, h = g["awayTeam"]["abbrev"], g["homeTeam"]["abbrev"]
                    rows.append((day["date"], a, h))
                    rows.append((day["date"], h, a))
            nxt = data.get("nextStartDate")
            nd = date.fromisoformat(nxt) if nxt else d + timedelta(days=7)
            d = nd if nd > d else d + timedelta(days=7)
        df = pd.DataFrame(rows, columns=["date", "team", "opp"])
        return df[(df.date >= start.isoformat()) & (df.date <= end.isoformat())].reset_index(drop=True)

    # ---------------- stats reports ----------------
    def report(self, kind: str, report: str, cayenne: str, aggregate: bool = False) -> pd.DataFrame:
        out, start = [], 0
        while True:
            params = {"isAggregate": str(aggregate).lower(), "isGame": "false", "start": start, "limit": 100,
                      "sort": json.dumps([{"property": "playerId", "direction": "ASC"}]),
                      "cayenneExp": cayenne}
            data = self._get(f"{STATS}/{kind}/{report}", params)
            batch = data.get("data", [])
            out.extend(batch)
            total = int(data.get("total", len(out)))
            start += 100
            if not batch or start >= total:
                break
        return pd.DataFrame(out)

    def season_stats(self, season_start_year: int) -> tuple[pd.DataFrame, pd.DataFrame]:
        sid = f"{season_start_year}{season_start_year + 1}"
        return self._stats(f"seasonId={sid} and gameTypeId=2", False, season_start_year)

    def range_stats(self, start: date, end: date) -> tuple[pd.DataFrame, pd.DataFrame]:
        c = f'gameDate<="{end.isoformat()} 23:59:59" and gameDate>="{start.isoformat()}" and gameTypeId=2'
        return self._stats(c, True, None)

    def _stats(self, cayenne: str, aggregate: bool, season: int | None):
        sk = self.report("skater", "summary", cayenne, aggregate)
        if not len(sk):
            return pd.DataFrame(), pd.DataFrame()
        rt = self.report("skater", "realtime", cayenne, aggregate)
        fo = self.report("skater", "faceoffwins", cayenne, aggregate)
        S = pd.DataFrame({
            "nhl_id": sk.playerId, "name": sk.skaterFullName, "teams": sk.get("teamAbbrevs", ""),
            "pos": sk.get("positionCode", ""), "gp": sk.gamesPlayed, "g": sk.goals, "a": sk.assists,
            "pts": sk.points, "pm": sk.get("plusMinus", 0), "pim": sk.get("penaltyMinutes", 0),
            "ppg": sk.get("ppGoals", 0), "ppp": sk.get("ppPoints", 0), "shg": sk.get("shGoals", 0),
            "shp": sk.get("shPoints", 0), "gwg": sk.get("gameWinningGoals", 0), "sog": sk.get("shots", 0),
            "toi_pg": sk.get("timeOnIcePerGame", 0) / 60.0,
        })
        S["ppa"] = S.ppp - S.ppg
        if len(rt):
            S = S.merge(pd.DataFrame({"nhl_id": rt.playerId, "hit": rt.get("hits", 0), "blk": rt.get("blockedShots", 0)}),
                        on="nhl_id", how="left")
        if len(fo):
            S = S.merge(pd.DataFrame({"nhl_id": fo.playerId, "fow": fo.get("totalFaceoffWins", 0)}), on="nhl_id", how="left")
        for c in ("hit", "blk", "fow"):
            if c not in S:
                S[c] = 0
        S = S.fillna({"hit": 0, "blk": 0, "fow": 0})
        gl = self.report("goalie", "summary", cayenne, aggregate)
        G = pd.DataFrame()
        if len(gl):
            G = pd.DataFrame({
                "nhl_id": gl.playerId, "name": gl.goalieFullName, "teams": gl.get("teamAbbrevs", ""), "pos": "G",
                "gp": gl.gamesPlayed, "gs": gl.get("gamesStarted", gl.gamesPlayed), "w": gl.wins, "l": gl.losses,
                "ga": gl.goalsAgainst, "sa": gl.shotsAgainst, "sv": gl.get("saves", gl.shotsAgainst - gl.goalsAgainst),
                "sho": gl.shutouts, "toi_min": gl.get("timeOnIce", 0) / 60.0,
            })
            G["toi_pg"] = (G.toi_min / G.gp.clip(lower=1)).round(2)
        if season is not None:
            S["season"] = season
            if len(G):
                G["season"] = season
        return S, G

    def bios(self, season_start_year: int) -> pd.DataFrame:
        sid = f"{season_start_year}{season_start_year + 1}"
        frames = []
        for kind, name_col in (("skater", "skaterFullName"), ("goalie", "goalieFullName")):
            b = self.report(kind, "bios", f"seasonId={sid} and gameTypeId=2")
            if len(b):
                frames.append(pd.DataFrame({"nhl_id": b.playerId, "birth_date": b.get("birthDate")}))
        return pd.concat(frames, ignore_index=True) if frames else pd.DataFrame(columns=["nhl_id", "birth_date"])
