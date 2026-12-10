"""League-independent constants and tunable defaults.

Everything a manager might reasonably want to tune lives in DEFAULTS and can be
overridden from settings.toml (see settings.example.toml).
"""
from __future__ import annotations

import copy
import os
import tomllib
from dataclasses import dataclass
from pathlib import Path

APP_DIR = Path(os.environ.get("FH_HOME", Path.home() / ".fantasy_hockey"))
DATA_DIR = APP_DIR / "data"
TOKEN_FILE = APP_DIR / "yahoo_token.json"
SETTINGS_FILE = Path(os.environ.get("FH_SETTINGS", Path.cwd() / "settings.toml"))


@dataclass(frozen=True)
class CatDef:
    """A scoring category the app knows how to project.

    key         internal name, also the column name in stats tables
    abbrs       Yahoo display names that map to this category
    goalie      True for goalie categories
    higher      True if more is better
    kind        'count' (summed weekly) or 'ratio' (team ratio, valued via volume)
    """
    key: str
    abbrs: tuple[str, ...]
    goalie: bool
    higher: bool = True
    kind: str = "count"


CATEGORIES: list[CatDef] = [
    CatDef("g", ("G",), False),
    CatDef("a", ("A",), False),
    CatDef("pts", ("P", "PTS"), False),
    CatDef("pm", ("+/-",), False),
    CatDef("pim", ("PIM",), False),
    CatDef("ppg", ("PPG",), False),
    CatDef("ppa", ("PPA",), False),
    CatDef("ppp", ("PPP",), False),
    CatDef("shg", ("SHG",), False),
    CatDef("shp", ("SHP",), False),
    CatDef("gwg", ("GWG",), False),
    CatDef("sog", ("SOG",), False),
    CatDef("fow", ("FW", "FOW"), False),
    CatDef("hit", ("HIT", "H"), False),
    CatDef("blk", ("BLK",), False),
    CatDef("w", ("W",), True),
    CatDef("l", ("L",), True, higher=False),
    CatDef("ga", ("GA",), True, higher=False),
    CatDef("gaa", ("GAA",), True, higher=False, kind="ratio"),
    CatDef("sv", ("SV",), True),
    CatDef("sa", ("SA",), True),
    CatDef("svpct", ("SV%",), True, kind="ratio"),
    CatDef("sho", ("SHO",), True),
]
CAT_BY_KEY = {c.key: c for c in CATEGORIES}
CAT_BY_ABBR = {a: c for c in CATEGORIES for a in c.abbrs}

# Raw per-season stat columns kept for every player (superset of what any
# category needs). Ratios are derived from these, never averaged directly.
SKATER_STATS = ["g", "a", "pts", "pm", "pim", "ppg", "ppa", "ppp", "shg", "shp",
                "gwg", "sog", "fow", "hit", "blk"]
GOALIE_STATS = ["gs", "w", "l", "ga", "sa", "sv", "sho", "toi_min"]
# Stat families for age curves (they age differently)
PHYSICAL_STATS = {"hit", "blk", "fow", "pim"}

SKATER_POS = ("C", "LW", "RW", "D")

# Yahoo -> NHL tri-codes where they differ
YAHOO_TO_NHL_TEAM = {
    "LA": "LAK", "NJ": "NJD", "SJ": "SJS", "TB": "TBL", "MON": "MTL",
    "WAS": "WSH", "CLS": "CBJ", "ARI": "UTA", "UTAH": "UTA", "NAS": "NSH",
    "CAL": "CGY", "WPG": "WPG", "VEG": "VGK", "LV": "VGK",
}

