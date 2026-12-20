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
from difflib import SequenceMatcher
from typing import Any

TOTALS_MARKET = "18"  # Sporty Over/Under
FIRST_HALF_MARKET = "68"  # Sporty 1st Half Over/Under (not used: never backtested)
MIN_ODDS = 1.10  # a shorter leg adds risk, not odds
MIN_GAMES = 4  # do not decide from a tiny sample
OVER_RATE_MIN = 0.8  # both teams need 4+ of 5 matches over the line
UNDER_RATE_MIN = 0.6  # both teams need 3+ of 5 matches under the line

# Edge mode: a handful of picks, each with a clear reason. Under is only ever
# 2.5; a very high-scoring game takes the highest Over line its form supports.
EDGE_UNDER_LINE = 2.5
EDGE_HIGH_LINES = (6.5, 5.5, 4.5, 3.5)  # highest first; no fallback to Over 2.5
EDGE_MIN_AVG = 3.0  # both teams must average 3+ total goals in their last five
EDGE_OVER_HITS = 2  # both teams must have 2+ of five matches over the chosen line
EDGE_UNDER_RATE = 0.8  # both teams need 4+ of five matches under 2.5
EDGE_UNDER_MAX = 2.2  # both teams average at most 2.2 total goals
# Target-odds mode relaxes the hit count but keeps the high-line, both-teams gate.
TARGET_MIN_AVG = 2.0
TARGET_HITS = 1
TARGET_LINES = (5.5, 4.5)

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
    """Return 'Over L', 'Under L', or None. Never both; never on thin data."""
    if int(home_stats.get("n") or 0) < MIN_GAMES or int(away_stats.get("n") or 0) < MIN_GAMES:
        return None
    home, away = {"stats": home_stats}, {"stats": away_stats}
    if _low(home, line) and _low(away, line):
        return f"Under {line}"
    if _low(home, line) or _low(away, line):
        return None
    if _strong(home, line) and _strong(away, line):
        return f"Over {line}"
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

    Under is only ever 2.5 and only when BOTH teams are sure low. A very
    high-scoring game takes the highest Over line both teams' form still
    supports; there is no lazy fallback to Over 2.5.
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
    """High-line candidates for a target-odds slip. No Over 2.5 fallback."""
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
            gate = int(math.floor(line)) + 1
            for outcome in market.get("outcomes") or []:
                if not isinstance(outcome, dict):
                    continue
                desc = str(outcome.get("desc") or outcome.get("name") or "").strip().lower()
                side = "Over" if desc.startswith("over") else "Under" if desc.startswith("under") else ""
                if not side:
                    continue
                # The user's rule: Under is only ever 2.5; never a lazy Over 2.5.
                if side == "Under" and abs(line - EDGE_UNDER_LINE) > 0.01:
                    continue
                if side == "Over" and abs(line - EDGE_UNDER_LINE) <= 0.01:
                    continue
                try:
                    odds = float(outcome.get("odds"))
                except (TypeError, ValueError):
                    continue
                if odds <= 1.0:
                    continue
                p = sum(_poisson(lam, k) for k in range(gate, 30)) if side == "Over" else sum(_poisson(lam, k) for k in range(0, gate))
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
            gate = int(math.floor(line)) + 1
            for outcome in market.get("outcomes") or []:
                if not isinstance(outcome, dict):
                    continue
                desc = str(outcome.get("desc") or outcome.get("name") or "").strip().lower()
                side = "Over" if desc.startswith("over") else "Under" if desc.startswith("under") else ""
                if not side or (side == "Under" and abs(line - EDGE_UNDER_LINE) > 0.01) or (side == "Over" and abs(line - EDGE_UNDER_LINE) <= 0.01):
                    continue
                try:
                    odds = float(outcome.get("odds"))
                except (TypeError, ValueError):
                    continue
                if odds <= 1.0:
                    continue
                p = sum(_poisson(lam, k) for k in range(gate, 30)) if side == "Over" else sum(_poisson(lam, k) for k in range(0, gate))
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

    A line is supported when enough past meetings cleared it (2+ of 5 for an
    Over, 3+ of 5 for Under 2.5) and the priced Poisson edge is positive.
    Under is only ever 2.5; Over 2.5 and push lines are never used.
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
            gate = int(math.floor(line)) + 1
            for outcome in market.get("outcomes") or []:
                if not isinstance(outcome, dict):
                    continue
                desc = str(outcome.get("desc") or outcome.get("name") or "").strip().lower()
                side = "Over" if desc.startswith("over") else "Under" if desc.startswith("under") else ""
                if not side or (side == "Under" and abs(line - EDGE_UNDER_LINE) > 0.01) or (side == "Over" and abs(line - EDGE_UNDER_LINE) <= 0.01):
                    continue
                try:
                    odds = float(outcome.get("odds"))
                except (TypeError, ValueError):
                    continue
                if odds <= 1.0:
                    continue
                hits = sum(1 for value in totals_list if (value > line if side == "Over" else value < line))
                if hits < (2 if side == "Over" else 3):
                    continue
                p = sum(_poisson(lam, k) for k in range(gate, 30)) if side == "Over" else sum(_poisson(lam, k) for k in range(0, gate))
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
    """New logic: current-season form is primary, H2H only confirms.

    A pick needs a real edge (>= 0.25), a 60%+ hit rate in the last five, and
    a matching 60%+ rate in recent H2H meetings. Under is only ever 2.5, Over
    is 3.5 or 4.5, and there is no odds target driving longshots.
    """
    from linecraft.espn import h2h, research_fixtures

    researched = research_fixtures(fixtures, line=EDGE_UNDER_LINE, last_n=5)
    candidates: list[tuple[float, dict[str, Any], dict[str, Any]]] = []
    for row in researched:
        home, away = row["home_stats"], row["away_stats"]
        if int(home.get("n") or 0) < 5 or int(away.get("n") or 0) < 5:
            continue
        meetings = h2h(str(row.get("leagueCode") or ""), str(row.get("eventId") or ""), 5)
        meetings = [g for g in meetings if int(str(g.get("date") or "")[:4] or 0) >= 2023]
        if len(meetings) < 3:
            continue
        h2h_totals = [int(g["total"]) for g in meetings]
        lam = (float(home["tpg"]) + float(away["tpg"])) / 2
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
            if line not in (2.5, 3.5, 4.5):
                continue
            for outcome in market.get("outcomes") or []:
                if not isinstance(outcome, dict):
                    continue
                desc = str(outcome.get("desc") or outcome.get("name") or "").strip().lower()
                side = "Over" if desc.startswith("over") else "Under" if desc.startswith("under") else ""
                if not side:
                    continue
                if side == "Under" and abs(line - EDGE_UNDER_LINE) > 0.01:
                    continue
                if side == "Over" and abs(line - EDGE_UNDER_LINE) <= 0.01:
                    continue
                try:
                    odds = float(outcome.get("odds"))
                except (TypeError, ValueError):
                    continue
                if odds <= 1.0:
                    continue
                hit = lambda t: t > line if side == "Over" else t < line
                form_hits = sum(1 for g in home["games"] + away["games"] if hit(int(g["total"])))
                form_rate = form_hits / (len(home["games"]) + len(away["games"]))
                h2h_hits = sum(1 for t in h2h_totals if hit(t))
                h2h_rate = h2h_hits / len(h2h_totals)
                if form_rate < min_hit_rate or h2h_rate < min_hit_rate:
                    continue
                gate = int(math.floor(line)) + 1
                p = sum(_poisson(lam, k) for k in range(gate, 30)) if side == "Over" else sum(_poisson(lam, k) for k in range(0, gate))
                edge = p * odds - 1
                if edge < min_edge:
                    continue
                oid = outcome.get("id") or outcome.get("outcomeId")
                if not oid:
                    continue
                if best is None or edge > best[0]:
                    best = (edge, f"{side} {line:g}", str(oid), odds, p, form_rate, h2h_rate, line)
        if best is None:
            continue
        edge, side, oid, odds, p, form_rate, h2h_rate, line = best
        fact = (
            f"ESPN last 5: {row['home']} {home['gfa']:.1f} for/{home['gaa']:.1f} against, "
            f"{row['away']} {away['gfa']:.1f} for/{away['gaa']:.1f} against per game; "
            f"{form_rate:.0%} of last-10 team matches and {h2h_rate:.0%} of {len(h2h_totals)} recent H2H meetings "
            f"hit {side} {line:g}. Model p {p:.2f} at {odds:.2f}, edge {edge:+.2f}."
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
        }
        candidates.append((edge, keep, ready))
    candidates.sort(key=lambda triple: triple[0], reverse=True)
    return [k for _, k, _ in candidates[:max_picks]], [r for _, _, r in candidates[:max_picks]]


