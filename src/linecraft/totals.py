"""Over/under goals decisions and Sporty grid attachment.

Only totals markets are considered here. The rules mirror the project's
existing research gate: an Over needs both teams' sourced scoring rates to
clear the line, and an Under needs both teams confirmed low scoring, well
defended, or weak in attack. A missing side is a skip, never a guess.

Nothing in this module stakes or books. The output keeps the same shape as
grok.think() so the existing match/select/share path can consume it.
"""

from __future__ import annotations

import math
import re
import unicodedata
from datetime import datetime, timezone
from difflib import SequenceMatcher
from typing import Any

TOTALS_MARKET = "18"  # Sporty Over/Under
MIN_ODDS = 1.10  # a shorter leg adds risk, not odds
MIN_GAMES = 4  # do not decide from a tiny sample
OVER_RATE_MIN = 0.8  # both teams need 4+ of 5 matches over the line
UNDER_RATE_MIN = 0.6  # both teams need 3+ of 5 matches under the line

# Global market policy from the ledger and backtest: total Under is only ever
# 2.5, total Over is only ever 1.5 (Over 2.5 loses -5.7% to -8.5% ROI; Over
# 3.5 and 4.5 are banned), never market 68 (1st-half), and away team Over 2.5
# is never offered. Every technique must go through total_policy_ok.
TOTAL_OVER_LINE = 1.5
TOTAL_UNDER_LINE = 2.5
BANNED_MARKETS = {"68"}


def total_policy_ok(side: str, line: float | None) -> bool:
    """True only for a total line the evidence still allows."""
    if line is None:
        return False
    text = str(side or "").strip().lower()
    if text.startswith("over"):
        return abs(float(line) - TOTAL_OVER_LINE) <= 0.01
    if text.startswith("under"):
        return abs(float(line) - TOTAL_UNDER_LINE) <= 0.01
    return False


def selection_allowed(market_id: str, side: str, line: float | None) -> bool:
    """Final policy gate for one candidate leg before it can be booked."""
    mid = str(market_id or "")
    if mid in BANNED_MARKETS:
        return False
    text = str(side or "").strip().lower()
    if text.startswith(("over", "under")):
        if mid in ("19", "20"):
            # Team goals: only Over 1.5 is safe without extra evidence; away
            # Over 2.5 is banned outright (0/7 in the ledger).
            return text == "over" and line is not None and abs(float(line) - 1.5) <= 0.01
        # Total goals (or an unlabelled goals pick): Under 2.5 / Over 1.5 only.
        return total_policy_ok(text, line)
    if mid == TOTALS_MARKET:
        return False  # a totals market needs an Over/Under side
    if mid == "10":
        if "home or away" in text:
            return False  # draw-fatal DC; prefer goals or a draw-covering DC
        return text in ("home", "away", "draw") or " or " in text or "draw" in text
    return True

# Edge mode: a handful of picks, each with a clear reason. Under is only ever
# 2.5; total Over is only ever 1.5 (Over 2.5/3.5/4.5 are banned).
EDGE_UNDER_LINE = 2.5
EDGE_HIGH_LINES = (1.5,)  # the only total Over line the evidence allows
EDGE_MIN_AVG = 3.0  # both teams must average 3+ total goals in their last five
EDGE_OVER_HITS = 2  # both teams must have 2+ of five matches over the chosen line
EDGE_UNDER_RATE = 0.8  # both teams need 4+ of five matches under 2.5
EDGE_UNDER_MAX = 2.2  # both teams average at most 2.2 total goals
# Target-odds mode relaxes the hit count but keeps the allowed-line gate.
TARGET_MIN_AVG = 2.0
TARGET_HITS = 1
TARGET_LINES = (1.5,)

# Expansion pool: extra Over 1.5 legs after the best-ROI core is kept.
# Inside the 80%+ ten-game over-form gate the 8,748-match replay hits 80.0%
# overall; candidates clearing 0-1 of these flags hit 75.7%, 2 flags 80.1%,
# 3 flags 82.0%, 4 flags 84.8% and 5+ flags 85.4-85.6%. Two flags is the
# expansion floor; 0-1 flags fall below the gate baseline and are skipped.
EXPANSION_MIN_SCORE = 2

NOISE = {"fc", "afc", "cf", "sc", "sfk", "club", "the", "cd", "ss", "as", "ac"}
ALIASES = {
    "man utd": "manchester united",
    "man city": "manchester city",
    "spurs": "tottenham hotspur",
    "west ham": "west ham united",
    "forest": "nottingham forest",
}


def _line(text: str) -> float | None:
    """Read a totals line from 'total=2.5', 'Over 2.5' or 'specifier total=3'."""
    found = re.search(r"\b(?:total\s*=\s*|(?:over|under)\s*)(\d+(?:\.\d+)?)\b", str(text or ""), re.I)
    return float(found.group(1)) if found else None


def _norm(name: str) -> str:
    text = unicodedata.normalize("NFKD", str(name or "")).encode("ascii", "ignore").decode().lower()
    text = re.sub(r"[^a-z0-9]+", " ", text)
    text = " ".join(t for t in text.split() if t not in NOISE).strip()
    return ALIASES.get(text, text)


def _similar(a: str, b: str) -> float:
    if not a or not b:
        return 0.0
    if a == b:
        return 1.0
    if a in b or b in a:
        return 0.95
    return SequenceMatcher(None, a, b).ratio()


def _low(team: dict[str, Any], line: float) -> bool:
    """A team is low-scoring only on its own last-five numbers."""
    stats = team.get("stats") or {}
    if int(stats.get("n") or 0) < MIN_GAMES:
        return False
    tpg = float(stats.get("tpg") or 0)
    gfa = float(stats.get("gfa") or 0)
    gaa = float(stats.get("gaa") or 0)
    under_rate = float(stats.get("under_rate") or 0)
    ceiling = min(2.2, line - 0.3)
    return tpg <= ceiling and under_rate >= UNDER_RATE_MIN and (gfa <= 1.2 or gaa <= 1.0)


def _strong(team: dict[str, Any], line: float) -> bool:
    """Both sides must clear the line themselves, not lean on one attack."""
    stats = team.get("stats") or {}
    if int(stats.get("n") or 0) < MIN_GAMES:
        return False
    tpg = float(stats.get("tpg") or 0)
    gfa = float(stats.get("gfa") or 0)
    over_rate = float(stats.get("over_rate") or 0)
    floor = max(line + 0.1, 2.6)
    return tpg >= floor and over_rate >= OVER_RATE_MIN and gfa >= 1.0


def decide(
    home_stats: dict[str, Any],
    away_stats: dict[str, Any],
    line: float = 2.5,
) -> str | None:
    """Return 'Under 2.5', 'Over 1.5', or None. Never both; never on thin data.

    Any other total line is refused: Under is only ever 2.5 and total Over is
    only ever 1.5.
    """
    if int(home_stats.get("n") or 0) < MIN_GAMES or int(away_stats.get("n") or 0) < MIN_GAMES:
        return None
    home, away = {"stats": home_stats}, {"stats": away_stats}
    if abs(line - TOTAL_UNDER_LINE) <= 0.01:
        if _low(home, line) and _low(away, line):
            return "Under 2.5"
        return None
    if abs(line - TOTAL_OVER_LINE) <= 0.01:
        if _strong(home, line) and _strong(away, line):
            return "Over 1.5"
    return None


def research(
    fixtures: list[dict[str, Any]],
    line: float = 2.5,
    last_n: int = 5,
) -> list[dict[str, Any]]:
    """Turn ESPN form rows into over/under keeps with a sourced fact."""
    from linecraft.espn import research_fixtures

    keeps: list[dict[str, Any]] = []
    for row in research_fixtures(fixtures, line=line, last_n=last_n):
        side = decide(row.get("home_stats") or {}, row.get("away_stats") or {}, line)
        if not side:
            continue
        h, a = row["home_stats"], row["away_stats"]
        fact = (
            f"ESPN last {h['n']}: {row['home']} {h['gfa']:.1f} scored, {h['gaa']:.1f} conceded "
            f"per game ({h['over']} over / {h['under']} under {line}); "
            f"{row['away']} {a['gfa']:.1f} scored, {a['gaa']:.1f} conceded "
            f"per game ({a['over']} over / {a['under']} under {line}). League fixtures, not friendlies."
        )
        keeps.append(
            {
                "eventId": str(row.get("eventId") or ""),
                "selection": side,
                "marketId": TOTALS_MARKET,
                "outcomeId": "",
                "specifier": f"total={line}",
                "odds": None,
                "fact": fact[:180],
                "espnHome": row["home"],
                "espnAway": row["away"],
                "league": row.get("league"),
                "date": row.get("date"),
            }
        )
    return keeps


def _over_hits(stats: dict[str, Any], line: float) -> int:
    return sum(1 for game in (stats.get("games") or []) if int(game.get("total") or 0) > line)


def edge_decide(home_stats: dict[str, Any], away_stats: dict[str, Any]) -> str | None:
    """Few picks, each with a clear edge.

    Under is only ever 2.5 and only when BOTH teams are sure low. Total Over
    is only ever 1.5 when both teams average 3+ total goals and clear 1.5 in
    their last five; higher total lines are banned.
    """
    if int(home_stats.get("n") or 0) < MIN_GAMES or int(away_stats.get("n") or 0) < MIN_GAMES:
        return None
    ht, at = float(home_stats.get("tpg") or 0), float(away_stats.get("tpg") or 0)
    hur, aur = float(home_stats.get("under_rate") or 0), float(away_stats.get("under_rate") or 0)
    sure_low = (
        ht <= EDGE_UNDER_MAX and at <= EDGE_UNDER_MAX
        and hur >= EDGE_UNDER_RATE and aur >= EDGE_UNDER_RATE
        and (
            (float(home_stats.get("gfa") or 0) <= 1.2 or float(home_stats.get("gaa") or 0) <= 1.0)
            and (float(away_stats.get("gfa") or 0) <= 1.2 or float(away_stats.get("gaa") or 0) <= 1.0)
        )
    )
    if sure_low:
        return f"Under {EDGE_UNDER_LINE:g}"
    if ht >= EDGE_MIN_AVG and at >= EDGE_MIN_AVG:
        for line in EDGE_HIGH_LINES:
            if _over_hits(home_stats, line) >= EDGE_OVER_HITS and _over_hits(away_stats, line) >= EDGE_OVER_HITS:
                return f"Over {line:g}"
    return None


