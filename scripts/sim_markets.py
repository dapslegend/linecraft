#!/usr/bin/env python3
"""Replay every Sporty market through the score states of today's games.

For each upcoming game it walks hypothetical states (0-0, 1-0, 1-1, 2-0 ...),
recomputes each market outcome's chance of still winning from that state with
a Poisson model, and compares it with the live pre-match odds. That answers
"we took Over 1.5, it is 1-0 now - what else could we have taken, and at what
odds?", using only real prices (no invented in-play odds).

    python3 scripts/sim_markets.py [--date 2026-12-15] [--leagues eng.1,eng.2] [--top 3]
"""

from __future__ import annotations

import argparse
import json
import math
import sys
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from linecraft import espn, totals  # noqa: E402
from linecraft.config import load_config  # noqa: E402
from linecraft.feeds import pull_games  # noqa: E402

MAX_GOALS = 8


def poisson(lam: float, k: int) -> float:
    return math.exp(-lam) * lam ** k / math.factorial(k)


def final_probs(lam_h: float, lam_a: float, state: tuple[int, int]) -> dict[str, float]:
    """Probability of each market family from a live state, via joint Poisson."""
    sh, sa = state
    rem_h, rem_a = max(lam_h - sh, 0.05), max(lam_a - sa, 0.05)
    win_h = win_a = draw = 0.0
    btts_yes = 0.0
    dist_h = [poisson(rem_h, k) for k in range(MAX_GOALS + 1)]
    dist_a = [poisson(rem_a, k) for k in range(MAX_GOALS + 1)]
    totals: dict[int, float] = defaultdict(float)
    team_h: dict[int, float] = defaultdict(float)
    team_a: dict[int, float] = defaultdict(float)
    for h, ph in enumerate(dist_h):
        for a, pa in enumerate(dist_a):
            p = ph * pa
            fh, fa = sh + h, sa + a
            if fh > fa:
                win_h += p
            elif fh == fa:
                draw += p
            else:
                win_a += p
            if fh >= 1 and fa >= 1:
                btts_yes += p
            totals[fh + fa] += p
            team_h[fh] += p
            team_a[fa] += p
    return {
        "home": win_h, "draw": draw, "away": win_a,
        "1x": win_h + draw, "12": win_h + win_a, "x2": draw + win_a,
        "btts": btts_yes,
        "totals": totals, "team_h": team_h, "team_a": team_a,
    }


def outcome_prob(desc: str, market_id: str, probs: dict, line: float | None) -> float | None:
    text = desc.strip().lower()
    if market_id == "18" and line is not None:
        if text.startswith("over"):
            return sum(p for t, p in probs["totals"].items() if t > line)
        if text.startswith("under"):
            return sum(p for t, p in probs["totals"].items() if t < line)
    if market_id == "19" and line is not None and text.startswith("over"):
        return sum(g for goals, g in probs["team_h"].items() if goals > line)
    if market_id == "20" and line is not None and text.startswith("over"):
        return sum(g for goals, g in probs["team_a"].items() if goals > line)
    if market_id == "10":
        key = {"home or draw": "1x", "home or away": "12", "draw or away": "x2"}.get(text)
        return probs[key] if key else None
    if market_id == "1":
        key = {"home": "home", "draw": "draw", "away": "away"}.get(text)
        return probs[key] if key else None
    if market_id == "29":
        return probs["btts"] if text.startswith("yes") else 1 - probs["btts"] if text.startswith("no") else None
    return None


