"""Yahoo Fantasy Sports API: OAuth2 + league data.

You need a Yahoo app (free): https://developer.yahoo.com/apps/create/
  - Application type: Installed Application (or Web Application)
  - Redirect URI: oob   (or https://localhost:8080 if Yahoo insists on https)
  - API permissions: Fantasy Sports - Read
Put the Client ID / Client Secret in settings.toml, then run
  python -m fantasy_hockey auth
"""
from __future__ import annotations

import base64
import json
import re
import time
import urllib.parse
from pathlib import Path

import requests

from ..config import TOKEN_FILE

AUTH_URL = "https://api.login.yahoo.com/oauth2/request_auth"
TOKEN_URL = "https://api.login.yahoo.com/oauth2/get_token"
API = "https://fantasysports.yahooapis.com/fantasy/v2"


class YahooAuthError(RuntimeError):
    pass


def extract_code(text: str) -> str:
    """The authorization code from a bare code or any form of the redirect address
    (with or without https://, extra parameters or a #fragment)."""
    text = urllib.parse.unquote((text or "").strip().strip('"\''))
    m = re.search(r"[?&#]code=([^&#\s]+)", text) or re.search(r"^code=([^&#\s]+)", text)
    if m:
        return m.group(1)
    return "" if ("/" in text or " " in text) else text


class YahooOAuth:
    def __init__(self, client_id: str, client_secret: str, redirect_uri: str = "oob", token_file: Path = TOKEN_FILE,
                 refresh_token: str = "", scope: str = "fspt-r"):
        if not client_id or not client_secret:
            raise YahooAuthError("Yahoo client_id / client_secret missing: add them to settings.toml")
        self.client_id, self.client_secret, self.redirect_uri = client_id, client_secret, redirect_uri
        self.scope = (scope or "").strip()
        self.token_file = Path(token_file)
        self.token = json.loads(self.token_file.read_text()) if self.token_file.exists() else None
        if self.token and self.token.get("client_id") not in (None, client_id):
            self.token = None  # saved login belongs to a different Yahoo app
        if not self.token and refresh_token:
            # cloud deployments: bootstrap from the stored refresh token
            self.token = {"refresh_token": refresh_token, "expires_at": 0}

    def logout(self) -> None:
        self.token = None
        self.token_file.unlink(missing_ok=True)

    def authorize_url(self) -> str:
        params = {"client_id": self.client_id, "redirect_uri": self.redirect_uri,
                  "response_type": "code", "language": "en-us"}
        if self.scope:
            params["scope"] = self.scope
        q = urllib.parse.urlencode(params)
        return f"{AUTH_URL}?{q}"

    def _basic(self) -> str:
        return base64.b64encode(f"{self.client_id}:{self.client_secret}".encode()).decode()

    def _post(self, data: dict) -> dict:
        r = requests.post(TOKEN_URL, data=data, timeout=30,
                          headers={"Authorization": f"Basic {self._basic()}",
                                   "Content-Type": "application/x-www-form-urlencoded"})
        if r.status_code != 200:
            raise YahooAuthError(f"Yahoo token request failed ({r.status_code}): {r.text[:300]}")
        tok = r.json()
        tok["expires_at"] = time.time() + int(tok.get("expires_in", 3600)) - 60
        tok["client_id"] = self.client_id
        if "refresh_token" not in tok and self.token:
            tok["refresh_token"] = self.token.get("refresh_token")
        self.token = tok
        self.token_file.parent.mkdir(parents=True, exist_ok=True)
        self.token_file.write_text(json.dumps(tok))
        return tok

    def exchange(self, code_or_url: str) -> dict:
        """Accepts the bare code Yahoo shows (oob) or the full redirected URL."""
        code = extract_code(code_or_url)
        if not code:
            raise YahooAuthError("No authorization code found")
        try:
            return self._post({"grant_type": "authorization_code", "redirect_uri": self.redirect_uri, "code": code})
        except YahooAuthError as e:
            if "INVALID_AUTHORIZATION_CODE" in str(e):
                raise YahooAuthError(
                    f"Yahoo rejected code {code[:4]}…{code[-4:]} ({len(code)} characters): it is single-use and "
                    "expires within minutes. Tap the Yahoo link again and paste the new address straight away.") from e
            raise

    def access_token(self) -> str:
        if not self.token:
            raise YahooAuthError("Not authorized yet: run `python -m fantasy_hockey auth` or use the Data page")
        if time.time() >= float(self.token.get("expires_at", 0)):
            self._post({"grant_type": "refresh_token", "redirect_uri": self.redirect_uri,
                        "refresh_token": self.token["refresh_token"]})
        return self.token["access_token"]

    @property
    def authorized(self) -> bool:
        return bool(self.token and self.token.get("refresh_token"))


def oauth_from_settings(s: dict) -> "YahooOAuth":
    y = s["yahoo"]
    return YahooOAuth(y["client_id"], y["client_secret"], y.get("redirect_uri", "oob"),
                      refresh_token=y.get("refresh_token", ""), scope=y.get("scope", "fspt-r"))


