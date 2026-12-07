# Methodology

How this app turns your league into numbers. It follows the earlier reference
doc (*NHL fantasy league: metrics, ratings and methodology reference*), with
the in-season changes noted below.

## One unit for everything

All values are in **category wins per week** (in a "one win per matchup"
league, matchup wins per week). Player value, free-agent impact, trade impact
and matchup previews are all measured in that unit, so you can compare them
directly.

## Projections (`model/projections.py`)

* **Skaters:** per-game rate = (weighted stats + k × peer mean) ÷ (weighted
  games + k).
  * The seasons used are this season so far, last season and the season
    before, weighted 1.0, 0.7 and 0.45. This season is simply the most recent
    sample, which is how the doc's rest-of-season re-projection works.
  * A player's peer group is his position group (F or D) and his ice-time
    third (tercile).
  * **k is estimated from the data, not assumed.** It is the ratio of
    game-to-game variance to the variance between players, worked out by
    method of moments. Game-to-game variance is treated as Poisson, because
    the app doesn't download per-player game logs (that would take one API
    call per player).
  * **Age curves** are fit from year-over-year changes, separately for
    offensive stats and physical stats (hits, blocks, faceoffs, PIM). Older
    seasons are adjusted to the player's current age.
* **Goalies:** start share and per-start W, L, SHO and shots against are all
  shrunk toward the goalie pool. Save % is shrunk with a binomial constant
  estimated from the pool. GAA and SV% are rebuilt from those pieces, never
  averaged directly.
* **Availability:** the share of team games played, shrunk toward 0.88, minus
  0.01 per year of age over 32. Yahoo injury status is then applied:
  * rest of season: DTD 0.95, O 0.55, IR 0.35, IR-LT 0.15, SUSP 0
  * this week: DTD 0.6, O / IR 0
  * all of these can be changed in `settings.toml`.
* **Overrides:** use `overrides.csv` (availability, rate multiplier, start
  share) for news the model can't know yet.

## Daily lineups (`model/lineup.py`, `model/engine.py`)

* Every team's roster is simulated **day by day against the real NHL
  schedule**. Each night, an optimal lineup is set from the players who
  actually play.
* Assignment is greedy by value with augmenting paths: a C/LW slides to LW to
  open a C slot, and so on. Fitting players into slots this way is a
  transversal matroid, so the result is **the best possible lineup**, not
  just a good guess. This improves on the doc's most-constrained-first
  heuristic, and the tests check it against brute force.
* A goalie counts only for his expected share of starts, and a goalie who
  would hurt your ratios is benched.
* Because of this, slot fit, crowded vs light nights and positional logjams
  come out of the simulation directly instead of being separate adjustments.

## Category worth (`Engine.calibrate`)

* For each category, σ = the standard deviation of the weekly difference
  between two teams. One more unit of the category is worth φ(0)/σ category
  wins.
* σ starts from the projection model. As matchups complete, it is shrunk
  toward your league's own history with weight **n/(n+150)**, where n is the
  number of completed matchups. The model's weekly variance is rescaled the
  same way.
* So category weights are a *living* number that keeps updating through the
  season.
* The app also reports **signal-to-noise** for each category: the spread
  between teams divided by the week-to-week noise within a team. A low value
  means a category is close to a coin flip, so drafting or trading for it
  barely changes results.

## Player value (`model/valuation.py`)

* Weekly value = value per game × expected games per week over the rest of
  the season.
* **Replacement level is the actual free-agent pool:** the average of the
  top 3 healthy free agents at each position, blended 50% toward the
  position-agnostic level (capped at 60%, as the doc advises). Each player is
  measured against the cheapest-to-fill position he's eligible for.
* Three rankings are shown side by side, as the doc recommends:
  * **value** over replacement
  * **z-score** of the same projections, with every category weighted equally
  * a 50/50 **hybrid** of the two

## Team-level tools

| Tool | How it's computed |
|---|---|
| All-play % | Every completed week, every team is compared against every other team, category by category. |
| Luck | Actual wins − all-play expected wins (zero-sum across the league). |
| Power rankings | Projected all-play strength (next 21 days), blended with realized all-play. Realized gets weight weeks/(weeks+6). |
| Matchup preview | Stats already banked this week + the rest of the week simulated with this-week availability. Each category uses a normal model (with a continuity correction, so ties count for counting stats). Categories are combined with a W/L/T convolution. "Swing" = expected share of the category between 35% and 65%. |
| Free agents | The top FAs × your 6 weakest roster spots. Each add/drop is re-simulated over 14 days (rest-of-season impact) and over the rest of this week against your actual opponent. |
| Trade finder | 1-for-1 up to 2-for-2 with every team. It first shortlists using each player's exact marginal value *to that specific team*. Then it scores the best ~600 candidates exactly, by re-simulating both rosters and recomputing all-play against the whole league. It keeps only trades that help **both** sides and ranks them by your gain × √fairness. In uneven trades, the side receiving more players drops its lowest-value player. The open roster spot is not credited, because either side could add a free agent without the trade. |
| Trade analyzer | Any trade you build, with before/after weekly category totals for both teams. |

## What's validated and what isn't

* The machinery is tested:
  * the lineup optimizer against brute force
  * every probability sums to 1
  * luck is zero-sum
  * trades the finder suggests help both sides
  * the Yahoo/NHL parsers run against mocked responses shaped like Yahoo's
    JSON
* **It has not been checked against your real league yet.** The demo league
  is synthetic and should not be used for strategy (for example, which
  categories to punt).
* Once real data is loaded, the n/(n+150) shrinkage moves category weights
  toward what actually decides matchups in your league.

Known simplifications:
* Weekly categories are treated as independent of each other.
* Game-to-game variance is Poisson × an overdispersion factor (1.3), because
  game logs aren't pulled.
* Waiver order, add limits, playoffs, keepers and goalie minimum-start rules
  are shown or ignored, not modelled.
* Future injuries only lower availability: news has to come from Yahoo's
  status field or `overrides.csv`.
