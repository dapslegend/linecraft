# Linecraft

Public sports price analysis and share-only booking. Backend only.

Linecraft reads a complete market of decimal odds and returns de-vigged probabilities, hold, and margin. It can also pull a configured sportsbook feed, ask Grok to research the board, and post a share code.

It does not stake. It does not store accounts. It does not put secrets in the repo.

Frontend deployment is intentionally not in this repository yet.

## Run

```bash
PYTHONPATH=src python3 -m linecraft.server
```

Default bind is `127.0.0.1:8787`. Non-loopback binds are refused.

```bash
curl -s http://127.0.0.1:8787/health
curl -s -X POST http://127.0.0.1:8787/v1/markets/analyse \
  -H 'content-type: application/json' \
  -d '{"outcomes":[{"name":"Home","odds":1.91},{"name":"Away","odds":1.91}]}'
```

`method` may be `shin` (default) or `proportional`.

## Book a share

Copy `.env.example` to `.env` and set `GROK_API_KEY`. Copy `config.example.json` if you want a local config. Default provider is Sporty. Grok research is on. Booking posts a share code only.

```bash
set -a && source .env && set +a
PYTHONPATH=src python3 -m linecraft --config config.example.json --pull-only
PYTHONPATH=src python3 -m linecraft --config config.example.json --no-book
PYTHONPATH=src python3 -m linecraft --config config.example.json
```

`provider` may be `sporty`, `1xbet`, or `generic`. Sports, pages, markets, and the time window come from config. A 1xBet or generic feed is pulled, but a share is refused unless that book has a share-only URL. There is no stake field.

A researched keep is not booked unless it still matches a live grid outcome id. Share odds are always strings. An Under is dropped unless both teams are confirmed low scoring, well defended, or weak in attack. An Over is dropped unless both teams' sourced scoring rates clear that line. Grok decides Home, Away, Draw, or double chance. Expected goals are context, not the decision. A Draw, Home or Draw, Draw or Away, or Home or Away needs both teams at 2 or more draws in their last five finished games. A straight Home or Away does not need that count. Every keep also needs a sourced stake, such as table place, points gap, relegation, promotion, or a cup round. A friendly or a dead rubber is dropped. The default window is 01:00 to midnight in Africa/Lagos, and the share cap is 50 so the slip can be shuffled by hand. One miss kills a full accumulator. A share code is not a sure thing and is not 80%.

## Read a booked share back

Sporty keeps a booked slip server-side. `GET /api/ng/orders/share/{code}` returns every leg with teams, market, line, odds, kick-off, live score and a per-leg `isWinning` flag, so a past ticket can be reconstructed and graded exactly (no fuzzy name matching).

```bash
PYTHONPATH=src python3 scripts/share_lookup.py Q3SCB0 YT46F9     # print legs + verdicts
PYTHONPATH=src python3 scripts/share_lookup.py --ledger          # every code in tickets.json
PYTHONPATH=src python3 scripts/share_lookup.py <code> --import   # write legs/verdicts back to tickets.json
```

Read-only: it never books or stakes. Sporty answers bursts with HTTP 403, so the tool backs off and retries; when the IP is blocked it falls back to `r.jina.ai` (`--via=jina` to force it, `--via=direct` to disable). Share codes stay readable for about 10 days after the last match starts. The settlement flag (`isWinning`) and score are authoritative; the odds returned for already-settled legs are placeholders, so the ledger keeps the odds recorded at booking. `scripts/vps_share_audit.py` runs the same lookup from a remote box (credentials from `VPS_HOST`/`VPS_USER`/`VPS_PASS`, helper staged under `/tmp/`).

## Over/under goals from ESPN form

Set `research` to `espn` and `selection` to `totals` to replace Grok with ESPN form research and keep Over/Under goals only. Sporty is still the bookmaker: its market 18 grid supplies outcome ids and odds, and the share code is posted from that grid. ESPN is research only; no keys are needed.