def states_for(lam: float) -> list[tuple[int, int]]:
    out = [(0, 0)]
    for total in range(1, 5):
        for sh in range(0, total + 1):
            sa = total - sh
            if sh <= 3 and sa <= 3:
                out.append((sh, sa))
    return out


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Replay all Sporty markets through score states. Read-only.")
    parser.add_argument("--date", default=datetime.now(timezone.utc).date().isoformat())
    parser.add_argument("--leagues", default="")
    parser.add_argument("--top", type=int, default=3, help="alternatives to list per game")
    parser.add_argument("--out", default="sim_report.json")
    parser.add_argument("--markets", default="18,10,19,20,1,29,11", help="Sporty market ids to review")
    args = parser.parse_args(argv)
    config = load_config("config.espn.json")
    config.setdefault("markets", {})["Football"] = [m.strip() for m in args.markets.split(",") if m.strip()]
    leagues = [c.strip() for c in args.leagues.split(",")] if args.leagues else list(config["espn"]["leagues"])
    fixtures = espn.pull_fixtures(leagues, args.date, 0)
    board = pull_games(config)
    researched = espn.research_fixtures(fixtures, line=2.5, last_n=10)

    save_counter: Counter = Counter()
    save_odds: dict[str, list[float]] = defaultdict(list)
    report = []
    for row in researched:
        home, away = row["home_stats"], row["away_stats"]
        if int(home.get("n") or 0) < 4 or int(away.get("n") or 0) < 4:
            continue
        grid = None
        hn, an = totals._norm(row["home"]), totals._norm(row["away"])
        for fixture in board:
            if str(fixture.get("sport") or "Football").casefold() != "football":
                continue
            if min(totals._similar(hn, totals._norm(fixture.get("home"))), totals._similar(an, totals._norm(fixture.get("away")))) >= 0.82:
                grid = fixture
                break
        if grid is None:
            continue
        lam_h = (float(home["gfa"]) + float(away["gaa"])) / 2
        lam_a = (float(away["gfa"]) + float(home["gaa"])) / 2

        # Every offered outcome once, with live odds.
        outcomes = []
        for market in grid.get("markets") or []:
            mid = str(market.get("id"))
            line = totals._line(str(market.get("specifier") or ""))
            for out in market.get("outcomes") or []:
                try:
                    odds = float(out.get("odds"))
                except (TypeError, ValueError):
                    continue
                desc = str(out.get("desc") or out.get("name") or "")
                if odds <= 1.0:
                    continue
                outcomes.append({"market": mid, "line": line, "desc": desc, "odds": odds})

        primary = max(
            ((outcome_prob(o["desc"], o["market"], final_probs(lam_h, lam_a, (0, 0)), o["line"]) or 0) * o["odds"], o)
            for o in outcomes
        )[1] if outcomes else None
        if primary is None:
            continue

        rows = []
        for state in states_for(lam_h + lam_a):
            probs = final_probs(lam_h, lam_a, state)
            p_primary = outcome_prob(primary["desc"], primary["market"], probs, primary["line"])
            if p_primary is None or p_primary >= 0.5:
                continue
            ranked = []
            for o in outcomes:
                if o is primary or o["desc"] == primary["desc"]:
                    continue
                p = outcome_prob(o["desc"], o["market"], probs, o["line"])
                if p is None or p < 0.55:
                    continue
                ranked.append({"desc": o["desc"], "market": o["market"], "line": o["line"], "odds": o["odds"], "p": round(p, 3), "score": round(p * o["odds"], 3)})
            ranked.sort(key=lambda r: -r["score"])
            if not ranked:
                continue
            best = ranked[0]
            key = f"{best['market']}:{best['desc']}"
            save_counter[key] += 1
            save_odds[key].append(best["odds"])
            rows.append({"state": f"{state[0]}-{state[1]}", "primary": primary["desc"], "p_primary": round(p_primary, 3), "best": best, "top": ranked[: args.top]})
        if rows:
            report.append({"game": f"{row['home']} v {row['away']}", "primary": primary["desc"], "primary_odds": primary["odds"], "risk_states": rows})

    summary = [
        {"market": key, "count": count, "avg_odds": round(sum(save_odds[key]) / len(save_odds[key]), 2)}
        for key, count in save_counter.most_common()
    ]
    Path(args.out).write_text(json.dumps({"summary": summary, "games": report}, indent=1), encoding="utf-8")
    print(f"GAMES {len(report)}  OUTCOME {args.out}")
    for row in summary[:12]:
        print(f"  save {row['market']:<24} x{row['count']:<3} avg odds {row['avg_odds']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
