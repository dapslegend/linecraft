#!/usr/bin/env python3
"""Book a slip whose combined odds land in a target range (default 100k-500k).

It takes one DNA pick per game, sorts them by win probability (never by odds),
and adds legs until the product reaches the minimum. If the last leg pushes it
past the maximum it swaps in a smaller-odds leg that lands inside the range.
Refuses to book when the range cannot be hit. Share only: never stakes.

    python3 scripts/target_range.py --date 2026-12-15 --min 100000 --max 500000 [--book]
"""

from __future__ import annotations

import argparse
import json
import math
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from linecraft import espn, rating, totals  # noqa: E402
from linecraft.book import book_share  # noqa: E402
from linecraft.config import load_config  # noqa: E402
from linecraft.feeds import pull_games  # noqa: E402

LEAGUES = (
    "eng.1,eng.2,eng.3,eng.4,eng.league_cup,eng.fa,esp.1,esp.2,esp.copa_del_rey,"
    "ita.1,ita.2,ita.coppa_italia,ger.1,ger.2,ger.dfb_pokal,fra.1,fra.2,fra.coupe_de_france,"
    "ned.1,por.1,por.taca,bel.1,tur.1,gre.1,uefa.champions,uefa.europa,uefa.europa_conf,ksa.1,rsa.1,col.1,"
    "den.1,nor.1,swe.1,sui.1,aut.1,pol.1,czech.1,croat.1,rom.1,serb.1,hun.1,bul.1,isr.1,"
    "mex.1,arg.1,bra.1,uru.1,chi.1,per.1,ecu.1,jpn.1,kor.1,aus.1,"
    "fifa.intercontinental,fifa.cwc,fifa.confederations"
)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Book a slip inside an odds range. Never stakes.")
    parser.add_argument("--date", default=datetime.now(timezone.utc).date().isoformat())
    parser.add_argument("--span", type=int, default=0, help="extra days to include after --date")
    parser.add_argument("--leagues", default=LEAGUES)
    parser.add_argument("--min", type=float, default=100_000)
    parser.add_argument("--max", type=float, default=500_000)
    parser.add_argument("--min-p", type=float, default=0.70, help="every leg must be at least this likely")
    parser.add_argument("--all", action="store_true", help="take every qualifying game; ignore the odds target")
    parser.add_argument("--rank", choices=["probability", "goals_first"], default="goals_first", help="how to choose a game's outcome")
    parser.add_argument("--objective", choices=["greedy", "prob_opt"], default="prob_opt", help="prob_opt (default) = exact subset with the highest win probability inside the odds range; greedy = surest legs first")
    parser.add_argument("--split", type=int, default=1, help="book the chosen legs as N separate tickets")
    parser.add_argument("--split-by", choices=["certainty", "market"], default="certainty", help="certainty = SURE vs NOT SO SURE halves; market = round-robin by market type")
    parser.add_argument("--force", help="Override a game's pick, comma list of Team=Selection (e.g. 'Aston Villa=Under 2.5'); the global line policy still applies")
    parser.add_argument("--top", type=int, default=0, help="Keep only the n best-ranked legs after selection")
    parser.add_argument("--tops", default="", help="Book several sizes from the same ranked pool, e.g. 25,15")
    parser.add_argument("--book", action="store_true")
    args = parser.parse_args(argv)
    config = load_config("config.espn.json")
    leagues = [c.strip() for c in args.leagues.split(",") if c.strip()]
    fixtures = espn.pull_fixtures(leagues, args.date, args.span)
    board = pull_games(config)
    # Normalized side strength: form10, goal difference, H2H, tier, table
    # position and urgency, so a League Two side cannot out-rank a top club.
    rows = espn.research_fixtures(fixtures, line=2.5, last_n=10)
    strengths = rating.build_strengths(rows, espn.h2h, lambda team_id: espn.team_league_index().get(team_id, ""))
    force: dict[str, str] = {}
    for item in (args.force or "").split(","):
        if "=" in item:
            team, selection = item.split("=", 1)
            force[totals._norm(team.strip())] = selection.strip()
    _, ready = totals.best_per_game(
        fixtures, board, rank_by=args.rank, min_p=args.min_p, strengths=strengths, force=force or None
    )
    if not ready:
        print("NO_PICKS")
        return 3

    # Respect the configured leg cap (best-ranked legs are first).
    cap = int(config.get("max_legs") or 50)
    if args.top:
        cap = min(cap, args.top)

    if args.objective == "prob_opt":
        if not args.all:
            chosen = totals.optimize_subset(ready, args.min, args.max, cap)
            if not chosen:
                print(f"NO_SUBSET (want {args.min:,.0f}-{args.max:,.0f}); not booking")
                return 4
            chosen.sort(key=lambda row: float(row.get("modelP") or 0), reverse=True)
            product = totals.product_of(chosen)
        else:
            # --all keeps every qualifying game; density order only decides
            # the display/split order.
            def density(row: dict) -> float:
                p = max(float(row.get("modelP") or 1e-9), 1e-9)
                o = max(float(row["odds"]), 1.0001)
                return math.log(p) / math.log(o)

            chosen, product = [], 1.0
            for row in sorted(ready, key=density, reverse=True):
                chosen.append(row)
                product *= float(row["odds"])
    else:
        pool = sorted(ready, key=lambda row: float(row.get("modelP") or 0), reverse=True)
        chosen = []
        product = 1.0
        for row in pool:
            if not args.all and product >= args.min:
                break
            chosen.append(row)
            product *= float(row["odds"])
        if not args.all and product > args.max and chosen:
            base = product / float(chosen.pop()["odds"])
            picked_ids = {r["eventId"] for r in chosen}
            for row in pool:
                if row["eventId"] in picked_ids:
                    continue
                candidate = base * float(row["odds"])
                if args.min <= candidate <= args.max:
                    chosen.append(row)
                    product = candidate
                    break

    if len(chosen) > cap:
        chosen = chosen[:cap]
        product = 1.0
        for row in chosen:
            product *= float(row["odds"])
    for row in chosen:
        print(f"{row['selection']:<24} {row['home'][:22]:<22} v {row['away'][:22]:<22} p={row['modelP']:.2f} @ {row['odds']}")
    all_win = 1.0
    for row in chosen:
        all_win *= float(row.get("modelP") or 0)
    print(f"\nLEGS {len(chosen)} COMBINED {product:,.2f} ALL-WIN {all_win:.4%}")
    if not args.all:
        in_range = (args.min <= product <= args.max) if args.objective == "greedy" else (product >= args.min)
        if not in_range:
            print(f"OUT_OF_RANGE (want {args.min:,.0f}-{args.max:,.0f}); not booking")
            return 4
    if not args.book:
        return 0
    if args.tops:
        tickets = []
        for size in [int(x) for x in args.tops.split(",") if x.strip().isdigit()]:
            group = chosen[:size]
            if not group:
                continue
            prod = chance = 1.0
            for row in group:
                prod *= float(row["odds"])
                chance *= float(row.get("modelP") or 0)
            result = book_share(config, [
                {"eventId": r["eventId"], "marketId": r["marketId"], "specifier": r["specifier"], "outcomeId": r["outcomeId"], "odds": r["odds"]}
                for r in group
            ])
            code = ((result.get("data") or {}).get("shareCode") or result.get("shareCode"))
            tickets.append({
                "ticket": f"BEST {size}",
                "shareCode": code if str(result.get("bizCode")) == "10000" and code else None,
                "bizCode": result.get("bizCode"),
                "n": len(group),
                "combined": round(prod, 2),
                "allWin": f"{chance:.4%}",
            })
        print(json.dumps(tickets, indent=1))
        return 0 if all(t["shareCode"] for t in tickets) else 5
    n = max(1, int(args.split))
    if n > 1:
        # Certainty: the surest half first, the rest second. Market: round-robin
        # so each ticket mixes goals, team goals and double chance.
        if args.split_by == "market":
            buckets: list[list[dict]] = [[] for _ in range(n)]
            order: dict[str, int] = {}
            for row in chosen:
                key = f"{row['marketId']}:{str(row['selection']).split()[0]}"
                buckets[order.setdefault(key, len(order) % n)].append(row)
            labels = [f"MIX {i + 1}" for i in range(n)]
        else:
            # Split as evenly as possible: with two tickets the top half by
            # certainty is SURE and the rest NOT SO SURE; with n tickets no
            # bucket is dropped just because len(legs) is not divisible by n.
            ordered = sorted(chosen, key=lambda r: float(r.get("modelP") or 0), reverse=True)
            base, extra = divmod(len(ordered), n)
            buckets = []
            start = 0
            for i in range(n):
                size = base + (1 if i < extra else 0)
                buckets.append(ordered[start:start + size])
                start += size
            labels = ["SURE", "NOT SO SURE"] + [f"LESS SURE {i}" for i in range(3, n + 1)]
        tickets = []
        for i, group in enumerate(buckets):
            if not group:
                continue
            prod = 1.0
            chance = 1.0
            for row in group:
                prod *= float(row["odds"])
                chance *= float(row.get("modelP") or 0)
            result = book_share(config, [
                {"eventId": r["eventId"], "marketId": r["marketId"], "specifier": r["specifier"], "outcomeId": r["outcomeId"], "odds": r["odds"]}
                for r in group
            ])
            code = ((result.get("data") or {}).get("shareCode") or result.get("shareCode"))
            ok = str(result.get("bizCode")) == "10000" and bool(code)
            tickets.append({
                "ticket": labels[i] if i < len(labels) else f"TICKET {i + 1}",
                "shareCode": code if ok else None,
                "bizCode": result.get("bizCode"),
                "n": len(group),
                "combined": round(prod, 2),
                "allWin": f"{chance:.4%}",
            })
        print(json.dumps(tickets, indent=1))
        return 0 if all(t["shareCode"] for t in tickets) else 5
    result = book_share(config, [
        {"eventId": r["eventId"], "marketId": r["marketId"], "specifier": r["specifier"], "outcomeId": r["outcomeId"], "odds": r["odds"]}
        for r in chosen
    ])
    code = ((result.get("data") or {}).get("shareCode") or result.get("shareCode"))
    ok = str(result.get("bizCode")) == "10000" and bool(code)
    print(json.dumps({"shareCode": code if ok else None, "bizCode": result.get("bizCode"), "message": result.get("message"), "n": len(chosen), "combined": round(product, 2), "stake": False}, indent=1))
    return 0 if ok else 5


if __name__ == "__main__":
    raise SystemExit(main())
