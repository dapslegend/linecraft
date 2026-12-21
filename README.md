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

Each team's last five finished games come from the ESPN team schedule. The totals policy is global across every technique: **Under is only ever 2.5** and **total Over is only ever 1.5** (Over 2.5 loses in the backtest and Over 3.5/4.5 hit 40% and 0/1 in booked legs), the 1st-half market 68 is never used, and away team Over 2.5 is never offered. An Over 1.5 needs both teams to have at least four games over 1.5 in five, both averaging at least 2.6 total goals and at least 1.0 scored. An Under 2.5 needs both teams to have at least three games under 2.5 in five, both averaging at most 2.2 total goals, with a low scoring rate or a tight defence. Anything less is a skip. ESPN and Sporty use different event ids, so a keep is only booked when both club names and the line match a live Sporty outcome. A researched pick with no grid match is dropped.

### Edge mode (`edge: true`, `--edge`)

Edge mode books a handful of slips where each leg has a clear reason. Under is only ever **Under 2.5**, and only when both teams have at least four of five games under 2.5 and both average at most 2.2 total goals. A high-scoring game (both teams averaging 3+ total goals) takes **Over 1.5** when both teams' last five clear it; higher total lines are banned. `max_picks` and `max_legs` cap the slip (10 by default). Use `--date 2026-12-11` with `span: 0` to keep the board to a single matchday.

Set `target_odds` (or pass `--target-odds 1000`) to build a slip whose combined decimal odds clear that product. It relaxes the hit count to at least one of five games over the line for each team, still requires both teams to average 2+ total goals, and only takes **Over 1.5** (the one total Over line the evidence allows). It picks the fewest highest-odds legs from the grid, never an Over 2.5 filler, and stops at `max_legs`.

Set `technique` to `poisson` (or pass `--technique poisson`) for a different rule: build an expected-total from each side's ESPN last-five goals for and against, price the **Over 1.5 / Under 2.5** lines against the live Sporty odds, and keep the best-value outcome per game. The model probability is blended 50/50 with the de-vigged market price, and legs below 1.10 are dropped. Integer lines are skipped. Legs are added by edge until the target odds are cleared.

Set `technique` to `h2h` (or pass `--technique h2h`) to **rebuild the whole slip from head-to-head meetings** instead of last-five form. ESPN's event summary carries a head-to-head series. A line is only supported when 2+ of the last 5 meetings cleared **Over 1.5**, or 3+ of 5 stayed under 2.5, and the market-blended Poisson edge is positive. Under is only ever 2.5; Over 2.5 and push lines are never used. A game with no H2H data, or a pick its H2H does not support, is replaced by one that does. The highest supported odds per game are used so the target clears in as few legs as possible. A 1000x target implies roughly a 0.1% chance if prices were fair; a share code is not a sure thing.

### Disciplined mode (`technique: "disciplined"`)

Kept as a technique name for compatibility. The original rule took total Over 3.5/4.5, which the ledger and backtest banned, so it now routes through the hardened DNA++ ticket and takes its `max_picks` slice. Every global rule applies: Over 1.5 / Under 2.5 only, minimum odds 1.10, blended probability, and the double-chance gates.

### One best event per game (`technique: "per-game"`)

Picks exactly one outcome for every game that matches a live Sporty line. Last-five form sets the expected total, recent H2H is a confirmation/tie-break signal, and the highest combined score of edge and hit rate wins. Total Over is only ever 1.5 and Under only ever 2.5 (Under also needs the backtest's 2.2 average-total ceiling); team goals are Over 1.5 with away Over 2.5 banned; double chances need a 70%+ observed unbeaten rate and are a fallback only. The Poisson estimate is capped at the observed ten-game rate plus ten points (and 0.90) before the 50/50 market blend, so a hot scoring run cannot report near-certainty for an ~80% historical bucket. `max_legs` must be raised to cover the whole board. This produces a very large accumulator — the combined odds are enormous and a single miss kills the slip.

Set `sure_legs` (or pass `--sure-legs 15`) to cut that board down to the highest-probability legs. Ranking uses the blended win probability plus form/H2H hit rates, never the odds, so longshots are dropped even when they carry a bigger edge. It is a relative ranking, not a guarantee: fifteen legs still means a low all-win chance.

### DNA profile (`technique: "dna"`)

Kept as a technique name for compatibility. It now delegates to DNA++ (`dna3`) so the old Over 3.5 "open game" branch can never be booked. See below.

### DNA+ (`technique: "dna2"`)

Kept as a technique name for compatibility. It now delegates to DNA++ (`dna3`); the old Under 2.5 60% gate and Over 3.5 branch are retired.

### DNA++ (`technique: "dna3"`)

The active decision tree, driven by the ledger and the 8,748-match backtest. Total Over 2.5/3.5/4.5 are banned. Under 2.5 needs an 80%+ ten-game under rate, a 2.2 average total and a lockdown profile (+6.1% ROI at that bar; 0.65–0.75 loses). Draw-prone games skip team goals (a 1-1 kills them) and take a double chance covering the draw. Home team Over 1.5 needs 70%+ scored-2+ over ten against 60%+ conceded-2+; away Over 1.5 needs 80%+ on both sides (away Over 1.5 hit only 54.5% in booked legs and Over 2.5 is banned). Double chances need a side unbeaten in 70%+ of its last ten and are a fallback only: at real DC prices the margin-aware backtest is negative, so the ticket drops any fallback below that bar. The low-DC swap only takes an alternate with real support. Reported probability is the 50/50 blend of the observed rate and the de-vigged Sporty price, so a leg the market prices at 30% is never shown as 80%.

### Mixed goals + double chance (`technique: "mixed"`)

Kept as a technique name for compatibility. It routes through the per-game picker in `goals_first` mode: one leg per game, goals always preferred when any is supported, with a double chance used only as a fallback when no goal pick is verified, under the same global line policy (Over 1.5 / Under 2.5), minimum odds and blended probability. Sporty requests are paced with backoff because bursts are rate-limited (bizCode 19411).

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