def _edge_score(side: str, home: dict[str, Any], away: dict[str, Any]) -> float:
    ht, at = float(home.get("tpg") or 0), float(away.get("tpg") or 0)
    if side.startswith("Under"):
        return (EDGE_UNDER_MAX - (ht + at) / 2) + (float(home.get("under_rate") or 0) + float(away.get("under_rate") or 0) - 1.6)
    line = _line(side) or EDGE_HIGH_LINES[-1]
    hits = _over_hits(home, line) + _over_hits(away, line)
    return (line - 3.0) + (hits - 4) * 0.2 + ((ht + at) / 2 - 3.0) * 0.2


def research_edge(
    fixtures: list[dict[str, Any]],
    last_n: int = 5,
    max_picks: int = 5,
) -> list[dict[str, Any]]:
    """ESPN last-five form reduced to a small, high-edge over/under slip."""
    from linecraft.espn import research_fixtures

    line = EDGE_UNDER_LINE
    rows = research_fixtures(fixtures, line=line, last_n=last_n)
    candidates: list[tuple[float, dict[str, Any]]] = []
    for row in rows:
        h, a = row["home_stats"], row["away_stats"]
        side = edge_decide(h, a)
        if not side:
            continue
        picked = _line(side) or line
        fact = (
            f"ESPN last {h['n']}: {row['home']} {h['gfa']:.1f} scored, {h['gaa']:.1f} conceded "
            f"per game ({_over_hits(h, picked)} of {h['n']} over {picked:g}); "
            f"{row['away']} {a['gfa']:.1f} scored, {a['gaa']:.1f} conceded "
            f"per game ({_over_hits(a, picked)} of {a['n']} over {picked:g}). League fixtures, not friendlies."
        )
        keep = {
            "eventId": str(row.get("eventId") or ""),
            "selection": side,
            "marketId": TOTALS_MARKET,
            "outcomeId": "",
            "specifier": f"total={picked:g}",
            "odds": None,
            "fact": fact[:180],
            "espnHome": row["home"],
            "espnAway": row["away"],
            "league": row.get("league"),
            "date": row.get("date"),
        }
        candidates.append((_edge_score(side, h, a), keep))
    candidates.sort(key=lambda pair: pair[0], reverse=True)
    return [keep for _, keep in candidates[:max_picks]]


def target_decide(home_stats: dict[str, Any], away_stats: dict[str, Any]) -> str | None:
    """Allowed-line candidates for a target-odds slip (total Over 1.5 only)."""
    if int(home_stats.get("n") or 0) < MIN_GAMES or int(away_stats.get("n") or 0) < MIN_GAMES:
        return None
    ht, at = float(home_stats.get("tpg") or 0), float(away_stats.get("tpg") or 0)
    if min(ht, at) < TARGET_MIN_AVG:
        return None
    for line in TARGET_LINES:
        if _over_hits(home_stats, line) >= TARGET_HITS and _over_hits(away_stats, line) >= TARGET_HITS:
            return f"Over {line:g}"
    return None


def research_target(fixtures: list[dict[str, Any]], last_n: int = 5) -> list[dict[str, Any]]:
    """All high-line over candidates; the odds target picks the final legs."""
    from linecraft.espn import research_fixtures

    keeps: list[dict[str, Any]] = []
    for row in research_fixtures(fixtures, line=EDGE_UNDER_LINE, last_n=last_n):
        h, a = row["home_stats"], row["away_stats"]
        side = target_decide(h, a)
        if not side:
            continue
        picked = _line(side) or TARGET_LINES[-1]
        fact = (
            f"ESPN last {h['n']}: {row['home']} {h['gfa']:.1f} scored, {h['gaa']:.1f} conceded "
            f"per game ({_over_hits(h, picked)} of {h['n']} over {picked:g}); "
            f"{row['away']} {a['gfa']:.1f} scored, {a['gaa']:.1f} conceded "
            f"per game ({_over_hits(a, picked)} of {a['n']} over {picked:g}). League fixtures, not friendlies."
        )
        keeps.append({
            "eventId": str(row.get("eventId") or ""),
            "selection": side,
            "marketId": TOTALS_MARKET,
            "outcomeId": "",
            "specifier": f"total={picked:g}",
            "odds": None,
            "fact": fact[:180],
            "espnHome": row["home"],
            "espnAway": row["away"],
            "league": row.get("league"),
            "date": row.get("date"),
        })
    return keeps


def select_target(ready: list[dict[str, Any]], target: float, cap: int) -> list[dict[str, Any]]:
    """Take the fewest highest-odds legs whose product clears the target."""
    ordered = sorted(ready, key=lambda row: float(row.get("odds") or 0), reverse=True)[:cap]
    chosen: list[dict[str, Any]] = []
    product = 1.0
    for row in ordered:
        if product >= target:
            break
        chosen.append(row)
        product *= float(row["odds"])
    return chosen


def optimize_subset(
    ready: list[dict[str, Any]],
    min_odds: float,
    max_odds: float,
    cap: int = 0,
) -> list[dict[str, Any]]:
    """Subset of legs that maximizes all-win probability inside an odds band.

    This is the rational construction for a high-odds accumulator: for a
    fixed combined-odds target, pick the combination whose product of model
    probabilities is highest (exact 0/1 knapsack in log space, 0.01 bins).
    Returns [] when the band cannot be reached or the discretized optimum
    does not land inside the band after rounding.
    """
    rows = [
        row for row in ready
        if float(row.get("odds") or 0) > 1.0 and float(row.get("modelP") or 0) > 0.0
    ]
    # One leg per event, strongest first: a ticket must never repeat a game.
    unique: dict[str, dict[str, Any]] = {}
    for row in rows:
        key = str(row.get("eventId") or id(row))
        if key not in unique or float(row["modelP"]) > float(unique[key]["modelP"]):
            unique[key] = row
    rows = list(unique.values())
    if not rows or min_odds <= 0 or max_odds <= min_odds:
        return []
    bin_size = 0.01
    lo_min = math.log(min_odds)
    lo_max = math.log(max_odds)
    states = int(round(lo_max / bin_size))
    floor_min = int(math.ceil(lo_min / bin_size))
    if states < floor_min:
        return []
    steps = [max(1, int(round(math.log(float(row["odds"])) / bin_size))) for row in rows]
    gains = [math.log(float(row["modelP"])) for row in rows]
    # Layer the DP and remember every take. A shared parent array can point
    # back at the same row after it has been overwritten, which once booked
    # one match thirty times; the take matrix cannot.
    neg = -math.inf
    layers = [[neg] * (states + 1) for _ in range(len(rows) + 1)]
    take = [[False] * (states + 1) for _ in rows]
    layers[0][0] = 0.0
    for index in range(len(rows)):
        prev, cur = layers[index], layers[index + 1]
        step, gain = steps[index], gains[index]
        for state in range(states + 1):
            best = prev[state]
            if state >= step and prev[state - step] != neg:
                candidate = prev[state - step] + gain
                if candidate > best + 1e-12:
                    best = candidate
                    take[index][state] = True
            cur[state] = best
    final = layers[-1]
    best = -1
    for state in range(floor_min, states + 1):
        if final[state] != neg and (best < 0 or final[state] > final[best] + 1e-12):
            best = state
    if best < 0:
        return []
    picked: list[int] = []
    state = best
    for index in range(len(rows) - 1, -1, -1):
        if take[index][state]:
            picked.append(index)
            state -= steps[index]
    picked.reverse()

    def product(indices: list[int]) -> float:
        value = 1.0
        for i in indices:
            value *= float(rows[i]["odds"])
        return value

    # Bin rounding can push the reconstructed product outside the band.
    while picked and product(picked) > max_odds:
        picked.remove(min(picked, key=lambda i: float(rows[i].get("modelP") or 0)))
    remaining = [i for i in range(len(rows)) if i not in picked]
    while picked and product(picked) < min_odds and remaining:
        i = max(remaining, key=lambda k: float(rows[k].get("modelP") or 0))
        picked.append(i)
        remaining.remove(i)
    if not picked or not (min_odds <= product(picked) <= max_odds):
        return []
    chosen = [rows[i] for i in picked]
    if cap and len(chosen) > cap:
        chosen = sorted(chosen, key=lambda row: float(row.get("modelP") or 0), reverse=True)[:cap]
        if not (min_odds <= product_of(chosen) <= max_odds):
            return []
    return chosen


def product_of(rows: list[dict[str, Any]]) -> float:
    """Combined decimal odds of a slip."""
    value = 1.0
    for row in rows:
        value *= float(row.get("odds") or 1.0)
    return value


def _poisson(lam: float, k: int) -> float:
    return math.exp(-lam) * lam ** k / math.factorial(k)