class YahooClient:
    def __init__(self, oauth: YahooOAuth, raw_dir: Path | None = None, pause: float = 0.25):
        self.oauth, self.raw_dir, self.pause = oauth, raw_dir, pause
        self.session = requests.Session()

    def get(self, path: str) -> dict:
        url = f"{API}/{path}"
        for attempt in range(4):
            r = self.session.get(url, params={"format": "json"}, timeout=40,
                                 headers={"Authorization": f"Bearer {self.oauth.access_token()}"})
            if r.status_code == 401 and attempt == 0:
                self.oauth.token["expires_at"] = 0  # force refresh
                continue
            if r.status_code in (429, 500, 502, 503, 999):
                time.sleep(2 * (attempt + 1))
                continue
            if r.status_code == 403 and "not authorized" in r.text:
                raise RuntimeError(
                    "Yahoo refused Fantasy data (403: application not authorized). The login itself worked. "
                    "Since mid-2026 Yahoo only serves Fantasy data to apps it has approved: apply for access "
                    "for this Client ID on Yahoo's Fantasy developer access page, then log in again here. "
                    "If the app is approved, check it has Fantasy Sports - Read ticked.")
            if r.status_code != 200:
                raise RuntimeError(f"Yahoo API {r.status_code} for {path}: {r.text[:300]}")
            data = r.json()
            if self.raw_dir:
                self.raw_dir.mkdir(parents=True, exist_ok=True)
                safe = "".join(ch if ch.isalnum() else "_" for ch in path)[:150]
                (self.raw_dir / f"{safe}.json").write_text(json.dumps(data))
            time.sleep(self.pause)
            return data["fantasy_content"]
        raise RuntimeError(f"Yahoo API kept failing for {path}")


# ---------------- Yahoo JSON helpers ----------------
# Yahoo's JSON is a literal XML translation: records are lists of one-key
# dicts, collections are {"count": n, "0": {...}, "1": {...}}.

def flat(x) -> dict:
    """Merge a Yahoo list-of-dicts record (possibly nested lists) into one dict."""
    out = {}
    if isinstance(x, dict):
        return dict(x)
    if isinstance(x, list):
        for item in x:
            if isinstance(item, dict):
                out.update(item)
            elif isinstance(item, list):
                out.update(flat(item))
    return out


def items(coll, name: str) -> list:
    """Return the list of `name` records from a Yahoo collection dict."""
    if not isinstance(coll, dict):
        return []
    out = []
    n = int(coll.get("count", 0) or 0)
    keys = [str(i) for i in range(n)] if n else sorted((k for k in coll if k.isdigit()), key=int)
    for k in keys:
        v = coll.get(k)
        if isinstance(v, dict) and name in v:
            out.append(v[name])
    return out


def parse_player(p) -> dict:
    """A Yahoo `player` record -> flat dict with stats/selected_position."""
    meta = flat(p[0]) if isinstance(p, list) and p else flat(p)
    extra = {}
    if isinstance(p, list):
        for part in p[1:]:
            if isinstance(part, dict):
                extra.update(part)
    name = meta.get("name", {})
    elig = [e["position"] for e in meta.get("eligible_positions", []) if isinstance(e, dict) and "position" in e]
    out = dict(
        player_key=meta.get("player_key"),
        name=name.get("full") if isinstance(name, dict) else str(name),
        yahoo_team=meta.get("editorial_team_abbr", "").upper(),
        display_position=meta.get("display_position", ""),
        eligible=elig,
        status=meta.get("status", "") or "",
        position_type=meta.get("position_type", ""),
    )
    po = meta.get("percent_owned") or extra.get("percent_owned")
    if po is not None:
        po = flat(po)
        out["pct_owned"] = float(po.get("value", 0) or 0)
    sp = extra.get("selected_position")
    if sp is not None:
        out["selected_position"] = flat(sp).get("position", "")
    ps = extra.get("player_stats")
    if ps:
        out["stats"] = {s["stat"]["stat_id"]: s["stat"]["value"] for s in ps.get("stats", []) if "stat" in s}
    return out


def parse_team(t) -> dict:
    meta = flat(t[0]) if isinstance(t, list) and t else flat(t)
    out = dict(team_key=meta.get("team_key"), name=meta.get("name"),
               is_mine=str(meta.get("is_owned_by_current_login", "0")) == "1",
               waiver_priority=meta.get("waiver_priority"), moves=meta.get("number_of_moves"),
               trades=meta.get("number_of_trades"))
    mgrs = meta.get("managers", [])
    if mgrs:
        m = mgrs[0].get("manager", {}) if isinstance(mgrs, list) else {}
        out["manager"] = m.get("nickname", "")
    ra = meta.get("roster_adds")
    if isinstance(ra, dict):
        out["adds_this_week"] = ra.get("value")
    if isinstance(t, list):
        for part in t[1:]:
            if isinstance(part, dict) and "team_stats" in part:
                out["stats"] = {s["stat"]["stat_id"]: s["stat"]["value"]
                                for s in part["team_stats"].get("stats", []) if "stat" in s}
    return out
