"""One object that runs the whole pipeline on a LeagueData snapshot."""
from __future__ import annotations

from datetime import timedelta
from pathlib import Path

import pandas as pd

from .data import LeagueData
from .model import inseason, moves
from .model.engine import Engine
from .model.projections import project
from .model.valuation import value_players


class Analysis:
    def __init__(self, ld: LeagueData, settings: dict, overrides: Path | None = None):
        self.ld, self.settings = ld, settings
        self.proj = project(ld, settings, overrides)
        self.eng = Engine(ld, self.proj, settings)
        today = ld.today
        horizon_end = min(today + timedelta(days=int(settings["analysis"]["trade_horizon_days"]) - 1), ld.season_end())
        self.hist_norm = inseason.normalized_history(ld)
        n_matchups = int(len(ld.matchups[ld.matchups.complete]) / 2) if len(ld.matchups) else 0
        self.n_matchups = n_matchups
        self.cat_info = self.eng.calibrate(today, horizon_end, self.hist_norm, n_matchups)
        self.values = value_players(self.eng)
        self.hist = inseason.history_tables(ld)
        self.ros_dists, self.ros_tots = self.eng.team_dists(today, horizon_end, "ros")
        self.allplay_proj = self.eng.all_play(self.ros_dists)
        self.power = inseason.power_rankings(ld, self.hist, self.allplay_proj,
                                             float(settings["analysis"]["power_rank_prior_weeks"]))
        self.week = int(ld.settings["current_week"])
        self.my_team = ld.my_team

    # ---- cheap views ----
    def roster(self, team_key: str) -> pd.DataFrame:
        return self.values[self.values.owner == team_key].sort_values("vor_ros", ascending=False)

    def matchup(self, team_key: str | None = None, week: int | None = None):
        team_key = team_key or self.my_team
        week = week or self.week
        opp = inseason.current_opponent(self.ld, week, team_key)
        if opp is None:
            return None, None, None
        h, s = inseason.matchup_preview(self.eng, week, team_key, opp)
        return opp, h, s

    def week_lineup(self, team_key: str | None = None, week: int | None = None):
        team_key = team_key or self.my_team
        week = week or self.week
        ws, we = self.ld.week_dates(week)
        start = max(self.ld.today, ws)
        keys = self.eng.rosters()[team_key]
        _, _, starts, daily = self.eng.simulate(keys, start, we, "week", detail=True)
        return keys, starts, daily

    # ---- heavier, call on demand ----
    def fa_targets(self, progress=None):
        return moves.fa_targets(self.eng, self.values, self.my_team, progress)

    def trades(self, progress=None, partners=None, max_size=2):
        return moves.trade_finder(self.eng, self.values, self.my_team, progress, max_size=max_size, partners=partners)

    def analyze_trade(self, other, give, get):
        return moves.analyze_trade(self.eng, self.values, self.my_team, other, give, get)

    def alerts(self) -> list[tuple[str, str]]:
        """(severity, message) for the dashboard."""
        out = []
        V = self.values
        mine = V[V.owner == self.my_team]
        ir_slots = int(self.ld.settings["roster_slots"].get("IR+", 0)) + int(self.ld.settings["roster_slots"].get("IR", 0))
        hurt_active = mine[mine.status.isin(["IR", "IR-LT", "O", "IR-NR"]) & ~mine.selected_position.isin(["IR", "IR+", ""])]
        used_ir = (mine.selected_position.isin(["IR", "IR+"])).sum()
        for r in hurt_active.itertuples():
            tip = " — an IR slot is open" if used_ir < ir_slots and r.status.startswith("IR") else ""
            out.append(("warning", f"{r.name} is {r.status} but sitting in {r.selected_position}{tip}."))
        healthy_ir = mine[mine.selected_position.isin(["IR", "IR+"]) & (mine.status == "")]
        for r in healthy_ir.itertuples():
            out.append(("error", f"{r.name} is healthy but in an IR slot: Yahoo will block your roster moves until he's activated."))
        dtd = mine[mine.status == "DTD"]
        if len(dtd):
            out.append(("info", "Day-to-day: " + ", ".join(dtd.name) + "."))
        keys, starts, daily = self.week_lineup()
        n_slots = len(self.eng.slots)
        empty = [(d, n_slots - len(lu)) for d, lu in daily if n_slots - len(lu) > 0]
        total_open = sum(n for _, n in empty)
        if total_open >= 4:
            best = sorted(empty, key=lambda x: (-int(self.eng.games_per_date[self.eng.dix[x[0]]] <= 16), -x[1]))[:3]
            nights = ", ".join(f"{pd.Timestamp(d):%a} ({n} open)" for d, n in best)
            out.append(("info", f"{total_open} unfilled lineup slot-games left this week (e.g. {nights}). "
                                "A streamer who plays those nights adds real games: see ➕ Free agents."))
        wasted = []
        for k in keys:
            g = V.set_index("player_key").games_this_week.get(k, 0)
            if g and starts.get(k, 0) < 0.5 * g and V.set_index("player_key").status.get(k, "") == "":
                wasted.append(V.set_index("player_key").name[k])
        if wasted:
            out.append(("info", "Players who mostly can't crack your lineup this week: " + ", ".join(wasted[:6]) + "."))
        return out
