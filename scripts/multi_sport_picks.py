#!/usr/bin/env python3
"""One lean per game for NBA, NFL and NHL from the free ESPN APIs.

For each team it pulls the last five finished games (points/goals for and
against), then leans:
  winner  - the side with the better net rating, plus home advantage
  total   - Over if the combined expectation beats a typical line, else Under
These are leans from form, not priced edges and not locks.

    python3 scripts/multi_sport_picks.py [--date 2026-12-14] [--sport nba|nfl|nhl]
"""

from __future__ import annotations

import argparse
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from linecraft.espn import _get  # noqa: E402

SPORTS = {
    # clear: minimum net-rating separation before a winner lean is shown at all.
    # total_gap: minimum distance from a typical line before a total lean is shown.
    "nba": {"path": "basketball/nba", "home_edge": 2.5, "typical": 232.0, "unit": "pts", "clear": 4.0, "total_gap": 6.0},
    "nfl": {"path": "football/nfl", "home_edge": 1.5, "typical": 45.0, "unit": "pts", "clear": 3.0, "total_gap": 3.5},
    "nhl": {"path": "hockey/nhl", "home_edge": 0.2, "typical": 6.3, "unit": "goals", "clear": 0.6, "total_gap": 0.9},
}


def _num(value) -> float | None:
    if isinstance(value, dict):
        value = value.get("value")
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def last_five(base: str, team_id: str) -> list[tuple[float, float]]:
    """(scored, conceded) for the last five finished games, newest first."""
    try:
        payload = _get(f"https://site.api.espn.com/apis/site/v2/sports/{base}/teams/{team_id}/schedule")
    except Exception:
        return []
    games = []
    for event in payload.get("events") or []:
        comps = event.get("competitions") or []
        if not comps:
            continue
        comp = comps[0]
        status = (comp.get("status") or {}).get("type") or {}
        if not status.get("completed"):
            continue
        mine = theirs = None
        for side in comp.get("competitors") or []:
            score = _num(side.get("score"))
            if str((side.get("team") or {}).get("id")) == str(team_id):
                mine = score
            else:
                theirs = score
        if mine is None or theirs is None:
            continue
        games.append((str(event.get("date") or ""), mine, theirs))
    games.sort(key=lambda row: row[0], reverse=True)
    return [(mine, theirs) for _, mine, theirs in games[:5]]


def profile(base: str, team_id: str) -> dict:
    games = last_five(base, team_id)
    if not games:
        return {"n": 0, "pf": 0.0, "pa": 0.0, "net": 0.0, "wins": 0}
    n = len(games)
    pf = sum(g[0] for g in games) / n
    pa = sum(g[1] for g in games) / n
    return {"n": n, "pf": pf, "pa": pa, "net": pf - pa, "wins": sum(1 for g in games if g[0] > g[1])}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Multi-sport leans from ESPN form. Read-only.")
    parser.add_argument("--date", default=datetime.now(timezone.utc).date().isoformat())
    parser.add_argument("--sport", choices=sorted(SPORTS), action="append")
    args = parser.parse_args(argv)
    day = args.date.replace("-", "")
    for key in args.sport or ["nba", "nfl", "nhl"]:
        spec = SPORTS[key]
        payload = _get(f"https://site.api.espn.com/apis/site/v2/sports/{spec['path']}/scoreboard?dates={day}")
        events = payload.get("events") or []
        print(f"\n== {key.upper()} ({len(events)} games, {args.date})")
        for event in events:
            comp = (event.get("competitions") or [{}])[0]
            sides = {}
            for side in comp.get("competitors") or []:
                team = side.get("team") or {}
                sides[str(side.get("homeAway"))] = {
                    "id": str(team.get("id") or ""),
                    "name": str(team.get("shortDisplayName") or team.get("displayName") or ""),
                    "record": next((r.get("summary") for r in side.get("records") or [] if r.get("type") == "total"), ""),
                }
            home, away = sides.get("home"), sides.get("away")
            if not home or not away or not home["id"] or not away["id"]:
                continue
            hp = profile(spec["path"], home["id"])
            time.sleep(0.4)
            ap = profile(spec["path"], away["id"])
            time.sleep(0.4)
            if hp["n"] < 3 or ap["n"] < 3:
                print(f"   {home['name']} v {away['name']}: thin form data, skip")
                continue
            h_score = hp["net"] + spec["home_edge"]
            a_score = ap["net"]
            diff = h_score - a_score
            lean = "-" if abs(diff) < spec["clear"] else (home["name"] if diff > 0 else away["name"])
            expected = (hp["pf"] + ap["pa"]) / 2 + (ap["pf"] + hp["pa"]) / 2
            gap = expected - spec["typical"]
            total = "-" if abs(gap) < spec["total_gap"] else ("Over" if gap > 0 else "Under")
            when = str(event.get("date") or "")[11:16]
            print(
                f"   {when}Z {home['name']:<18} v {away['name']:<18} "
                f"| form {hp['wins']}-{hp['n'] - hp['wins']} vs {ap['wins']}-{ap['n'] - ap['wins']} "
                f"| lean {lean:<18} | {total} {spec['typical']:g} (exp {expected:.1f} {spec['unit']}, gap {gap:+.1f})"
            )
    print("\nLeans only: form-based, not a priced edge and not a lock.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