```bash
PYTHONPATH=src python3 -m linecraft --config config.espn.json --no-book         # preview
PYTHONPATH=src python3 -m linecraft --config config.espn.json                   # post share code
PYTHONPATH=src python3 -m linecraft --config config.espn.json --date 2026-12-12 --line 2.5 --leagues eng.1,esp.1
```

The config's `espn` block holds the good-league codes, matchday (`day`, empty means today), `span` of days ahead, `line` (default 2.5) and `last_n` (default 5). ESPN's `dates` parameter accepts a single day, so a span is fetched one day at a time.

Each team's last five finished games come from the ESPN team schedule. An Over needs both teams to have at least four games over the line in five, both averaging at least 2.6 total goals and at least 1.0 scored. An Under needs both teams to have at least three games under the line in five, both averaging at most 2.2 total goals, with a low scoring rate or a tight defence. Anything less is a skip. ESPN and Sporty use different event ids, so a keep is only booked when both club names and the line match a live Sporty outcome. A researched pick with no grid match is dropped.

### Edge mode (`edge: true`, `--edge`)

Edge mode books a handful of slips where each leg has a clear reason. Under is only ever **Under 2.5**, and only when both teams have at least four of five games under 2.5 and both average at most 2.2 total goals. A very high-scoring game (both teams averaging 3+ total goals) takes the **highest** Over line both teams' last five support — 6.5, then 5.5, 4.5, 3.5 — with at least two of five games over that line for each side. There is no lazy fallback to Over 2.5. `max_picks` and `max_legs` cap the slip (10 by default). Use `--date 2026-12-11` with `span: 0` to keep the board to a single matchday.

Set `target_odds` (or pass `--target-odds 1000`) to build a slip whose combined decimal odds clear that product. It relaxes the hit count to at least one of five games over the line for each team, still requires both teams to average 2+ total goals, and takes the highest supported Over line (5.5 then 4.5). It picks the fewest highest-odds legs from the grid, never an Over 2.5 filler, and stops at `max_legs`.

Set `technique` to `poisson` (or pass `--technique poisson`) for a different rule: build an expected-total from each side's ESPN last-five goals for and against, price every half-line Over/Under against the live Sporty odds, and keep the best-value outcome per game. Under is only ever 2.5, Over 2.5 is never used, and integer lines are skipped. Legs are added by edge until the target odds are cleared. This looks at a wider board, so it produces different games from the hit-count rule.

Set `technique` to `h2h` (or pass `--technique h2h`) to **rebuild the whole slip from head-to-head meetings** instead of last-five form. ESPN's event summary carries a head-to-head series. A line is only supported when 2+ of the last 5 meetings cleared an Over, or 3+ of 5 stayed under 2.5, and the priced Poisson edge is positive. Under is only ever 2.5; Over 2.5 and push lines are never used. A game with no H2H data, or a pick its H2H does not support, is replaced by one that does. The highest supported odds per game are used so the target clears in as few legs as possible. A 1000x target implies roughly a 0.1% chance if prices were fair; a share code is not a sure thing.

### Disciplined mode (`technique: "disciplined"`)

Current-season last-five form is primary and recent H2H (2023 onward) only confirms. A pick needs a real edge (`min_edge`, 0.25), a 60%+ hit rate across the ten team matches (`min_hit_rate`), and a 60%+ rate in H2H. Under is only ever 2.5; Over is 3.5 or 4.5; there is no odds target and no accumulator chasing. `max_picks` caps the slip. From 27 top-league games on a matchday, only the strongest few normally qualify — an empty or one-leg board is a valid result.

### One best event per game (`technique: "per-game"`)

Picks exactly one Over/Under outcome for every game that matches a live Sporty line. Last-five form sets the expected total, recent H2H is a confirmation/tie-break signal, and the highest combined score of edge and hit rate wins. Under is only ever 2.5, Over 2.5 is never used, and `max_legs` must be raised to cover the whole board. This produces a very large accumulator — the combined odds are enormous and a single miss kills the slip.