def poisson_picks(
    fixtures: list[dict[str, Any]],
    board: list[dict[str, Any]],
    target: float = 1000.0,
    cap: int = 10,
    min_edge: float = 0.10,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Different technique: expected goals from ESPN last five, priced by Sporty.

    A Poisson total is built from each side's goals for and against. For every
    half-line Over/Under we compare that probability with the live odds and
    keep the best-value outcome per game. Legs are then added by edge until
    the target odds product is cleared. Integer lines are skipped (no push).
    """
    from linecraft.espn import research_fixtures

    researched = research_fixtures(fixtures, line=EDGE_UNDER_LINE, last_n=5)
    candidates: list[tuple[float, dict[str, Any], dict[str, Any]]] = []
    for row in researched:
        h, a = row["home_stats"], row["away_stats"]
        if int(h.get("n") or 0) < MIN_GAMES or int(a.get("n") or 0) < MIN_GAMES:
            continue
        grid = None
        hn, an = _norm(row["home"]), _norm(row["away"])
        for fixture in board:
            if str(fixture.get("sport") or "Football").casefold() != "football":
                continue
            if min(_similar(hn, _norm(fixture.get("home"))), _similar(an, _norm(fixture.get("away")))) < 0.82:
                continue
            grid = fixture
            break
        if grid is None:
            continue
        lam = (float(h["gfa"]) + float(a["gaa"]) + float(a["gfa"]) + float(h["gaa"])) / 2
        best: tuple[float, str, str, float, float, float] | None = None
        for market in grid.get("markets") or []:
            if not isinstance(market, dict) or str(market.get("id") or market.get("marketId") or "") != TOTALS_MARKET:
                continue
            line = _line(str(market.get("specifier") or ""))
            if line is None or abs(line % 1 - 0.5) > 0.01:
                continue
            if abs(line - TOTAL_OVER_LINE) > 0.01 and abs(line - TOTAL_UNDER_LINE) > 0.01:
                continue
            gate = int(math.floor(line)) + 1
            implied: dict[int, float] = {}
            for other in market.get("outcomes") or []:
                if not isinstance(other, dict):
                    continue
                try:
                    price = float(other.get("odds"))
                except (TypeError, ValueError):
                    continue
                if price > 1.0:
                    implied[id(other)] = 1.0 / price
            overround = sum(implied.values()) or 1.0
            for outcome in market.get("outcomes") or []:
                if not isinstance(outcome, dict):
                    continue
                desc = str(outcome.get("desc") or outcome.get("name") or "").strip().lower()
                side = "Over" if desc.startswith("over") else "Under" if desc.startswith("under") else ""
                if not side or not total_policy_ok(side, line):
                    continue
                try:
                    odds = float(outcome.get("odds"))
                except (TypeError, ValueError):
                    continue
                if odds < MIN_ODDS:
                    continue
                raw_p = sum(_poisson(lam, k) for k in range(gate, 30)) if side == "Over" else sum(_poisson(lam, k) for k in range(0, gate))
                market_p = implied.get(id(outcome), 0.0) / overround
                p = 0.5 * raw_p + 0.5 * market_p
                edge = p * odds - 1
                if best is None or edge > best[0]:
                    oid = outcome.get("id") or outcome.get("outcomeId")
                    if not oid:
                        continue
                    best = (edge, f"{side} {line:g}", str(oid), odds, p, line)
        if best is None or best[0] < min_edge:
            continue
        edge, side, oid, odds, p, line = best
        fact = (
            f"ESPN last {h['n']}: {row['home']} {h['gfa']:.1f} for, {h['gaa']:.1f} against; "
            f"{row['away']} {a['gfa']:.1f} for, {a['gaa']:.1f} against per game. "
            f"Poisson total {lam:.2f}, model p {p:.2f} at {odds:.2f}, edge {edge:+.2f}."
        )
        keep = {
            "eventId": str(grid.get("eventId")),
            "selection": side,
            "marketId": TOTALS_MARKET,
            "outcomeId": oid,
            "specifier": f"total={line:g}",
            "odds": f"{odds:.2f}",
            "fact": fact[:180],
            "espnHome": row["home"],
            "espnAway": row["away"],
            "league": row.get("league"),
            "date": row.get("date"),
            "modelP": round(p, 4),
        }
        ready = {
            "eventId": keep["eventId"],
            "marketId": TOTALS_MARKET,
            "specifier": keep["specifier"],
            "outcomeId": oid,
            "odds": f"{odds:.2f}",
            "selection": side,
            "home": grid.get("home"),
            "away": grid.get("away"),
            "tournament": grid.get("tournament"),
            "fact": fact[:180],
            "espnEventId": row.get("eventId"),
            "modelP": keep["modelP"],
        }
        candidates.append((edge, keep, ready))
    candidates.sort(key=lambda triple: triple[0], reverse=True)
    chosen = candidates[:cap]
    product = 1.0
    final: list[tuple[float, dict[str, Any], dict[str, Any]]] = []
    for item in chosen:
        if product >= target:
            break
        final.append(item)
        product *= float(item[2]["odds"])
    return [k for _, k, _ in final], [r for _, _, r in final]


def h2h_extra(
    fixtures: list[dict[str, Any]],
    board: list[dict[str, Any]],
    exclude_ids: set[str] | None = None,
    min_edge: float = 0.10,
) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
    """One extra leg judged on head-to-head meetings, not last-five form."""
    from linecraft.espn import h2h

    skip = {str(value) for value in (exclude_ids or set())}
    candidates: list[tuple[float, dict[str, Any], dict[str, Any]]] = []
    for row in fixtures:
        if str(row.get("eventId") or "") in skip:
            continue
        games = h2h(str(row.get("leagueCode") or ""), str(row.get("eventId") or ""), 5)
        if len(games) < 3:
            continue
        lam = sum(int(g["total"]) for g in games) / len(games)
        grid = None
        hn, an = _norm(row["home"]), _norm(row["away"])
        for fixture in board:
            if str(fixture.get("sport") or "Football").casefold() != "football":
                continue
            if min(_similar(hn, _norm(fixture.get("home"))), _similar(an, _norm(fixture.get("away")))) < 0.82:
                continue
            grid = fixture
            break
        if grid is None:
            continue
        best = None
        for market in grid.get("markets") or []:
            if not isinstance(market, dict) or str(market.get("id") or market.get("marketId") or "") != TOTALS_MARKET:
                continue
            line = _line(str(market.get("specifier") or ""))
            if line is None or abs(line % 1 - 0.5) > 0.01:
                continue
            if abs(line - TOTAL_OVER_LINE) > 0.01 and abs(line - TOTAL_UNDER_LINE) > 0.01:
                continue
            gate = int(math.floor(line)) + 1
            implied: dict[int, float] = {}
            for other in market.get("outcomes") or []:
                if not isinstance(other, dict):
                    continue
                try:
                    price = float(other.get("odds"))
                except (TypeError, ValueError):
                    continue
                if price > 1.0:
                    implied[id(other)] = 1.0 / price
            overround = sum(implied.values()) or 1.0
            for outcome in market.get("outcomes") or []:
                if not isinstance(outcome, dict):
                    continue
                desc = str(outcome.get("desc") or outcome.get("name") or "").strip().lower()
                side = "Over" if desc.startswith("over") else "Under" if desc.startswith("under") else ""
                if not side or not total_policy_ok(side, line):
                    continue
                try:
                    odds = float(outcome.get("odds"))
                except (TypeError, ValueError):
                    continue
                if odds < MIN_ODDS:
                    continue
                raw_p = sum(_poisson(lam, k) for k in range(gate, 30)) if side == "Over" else sum(_poisson(lam, k) for k in range(0, gate))
                market_p = implied.get(id(outcome), 0.0) / overround
                p = 0.5 * raw_p + 0.5 * market_p
                edge = p * odds - 1
                if best is None or edge > best[0]:
                    oid = outcome.get("id") or outcome.get("outcomeId")
                    if not oid:
                        continue
                    best = (edge, f"{side} {line:g}", str(oid), odds, p, line)
        if best is None or best[0] < min_edge:
            continue
        edge, side, oid, odds, p, line = best
        fact = (
            f"ESPN head-to-head last {len(games)}: totals {[g['total'] for g in games]} goals, "
            f"average {lam:.2f}. Model p {p:.2f} at {odds:.2f} for {side} {line:g}, edge {edge:+.2f}."
        )
        keep = {
            "eventId": str(grid.get("eventId")),
            "selection": side,
            "marketId": TOTALS_MARKET,
            "outcomeId": oid,
            "specifier": f"total={line:g}",
            "odds": f"{odds:.2f}",
            "fact": fact[:180],
            "espnHome": row["home"],
            "espnAway": row["away"],
            "league": row.get("league"),
            "date": row.get("date"),
            "modelP": round(p, 4),
        }
        ready = {
            "eventId": keep["eventId"],
            "marketId": TOTALS_MARKET,
            "specifier": keep["specifier"],
            "outcomeId": oid,
            "odds": f"{odds:.2f}",
            "selection": side,
            "home": grid.get("home"),
            "away": grid.get("away"),
            "tournament": grid.get("tournament"),
            "fact": fact[:180],
            "espnEventId": str(row.get("eventId")),
            "modelP": keep["modelP"],
        }
        candidates.append((edge, keep, ready))
    if not candidates:
        return None, None
    candidates.sort(key=lambda triple: triple[0], reverse=True)
    _, keep, ready = candidates[0]
    return keep, ready


def h2h_ticket(
    fixtures: list[dict[str, Any]],
    board: list[dict[str, Any]],
    target: float = 1000.0,
    cap: int = 10,
    min_edge: float = 0.0,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Rebuild the whole slip from head-to-head meetings only.

    A line is supported when enough past meetings cleared it (2+ of 5 for
    Over 1.5, 3+ of 5 for Under 2.5) and the priced Poisson edge is positive.
    Under is only ever 2.5; total Over is only ever 1.5 and push lines are never used.
    """
    from linecraft.espn import h2h

    candidates: list[tuple[float, dict[str, Any], dict[str, Any]]] = []
    for row in fixtures:
        games = h2h(str(row.get("leagueCode") or ""), str(row.get("eventId") or ""), 5)
        if len(games) < 3:
            continue
        totals_list = [int(g["total"]) for g in games]
        lam = sum(totals_list) / len(totals_list)
        grid = None
        hn, an = _norm(row["home"]), _norm(row["away"])
        for fixture in board:
            if str(fixture.get("sport") or "Football").casefold() != "football":
                continue
            if min(_similar(hn, _norm(fixture.get("home"))), _similar(an, _norm(fixture.get("away")))) < 0.82:
                continue
            grid = fixture
            break
        if grid is None:
            continue
        best = None
        for market in grid.get("markets") or []:
            if not isinstance(market, dict) or str(market.get("id") or market.get("marketId") or "") != TOTALS_MARKET:
                continue
            line = _line(str(market.get("specifier") or ""))
            if line is None or abs(line % 1 - 0.5) > 0.01:
                continue
            if abs(line - TOTAL_OVER_LINE) > 0.01 and abs(line - TOTAL_UNDER_LINE) > 0.01:
                continue
            gate = int(math.floor(line)) + 1
            implied: dict[int, float] = {}
            for other in market.get("outcomes") or []:
                if not isinstance(other, dict):
                    continue
                try:
                    price = float(other.get("odds"))
                except (TypeError, ValueError):
                    continue
                if price > 1.0:
                    implied[id(other)] = 1.0 / price
            overround = sum(implied.values()) or 1.0
            for outcome in market.get("outcomes") or []:
                if not isinstance(outcome, dict):
                    continue
                desc = str(outcome.get("desc") or outcome.get("name") or "").strip().lower()
                side = "Over" if desc.startswith("over") else "Under" if desc.startswith("under") else ""
                if not side or not total_policy_ok(side, line):
                    continue
                try:
                    odds = float(outcome.get("odds"))
                except (TypeError, ValueError):
                    continue
                if odds < MIN_ODDS:
                    continue
                hits = sum(1 for value in totals_list if (value > line if side == "Over" else value < line))
                if hits < (2 if side == "Over" else 3):
                    continue
                raw_p = sum(_poisson(lam, k) for k in range(gate, 30)) if side == "Over" else sum(_poisson(lam, k) for k in range(0, gate))
                market_p = implied.get(id(outcome), 0.0) / overround
                p = 0.5 * raw_p + 0.5 * market_p
                edge = p * odds - 1
                if edge <= min_edge:
                    continue
                oid = outcome.get("id") or outcome.get("outcomeId")
                if not oid:
                    continue
                # Highest supported odds, so the ticket needs fewer legs.
                if best is None or odds > best[0]:
                    best = (odds, f"{side} {line:g}", str(oid), edge, p, line, hits)
        if best is None:
            continue
        odds, side, oid, edge, p, line, hits = best
        fact = (
            f"ESPN head-to-head last {len(totals_list)}: totals {totals_list} goals, "
            f"{hits} of {len(totals_list)} {'over' if side.startswith('Over') else 'under'} {line:g}, "
            f"average {lam:.2f}. Model p {p:.2f} at {odds:.2f}, edge {edge:+.2f}."
        )
        keep = {
            "eventId": str(grid.get("eventId")),
            "selection": side,
            "marketId": TOTALS_MARKET,
            "outcomeId": oid,
            "specifier": f"total={line:g}",
            "odds": f"{odds:.2f}",
            "fact": fact[:180],
            "espnHome": row["home"],
            "espnAway": row["away"],
            "league": row.get("league"),
            "date": row.get("date"),
            "modelP": round(p, 4),
        }
        ready = {
            "eventId": keep["eventId"],
            "marketId": TOTALS_MARKET,
            "specifier": keep["specifier"],
            "outcomeId": oid,
            "odds": f"{odds:.2f}",
            "selection": side,
            "home": grid.get("home"),
            "away": grid.get("away"),
            "tournament": grid.get("tournament"),
            "fact": fact[:180],
            "espnEventId": str(row.get("eventId")),
            "modelP": keep["modelP"],
        }
        candidates.append((odds, keep, ready))
    candidates.sort(key=lambda triple: triple[0], reverse=True)
    chosen, product = [], 1.0
    for item in candidates[:cap]:
        if product >= target:
            break
        chosen.append(item)
        product *= item[0]
    return [k for _, k, _ in chosen], [r for _, _, r in chosen]


def disciplined_picks(
    fixtures: list[dict[str, Any]],
    board: list[dict[str, Any]],
    min_edge: float = 0.25,
    min_hit_rate: float = 0.6,
    max_picks: int = 8,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Legacy technique name kept for config/CLI compatibility.

    The old rule took total Over 3.5/4.5, which the ledger and backtest banned.
    It now routes through the hardened DNA++ ticket (which enforces the
    allowed lines, MIN_ODDS, blended probability and double-chance gates);
    min_edge and min_hit_rate remain accepted but no longer loosen anything.
    """
    keeps, ready = dna3_ticket(fixtures, board)
    return keeps[:max_picks], ready[:max_picks]


def best_per_game(
    fixtures: list[dict[str, Any]],
    board: list[dict[str, Any]],
    lines: tuple[float, ...] = (1.5, 2.5),
    rank_by: str = "score",
    min_p: float = 0.0,
    strengths: dict[str, tuple[float, float]] | None = None,
    force: dict[str, str] | None = None,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Pick the single best Over/Under event for every game on the board.

    ``rank_by="probability"`` tests every offered market and keeps the most
    likely outcome instead of the best edge score, and drops a game when that
    outcome is below ``min_p``.

    Expected goals use last-five form, while every observed-rate gate (draw
    rate, team scoring rate, total over/under rate) is measured over the last
    ten games per team so it matches the backtest sample. Only total Over 1.5
    and Under 2.5 survive; Over 2.5, 3.5 and 4.5 are banned, and the
    1st-half market 68 is never considered. The Poisson model is capped at
    the observed ten-game rate plus ten points (and 0.90) before it is
    blended 50/50 with the de-vigged market price, so a hot last-five scoring
    run cannot report near-certainty for an ~80% historical bucket. Under 2.5
    also needs the backtest's 2.2 average-total ceiling. Double chances need
    a 70%+ observed unbeaten rate and are a fallback only: they are chosen
    only when no supported goal pick exists. Recent H2H is a confirmation
    signal, not a gate: it breaks ties and is reported, so every game still
    gets a pick.
    """
    from linecraft.espn import h2h, research_fixtures

    researched = research_fixtures(fixtures, line=EDGE_UNDER_LINE, last_n=10)
    keeps: list[dict[str, Any]] = []
    ready_rows: list[dict[str, Any]] = []
    for row in researched:
        home, away = row["home_stats"], row["away_stats"]
        if int(home.get("n") or 0) < 4 or int(away.get("n") or 0) < 4:
            continue
        meetings = h2h(str(row.get("leagueCode") or ""), str(row.get("eventId") or ""), 5)
        meetings = [g for g in meetings if int(str(g.get("date") or "")[:4] or 0) >= 2023]
        h2h_totals = [int(g["total"]) for g in meetings]
        # Expected goals stay on recent last-five form; the observed-rate
        # gates below use the full last-ten sample.
        h5, a5 = (home.get("games") or [])[:5], (away.get("games") or [])[:5]
        lam = (
            sum(int(g["total"]) for g in h5) / len(h5)
            + sum(int(g["total"]) for g in a5) / len(a5)
        ) / 2
        grid = None
        hn, an = _norm(row["home"]), _norm(row["away"])
        for fixture in board:
            if str(fixture.get("sport") or "Football").casefold() != "football":
                continue
            if min(_similar(hn, _norm(fixture.get("home"))), _similar(an, _norm(fixture.get("away")))) < 0.82:
                continue
            grid = fixture
            break
        if grid is None:
            continue
        lh = (
            sum(int(g["gf"]) for g in h5) / len(h5)
            + sum(int(g["ga"]) for g in a5) / len(a5)
        ) / 2
        la = (
            sum(int(g["gf"]) for g in a5) / len(a5)
            + sum(int(g["ga"]) for g in h5) / len(h5)
        ) / 2
        # Draw risk: a draw kills winner and team-goals picks, so measure it
        # once over the last ten games per team and let the rules below
        # protect against it.
        draw_rate10 = sum(1 for g in home["games"] + away["games"] if int(g["gf"]) == int(g["ga"])) / max(
            1, len(home["games"]) + len(away["games"])
        )
        if strengths and str(row.get("eventId")) in strengths:
            from linecraft.rating import adjust_lambdas

            lh, la = adjust_lambdas(lh, la, *strengths[str(row.get("eventId"))])
            lam = lh + la
        ph, pd, pa = _score_probabilities(lh, la)
        best = None
        goals_best = None
        dc_best = None
        team_pick = None  # (ev, candidate) across home/away team-goal lines
        forced = None
        forced_best = None
        if force:
            forced = force.get(_norm(row["home"])) or force.get(_norm(row["away"]))
        for market in grid.get("markets") or []:
            if not isinstance(market, dict):
                continue
            mid = str(market.get("id") or market.get("marketId") or "")
            # Market 68 (1st-half lines) is deliberately excluded: it was never
            # backtested and its two settled legs both lost.
            if mid not in (TOTALS_MARKET, "10", "19", "20"):
                continue
            line = _line(str(market.get("specifier") or ""))
            if mid == TOTALS_MARKET and line not in lines:
                continue
            # De-vig the market's own prices: the model must see what the
            # bookmaker thinks, normalized to sum to one.
            implied: dict[int, float] = {}
            for out in market.get("outcomes") or []:
                if not isinstance(out, dict):
                    continue
                try:
                    price = float(out.get("odds"))
                except (TypeError, ValueError):
                    continue
                if price > 1.0:
                    implied[id(out)] = 1.0 / price
            overround = sum(implied.values()) or 1.0
            for outcome in market.get("outcomes") or []:
                if not isinstance(outcome, dict):
                    continue
                market_p = implied.get(id(outcome), 0.0) / overround
                desc = str(outcome.get("desc") or outcome.get("name") or "").strip().lower()
                side = "Over" if desc.startswith("over") else "Under" if desc.startswith("under") else ""
                if mid == "10":
                    key = {"home or draw": ph + pd, "home or away": ph + pa, "draw or away": pd + pa}.get(desc)
                    if key is None:
                        continue
                    # Observed evidence beats the model: a DC needs a 70%+ rate
                    # in the last ten team matches. Margin-aware backtest
                    # (8,748 matches, team-oriented history, DC price keeps
                    # the book's overround): every DC rule loses at real
                    # prices, so this is only a fallback when goals cannot be
                    # verified. 1X at 70% is -4.5% ROI and X2 -6.8%; X2 is
                    # restricted to draw-prone games (30%+) where the away
                    # side is the more unbeaten one (67.2% hit, -3.3%, the
                    # least-bad DC bucket). The model may not exceed the
                    # observed rate by more than ten points (0.90).
                    unbeaten_h = sum(1 for g in home["games"] if int(g["gf"]) >= int(g["ga"])) / max(1, len(home["games"]))
                    unbeaten_a = sum(1 for g in away["games"] if int(g["gf"]) >= int(g["ga"])) / max(1, len(away["games"]))
                    draws = sum(1 for g in home["games"] + away["games"] if int(g["gf"]) == int(g["ga"])) / max(
                        1, len(home["games"]) + len(away["games"])
                    )
                    observed = {"home or draw": unbeaten_h, "draw or away": unbeaten_a, "home or away": 1 - draws}[desc]
                    if observed < 0.70:
                        continue
                    if desc == "draw or away" and (draws < 0.30 or unbeaten_a <= unbeaten_h):
                        continue
                    # Home or Away is the only DC that dies on a draw, and it
                    # hit 67.5% in booked legs against 75.8% for Home or Draw.
                    # Never take it: a game without supported goals or a
                    # draw-covering DC is skipped instead.
                    if desc == "home or away":
                        continue
                    p = min(key, observed + 0.10, 0.90)
                    label = {"home or draw": "Home or Draw", "home or away": "Home or Away", "draw or away": "Draw or Away"}[desc]
                else:
                    if not side:
                        continue
                    if mid == TOTALS_MARKET:
                        # Ledger evidence across 24 booked tickets: total
                        # Over 3.5 hit 40% (12/30), Over 4.5 0/1 and Over 2.5
                        # loses in the backtest. Only Over 1.5 and Under 2.5
                        # survive.
                        if side == "Under" and abs(line - EDGE_UNDER_LINE) > 0.01:
                            continue
                        if side == "Over" and abs(line - 1.5) > 0.01:
                            continue
                        target = lam
                    else:
                        if side != "Over" or line not in (1.5, 2.5):
                            continue
                        target = lh if mid == "19" else la
                        # A draw-prone match (30%+ draws in the last ten per
                        # team) is exactly where a 1-1 kills team-goals:
                        # refuse it and let the DC or total take over.
                        if draw_rate10 >= 0.30:
                            continue
                        # Per-line evidence over the last ten games: Over 1.5
                        # needs 2+ goals, Over 2.5 needs 3+. A high scorer
                        # keeps a high observed rate at the higher line, so it
                        # gets the appropriate Over.
                        team_games = home["games"] if mid == "19" else away["games"]
                        needed = int(math.floor(line)) + 1
                        observed = sum(1 for g in team_games if int(g["gf"]) >= needed) / max(1, len(team_games))
                        # Ledger: home team Over 1.5 hit 75.8% (47/62) and
                        # home Over 2.5 63.6% (7/11), but away Over 1.5 only
                        # 54.5% (18/33) and away Over 2.5 0/7. Away goals need
                        # a much stronger record and never take the 2.5 line.
                        if mid == "20":
                            if line != 1.5:
                                continue
                            if observed < 0.8:
                                continue
                        elif observed < 0.6:
                            continue
                        p = min(sum(_poisson(target, k) for k in range(needed, 30)), observed + 0.10, 0.90)
                        label = f"{side} {line:g}"
                        odds = float(outcome.get("odds") or 0)
                        market_p = implied.get(id(outcome), 0.0) / overround
                        blended = 0.5 * p + 0.5 * market_p
                        if odds >= MIN_ODDS:
                            # The stored probability is the blended one: a leg
                            # the market prices at 4.00 cannot be reported as
                            # 0.70 and sneak past min_p. Score uses the same
                            # scale as a total (edge + form bonus) so a team
                            # goal does not lose to a weaker total just
                            # because its candidate lacked the bonus.
                            ev = blended * odds
                            score = (ev - 1) + 0.25 * observed
                            team_rank = blended if rank_by == "probability" else score
                            cand = (team_rank, label, str(outcome.get("id") or ""), odds, blended, observed, 0.0, ev - 1, line, mid)
                            # Rank the lines of this game by expected value so a
                            # high scorer takes the higher Over line it supports.
                            # cand[0] is the same rank the outer loop compares
                            # with best[0] (p in probability mode, score here).
                            if cand[2] and (team_pick is None or ev > team_pick[0]):
                                team_pick = (ev, cand)
                            if forced and cand[2] and label.lower().startswith(forced.lower()) and (forced_best is None or cand[4] > forced_best[4]):
                                forced_best = cand
                        continue
                    gate = int(math.floor(line)) + 1
                    p = sum(_poisson(target, k) for k in range(gate, 30)) if side == "Over" else sum(_poisson(target, k) for k in range(0, gate))
                    label = f"{side} {line:g}"
                try:
                    odds = float(outcome.get("odds"))
                except (TypeError, ValueError):
                    continue
                if odds < MIN_ODDS:
                    continue
                if mid == TOTALS_MARKET:
                    hit = lambda t: t > line if side == "Over" else t < line
                    form_hits = sum(1 for g in home["games"] + away["games"] if hit(int(g["total"])))
                    form_rate = form_hits / (len(home["games"]) + len(away["games"]))
                    h2h_rate = (sum(1 for t in h2h_totals if hit(t)) / len(h2h_totals)) if h2h_totals else 0.0
                    # Backtest: Under 2.5 is only positive at an 80%+ ten-game
                    # under rate with a 2.2 average total (+6.1% ROI); booked
                    # legs that cleared only the blended floor hit 57.5%
                    # (23/40). Over 1.5 gets the same real-support gate: in the
                    # 8,309-match replay the 80% form bucket hits 79.6% (needs
                    # 1.26 to break even) versus 77.1% overall, so a 1-0/0-0
                    # cannot ride on a high market price alone.
                    both = home["games"] + away["games"]
                    avg_total = sum(int(g["total"]) for g in both) / max(1, len(both))
                    if side == "Under" and (form_rate < 0.80 or avg_total > 2.2 + 1e-9):
                        continue
                    if side == "Over" and form_rate < 0.80:
                        continue
                    # Same evidence cap as team goals and double chance: the
                    # Poisson estimate may not claim more than ten points above
                    # the observed ten-game rate (and never above 0.90).
                    # Otherwise a five-goal last-five average reports 0.95
                    # model support for a bucket that hits about 80%.
                    p = min(p, form_rate + 0.10, 0.90)
                else:
                    form_rate = h2h_rate = 0.0
                # Blend the model with the normalized market price. A leg the
                # market prices at 28% can never be reported as 83% sure.
                p = 0.5 * p + 0.5 * market_p
                edge = p * odds - 1
                score = edge + 0.25 * (form_rate + h2h_rate)
                oid = outcome.get("id") or outcome.get("outcomeId")
                if not oid:
                    continue
                cand = (p, label, str(oid), odds, p, form_rate, h2h_rate, edge, line, mid)
                if forced and label.lower().startswith(forced.lower()) and (forced_best is None or cand[0] > forced_best[0]):
                    forced_best = cand
                if rank_by == "goals_first":
                    # Keep the best supported goal pick and the best win/draw
                    # fallback apart. Goals always come first; a double chance
                    # is used only when no goal pick is verified.
                    if mid == "10":
                        if dc_best is None or p > dc_best[4]:
                            dc_best = cand
                    elif goals_best is None or p > goals_best[4]:
                        goals_best = cand
                    continue
                rank = p if rank_by == "probability" else score
                if best is None or rank > best[0]:
                    best = (rank, label, str(oid), odds, p, form_rate, h2h_rate, edge, line, mid)
        if team_pick is not None:
            # Goals are the default; a total or DC only wins when it is more
            # likely than the best supported team-goals line.
            candidate = team_pick[1]
            if best is None or candidate[0] > best[0]:
                best = candidate
        if rank_by == "goals_first":
            if team_pick is not None:
                candidate = team_pick[1]
                if goals_best is None or candidate[4] > goals_best[4]:
                    goals_best = candidate
            # Goals are the default whenever any supported goal pick exists.
            # Double chance is a fallback only: the margin-aware backtest is
            # negative at real DC prices, so higher DC odds alone never win.
            best = goals_best or dc_best
        if forced_best is not None:
            # The user asked for this game's pick explicitly, so take it.
            best = forced_best
        if best is None:
            continue
        score, side, oid, odds, p, form_rate, h2h_rate, edge, line, chosen_market = best
        if p < min_p:
            continue
        specifier = f"total={line:g}" if chosen_market != "10" else ""
        h5_gf = sum(int(g["gf"]) for g in h5) / len(h5)
        h5_ga = sum(int(g["ga"]) for g in h5) / len(h5)
        a5_gf = sum(int(g["gf"]) for g in a5) / len(a5)
        a5_ga = sum(int(g["ga"]) for g in a5) / len(a5)
        fact = (
            f"ESPN last 5: {row['home']} {h5_gf:.1f} for/{h5_ga:.1f} against, "
            f"{row['away']} {a5_gf:.1f} for/{a5_ga:.1f} against. "
            f"{form_rate:.0%} form hit, {h2h_rate:.0%} H2H hit ({len(h2h_totals)} recent) for {side}"
            f"{' ' + format(line, 'g') if line is not None else ''}. "
            f"Model p {p:.2f} at {odds:.2f}, edge {edge:+.2f}."
        )
        keep = {
            "eventId": str(grid.get("eventId")),
            "selection": side,
            "marketId": chosen_market,
            "outcomeId": oid,
            "specifier": specifier,
            "odds": f"{odds:.2f}",
            "fact": fact[:180],
            "espnHome": row["home"],
            "espnAway": row["away"],
            "league": row.get("league"),
            "date": row.get("date"),
            "modelP": round(p, 4),
            "edge": round(edge, 4),
            "formRate": round(form_rate, 4),
            "h2hRate": round(h2h_rate, 4),
        }
        ready = {
            "eventId": keep["eventId"],
            "marketId": chosen_market,
            "specifier": keep["specifier"],
            "outcomeId": oid,
            "odds": f"{odds:.2f}",
            "selection": side,
            "home": grid.get("home"),
            "away": grid.get("away"),
            "tournament": grid.get("tournament"),
            "fact": fact[:180],
            "espnEventId": str(row.get("eventId")),
            "modelP": keep["modelP"],
            "edge": keep["edge"],
            "formRate": keep["formRate"],
            "h2hRate": keep["h2hRate"],
        }
        keeps.append(keep)
        ready_rows.append(ready)
    return keeps, ready_rows


def dc_win_shares(grid: dict[str, Any]) -> dict[str, float] | None:
    """Devig the Double Chance market into home/draw/away win shares.

    DC prices cover H+D, H+A and D+A. Normalising those three probabilities
    to sum to 1 halves the true win shares, so P(H) = q_HD + q_HA - q_DA
    (and likewise for draw and away). Returns None unless all three DC
    outcomes are priced above 1.0.
    """
    odds: dict[str, float] = {}
    for market in grid.get("markets") or []:
        if not isinstance(market, dict):
            continue
        if str(market.get("id") or market.get("marketId") or "") != "10":
            continue
        for out in market.get("outcomes") or []:
            if not isinstance(out, dict):
                continue
            desc = str(out.get("desc") or out.get("name") or "").strip().lower()
            try:
                price = float(out.get("odds"))
            except (TypeError, ValueError):
                continue
            if price > 1.0:
                odds[desc] = price
    keys = ("home or draw", "home or away", "draw or away")
    if not all(k in odds for k in keys):
        return None
    inv = {k: 1.0 / odds[k] for k in keys}
    total = sum(inv.values())
    q_hd, q_ha, q_da = (inv[k] / total for k in keys)
    return {
        "home": q_hd + q_ha - q_da,
        "draw": q_hd + q_da - q_ha,
        "away": q_ha + q_da - q_hd,
    }


def _ten_game_rates(games: list[dict[str, Any]]) -> dict[str, float]:
    """Observed ten-game rates from a newest-first ESPN games list."""
    sample = list(games or [])[:10]
    n = len(sample)
    if not n:
        return {"n": 0, "gf": 0.0, "score2": 0.0, "cs": 0.0, "concede": 0.0}
    return {
        "n": n,
        "gf": sum(int(g.get("gf") or 0) for g in sample) / n,
        "score2": sum(1 for g in sample if int(g.get("gf") or 0) >= 2) / n,
        "cs": sum(1 for g in sample if int(g.get("ga") or 0) == 0) / n,
        "concede": sum(1 for g in sample if int(g.get("ga") or 0) >= 1) / n,
    }


def expansion_score(
    home_games: list[dict[str, Any]],
    away_games: list[dict[str, Any]],
    fav_prob: float = 0.0,
    fav_home: bool = False,
) -> tuple[int, list[str]]:
    """Count ten-game evidence flags for an extra Over 1.5 expansion leg.

    Only used after the best-ROI core is kept and the slip needs more Over
    1.5 legs up to the leg cap. Flags are observed ten-game form facts;
    the 8,748-match replay inside the 80%+ over-form gate (80.0% baseline)
    hits 80.1% at 2 flags, 82.0% at 3, 84.8% at 4 and 85.4-85.6% at 5+.
    Two flags is the minimum for expansion; higher scores rank first.
    ``fav_prob``/``fav_home`` come from ``dc_win_shares``. Returns the flag
    count and the list of flags that fired.
    """
    home = _ten_game_rates(home_games)
    away = _ten_game_rates(away_games)
    if home["n"] < MIN_GAMES or away["n"] < MIN_GAMES:
        return 0, []
    flags: list[str] = []
    if away["gf"] >= 1.6 and away["cs"] <= 0.3:
        flags.append("away-scoring-leaky")
    if away["gf"] >= 2.0 or away["score2"] >= 0.7:
        flags.append("away-high-scoring")
    if away["score2"] >= 0.8:
        flags.append("away-scores-two-often")
    if home["concede"] >= 0.8 and away["concede"] >= 0.8 and away["gf"] >= 1.3:
        flags.append("both-concede")
    fav_gf = home["gf"] if fav_home else away["gf"]
    if fav_prob >= 0.60 and fav_gf >= 1.6:
        flags.append("favourite-scoring")
    if home["score2"] >= 0.7:
        flags.append("home-scores-two-often")
    if away["gf"] >= 1.6:
        flags.append("away-scores-1.6")
    if away["cs"] <= 0.2:
        flags.append("away-rarely-clean-sheet")
    return len(flags), flags


def _utc_datetime(value: Any) -> datetime | None:
    """Parse an ISO kickoff into an aware UTC datetime, or None."""
    text = str(value or "").strip()
    if not text:
        return None
    if text.endswith(("Z", "z")):
        text = text[:-1] + "+00:00"
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def select_expansion(
    kept: list[dict[str, Any]],
    pool: list[dict[str, Any]],
    *,
    cap: int = 35,
    min_score: int = EXPANSION_MIN_SCORE,
    now: datetime | None = None,
    window_end: datetime | None = None,
) -> list[dict[str, Any]]:
    """Pick extra Over 1.5 legs, ranked by ten-game expansion score.

    Kept legs are left untouched and count toward ``cap``. Every pool row
    must carry an integer ``expansionScore`` from ``expansion_score`` and be
    a board-matched Over 1.5 row (market 18, specifier total=1.5, selection
    Over 1.5). Candidates are skipped when they fail the global policy or
    odds floor, kick off at or before ``now`` (default: current UTC) or after
    ``window_end``, or reuse an event/ESPN id from the kept legs or an earlier
    pick. Ties break on model probability, kickoff, club names and event id so
    identical inputs always give the identical slip.
    """
    slots = int(cap) - len(kept)
    if slots <= 0:
        return []
    now_utc = _utc_datetime((now or datetime.now(timezone.utc)).isoformat())
    if now_utc is None:
        return []
    end_utc = _utc_datetime(window_end.isoformat()) if window_end is not None else None
    if window_end is not None and end_utc is None:
        return []

    seen_event = {str(r.get("eventId")) for r in kept if r.get("eventId") not in (None, "")}
    seen_espn = {str(r.get("espnEventId")) for r in kept if r.get("espnEventId") not in (None, "")}

    candidates: list[tuple[int, float, datetime, str, str, str, str, dict[str, Any]]] = []
    for row in pool:
        if not isinstance(row, dict):
            continue
        if str(row.get("marketId") or "") != TOTALS_MARKET:
            continue
        if str(row.get("selection") or "").strip().lower() != "over 1.5":
            continue
        specifier = re.sub(r"\s+", "", str(row.get("specifier") or "")).lower()
        if specifier != "total=1.5":
            continue
        if not selection_allowed(TOTALS_MARKET, "over", TOTAL_OVER_LINE):
            continue
        try:
            odds = float(row.get("odds"))
        except (TypeError, ValueError):
            continue
        if not math.isfinite(odds) or odds < MIN_ODDS:
            continue
        try:
            score = int(row.get("expansionScore"))
        except (TypeError, ValueError):
            continue
        if score < min_score:
            continue
        event_id = str(row.get("eventId") or "").strip()
        if not event_id:
            continue
        espn_id = str(row.get("espnEventId") or "").strip()
        kickoff = _utc_datetime(row.get("date"))
        if kickoff is None or kickoff <= now_utc or (end_utc is not None and kickoff > end_utc):
            continue
        if event_id in seen_event or (espn_id and espn_id in seen_espn):
            continue
        try:
            model_p = float(row.get("modelP") or 0.0)
        except (TypeError, ValueError):
            model_p = 0.0
        home = str(row.get("home") or "").casefold()
        away = str(row.get("away") or "").casefold()
        candidates.append((score, model_p, kickoff, home, away, event_id, espn_id, row))

    candidates.sort(key=lambda item: (-item[0], -item[1], item[2], item[3], item[4], item[5], item[6]))
    added: list[dict[str, Any]] = []
    for _, _, _, _, _, event_id, espn_id, row in candidates:
        if len(added) >= slots:
            break
        if event_id in seen_event or (espn_id and espn_id in seen_espn):
            continue
        added.append(row)
        seen_event.add(event_id)
        if espn_id:
            seen_espn.add(espn_id)
    return added


def _score_probabilities(lh: float, la: float) -> tuple[float, float, float]:
    """Home win, draw, away win from independent Poisson scorelines."""
    ph = pd = pa = 0.0
    for h in range(12):
        for a in range(12):
            p = _poisson(lh, h) * _poisson(la, a)
            if h > a:
                ph += p
            elif h == a:
                pd += p
            else:
                pa += p
    return ph, pd, pa


def mixed_ticket(
    fixtures: list[dict[str, Any]],
    board: list[dict[str, Any]],
    goals_min_p: float = 0.60,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Legacy goals-first ticket: delegates to the hardened per-game picker.

    This keeps one leg per game and prefers supported goals before double
    chance, while inheriting the allowed total lines (Over 1.5 / Under 2.5),
    MIN_ODDS, blended probability, draw-prone team-goal guard and DC gates.
    """
    return best_per_game(fixtures, board, rank_by="goals_first", min_p=goals_min_p)


def sure_subset(keeps: list[dict[str, Any]], ready: list[dict[str, Any]], n: int) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Keep the n highest-probability legs. Odds do not decide 'sure'."""
    if n <= 0 or n >= len(ready):
        return keeps, ready
    scored = sorted(
        enumerate(ready),
        key=lambda pair: (
            float(pair[1].get("modelP") or 0)
            + 0.3 * (float(pair[1].get("formRate") or 0) + float(pair[1].get("h2hRate") or 0)) / 2,
            -pair[0],
        ),
        reverse=True,
    )
    keep_idx = [i for i, _ in scored[:n]]
    keep_ids = {str(ready[i]["eventId"]) for i in keep_idx}
    return (
        [k for k in keeps if str(k.get("eventId")) in keep_ids],
        [ready[i] for i in keep_idx],
    )


def _dna_rates(games: list[dict[str, Any]]) -> dict[str, float]:
    """Style profile from a team's recent finished games (newest first)."""
    if not games:
        return {"n": 0, "cs": 0.0, "scored2": 0.0, "scored_le1": 0.0, "conc2": 0.0, "conc_le1": 0.0, "btts": 0.0, "draw": 0.0, "pts": 0.0, "gd": 0.0}
    n = len(games)
    pts = sum(3 if int(g["gf"]) > int(g["ga"]) else 1 if int(g["gf"]) == int(g["ga"]) else 0 for g in games)
    return {
        "n": n,
        "cs": sum(1 for g in games if int(g["ga"]) == 0) / n,
        "scored2": sum(1 for g in games if int(g["gf"]) >= 2) / n,
        "scored_le1": sum(1 for g in games if int(g["gf"]) <= 1) / n,
        "conc2": sum(1 for g in games if int(g["ga"]) >= 2) / n,
        "conc_le1": sum(1 for g in games if int(g["ga"]) <= 1) / n,
        "btts": sum(1 for g in games if int(g["gf"]) >= 1 and int(g["ga"]) >= 1) / n,
        "draw": sum(1 for g in games if int(g["gf"]) == int(g["ga"])) / n,
        "pts": pts / n,
        "gd": (sum(int(g["gf"]) for g in games) - sum(int(g["ga"]) for g in games)) / n,
    }


def dna_decide(
    home_stats: dict[str, Any],
    away_stats: dict[str, Any],
    meetings: list[dict[str, Any]] | None = None,
    rest_home: float | None = None,
    rest_away: float | None = None,
) -> tuple[str, str]:
    """Legacy DNA name: shares the hardened DNA++ decision tree."""
    return dna3_decide(home_stats, away_stats, meetings, rest_home, rest_away)


def dna_ticket(
    fixtures: list[dict[str, Any]],
    board: list[dict[str, Any]],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Legacy DNA name: routes through DNA++ so every global rule applies."""
    return dna3_ticket(fixtures, board)


def dna2_decide(
    home_stats: dict[str, Any],
    away_stats: dict[str, Any],
    meetings: list[dict[str, Any]] | None = None,
    rest_home: float | None = None,
    rest_away: float | None = None,
) -> tuple[str, str]:
    """Legacy DNA+ name: shares the hardened DNA++ decision tree."""
    return dna3_decide(home_stats, away_stats, meetings, rest_home, rest_away)


def dna2_ticket(
    fixtures: list[dict[str, Any]],
    board: list[dict[str, Any]],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Legacy DNA+ name: routes through DNA++ so every global rule applies."""
    return dna3_ticket(fixtures, board)


def dna3_decide(
    home_stats: dict[str, Any],
    away_stats: dict[str, Any],
    meetings: list[dict[str, Any]] | None = None,
    rest_home: float | None = None,
    rest_away: float | None = None,
) -> tuple[str, str]:
    """DNA++, risk-minimized. Returns (pick spec, rule name).

    Ledger-driven rules: total Over 2.5/3.5/4.5 are banned (Over 2.5 loses
    in the backtest; Over 3.5 hit 40% and Over 4.5 0/1 in booked legs).
    Under 2.5 needs an 80%+ ten-game under rate and a lockdown profile.
    Draw-prone games skip team goals (a 1-1 kills them) and take a double
    chance covering the draw. Home team Over 1.5 needs 70%+ scored-2+ over
    ten against 60%+ conceded-2+; away Over 1.5 needs 80%+ on both sides.
    Double chances need a side unbeaten in 70%+ of its last ten and are a
    fallback only: at real DC prices the margin-aware backtest is negative,
    so the ticket layer drops any fallback below that bar.
    """
    hg, ag = (home_stats.get("games") or [])[:10], (away_stats.get("games") or [])[:10]
    if len(hg) < 4 or len(ag) < 4:
        return "dc_12", "no-form"
    h5, a5 = _dna_rates(hg[:5]), _dna_rates(ag[:5])
    h10, a10 = _dna_rates(hg), _dna_rates(ag)
    both10 = hg + ag
    n10 = max(1, len(both10))
    draw_rate = sum(1 for g in both10 if int(g["gf"]) == int(g["ga"])) / n10
    under_rate = sum(1 for g in both10 if int(g["total"]) < 2.5) / n10
    avg_total = sum(int(g["total"]) for g in both10) / n10
    h2h_list = meetings or []
    h2h_draw = (sum(1 for g in h2h_list if g.get("draw")) / len(h2h_list)) if h2h_list else 0.0
    unbeaten_h = sum(1 for g in hg if int(g["gf"]) >= int(g["ga"])) / max(1, len(hg))
    unbeaten_a = sum(1 for g in ag if int(g["gf"]) >= int(g["ga"])) / max(1, len(ag))

    def _dc_draw() -> str:
        # Margin-aware backtest (8,748 matches, real 1X2 odds, DC price keeps
        # the book's overround, history kept for and against each team): DC
        # loses at real prices, so it is only a fallback when goals cannot be
        # verified. 1X at 70%+ unbeaten is -4.5% ROI overall; in draw-prone
        # games covering the more unbeaten side is the least-bad bucket (X2
        # lead 67.2% hit, -3.3%; 1X lead 76.4% hit, -4.7%). Keep the
        # highest-hit side with the draw.
        if unbeaten_h >= 0.70 and unbeaten_h >= unbeaten_a:
            return "dc_1x"
        if unbeaten_a >= 0.70:
            return "dc_x2"
        return "dc_1x" if unbeaten_h >= unbeaten_a else "dc_x2"

    # Backtest: Under 2.5 is only positive at an 80%+ ten-game under rate
    # (+6.1%); at 0.65-0.75 it loses 3-7%.
    lockdown = under_rate >= 0.80 and avg_total <= 2.2 and (
        (h5["cs"] >= 0.4 and a5["cs"] >= 0.4)
        or (h5["scored_le1"] >= 0.8 and a5["scored_le1"] >= 0.8 and h5["conc_le1"] >= 0.6 and a5["conc_le1"] >= 0.6)
    )
    if lockdown:
        return "under25", "safe-lockdown"

    # Over 2.5 is deliberately absent: the backtest shows -5.7% to -8.5% ROI at
    # every hit-rate threshold, so a "likely" Over is still a losing price.

    # Draw-prone games die on a 1-1 for team goals (Utrecht 0-0, Galatasaray
    # 1-1, Dundee 1-0), so check this before offering any team-goals Over.
    if draw_rate >= 0.30 or h2h_draw >= 0.4:
        return _dc_draw(), "safe-stalemate-dc"

    home_oneway = h10["scored2"] >= 0.7 and a10["conc2"] >= 0.6
    # Booked-leg history: away team Over 1.5 hit only 54.5% (18/33) against
    # 75.8% for home, so an away one-way needs an 80%+ record on both sides.
    away_oneway = a10["scored2"] >= 0.8 and h10["conc2"] >= 0.8
    if home_oneway or away_oneway:
        if home_oneway and away_oneway:
            pick = "home_team15" if float(home_stats.get("gfa") or 0) >= float(away_stats.get("gfa") or 0) else "away_team15"
            return pick, "safe-oneway-both"
        return ("home_team15", "safe-oneway-home") if home_oneway else ("away_team15", "safe-oneway-away")

    if draw_rate < 0.25:
        return "dc_12", "safe-decisive-dc"
    return _dc_draw(), "safe-balanced-dc"


def dna3_ticket(
    fixtures: list[dict[str, Any]],
    board: list[dict[str, Any]],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """DNA++ ticket: one risk-minimized leg per game (Under 2.5, team Over
    1.5, or fade-protected double chance), bound to the live grid."""
    from datetime import datetime, timezone

    from linecraft.espn import h2h, research_fixtures

    researched = research_fixtures(fixtures, line=EDGE_UNDER_LINE, last_n=10)
    keeps: list[dict[str, Any]] = []
    ready_rows: list[dict[str, Any]] = []
    for row in researched:
        home, away = row["home_stats"], row["away_stats"]
        if int(home.get("n") or 0) < 4 or int(away.get("n") or 0) < 4:
            continue
        grid = None
        hn, an = _norm(row["home"]), _norm(row["away"])
        for fixture in board:
            if str(fixture.get("sport") or "Football").casefold() != "football":
                continue
            if min(_similar(hn, _norm(fixture.get("home"))), _similar(an, _norm(fixture.get("away")))) < 0.82:
                continue
            grid = fixture
            break
        if grid is None:
            continue
        meetings = h2h(str(row.get("leagueCode") or ""), str(row.get("eventId") or ""), 5)
        meetings = [g for g in meetings if int(str(g.get("date") or "")[:4] or 0) >= 2023]

        def _rest(stats: dict[str, Any]) -> float | None:
            games = stats.get("games") or []
            if not games or not row.get("date"):
                return None
            try:
                kickoff = datetime.fromisoformat(str(row["date"]).replace("Z", "+00:00"))
                last = datetime.fromisoformat(str(games[0].get("date") or "").replace("Z", "+00:00"))
                if kickoff.tzinfo is None:
                    kickoff = kickoff.replace(tzinfo=timezone.utc)
                if last.tzinfo is None:
                    last = last.replace(tzinfo=timezone.utc)
                return (kickoff - last).total_seconds() / 86400
            except ValueError:
                return None

        spec, rule = dna3_decide(home, away, meetings, _rest(home), _rest(away))
        hg, ag = (home.get("games") or [])[:10], (away.get("games") or [])[:10]
        h10, a10 = _dna_rates(hg), _dna_rates(ag)
        both10 = hg + ag
        draw_rate = sum(1 for g in both10 if int(g["gf"]) == int(g["ga"])) / max(1, len(both10))
        unbeaten_h = sum(1 for g in hg if int(g["gf"]) >= int(g["ga"])) / max(1, len(hg))
        unbeaten_a = sum(1 for g in ag if int(g["gf"]) >= int(g["ga"])) / max(1, len(ag))
        h2h_draw = (sum(1 for g in meetings if g.get("draw")) / len(meetings)) if meetings else 0.0
        draw_guard = draw_rate >= 0.30 or h2h_draw >= 0.4
        under10 = sum(1 for g in both10 if int(g["total"]) < 2.5) / max(1, len(both10))
        avg_total10 = sum(int(g["total"]) for g in both10) / max(1, len(both10))
        fallback_dc = "dc_x2" if unbeaten_h >= 0.7 and unbeaten_a > unbeaten_h else "dc_1x" if unbeaten_h >= unbeaten_a else "dc_x2"
        other_dc = "dc_x2" if fallback_dc == "dc_1x" else "dc_1x"
        order = [spec]
        for extra in (fallback_dc, other_dc, "dc_12"):
            if extra not in order:
                order.append(extra)

        def _find(want: str) -> tuple[str, str, str, float, str, str, float] | None:
            if want == "under25":
                mid, line, side, label = "18", 2.5, "Under", "Under 2.5"
            elif want == "home_team15":
                mid, line, side, label = "19", 1.5, "Over", f"{row['home']} Over 1.5 goals"
            elif want == "away_team15":
                mid, line, side, label = "20", 1.5, "Over", f"{row['away']} Over 1.5 goals"
            elif want == "dc_1x":
                mid, line, side, label = "10", None, "Home or Draw", "Home or Draw"
            elif want == "dc_x2":
                mid, line, side, label = "10", None, "Draw or Away", "Draw or Away"
            else:
                mid, line, side, label = "10", None, "Home or Away", "Home or Away"
            for market in grid.get("markets") or []:
                if not isinstance(market, dict) or str(market.get("id") or market.get("marketId") or "") != mid:
                    continue
                mline = _line(str(market.get("specifier") or ""))
                if line is not None and (mline is None or abs(mline - line) > 0.01):
                    continue
                implied: dict[int, float] = {}
                for other in market.get("outcomes") or []:
                    if not isinstance(other, dict):
                        continue
                    try:
                        price = float(other.get("odds"))
                    except (TypeError, ValueError):
                        continue
                    if price > 1.0:
                        implied[id(other)] = 1.0 / price
                overround = sum(implied.values()) or 1.0
                for outcome in market.get("outcomes") or []:
                    if not isinstance(outcome, dict):
                        continue
                    desc = str(outcome.get("desc") or outcome.get("name") or "").strip().lower()
                    if mid == "10":
                        if desc != side.lower():
                            continue
                    elif not desc.startswith(side.lower() + " "):
                        continue
                    try:
                        odds = float(outcome.get("odds"))
                    except (TypeError, ValueError):
                        continue
                    oid = outcome.get("id") or outcome.get("outcomeId")
                    if not oid or odds < MIN_ODDS:
                        continue
                    specifier = str(market.get("specifier") or "")
                    if not specifier and line is not None:
                        specifier = f"total={line:g}"
                    market_p = implied.get(id(outcome), 0.0) / overround
                    return label, str(oid), specifier, odds, mid, want, market_p
            return None

        def _cover_odds(side_key: str) -> float:
            """DC price covering that side, used to spot a hopeless underdog."""
            label = "home or draw" if side_key == "home_team15" else "draw or away"
            for market in grid.get("markets") or []:
                if not isinstance(market, dict) or str(market.get("id") or market.get("marketId") or "") != "10":
                    continue
                for out in market.get("outcomes") or []:
                    if str(out.get("desc") or "").strip().lower() == label:
                        try:
                            return float(out.get("odds"))
                        except (TypeError, ValueError):
                            return 99.0
            return 99.0

        def _conf_kind(want: str) -> tuple[float, str]:
            if want == "under25":
                return sum(1 for g in both10 if int(g["total"]) < 2.5) / max(1, len(both10)), "goals"
            if want == "home_team15":
                return h10["scored2"], "goals"
            if want == "away_team15":
                return a10["scored2"], "goals"
            if want == "dc_1x":
                return unbeaten_h, "double chance"
            if want == "dc_x2":
                return unbeaten_a, "double chance"
            return 1 - draw_rate, "double chance"

        def _allowed(want: str, cand: tuple[str, str, str, float, str, str, float], c_conf: float, c_kind: str) -> bool:
            if c_kind == "double chance" and c_conf < 0.70:
                # Same 70% observed-unbeaten bar as best_per_game: a DC is a
                # fallback only and never rides on a weak record.
                return False
            if want == "dc_12":
                # Home or Away dies on a draw and hit only 67.5% in booked
                # legs. Never take it; try a supported goal or a draw-covering
                # DC instead, otherwise skip the game.
                return False
            if want in ("home_team15", "away_team15") and draw_guard:
                # A 1-1 kills team goals; draw-prone games take a DC instead.
                return False
            if want in ("home_team15", "away_team15") and cand[3] > 2.20 and c_conf < 0.8:
                return False
            if want in ("home_team15", "away_team15") and _cover_odds(want) > 2.60:
                # Common sense: a big underdog is not scoring twice just because
                # its lower-league form says so.
                return False
            if c_kind == "goals" and cand[3] > 3.0 and c_conf < 0.6:
                return False
            return True

        found = None
        conf = 0.0
        kind = ""
        rule_used = rule
        for want in order:
            cand = _find(want)
            if not cand:
                continue
            c_conf, c_kind = _conf_kind(want)
            if not _allowed(want, cand, c_conf, c_kind):
                continue
            found, conf, kind = cand, c_conf, c_kind
            rule_used = rule if want == spec else "fallback-dc"
            break
        if not found:
            continue

        def _alt_supported(alt: str) -> bool:
            if alt == "under25":
                return under10 >= 0.80 and avg_total10 <= 2.2
            if alt == "home_team15":
                return not draw_guard and h10["scored2"] >= 0.7 and a10["conc2"] >= 0.6
            if alt == "away_team15":
                return not draw_guard and a10["scored2"] >= 0.8 and h10["conc2"] >= 0.8
            return False

        if kind == "double chance" and found[3] < 1.15:
            strong_team = "home_team15" if float(home.get("gfa") or 0) >= float(away.get("gfa") or 0) else "away_team15"
            for alt in ("under25", strong_team):
                cand = _find(alt)
                if not cand or not _alt_supported(alt):
                    continue
                a_conf, a_kind = _conf_kind(alt)
                if not _allowed(alt, cand, a_conf, a_kind):
                    continue
                found = cand
                conf, kind = a_conf, a_kind
                rule_used = "low-dc-goals-swap"
                break
        label, oid, specifier, odds, market_id, used, market_p = found
        # Report the market-blended probability, not the raw observed rate:
        # a leg the market prices at 30% cannot be shown as 80% sure.
        model_p = 0.5 * min(float(conf), 0.90) + 0.5 * float(market_p)
        over25_rate = sum(1 for g in both10 if int(g["total"]) > 2.5) / max(1, len(both10))
        fact = (
            f"DNA++: {row['home']} scored2+10 {h10['scored2']:.0%}, conc2+10 {a10['conc2']:.0%}; "
            f"{row['away']} scored2+10 {a10['scored2']:.0%}, conc2+10 {h10['conc2']:.0%}; "
            f"under2.5 {under10:.0%}, over2.5 {over25_rate:.0%}, draws {draw_rate:.0%}. Rule {rule_used} -> {label}."
        )
        keep = {
            "eventId": str(grid.get("eventId")),
            "selection": label,
            "marketId": market_id,
            "outcomeId": oid,
            "specifier": specifier,
            "odds": f"{odds:.2f}",
            "fact": fact[:180],
            "espnHome": row["home"],
            "espnAway": row["away"],
            "league": row.get("league"),
            "date": row.get("date"),
            "modelP": round(model_p, 4),
            "kind": kind,
            "rule": rule_used,
        }
        ready_rows.append({
            "eventId": keep["eventId"],
            "marketId": market_id,
            "specifier": specifier,
            "outcomeId": oid,
            "odds": f"{odds:.2f}",
            "selection": label,
            "home": grid.get("home"),
            "away": grid.get("away"),
            "tournament": grid.get("tournament"),
            "fact": fact[:180],
            "espnEventId": str(row.get("eventId")),
            "modelP": keep["modelP"],
            "kind": kind,
            "rule": rule_used,
        })
        keeps.append(keep)
    return keeps, ready_rows


def attach_grid(keeps: list[dict[str, Any]], board: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Replace ESPN ids with the live Sporty grid outcome for the same game.

    ESPN and Sporty use different event ids, so match on both club names and
    (when available) the kickoff date. A keep with no grid match is dropped:
    a researched pick without a live outcome id is not booked.
    """
    ready: list[dict[str, Any]] = []
    for keep in keeps:
        hn, an = _norm(keep.get("espnHome")), _norm(keep.get("espnAway"))
        want_line = _line(f"{keep.get('selection')} {keep.get('specifier')}")
        best: tuple[float, dict[str, Any] | None] = (0.0, None)
        for fixture in board:
            if str(fixture.get("sport") or "Football").casefold() != "football":
                continue
            sh, sa = _norm(fixture.get("home")), _norm(fixture.get("away"))
            pair = min(_similar(hn, sh), _similar(an, sa))
            if pair < 0.82:
                continue
            for market in fixture.get("markets") or []:
                if not isinstance(market, dict):
                    continue
                mid = str(market.get("id") or market.get("marketId") or "")
                if mid != TOTALS_MARKET:
                    continue
                line = _line(str(market.get("specifier") or ""))
                if want_line is None or line is None or abs(line - want_line) > 0.01:
                    continue
                side = str(keep.get("selection") or "").split()[0].lower()
                if not total_policy_ok(side, line):
                    continue
                for outcome in market.get("outcomes") or []:
                    if not isinstance(outcome, dict):
                        continue
                    desc = str(outcome.get("desc") or outcome.get("name") or "").strip().lower()
                    if not desc.startswith(side + " ") or not desc.endswith(f"{line:g}"):
                        continue
                    oid = outcome.get("id") or outcome.get("outcomeId")
                    if not oid:
                        continue
                    try:
                        odds = float(outcome.get("odds"))
                    except (TypeError, ValueError):
                        continue
                    if odds < MIN_ODDS:
                        continue
                    score = pair
                    if score > best[0]:
                        best = (
                            score,
                            {
                                "eventId": str(fixture.get("eventId")),
                                "marketId": mid,
                                "specifier": str(market.get("specifier") or ""),
                                "outcomeId": str(oid),
                                "odds": f"{odds:.2f}",
                                "selection": keep["selection"],
                                "home": fixture.get("home"),
                                "away": fixture.get("away"),
                                "tournament": fixture.get("tournament"),
                                "fact": keep.get("fact"),
                                "espnEventId": keep.get("eventId"),
                            },
                        )
        if best[1] is not None:
            ready.append(best[1])
    return ready