def best_per_game(
    fixtures: list[dict[str, Any]],
    board: list[dict[str, Any]],
    lines: tuple[float, ...] = (1.5, 2.5, 3.5, 4.5),
    rank_by: str = "score",
    min_p: float = 0.0,
    strengths: dict[str, tuple[float, float]] | None = None,
    force: dict[str, str] | None = None,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Pick the single best Over/Under event for every game on the board.

    ``rank_by="probability"`` tests every offered market and keeps the most
    likely outcome instead of the best edge score, and drops a game when that
    outcome is below ``min_p``.

    Current-season last-five form sets the expected total. Under is only ever
    2.5 and Over 2.5 is never used. Recent H2H is a confirmation signal, not a
    gate: it breaks ties and is reported, so every game still gets a pick.
    """
    from linecraft.espn import h2h, research_fixtures

    researched = research_fixtures(fixtures, line=EDGE_UNDER_LINE, last_n=5)
    keeps: list[dict[str, Any]] = []
    ready_rows: list[dict[str, Any]] = []
    for row in researched:
        home, away = row["home_stats"], row["away_stats"]
        if int(home.get("n") or 0) < 4 or int(away.get("n") or 0) < 4:
            continue
        meetings = h2h(str(row.get("leagueCode") or ""), str(row.get("eventId") or ""), 5)
        meetings = [g for g in meetings if int(str(g.get("date") or "")[:4] or 0) >= 2023]
        h2h_totals = [int(g["total"]) for g in meetings]
        lam = (float(home["tpg"]) + float(away["tpg"])) / 2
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
        lh = (float(home["gfa"]) + float(away["gaa"])) / 2
        la = (float(away["gfa"]) + float(home["gaa"])) / 2
        # Draw risk: a draw kills winner and team-goals picks, so measure it
        # once and let the rules below protect against it.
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
            if mid == FIRST_HALF_MARKET and line not in (0.5, 1.5):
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
                    # Observed evidence beats the model: a DC needs a 60%+ rate
                    # in the ten team matches, and the model may not exceed that
                    # rate by more than ten points (or 0.90 at all).
                    unbeaten_h = sum(1 for g in home["games"] if int(g["gf"]) >= int(g["ga"])) / max(1, len(home["games"]))
                    unbeaten_a = sum(1 for g in away["games"] if int(g["gf"]) >= int(g["ga"])) / max(1, len(away["games"]))
                    draws = sum(1 for g in home["games"] + away["games"] if int(g["gf"]) == int(g["ga"])) / max(
                        1, len(home["games"]) + len(away["games"])
                    )
                    observed = {"home or draw": unbeaten_h, "draw or away": unbeaten_a, "home or away": 1 - draws}[desc]
                    if observed < 0.60:
                        continue
                    # Home or Away dies on a draw (Crewe 1-1 Salford), so it
                    # is never taken in a draw-prone match.
                    if desc == "home or away" and draws >= 0.25:
                        continue
                    p = min(key, observed + 0.10, 0.90)
                    label = desc.title()
                elif mid == FIRST_HALF_MARKET:
                    # Low-scoring game with a readable winner: 1st-half Under.
                    # First halves carry ~45% of match goals (documented prior).
                    if side != "Under" or lam > 3.0:
                        continue
                    if max(ph, pd, pa) < 0.45 and abs(ph - pa) < 0.15:
                        continue
                    half = lam * 0.45
                    p = sum(_poisson(half, k) for k in range(0, int(line) + 1))
                    label = f"{side} {line:g} (1st half)"
                else:
                    if not side:
                        continue
                    if mid == TOTALS_MARKET:
                        # Ledger evidence across 24 booked tickets: total
                        # Over 3.5 hit 40% (12/30) and Over 4.5 0/1, while
                        # Over 2.5 is -EV in the backtest. Only Over 1.5 and
                        # Under 2.5 survive.
                        if side == "Under" and abs(line - EDGE_UNDER_LINE) > 0.01:
                            continue
                        if side == "Over" and abs(line - 1.5) > 0.01:
                            continue
                        target = lam
                    else:
                        if side != "Over" or line not in (1.5, 2.5):
                            continue
                        target = lh if mid == "19" else la
                        # A draw-prone match (30%+ draws in the last ten) is
                        # exactly where a 1-1 kills team-goals: refuse it and
                        # let the DC or total take over.
                        if draw_rate10 >= 0.30:
                            continue
                        # Per-line evidence: Over 1.5 needs 2+ goals, Over 2.5
                        # needs 3+. A high scorer keeps a high observed rate at
                        # the higher line, so it gets the appropriate Over.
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
                            # 0.70 and sneak past min_p.
                            ev = blended * odds
                            cand = (blended, label, str(outcome.get("id") or ""), odds, blended, 0.0, 0.0, ev - 1, line, mid)
                            # Rank the lines of this game by expected value so a
                            # high scorer takes the higher Over line it supports.
                            if cand[2] and (team_pick is None or ev > team_pick[0]):
                                team_pick = (ev, cand)
                            if forced and cand[2] and label.lower().startswith(forced.lower()) and (forced_best is None or cand[0] > forced_best[0]):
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
                    # under rate; booked legs that cleared only the blended
                    # floor hit 57.5% (23/40). Enforce the observed rate.
                    if side == "Under" and form_rate < 0.80:
                        continue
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
                    # Keep the best goals and the best win/draw apart, then
                    # choose: goals by default, the higher-odds side otherwise.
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
            if goals_best and dc_best:
                # The user's rule: goals are the default, but if the win/draw
                # alternative pays more, take it.
                best = goals_best if goals_best[3] >= dc_best[3] else dc_best
            else:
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
        fact = (
            f"ESPN last 5: {row['home']} {home['gfa']:.1f} for/{home['gaa']:.1f} against, "
            f"{row['away']} {away['gfa']:.1f} for/{away['gaa']:.1f} against. "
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
    """One leg per game: goals first, double chance only to save unsure games.

    Common sense comes before the model: a side averaging 2+ goals against a
    defence conceding 1.5+ is a goals pick (total or that team's goals), not a
    1.09 double chance. Goals also win when the DC price is so low it adds
    risk without payout. Only when neither side's scoring is clear do we fall
    back to a double chance: Home-or-Draw / Draw-or-Away in draw-heavy games,
    Home-or-Away when either side can win and a draw is unlikely.
    """
    from linecraft.espn import h2h, research_fixtures

    researched = research_fixtures(fixtures, line=EDGE_UNDER_LINE, last_n=5)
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
        lh = (float(home["gfa"]) + float(away["gaa"])) / 2
        la = (float(away["gfa"]) + float(home["gaa"])) / 2
        lam = lh + la
        ph, pd, pa = _score_probabilities(lh, la)

        # Goals first: total goals (18) plus team goals (19 home / 20 away),
        # so a known scoring side (e.g. Barcelona away) is priced on its own
        # attack instead of being forced into a low-payout double chance.
        goals = None
        for market in grid.get("markets") or []:
            if not isinstance(market, dict):
                continue
            mid = str(market.get("id") or market.get("marketId") or "")
            if mid not in (TOTALS_MARKET, "19", "20"):
                continue
            line = _line(str(market.get("specifier") or ""))
            if mid == TOTALS_MARKET:
                if line not in (2.5, 3.5, 4.5):
                    continue
                glam, team_label = lam, ""
            elif mid == "19":
                if line not in (1.5, 2.5):
                    continue
                # Common sense: only back a side that actually scores freely.
                if float(home["gfa"]) < 1.8:
                    continue
                glam, team_label = lh, str(row["home"])
            else:
                if line not in (1.5, 2.5):
                    continue
                if float(away["gfa"]) < 1.8:
                    continue
                glam, team_label = la, str(row["away"])
            for outcome in market.get("outcomes") or []:
                if not isinstance(outcome, dict):
                    continue
                desc = str(outcome.get("desc") or outcome.get("name") or "").strip().lower()
                side = "Over" if desc.startswith("over") else "Under" if desc.startswith("under") else ""
                if not side:
                    continue
                if mid == TOTALS_MARKET:
                    if (side == "Under" and abs(line - 2.5) > 0.01) or (side == "Over" and abs(line - 2.5) <= 0.01):
                        continue
                elif side != "Over":
                    continue
                try:
                    odds = float(outcome.get("odds"))
                except (TypeError, ValueError):
                    continue
                gate = int(math.floor(line)) + 1
                p = sum(_poisson(glam, k) for k in range(gate, 30)) if side == "Over" else sum(_poisson(glam, k) for k in range(0, gate))
                edge = p * odds - 1
                if edge <= -0.10:
                    continue
                oid = outcome.get("id") or outcome.get("outcomeId")
                if not oid:
                    continue
                label = f"{side} {line:g}" if mid == TOTALS_MARKET else f"{team_label} {side} {line:g} goals"
                score = p + 0.15 * max(-0.10, min(edge, 0.30))
                if goals is None or score > goals[7]:
                    goals = (p, label, str(oid), f"total={line:g}", odds, mid, edge, score)
        form_draws = sum(1 for g in home["games"] + away["games"] if int(g["gf"]) == int(g["ga"]))
        h2h_draws = sum(1 for g in meetings if g.get("draw"))
        draw_rate = (form_draws + h2h_draws) / (len(home["games"]) + len(away["games"]) + len(meetings))
        home_wins = sum(1 for g in home["games"] if int(g["gf"]) > int(g["ga"]))
        away_wins = sum(1 for g in away["games"] if int(g["gf"]) > int(g["ga"]))
        if draw_rate < 0.30:
            dc_side, dc_p = "Home or Away", ph + pa
        elif home_wins + (float(home["gfa"]) - float(home["gaa"])) >= away_wins + (float(away["gfa"]) - float(away["gaa"])):
            dc_side, dc_p = "Home or Draw", ph + pd
        else:
            dc_side, dc_p = "Draw or Away", pd + pa

        dc = None
        for market in grid.get("markets") or []:
            if not isinstance(market, dict) or str(market.get("id") or market.get("marketId") or "") != "10":
                continue
            for outcome in market.get("outcomes") or []:
                if not isinstance(outcome, dict):
                    continue
                desc = str(outcome.get("desc") or outcome.get("name") or "").strip().lower()
                if desc != dc_side.lower():
                    continue
                try:
                    odds = float(outcome.get("odds"))
                except (TypeError, ValueError):
                    continue
                oid = outcome.get("id") or outcome.get("outcomeId")
                if not oid:
                    continue
                dc = (dc_side, str(oid), str(market.get("specifier") or ""), odds)
                break
            if dc:
                break

        dc_odds = dc[3] if dc else 99.0
        goals_first = bool(goals) and (
            goals[0] >= 0.60
            or goals[0] >= goals_min_p
            or (lam >= 3.4 and goals[0] >= 0.55)
            or (dc_odds <= 1.20 and goals[0] >= 0.57)
        )
        if goals_first:
            side, oid, spec, odds, market_id = goals[1], goals[2], goals[3], goals[4], goals[5]
            p, kind = goals[0], "goals"
            fact = (
                f"ESPN last 5: {row['home']} {home['gfa']:.1f} for/{home['gaa']:.1f} against, "
                f"{row['away']} {away['gfa']:.1f} for/{away['gaa']:.1f} against. Expected total {lam:.2f}; "
                f"goals first p {p:.2f} at {odds:.2f} instead of {dc_side} @ {dc_odds:.2f}."
            )
        elif dc:
            side, oid, spec, odds = dc
            market_id = "10"
            p, kind = dc_p, "double chance"
            fact = (
                f"ESPN last 5 + recent H2H: draw rate {draw_rate:.0%}, "
                f"home wins {home_wins}, away wins {away_wins}, model p {p:.2f} for {side}. "
                f"Goals were not clear, so low-risk double chance saves this unsure game."
            )
        else:
            continue
        keep = {
            "eventId": str(grid.get("eventId")),
            "selection": side,
            "marketId": market_id,
            "outcomeId": oid,
            "specifier": spec,
            "odds": f"{odds:.2f}",
            "fact": fact[:180],
            "espnHome": row["home"],
            "espnAway": row["away"],
            "league": row.get("league"),
            "date": row.get("date"),
            "modelP": round(p, 4),
            "kind": kind,
        }
        ready_rows.append({
            "eventId": keep["eventId"],
            "marketId": market_id,
            "specifier": spec,
            "outcomeId": oid,
            "odds": f"{odds:.2f}",
            "selection": side,
            "home": grid.get("home"),
            "away": grid.get("away"),
            "tournament": grid.get("tournament"),
            "fact": fact[:180],
            "espnEventId": str(row.get("eventId")),
            "modelP": keep["modelP"],
            "kind": kind,
        })
        keeps.append(keep)
    return keeps, ready_rows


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
    """Unique DNA decision tree. Returns (pick spec, rule name).

    Last-five streaks decide scoring/lockdown; last-ten rates decide draws
    and openness; recent H2H and rest days only break the DC side.
    """
    hg, ag = (home_stats.get("games") or [])[:10], (away_stats.get("games") or [])[:10]
    if len(hg) < 4 or len(ag) < 4:
        return "dc_12", "no-form"
    h5, a5 = _dna_rates(hg[:5]), _dna_rates(ag[:5])
    hall, aall = _dna_rates(hg), _dna_rates(ag)
    both10 = hg + ag
    draw_all = hall["draw"] * len(hg) + aall["draw"] * len(ag)
    draw_rate = draw_all / max(1, len(both10))
    btts_rate = (hall["btts"] * len(hg) + aall["btts"] * len(ag)) / max(1, len(both10))
    over35_rate = sum(1 for g in both10 if int(g["total"]) > 3.5) / len(both10)
    avg_total = sum(int(g["total"]) for g in both10) / len(both10)
    h2h_list = meetings or []
    h2h_draw = (sum(1 for g in h2h_list if g.get("draw")) / len(h2h_list)) if h2h_list else 0.0

    strength_h = hall["pts"] * 10 + hall["gd"] * 3 + h5["pts"] * 5 + h5["gd"] * 2
    strength_a = aall["pts"] * 10 + aall["gd"] * 3 + a5["pts"] * 5 + a5["gd"] * 2
    if rest_home is not None and rest_away is not None:
        if rest_home - rest_away >= 3:
            strength_h += 2
        elif rest_away - rest_home >= 3:
            strength_a += 2
    dc_draw = "dc_1x" if strength_h >= strength_a else "dc_x2"

    lockdown = (
        (h5["cs"] >= 0.4 and a5["cs"] >= 0.4)
        or (h5["scored_le1"] >= 0.8 and a5["scored_le1"] >= 0.8 and h5["conc_le1"] >= 0.6 and a5["conc_le1"] >= 0.6)
    )
    if lockdown:
        under_rate = sum(1 for g in both10 if int(g["total"]) < 2.5) / len(both10)
        return ("under25", "lockdown") if under_rate >= 0.5 else (dc_draw, "lockdown-dc")

    home_oneway = h5["scored2"] >= 0.6 and a5["conc2"] >= 0.6
    away_oneway = a5["scored2"] >= 0.6 and h5["conc2"] >= 0.6
    if home_oneway or away_oneway:
        if home_oneway and away_oneway:
            return ("home_team15", "oneway-both") if float(home_stats.get("gfa") or 0) >= float(away_stats.get("gfa") or 0) else ("away_team15", "oneway-both")
        return ("home_team15", "oneway-home") if home_oneway else ("away_team15", "oneway-away")

    if (btts_rate >= 0.6 and over35_rate >= 0.4) or (avg_total >= 3.2 and over35_rate >= 0.4):
        return "over35", "open-game"

    if draw_rate >= 0.30 or h2h_draw >= 0.4:
        return dc_draw, "stalemate-dc"
    if draw_rate < 0.20:
        return "dc_12", "decisive-dc"
    return dc_draw, "balanced-dc"


def dna_ticket(
    fixtures: list[dict[str, Any]],
    board: list[dict[str, Any]],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Apply the DNA tree to every game and bind the live Sporty outcome."""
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
                return (kickoff - last).total_seconds() / 86400
            except ValueError:
                return None

        spec, rule = dna_decide(home, away, meetings, _rest(home), _rest(away))
        hg, ag = (home.get("games") or [])[:10], (away.get("games") or [])[:10]
        h5, a5 = _dna_rates(hg[:5]), _dna_rates(ag[:5])
        both10 = hg + ag
        draw_rate = sum(1 for g in both10 if int(g["gf"]) == int(g["ga"])) / max(1, len(both10))
        hall10, aall10 = _dna_rates(hg), _dna_rates(ag)
        strength_h = hall10["pts"] * 10 + hall10["gd"] * 3 + h5["pts"] * 5 + h5["gd"] * 2
        strength_a = aall10["pts"] * 10 + aall10["gd"] * 3 + a5["pts"] * 5 + a5["gd"] * 2
        fallback_dc = "dc_1x" if strength_h >= strength_a else "dc_x2"
        other_dc = "dc_x2" if fallback_dc == "dc_1x" else "dc_1x"
        order = [spec]
        for extra in (fallback_dc, other_dc, "dc_12"):
            if extra not in order:
                order.append(extra)

        def _find(want: str) -> tuple[str, str, str, float, str, float] | None:
            if want == "under25":
                mid, line, side, label = "18", 2.5, "Under", "Under 2.5"
            elif want == "over35":
                mid, line, side, label = "18", 3.5, "Over", "Over 3.5"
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
                    if not oid or odds <= 1.0:
                        continue
                    specifier = str(market.get("specifier") or f"total={line:g}" if line is not None else "")
                    return label, str(oid), specifier, odds, mid, want
            return None

        def _conf_kind(want: str) -> tuple[float, str]:
            if want == "under25":
                return sum(1 for g in both10 if int(g["total"]) < 2.5) / max(1, len(both10)), "goals"
            if want == "over35":
                return sum(1 for g in both10 if int(g["total"]) > 3.5) / max(1, len(both10)), "goals"
            if want == "home_team15":
                return h5["scored2"], "goals"
            if want == "away_team15":
                return a5["scored2"], "goals"
            if want == "dc_1x":
                return sum(1 for g in hg if int(g["gf"]) >= int(g["ga"])) / max(1, len(hg)), "double chance"
            if want == "dc_x2":
                return sum(1 for g in ag if int(g["gf"]) >= int(g["ga"])) / max(1, len(ag)), "double chance"
            return 1 - draw_rate, "double chance"

        found = None
        conf = kind = ""
        first_found = None
        rule_used = rule
        for want in order:
            cand = _find(want)
            if not cand:
                continue
            if first_found is None:
                first_found = cand
            c_conf, c_kind = _conf_kind(want)
            # Sanity rails: never keep a DC its own side fails half the time,
            # and never keep a 3/5 scoring streak priced like a longshot.
            if c_kind == "double chance" and c_conf < 0.5:
                continue
            if want in ("home_team15", "away_team15") and cand[3] > 2.20 and c_conf < 0.8:
                continue
            found, conf, kind = cand, c_conf, c_kind
            rule_used = rule if want == spec else "fallback-dc"
            break
        if found is None:
            found = first_found
            if found:
                conf, kind = _conf_kind(found[5])
                rule_used = "fallback-dc"
        if not found:
            continue
        label, oid, specifier, odds, market_id, used = found
        fact = (
            f"DNA: {row['home']} scored2+ {h5['scored2']:.0%}, conceded2+ {a5['conc2']:.0%}, CS {h5['cs']:.0%}; "
            f"{row['away']} scored2+ {a5['scored2']:.0%}, conceded2+ {h5['conc2']:.0%}, CS {a5['cs']:.0%}; "
            f"last-10 draws {draw_rate:.0%}. Rule {rule_used} -> {label}."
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
            "modelP": round(conf, 4),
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


def dna2_decide(
    home_stats: dict[str, Any],
    away_stats: dict[str, Any],
    meetings: list[dict[str, Any]] | None = None,
    rest_home: float | None = None,
    rest_away: float | None = None,
) -> tuple[str, str]:
    """DNA+, risk-minimized. Returns (pick spec, rule name).

    Advances DNA by demanding the *specific selection* proves itself over
    ten games, not just a five-game streak: Under 2.5 needs a 60%+ ten-game
    hit rate, a team-goals pick needs 70%+ scored-2+ over ten games against
    a defence conceding 2+ in 60%+, and Over 3.5 needs 50%+ over ten games
    at a 3.4+ average total. Double chances use ten-game unbeaten rates and
    never fade a side unbeaten in 70%+ of its last ten.
    """
    hg, ag = (home_stats.get("games") or [])[:10], (away_stats.get("games") or [])[:10]
    if len(hg) < 4 or len(ag) < 4:
        return "dc_12", "no-form"
    h5, a5 = _dna_rates(hg[:5]), _dna_rates(ag[:5])
    h10, a10 = _dna_rates(hg), _dna_rates(ag)
    both10 = hg + ag
    n10 = max(1, len(both10))
    draw_rate = sum(1 for g in both10 if int(g["gf"]) == int(g["ga"])) / n10
    btts_rate = sum(1 for g in both10 if int(g["gf"]) >= 1 and int(g["ga"]) >= 1) / n10
    under_rate = sum(1 for g in both10 if int(g["total"]) < 2.5) / n10
    over35_rate = sum(1 for g in both10 if int(g["total"]) > 3.5) / n10
    avg_total = sum(int(g["total"]) for g in both10) / n10
    h2h_list = meetings or []
    h2h_draw = (sum(1 for g in h2h_list if g.get("draw")) / len(h2h_list)) if h2h_list else 0.0
    unbeaten_h = sum(1 for g in hg if int(g["gf"]) >= int(g["ga"])) / max(1, len(hg))
    unbeaten_a = sum(1 for g in ag if int(g["gf"]) >= int(g["ga"])) / max(1, len(ag))

    def _dc_draw() -> str:
        # Stronger ten-game unbeaten side, with fade protection.
        if unbeaten_a > unbeaten_h:
            return "dc_1x" if unbeaten_h >= 0.7 else "dc_x2"
        if unbeaten_h > unbeaten_a:
            return "dc_x2" if unbeaten_a >= 0.7 else "dc_1x"
        return "dc_1x"

    lockdown = under_rate >= 0.6 and (
        (h5["cs"] >= 0.4 and a5["cs"] >= 0.4)
        or (h5["scored_le1"] >= 0.8 and a5["scored_le1"] >= 0.8 and h5["conc_le1"] >= 0.6 and a5["conc_le1"] >= 0.6)
    )
    if lockdown:
        return "under25", "safe-lockdown"

    home_oneway = h10["scored2"] >= 0.7 and a10["conc2"] >= 0.6
    # Booked-leg history: away team Over 1.5 hit only 54.5% (18/33) against
    # 75.8% for home, so an away one-way needs an 80%+ record on both sides.
    away_oneway = a10["scored2"] >= 0.8 and h10["conc2"] >= 0.8
    if home_oneway or away_oneway:
        if home_oneway and away_oneway:
            pick = "home_team15" if float(home_stats.get("gfa") or 0) >= float(away_stats.get("gfa") or 0) else "away_team15"
            return pick, "safe-oneway-both"
        return ("home_team15", "safe-oneway-home") if home_oneway else ("away_team15", "safe-oneway-away")

    if over35_rate >= 0.5 and avg_total >= 3.4 and btts_rate >= 0.5:
        return "over35", "safe-open"

    if draw_rate >= 0.30 or h2h_draw >= 0.4:
        return _dc_draw(), "safe-stalemate-dc"
    if draw_rate < 0.25:
        return "dc_12", "safe-decisive-dc"
    return _dc_draw(), "safe-balanced-dc"


def dna2_ticket(
    fixtures: list[dict[str, Any]],
    board: list[dict[str, Any]],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """DNA+ ticket: one risk-minimized leg per game, bound to the live grid."""
    from datetime import datetime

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
                return (kickoff - last).total_seconds() / 86400
            except ValueError:
                return None

        spec, rule = dna2_decide(home, away, meetings, _rest(home), _rest(away))
        hg, ag = (home.get("games") or [])[:10], (away.get("games") or [])[:10]
        h10, a10 = _dna_rates(hg), _dna_rates(ag)
        both10 = hg + ag
        draw_rate = sum(1 for g in both10 if int(g["gf"]) == int(g["ga"])) / max(1, len(both10))
        unbeaten_h = sum(1 for g in hg if int(g["gf"]) >= int(g["ga"])) / max(1, len(hg))
        unbeaten_a = sum(1 for g in ag if int(g["gf"]) >= int(g["ga"])) / max(1, len(ag))
        fallback_dc = "dc_x2" if unbeaten_h >= 0.7 and unbeaten_a > unbeaten_h else "dc_1x" if unbeaten_h >= unbeaten_a else "dc_x2"
        other_dc = "dc_x2" if fallback_dc == "dc_1x" else "dc_1x"
        order = [spec]
        for extra in (fallback_dc, other_dc, "dc_12"):
            if extra not in order:
                order.append(extra)

        def _find(want: str) -> tuple[str, str, str, float, str, float] | None:
            if want == "under25":
                mid, line, side, label = "18", 2.5, "Under", "Under 2.5"
            elif want == "over35":
                mid, line, side, label = "18", 3.5, "Over", "Over 3.5"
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
                    if not oid or odds <= 1.0:
                        continue
                    specifier = str(market.get("specifier") or "")
                    if not specifier and line is not None:
                        specifier = f"total={line:g}"
                    return label, str(oid), specifier, odds, mid, want
            return None

        def _conf_kind(want: str) -> tuple[float, str]:
            if want == "under25":
                return sum(1 for g in both10 if int(g["total"]) < 2.5) / max(1, len(both10)), "goals"
            if want == "over35":
                return sum(1 for g in both10 if int(g["total"]) > 3.5) / max(1, len(both10)), "goals"
            if want == "home_team15":
                return h10["scored2"], "goals"
            if want == "away_team15":
                return a10["scored2"], "goals"
            if want == "dc_1x":
                return unbeaten_h, "double chance"
            if want == "dc_x2":
                return unbeaten_a, "double chance"
            return 1 - draw_rate, "double chance"

        found = None
        conf = kind = ""
        first_found = None
        rule_used = rule
        for want in order:
            cand = _find(want)
            if not cand:
                continue
            if first_found is None:
                first_found = cand
            c_conf, c_kind = _conf_kind(want)
            if c_kind == "double chance" and c_conf < 0.5:
                continue
            if want in ("home_team15", "away_team15") and cand[3] > 2.20 and c_conf < 0.8:
                continue
            if c_kind == "goals" and cand[3] > 3.0 and c_conf < 0.6:
                continue
            found, conf, kind = cand, c_conf, c_kind
            rule_used = rule if want == spec else "fallback-dc"
            break
        if found is None:
            found = first_found
            if found:
                conf, kind = _conf_kind(found[5])
                rule_used = "fallback-dc"
        if not found:
            continue
        # A sub-1.15 double chance adds risk for almost no payout; swap to a
        # proven goals leg when one clears 55% over ten games.
        if kind == "double chance" and found[3] < 1.15:
            strong_team = "home_team15" if float(home.get("gfa") or 0) >= float(away.get("gfa") or 0) else "away_team15"
            for alt in ("under25", strong_team, "over35"):
                cand = _find(alt)
                if not cand:
                    continue
                c_conf, c_kind = _conf_kind(alt)
                if c_conf >= 0.55:
                    found, conf, kind = cand, c_conf, c_kind
                    rule_used = "low-dc-goals-swap"
                    break
        label, oid, specifier, odds, market_id, used = found
        under_rate = sum(1 for g in both10 if int(g["total"]) < 2.5) / max(1, len(both10))
        over35_rate = sum(1 for g in both10 if int(g["total"]) > 3.5) / max(1, len(both10))
        fact = (
            f"DNA+: {row['home']} scored2+10 {h10['scored2']:.0%}, conc2+10 {a10['conc2']:.0%}; "
            f"{row['away']} scored2+10 {a10['scored2']:.0%}, conc2+10 {h10['conc2']:.0%}; "
            f"under2.5 {under_rate:.0%}, over3.5 {over35_rate:.0%}, draws {draw_rate:.0%}. Rule {rule_used} -> {label}."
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
            "modelP": round(float(conf), 4),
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


def dna3_decide(
    home_stats: dict[str, Any],
    away_stats: dict[str, Any],
    meetings: list[dict[str, Any]] | None = None,
    rest_home: float | None = None,
    rest_away: float | None = None,
) -> tuple[str, str]:
    """DNA++, risk-minimized. Returns (pick spec, rule name).

    Advances DNA+ after review: Over 3.5 is banned (one goal short too often;
    Roma 2-1 Lazio landed on 3). Open games now take Over 2.5 only with a
    60%+ ten-game hit rate at a 3.0+ average total. Everything else keeps the
    DNA+ ten-game proof: lockdown Under 2.5 at 60%+, team goals at 70%+
    scored-2+ over ten, and fade-protected double chances.
    """
    hg, ag = (home_stats.get("games") or [])[:10], (away_stats.get("games") or [])[:10]
    if len(hg) < 4 or len(ag) < 4:
        return "dc_12", "no-form"
    h5, a5 = _dna_rates(hg[:5]), _dna_rates(ag[:5])
    h10, a10 = _dna_rates(hg), _dna_rates(ag)
    both10 = hg + ag
    n10 = max(1, len(both10))
    draw_rate = sum(1 for g in both10 if int(g["gf"]) == int(g["ga"])) / n10
    btts_rate = sum(1 for g in both10 if int(g["gf"]) >= 1 and int(g["ga"]) >= 1) / n10
    under_rate = sum(1 for g in both10 if int(g["total"]) < 2.5) / n10
    over25_rate = sum(1 for g in both10 if int(g["total"]) > 2.5) / n10
    avg_total = sum(int(g["total"]) for g in both10) / n10
    h2h_list = meetings or []
    h2h_draw = (sum(1 for g in h2h_list if g.get("draw")) / len(h2h_list)) if h2h_list else 0.0
    unbeaten_h = sum(1 for g in hg if int(g["gf"]) >= int(g["ga"])) / max(1, len(hg))
    unbeaten_a = sum(1 for g in ag if int(g["gf"]) >= int(g["ga"])) / max(1, len(ag))

    def _dc_draw() -> str:
        # Backtest (8,748 matches, real closing odds): 1X at 70%+ unbeaten is
        # +1.4% ROI, X2 at 70%+ is +0.5%, X2 at 60% is -0.3%. Prefer 1X.
        if unbeaten_h >= 0.70 and unbeaten_h >= unbeaten_a:
            return "dc_1x"
        if unbeaten_a >= 0.70:
            return "dc_x2"
        if unbeaten_h >= 0.60:
            return "dc_1x"
        return "dc_12"

    # Backtest: Under 2.5 is only positive at an 80%+ ten-game under rate
    # (+6.1%); at 0.65-0.75 it loses 3-7%.
    lockdown = under_rate >= 0.80 and avg_total <= 2.2 and (
        (h5["cs"] >= 0.4 and a5["cs"] >= 0.4)
        or (h5["scored_le1"] >= 0.8 and a5["scored_le1"] >= 0.8 and h5["conc_le1"] >= 0.6 and a5["conc_le1"] >= 0.6)
    )
    if lockdown:
        return "under25", "safe-lockdown"

    home_oneway = h10["scored2"] >= 0.7 and a10["conc2"] >= 0.6
    # Booked-leg history: away team Over 1.5 hit only 54.5% (18/33) against
    # 75.8% for home, so an away one-way needs an 80%+ record on both sides.
    away_oneway = a10["scored2"] >= 0.8 and h10["conc2"] >= 0.8
    if home_oneway or away_oneway:
        if home_oneway and away_oneway:
            pick = "home_team15" if float(home_stats.get("gfa") or 0) >= float(away_stats.get("gfa") or 0) else "away_team15"
            return pick, "safe-oneway-both"
        return ("home_team15", "safe-oneway-home") if home_oneway else ("away_team15", "safe-oneway-away")

    # Over 2.5 is deliberately absent: the backtest shows -5.7% to -8.5% ROI at
    # every hit-rate threshold, so a "likely" Over is still a losing price.

    if draw_rate >= 0.30 or h2h_draw >= 0.4:
        return _dc_draw(), "safe-stalemate-dc"
    if draw_rate < 0.25:
        return "dc_12", "safe-decisive-dc"
    return _dc_draw(), "safe-balanced-dc"


def dna3_ticket(
    fixtures: list[dict[str, Any]],
    board: list[dict[str, Any]],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """DNA++ ticket: one risk-minimized leg per game (Over 2.5/Under 2.5,
    team Over 1.5, or fade-protected double chance), bound to the live grid."""
    from datetime import datetime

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
        fallback_dc = "dc_x2" if unbeaten_h >= 0.7 and unbeaten_a > unbeaten_h else "dc_1x" if unbeaten_h >= unbeaten_a else "dc_x2"
        other_dc = "dc_x2" if fallback_dc == "dc_1x" else "dc_1x"
        order = [spec]
        for extra in (fallback_dc, other_dc, "dc_12"):
            if extra not in order:
                order.append(extra)

        def _find(want: str) -> tuple[str, str, str, float, str, float] | None:
            if want == "under25":
                mid, line, side, label = "18", 2.5, "Under", "Under 2.5"
            elif want == "over25":
                mid, line, side, label = "18", 2.5, "Over", "Over 2.5"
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
                    if not oid or odds <= 1.0:
                        continue
                    specifier = str(market.get("specifier") or "")
                    if not specifier and line is not None:
                        specifier = f"total={line:g}"
                    return label, str(oid), specifier, odds, mid, want
            return None

        def _cover_odds(side_key: str) -> float:
            """DC price covering that side, used to spot a hopeless underdog."""
            label = "home or draw" if side_key == "home_team15" else "draw or away"
            for market in grid.get("markets") or []:
                if str(market.get("id")) != "10":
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
            if want == "over25":
                return sum(1 for g in both10 if int(g["total"]) > 2.5) / max(1, len(both10)), "goals"
            if want == "home_team15":
                return h10["scored2"], "goals"
            if want == "away_team15":
                return a10["scored2"], "goals"
            if want == "dc_1x":
                return unbeaten_h, "double chance"
            if want == "dc_x2":
                return unbeaten_a, "double chance"
            return 1 - draw_rate, "double chance"

        found = None
        conf = kind = ""
        first_found = None
        rule_used = rule
        for want in order:
            cand = _find(want)
            if not cand:
                continue
            if first_found is None:
                first_found = cand
            c_conf, c_kind = _conf_kind(want)
            if c_kind == "double chance" and c_conf < 0.5:
                continue
            if want in ("home_team15", "away_team15") and cand[3] > 2.20 and c_conf < 0.8:
                continue
            if want in ("home_team15", "away_team15") and _cover_odds(want) > 2.60:
                # Common sense: a big underdog is not scoring twice just because
                # its lower-league form says so.
                continue
            if c_kind == "goals" and cand[3] > 3.0 and c_conf < 0.6:
                continue
            found, conf, kind = cand, c_conf, c_kind
            rule_used = rule if want == spec else "fallback-dc"
            break
        if found is None:
            # Prefer a plain double chance over reinstating a rejected leg.
            found = _find(fallback_dc) or _find("dc_12") or first_found
            if found:
                conf, kind = _conf_kind(found[5])
                rule_used = "fallback-dc"
        if not found:
            continue
        if kind == "double chance" and found[3] < 1.15:
            strong_team = "home_team15" if float(home.get("gfa") or 0) >= float(away.get("gfa") or 0) else "away_team15"
            for alt in ("under25", strong_team, "over25"):
                cand = _find(alt)
                if not cand:
                    continue
                c_conf, c_kind = _conf_kind(alt)
                if c_conf >= 0.60:
                    found, conf, kind = cand, c_conf, c_kind
                    rule_used = "low-dc-goals-swap"
                    break
        label, oid, specifier, odds, market_id, used = found
        under_rate = sum(1 for g in both10 if int(g["total"]) < 2.5) / max(1, len(both10))
        over25_rate = sum(1 for g in both10 if int(g["total"]) > 2.5) / max(1, len(both10))
        fact = (
            f"DNA++: {row['home']} scored2+10 {h10['scored2']:.0%}, conc2+10 {a10['conc2']:.0%}; "
            f"{row['away']} scored2+10 {a10['scored2']:.0%}, conc2+10 {h10['conc2']:.0%}; "
            f"under2.5 {under_rate:.0%}, over2.5 {over25_rate:.0%}, draws {draw_rate:.0%}. Rule {rule_used} -> {label}."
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
            "modelP": round(float(conf), 4),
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
                    if odds <= 1.0:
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