Set `sure_legs` (or pass `--sure-legs 15`) to cut that board down to the highest-probability legs. Ranking uses the model win probability plus form/H2H hit rates, never the odds, so longshots are dropped even when they carry a bigger edge. It is a relative ranking, not a guarantee: fifteen legs still means a low all-win chance.

### DNA profile (`technique: "dna"`)

A standalone algorithm that profiles each team from ESPN: last-10 draw and both-teams-scored rates, last-5 streaks for scoring 2+, conceding 2+, clean sheets and scoring/conceding at most one, recent H2H draws, and rest days since the last match. Its own decision tree then picks: **lockdown** pair → Under 2.5; **one-way scoring** (one side scored 2+ in 60%+ of its last five against an opponent conceding 2+ in 60%+) → that side's Over 1.5 team goals; **open game** (BTTS and Over 3.5 rates both high) → Over 3.5; **stalemate** (draws 30%+ in form or H2H) → Home or Draw / Draw or Away on the stronger blended last-10/last-5 side; otherwise decisive → Home or Away. Sanity rails reject a double chance its own side fails half its last-10 games, and a 3/5 scoring streak priced above 2.20. Every pick's fact records the DNA numbers and the rule that fired.

### DNA+ (`technique: "dna2"`)

DNA improved for risk. The specific selection must prove itself over ten games: Under 2.5 needs a 60%+ ten-game hit rate with a lockdown profile; a team-goals pick needs that side to have scored 2+ in 70%+ of its last ten against a defence conceding 2+ in 60%+; Over 3.5 needs 50%+ over ten games at a 3.4+ average total with BTTS support. Double chances use ten-game unbeaten rates and never fade a side unbeaten in 70%+ of its last ten. A double chance priced under 1.15 is swapped for a proven goals leg (55%+ over ten games), and longshot goals odds above 3.00 need 60%+ support. Confidence reported per leg is the selection's own ten-game hit rate.

### DNA++ (`technique: "dna3"`)

DNA+ with Over 3.5 removed. Review found total-goals lines at 3.5 lose on exactly three goals (e.g. Roma 2-1 Lazio), so open games now take **Over 2.5** only with a 60%+ ten-game hit rate at a 3.0+ average total with BTTS support. Team Over 1.5 goals keeps the 70%+ scored-2+ (ten games) vs 60%+ conceded-2+ gate; lockdown Under 2.5 keeps its 60%+ gate; double chances keep ten-game unbeaten selection with fade protection. The low-DC swap now requires 60%+ ten-game support. Allowed markets are totals 2.5 (Over/Under), team goals Over 1.5, and double chance only.

### Mixed goals + double chance (`technique: "mixed"`)

One leg per game, **goals first**. Total goals (market 18) and team goals (19 home / 20 away, only for a side averaging 1.8+ scored) are priced before any double chance, so a known scoring side is taken on goals rather than a 1.09 double chance. A goals pick needs a model probability of 60%+ (55%+ in a very high-scoring game with an expected total of 3.4+). Only when goals are unclear does the ticket fall back to a low-risk double chance to save the unsure game: Home-or-Draw or Draw-or-Away when draws are frequent in form/H2H, otherwise Home-or-Away (either side wins, no draw). Under is only ever 2.5 and Over 2.5 is never used. Sporty requests are paced with backoff because bursts are rate-limited (bizCode 19411).

## Test

```bash
PYTHONPATH=src python3 -m unittest discover -s tests -v
```

## API

| Method | Path | Purpose |
| --- | --- | --- |
| GET | `/health` | Liveness |
| GET | `/v1` | Endpoint index |
| POST | `/v1/markets/analyse` | De-vig one complete market |

A market needs 2 to 24 mutually exclusive outcomes. Names must be unique. Odds must be finite and greater than 1. An overround below 1 is rejected.

Hold is `1 - 1/overround`. Margin is `overround - 1`.

## What this is not

No stake placement. No user data. No secrets in the repo. A share code is a booking link, not a wager.
