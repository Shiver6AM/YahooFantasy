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
| More → Setup | Yahoo login, refresh, and a switch to the demo league. |

How the numbers are calculated: [METHODOLOGY.md](METHODOLOGY.md).

## Put it on your phone (Streamlit Community Cloud, free)

### 1. Pick your app's address

At <https://share.streamlit.io> you choose the app's web address when you
deploy (**App URL**), for example `https://my-hockey.streamlit.app`. Pick it
first: Yahoo needs it in the next step.

### 2. Create a Yahoo app (2 minutes)

At <https://developer.yahoo.com/apps/create/>, signed in with the Yahoo
account that's in your league:

* **Application name:** anything, e.g. "My hockey tracker"
* **Homepage URL** (if asked): your app address,
  `https://my-hockey.streamlit.app`
* **Redirect URI(s):** the same address, `https://my-hockey.streamlit.app`
  (no trailing slash)
* **OAuth client type:** Confidential client
* **API permissions:** Fantasy Sports → Read

Keep the **Client ID** and **Client Secret** handy. Your **league ID** is the
number in your league's URL: `hockey.fantasysports.yahoo.com/hockey/`**`12345`**.

### 3. Deploy

1. On share.streamlit.io, sign in with GitHub. Allow access to private repos
   if this repo is private.
2. **Create app** → **Deploy a public app from GitHub**, then set:
   * **Repository:** `Shiver6AM/YahooFantasy`
   * **Branch:** `main`
   * **Main file path:** `streamlit_app.py` (Streamlit's default; `app.py` also works)
   * **App URL:** the address from step 1
3. Open **Advanced settings**:
   * Choose Python **3.12**.
   * Paste this into **Secrets**:
     ```toml
     [league]
     league_id = "12345"

     [yahoo]
     client_id = "your client id"
     client_secret = "your client secret"
     redirect_uri = "https://my-hockey.streamlit.app"   # exactly what you gave Yahoo
     ```
4. Click **Deploy**.

### 4. Log in to Yahoo once

1. In the app, open **More → Setup** and tap **Log in with Yahoo**.
2. Approve. Yahoo sends you straight back to the app.
3. The app shows a line `refresh_token = "..."`. Add that line under
   `[yahoo]` in the app's **Secrets** (app menu ⋮ → Settings → Secrets).
   Streamlit restarts the app now and then, and this keeps you logged in.

(If Yahoo won't accept your app's address as a redirect URI, use `oob`
instead, on both Yahoo and in Secrets. The Setup page then asks you to paste
the code Yahoo shows.)

### 5. Make it private and add it to your home screen

* **Make it private:** in the app menu ⋮ → **Settings → Sharing**, choose
  "Only specific people can view this app" and add your email. Your league
  data is then visible only to you.
* **iPhone:** open the app URL in Safari → Share → **Add to Home Screen**.
* **Android:** open it in Chrome → ⋮ → **Add to Home screen**.

### How data refreshes

The app pulls fresh Yahoo + NHL data by itself when its snapshot is more than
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
