"""Normalized side-strength features for the totals model.

Every number comes from a public ESPN endpoint: last ten results, head-to-head,
league tier, league table position and the urgency that position implies.
Features are min-max normalized across the day's fixtures (data-science style),
then combined with documented weights into a 0-1 strength per side. The caller
feeds the strength difference into the goals model.

Weights are a starting prior, not a calibrated truth. scripts/review_tickets.py
exists to tune them against booked results.

Initial weights (sum 1.0):
    form10   0.30  points per game, last ten
    gd10     0.25  goal difference per game, last ten
    h2h      0.15  share of recent meetings won by this side
    tier     0.15  domestic league tier (a League Two club is not a top club)
    position 0.10  league-table position
    urgency  0.05  how close to a title or relegation fight the side is
"""

from __future__ import annotations

import math
from typing import Any

from linecraft.espn import EspnError, _get

WEIGHTS = {"form10": 0.22, "gd10": 0.18, "h2h": 0.10, "tier": 0.30, "position": 0.15, "urgency": 0.05}

TIER_ORDER = [
    "eng.1", "esp.1", "ita.1", "ger.1", "fra.1", "ned.1", "por.1", "bel.1", "tur.1", "gre.1",
    "eng.2", "esp.2", "ita.2", "ger.2", "fra.2", "eng.3", "eng.4",
]

_STANDINGS: dict[str, dict[str, dict[str, float]]] = {}


def tier_score(league: str) -> float:
    """1.0 for a top-five league, falling with the tier of the competition."""
    try:
        index = TIER_ORDER.index(league)
    except ValueError:
        return 0.5
    return round(1.0 / (1.0 + index * 0.35), 3)


def standings(league: str) -> dict[str, dict[str, float]]:
    """team id -> {rank, points, gp, ppg} for one league, cached per run."""
    if league in _STANDINGS:
        return _STANDINGS[league]
    table: dict[str, dict[str, float]] = {}
    try:
        payload = _get(f"https://site.api.espn.com/apis/v2/sports/soccer/{league}/standings")
    except EspnError:
        _STANDINGS[league] = table
        return table
    for child in payload.get("children") or []:
        for entry in (child.get("standings") or {}).get("entries") or []:
            team_id = str((entry.get("team") or {}).get("id") or "")
            if not team_id:
                continue
            stats = {str(s.get("name")): s.get("value") for s in entry.get("stats") or [] if isinstance(s, dict)}
            gp = float(stats.get("gamesPlayed") or 0) or 1.0
            table[team_id] = {
                "rank": float(stats.get("rank") or 0),
                "points": float(stats.get("points") or 0),
                "gp": gp,
                "ppg": float(stats.get("points") or 0) / gp,
            }
    _STANDINGS[league] = table
    return table


def _side_raw(
    games: list[dict[str, Any]],
    meetings: list[dict[str, Any]],
    team_id: str,
    league: str,
    is_home: bool,
    table_size: int = 20,
) -> dict[str, float]:
    last10 = (games or [])[:10]
    n = max(1, len(last10))
    points = sum(3 if int(g["gf"]) > int(g["ga"]) else 1 if int(g["gf"]) == int(g["ga"]) else 0 for g in last10)
    gd = sum(int(g["gf"]) - int(g["ga"]) for g in last10) / n
    # Shrink a short sample toward a neutral 0.5: four lucky games are not ten.
    weight = min(1.0, n / 10.0)
    form10 = (points / (3 * n)) * weight + 0.5 * (1 - weight)
    gd10 = ((max(0.0, min(1.0, (gd + 3.0) / 6.0))) * weight) + 0.5 * (1 - weight)
    h2h_wins = h2h_draws = h2h_n = 0
    for game in meetings or []:
        h2h_n += 1
        scores = [int(v) for v in game.get("scores") or []]
        if len(scores) < 2:
            continue
        mine_first = is_home  # ESPN series lists home side first
        mine, theirs = (scores[0], scores[1]) if mine_first else (scores[1], scores[0])
        if mine > theirs:
            h2h_wins += 1
        elif mine == theirs:
            h2h_draws += 1
    h2h_share = (h2h_wins + 0.5 * h2h_draws) / h2h_n if h2h_n else 0.5
    row = standings(league).get(str(team_id)) or {}
    rank = row.get("rank") or table_size / 2
    position = 1.0 - max(0.0, rank - 1) / max(1, table_size - 1)
    points_now = row.get("points") or 0.0
    # Urgency: close to the top (title) or the bottom (relegation) is urgent.
    dist_top = points_now / 3 if points_now else 5.0
    dist_bottom = max(0.0, table_size - rank) / 3
    urgency = max(0.0, min(1.0, 1.0 - min(dist_top, dist_bottom) / 8.0))
    return {
        "form10": form10,
        "gd10": gd10,
        "h2h": h2h_share,
        "tier": tier_score(league),
        "position": max(0.0, min(1.0, position)),
        "urgency": urgency,
    }


def _minmax(values: dict[Any, float]) -> dict[Any, float]:
    if not values:
        return {}
    lo, hi = min(values.values()), max(values.values())
    if hi - lo < 1e-9:
        return {key: 0.5 for key in values}
    return {key: (value - lo) / (hi - lo) for key, value in values.items()}


def build_strengths(
    rows: list[dict[str, Any]],
    h2h_fn,
    league_fn,
) -> dict[str, tuple[float, float]]:
    """eventId -> (home strength, away strength) normalized 0-1.

    ``rows`` are research rows (homeId/awayId/leagueCode/home_stats/...).
    ``h2h_fn(league, event_id)`` returns past meetings, ``league_fn(team_id)``
    returns the team's domestic league.
    """
    raw: dict[tuple[str, str], dict[str, float]] = {}
    for row in rows:
        home, away = row["home_stats"], row["away_stats"]
        if int(home.get("n") or 0) < 4 or int(away.get("n") or 0) < 4:
            continue
        event_id = str(row.get("eventId") or "")
        code = str(row.get("leagueCode") or "")
        meetings = h2h_fn(code, event_id) or []
        home_league = code if standings(code) else (league_fn(str(row.get("homeId"))) or code)
        away_league = code if standings(code) else (league_fn(str(row.get("awayId"))) or code)
        raw[(event_id, "home")] = _side_raw(home.get("games") or [], meetings, str(row.get("homeId")), home_league, True)
        raw[(event_id, "away")] = _side_raw(away.get("games") or [], meetings, str(row.get("awayId")), away_league, False)

    normalized: dict[str, dict[str, float]] = {feature: _minmax({key: value[feature] for key, value in raw.items()}) for feature in WEIGHTS}
    strengths: dict[str, tuple[float, float]] = {}
    for (event_id, side), _ in raw.items():
        total = sum(WEIGHTS[feature] * normalized[feature][(event_id, side)] for feature in WEIGHTS)
        current = list(strengths.get(event_id, (0.0, 0.0)))
        current[0 if side == "home" else 1] = round(total, 4)
        strengths[event_id] = (current[0], current[1])
    return strengths


def adjust_lambdas(lam_home: float, lam_away: float, strength_home: float, strength_away: float, k: float = 1.5) -> tuple[float, float]:
    """Shift each side's expected goals by the normalized strength difference."""
    diff = strength_home - strength_away
    return lam_home * math.exp(k * diff), lam_away * math.exp(-k * diff)