DEFAULTS: dict = {
    "league": {
        # Yahoo league id (the number in the league URL), e.g. 12345
        "league_id": "",
        # Leave blank to use the current NHL season's Yahoo game
        "game_key": "nhl",
        # where league data comes from: "auto" (Yahoo API when logged in, else the
        # league's public web pages), "api" or "web"
        "source": "auto",
        # your team: its number in the team page URL (.../hockey/12345/3 -> "3") or its name
        "my_team": "",
    },
    "yahoo": {
        "client_id": "",
        "client_secret": "",
        # "oob" or the https redirect URI you registered with Yahoo
        "redirect_uri": "oob",
        # Long-lived token: lets a cloud deployment log in without the browser step
        "refresh_token": "",
        "scope": "fspt-r",
    },
    "app": {
        # Pull fresh Yahoo/NHL data automatically when the latest snapshot is
        # older than this (0 = only when you press Refresh)
        "auto_refresh_hours": 6,
    },
    "projection": {
        "season_weights": [1.0, 0.7, 0.45],   # current, previous, two back
        "overdispersion": 1.3,                # weekly variance / Poisson variance
        "goalie_minutes_per_start": 59.0,
        "fa_pool_size": 400,                  # free agents pulled for analysis
    },
    "valuation": {
        "agnostic_blend": 0.5,       # replacement: weight toward position-agnostic (capped 0.6)
        "replacement_depth": 3,      # replacement = mean of top-N free agents at a position
        "history_shrink_k": 150,     # real-history weight n/(n+k), n = completed matchups
        "hybrid_weight_war": 0.5,    # hybrid rank = w*WAR pct + (1-w)*z pct
    },
    "availability": {
        # Rest-of-season availability multipliers by Yahoo status
        "ros": {"": 1.0, "DTD": 0.95, "O": 0.55, "IR": 0.35, "IR-LT": 0.15,
                "IR-NR": 0.35, "SUSP": 0.0, "NA": 0.0},
        # This-week availability (near-term news dominates)
        "week": {"": 1.0, "DTD": 0.6, "O": 0.0, "IR": 0.0, "IR-LT": 0.0,
                 "IR-NR": 0.0, "SUSP": 0.0, "NA": 0.0},
    },
    "analysis": {
        "fa_horizon_days": 14,       # schedule window used for add/drop ROS impact
        "trade_horizon_days": 21,    # schedule window used for trade impact
        "fa_candidates": 40,
        "drop_candidates": 6,
        "trade_exact_evals": 600,    # trades re-scored with full lineup simulation
        "power_rank_prior_weeks": 6, # realized weight = weeks/(weeks+this)
    },
}


def _deep_update(base: dict, upd: dict) -> dict:
    for k, v in upd.items():
        if isinstance(v, dict) and isinstance(base.get(k), dict):
            _deep_update(base[k], v)
        else:
            base[k] = v
    return base


def _streamlit_secrets() -> dict:
    """Streamlit Community Cloud keeps settings in its Secrets box (same TOML layout)."""
    try:
        import streamlit as st
        return {k: (dict(v) if hasattr(v, "keys") else v) for k, v in st.secrets.to_dict().items()}
    except Exception:
        return {}


def load_settings(path: Path | None = None) -> dict:
    s = copy.deepcopy(DEFAULTS)
    p = Path(path) if path else SETTINGS_FILE
    if p.exists():
        with open(p, "rb") as f:
            _deep_update(s, tomllib.load(f))
    sec = _streamlit_secrets()
    if sec:
        _deep_update(s, sec)
    # env overrides for secrets
    s["yahoo"]["client_id"] = os.environ.get("YAHOO_CLIENT_ID", s["yahoo"]["client_id"])
    s["yahoo"]["client_secret"] = os.environ.get("YAHOO_CLIENT_SECRET", s["yahoo"]["client_secret"])
    s["yahoo"]["refresh_token"] = os.environ.get("YAHOO_REFRESH_TOKEN", s["yahoo"].get("refresh_token", ""))
    for k in ("client_id", "client_secret", "redirect_uri", "refresh_token", "scope"):
        s["yahoo"][k] = str(s["yahoo"].get(k, "") or "").strip()
    s["league"]["league_id"] = str(s["league"].get("league_id", "")).strip()
    s["valuation"]["agnostic_blend"] = min(0.6, float(s["valuation"]["agnostic_blend"]))
    return s
