# Fantasy Hockey Tracker

A phone-first app for analyzing a Yahoo NHL head-to-head categories league.
It connects to your league read-only and pulls schedules and stats from the
public NHL APIs. It's hosted for free on Streamlit Community Cloud, so you
open it in your phone's browser and add it to your home screen.

| Page | What you get |
|---|---|
| **Home** | Record, all-play %, luck, power rank, this week's win chance and swing categories, roster alerts, the best 3 pickups, and your roster with values. |
| **Matchup** | Expected share of each category this week (or next), projected totals, and odds for every matchup in the league. |
| **Free agents** | Add/drop moves ranked by rest-of-season impact *or* this week's matchup, each tested by re-simulating your lineup night by night. Also shows open lineup slots by night for streaming. |
| **Trades** | A finder for 1-for-1 to 2-for-2 deals that help **both** teams, plus an analyzer for any trade you build. |
| More → Players | Search every player (free agents, all, or yours) with three rankings, then pick one for per-category detail. |
| More → Standings | Standings, all-play %, luck, power rankings, and your category ranks. |
| More → Teams | Any team's category strengths and weaknesses, roster, and how you'd fare head to head. |
| More → Lineup | Your optimal lineup for each day this week, and games per NHL team (including light nights). |
| More → Model | What each category is worth in your league, signal-to-noise, and replacement levels. |
| More → Setup | Refresh, pick your team, optional Yahoo API login, and a switch to the demo league. |

How the numbers are calculated: [METHODOLOGY.md](METHODOLOGY.md).

## Put it on your phone (Streamlit Community Cloud, free)

### Where the league data comes from

* **Public league (simplest):** if your league is publicly viewable on Yahoo
  (open `hockey.fantasysports.yahoo.com/hockey/<league id>` in a private
  browser window: if you see the standings without logging in, it is), the app
  reads its public pages: rosters, Yahoo position eligibility, injury tags,
  standings, weekly results and free agents. Nothing else to set up.
* **Yahoo API:** needed for a private league. Since mid-2026 Yahoo has to
  approve a developer app before it serves Fantasy data, which can take a
  while. When an API login exists the app uses it, and falls back to the
  public pages if Yahoo refuses.

### 1. Deploy

1. On share.streamlit.io, sign in with GitHub. Allow access to private repos
   if this repo is private.
2. **Create app** → **Deploy a public app from GitHub**, then set:
   * **Repository:** `Shiver6AM/YahooFantasy`
   * **Branch:** `main`
   * **Main file path:** `streamlit_app.py` (Streamlit's default; `app.py` also works)
3. Open **Advanced settings**:
   * Choose Python **3.12**.
   * Paste this into **Secrets**. The league id is the number in your league's
     address, `hockey.fantasysports.yahoo.com/hockey/`**`12345`**, and your team
     number is the last number in your team page's address (`.../hockey/12345/`**`3`**):
     ```toml
     [league]
     league_id = "12345"
     my_team = "3"
     ```
4. Click **Deploy**. The first data pull takes about 3 minutes; later ones
   reuse completed weeks and take about one.

You can also pick your team in **More → Setup**; it then shows the
`my_team` line to add to Secrets so the choice survives restarts.

### 2. Optional: the Yahoo API

1. At <https://developer.yahoo.com/apps/create/>, signed in with the Yahoo
   account that's in your league: **Confidential client**, redirect URI
   `https://localhost:8080`, API permissions **Fantasy Sports → Read**. Then
   apply for Fantasy API access for the app on Yahoo's developer site.
2. Add to Secrets:
   ```toml
   [yahoo]
   client_id = "your client id"
   client_secret = "your client secret"
   redirect_uri = "https://localhost:8080"
   ```
3. In the app, **More → Setup → Yahoo API**: open the Yahoo link, approve, copy
   the `https://localhost:8080/?code=…` address the browser lands on (the page
   itself won't load; that's expected), paste it and tap **Connect**.
4. Add the `refresh_token = "..."` line it shows under `[yahoo]` in Secrets.

### 3. Make it private and add it to your home screen

* **Make it private:** in the app menu ⋮ → **Settings → Sharing**, choose
  "Only specific people can view this app" and add your email. Your league
  data is then visible only to you.
* **iPhone:** open the app URL in Safari → Share → **Add to Home Screen**.
* **Android:** open it in Chrome → ⋮ → **Add to Home screen**.

### How data refreshes

The app pulls fresh league + NHL data by itself when its snapshot is more than
6 hours old (change this with `[app] auto_refresh_hours` in Secrets). You can
also tap **Refresh now** in Setup at any time.

On the cloud the first visit after the app has been asleep takes a minute or
two: Streamlit has to wake it up, and the app then fetches new data.
Completed seasons' NHL stats are cached, so later refreshes are faster.

## Optional tuning

Any section of [`settings.example.toml`](settings.example.toml) can be added
to Secrets, for example:

* injury multipliers by Yahoo status
* the number of days used for free-agent and trade impact
* replacement depth

Two optional files in the repo root:

* `overrides.csv` (see `overrides.example.csv`): for news the model can't
  know yet, such as "named the starter" or "easing back from injury".
* `player_map.csv` (`player_key,nhl_id`): for any Yahoo player the Setup
  page lists as unmatched to NHL stats.

## Run it on a computer instead

1. Install Python 3.11+.
2. Copy `settings.example.toml` to `settings.toml` and fill it in.
3. Run `run_app.bat` (Windows) or `pip install -r requirements.txt` followed
   by `streamlit run app.py`.
4. Log in on the Setup page, or with `python -m fantasy_hockey auth`.

## Tests

`python -m pytest -q`
