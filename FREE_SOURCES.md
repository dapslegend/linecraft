# Free game sources (verified 2026-12-15)

Checked by calling each endpoint from this machine. No guesses: a source is listed
as working only if it returned data here.

## Working

| Source | Endpoint | Key | Covers | Use in Linecraft |
| --- | --- | --- | --- | --- |
| ESPN (already used) | `site.api.espn.com/apis/site/v2/sports/{sport}/{league}/scoreboard` | none | Soccer, NBA, NFL, NHL, tennis, many leagues | Fixtures, form, last-5 schedules, H2H |
| TheSportsDB | `thesportsdb.com/api/v1/json/123/search_all_leagues.php?s=Soccer&c=England` | none (test key `123`) | Soccer leagues worldwide, past events | More fixtures and finished results for teams ESPN lacks |
| football-data.co.uk | `football-data.co.uk/mmz4281/2526/E0.csv` | none | Historical results **with closing odds** (B365, Pinnacle, ...) for English and European divisions | Honest backtests: real pre-match prices, no assumed odds |
| NHL official | `api-web.nhle.com/v1/schedule/now` | none | NHL schedule and scores | NHL fixtures if ESPN is thin |
| MLB StatsAPI | `statsapi.mlb.com/api/v1/schedule?sportId=1&date=YYYY-MM-DD` | none | MLB schedule and scores | Baseball board |
| football-data.org | `api.football-data.org/v4/competitions` | free key for fixtures | 192 competitions listed | Backup soccer fixtures |

## Blocked or key-gated here

| Source | Status | Note |
| --- | --- | --- |
| OpenLigaDB | connection timed out from this machine | German leagues, no key; retry from another network |
| FotMob | HTTP 404 on the old endpoint | Unofficial; endpoint changed, would need re-discovery |
| SofaScore | HTTP 403 | Unofficial and blocked |
| balldontlie (NBA) | HTTP 401 | Now needs a free account key |
| The Odds API | HTTP 401 | Free tier needs a key (500 requests/month) |
| API-Football / RapidAPI | not tested | Free tier is key-gated, 100 requests/day |

## What this unlocks

1. **More games per day** - TheSportsDB adds leagues ESPN does not carry, and MLB/NHL give
   the other sports for free with no key.
2. **No-assumption simulations** - football-data.co.uk ships the odds that were actually on
   the board, so the backtest can price a pick with the market's own number instead of a
   Poisson guess. That is the missing piece for reviewing tickets honestly.

All sources are read-only. Linecraft still books share codes only and never stakes.
