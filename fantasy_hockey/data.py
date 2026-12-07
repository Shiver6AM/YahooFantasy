"""The normalized league snapshot every analysis works from.

Sources (Yahoo + NHL, or the demo generator) produce a LeagueData; nothing
downstream knows where the data came from.

Tables
------
settings     dict: league_name, season (start year, e.g. 2026), scoring_type
             ('head' = each category counts, 'headone' = one win per matchup),
             num_teams, current_week, end_week, today (ISO date),
             categories [{key, abbr, higher, goalie, kind}],
             roster_slots {'C':3,...,'BN':4,'IR+':2},
             weeks [{week, start, end}] (ISO dates)
teams        team_key, name, manager, is_mine, waiver_priority, moves, trades
players      player_key, nhl_id, name, nhl_team, positions (list[str]),
             is_goalie, status, owner (team_key or None), selected_position,
             pct_owned, age
stats        nhl_id, season, gp, toi_pg + SKATER_STATS / GOALIE_STATS columns.
             One row per player-season, regular season only. Includes the
             current season to date.
recent       nhl_id, gp + stat columns over the last 14 days (form display)
team_games   season, team, games_played (NHL team GP per season, for
             goalie start share and availability)
weekly       week, team_key, one column per category key (completed weeks
             plus the in-progress week, flagged by `complete`)
matchups     week, team_key, opp_key, wins, losses, ties, complete
schedule     date (ISO), team, opp (NHL tri-codes, both directions listed)
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path

import pandas as pd

TABLES = ["teams", "players", "stats", "recent", "team_games", "weekly", "matchups", "schedule"]


@dataclass
class LeagueData:
    settings: dict
    teams: pd.DataFrame
    players: pd.DataFrame
    stats: pd.DataFrame
    recent: pd.DataFrame
    team_games: pd.DataFrame
    weekly: pd.DataFrame
    matchups: pd.DataFrame
    schedule: pd.DataFrame
    meta: dict = field(default_factory=dict)

    # ---- convenience -------------------------------------------------
    @property
    def cats(self) -> list[dict]:
        return self.settings["categories"]

    @property
    def cat_keys(self) -> list[str]:
        return [c["key"] for c in self.cats]

    @property
    def my_team(self) -> str:
        mine = self.teams.loc[self.teams.is_mine, "team_key"]
        return mine.iloc[0] if len(mine) else self.teams.team_key.iloc[0]

    @property
    def today(self) -> date:
        return date.fromisoformat(self.settings["today"])

    def team_name(self, key) -> str:
        if key is None:
            return "Free agent"
        m = self.teams.set_index("team_key").name
        return m.get(key, str(key))

    def week_dates(self, week: int) -> tuple[date, date]:
        for w in self.settings["weeks"]:
            if int(w["week"]) == int(week):
                return date.fromisoformat(w["start"]), date.fromisoformat(w["end"])
        raise KeyError(week)

    def season_end(self) -> date:
        end_week = int(self.settings["end_week"])
        return self.week_dates(end_week)[1]

    # ---- persistence -------------------------------------------------
    def save(self, folder: Path) -> Path:
        folder = Path(folder)
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "settings.json").write_text(json.dumps(self.settings, indent=1))
        (folder / "meta.json").write_text(json.dumps(self.meta, indent=1, default=str))
        for t in TABLES:
            df = getattr(self, t).copy()
            if "positions" in df.columns:
                df["positions"] = df["positions"].apply(lambda v: ",".join(v))
            df.to_csv(folder / f"{t}.csv", index=False)
        return folder

    @classmethod
    def load(cls, folder: Path) -> "LeagueData":
        folder = Path(folder)
        settings = json.loads((folder / "settings.json").read_text())
        meta = json.loads((folder / "meta.json").read_text()) if (folder / "meta.json").exists() else {}
        tables = {}
        for t in TABLES:
            p = folder / f"{t}.csv"
            df = pd.read_csv(p, keep_default_na=False, na_values=[""]) if p.exists() and p.stat().st_size > 1 else pd.DataFrame()
            if "positions" in df.columns:
                df["positions"] = df["positions"].fillna("").apply(lambda s: [x for x in str(s).split(",") if x])
            for col in ("status", "selected_position"):
                if col in df.columns:
                    df[col] = df[col].fillna("").astype(str)
            if "owner" in df.columns:
                df["owner"] = df["owner"].astype(object).where(df["owner"].notna(), None)
            if "is_mine" in df.columns:
                df["is_mine"] = df["is_mine"].astype(str).str.lower().isin(["true", "1"])
            if "complete" in df.columns:
                df["complete"] = df["complete"].astype(str).str.lower().isin(["true", "1"])
            if "is_goalie" in df.columns:
                df["is_goalie"] = df["is_goalie"].astype(str).str.lower().isin(["true", "1"])
            tables[t] = df
        return cls(settings=settings, meta=meta, **tables)
