#!/usr/bin/env python3
"""Book one share with all of today's games: soccer plus NBA, NFL and NHL.

Soccer legs come from DNA++ on today's ESPN fixtures. Basketball, football
and hockey legs come from each team's ESPN last five games: the winner lean
(or the totals lean when the winner price is too short), mapped onto the live
Sporty market (winner 219/406, totals 225/18). Share only: this never stakes.

    python3 scripts/book_all.py --date 2026-12-14 [--no-book]
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[0] / "src"))
sys.path.insert(0, str(HERE))

from linecraft import espn, totals  # noqa: E402
from linecraft.book import book_share  # noqa: E402
from linecraft.config import load_config  # noqa: E402
from linecraft.feeds import _get, pull_games, sporty_urls  # noqa: E402
from multi_sport_picks import SPORTS, profile  # noqa: E402

SOCCER_LEAGUES = ["eng.1", "esp.1", "ita.1", "ger.1", "fra.1", "ned.1", "por.1"]
SPORT_KEYS = {"nba": ("sr:sport:2", "219", "225"), "nfl": ("sr:sport:16", "219", "225"), "nhl": ("sr:sport:4", "406", "18")}


def paced_get(url: str):
    payload = _get(url)
    retries = 0
    while isinstance(payload, dict) and str(payload.get("bizCode")) == "19411" and retries < 4:
        retries += 1
        time.sleep(2 * retries)
        payload = _get(url)
    time.sleep(1.0)
    return payload


def sporty_events(sport_id: str, market_ids: list[str]) -> list[dict]:
    """All upcoming Sporty events for one sport, markets merged by (id, specifier)."""
    base = sporty_urls()["upcoming"]
    merged: dict[str, dict] = {}
    for market_id in market_ids:
        for page in range(1, 4):
            payload = paced_get(f"{base}?sportId={sport_id}&marketId={market_id}&pageSize=100&pageNum={page}")
            tours = (payload.get("data") or {}).get("tournaments") or []
            if not tours:
                break
            for tour in tours:
                for event in tour.get("events") or []:
                    event_id = str(event.get("eventId") or "")
                    if not event_id:
                        continue
                    row = merged.setdefault(event_id, {
                        "eventId": event_id,
                        "home": str(event.get("homeTeamName") or ""),
                        "away": str(event.get("awayTeamName") or ""),
                        "tournament": str(tour.get("name") or ""),
                        "markets": [],
                    })
                    keys = {(str(m.get("id")), str(m.get("specifier") or "")) for m in row["markets"]}
                    for market in event.get("markets") or []:
                        key = (str(market.get("id")), str(market.get("specifier") or ""))
                        if key not in keys:
                            row["markets"].append(market)
                            keys.add(key)
    return list(merged.values())


def match_event(events: list[dict], home: str, away: str) -> dict | None:
    """Match by both club names; tolerate a reversed home/away listing."""
    best = None
    for event in events:
        direct = min(
            totals._similar(totals._norm(home), totals._norm(event["home"])),
            totals._similar(totals._norm(away), totals._norm(event["away"])),
        )
        reversed_pair = min(
            totals._similar(totals._norm(home), totals._norm(event["away"])),
            totals._similar(totals._norm(away), totals._norm(event["home"])),
        )
        pair = max(direct, reversed_pair)
        if pair >= 0.8 and (best is None or pair > best[0]):
            best = (pair, event, direct >= reversed_pair)
    if not best:
        return None
    event = dict(best[1])
    if not best[2]:
        event["home"], event["away"] = event["away"], event["home"]
        event["_flipped"] = True
    return event


def outcome(event: dict, market_id: str, wanted: str, line: float | None = None) -> dict | None:
    for market in event["markets"]:
        if str(market.get("id")) != market_id:
            continue
        mline = totals._line(str(market.get("specifier") or ""))
        if line is not None and (mline is None or abs(mline - line) > 0.01):
            continue
        for out in market.get("outcomes") or []:
            desc = str(out.get("desc") or out.get("name") or "").strip()
            if desc.lower() == wanted.lower() or (line is not None and desc.lower().startswith(wanted.lower() + " ")):
                oid = out.get("id") or out.get("outcomeId")
                try:
                    odds = float(out.get("odds"))
                except (TypeError, ValueError):
                    continue
                if oid and odds > 1.0:
                    return {"outcomeId": str(oid), "odds": f"{odds:.2f}", "specifier": str(market.get("specifier") or ""), "desc": desc}
    return None


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Book one share with every game today. Never stakes.")
    parser.add_argument("--date", default=datetime.now(timezone.utc).date().isoformat())
    parser.add_argument("--config", default="config.espn.json")
    parser.add_argument("--no-book", action="store_true")
    args = parser.parse_args(argv)
    config = load_config(args.config)
    selections: list[dict] = []
    notes: list[str] = []

    # 1) Soccer: DNA++ on today's fixtures, bound to the live Sporty grid.
    board = pull_games(config)
    fixtures = espn.pull_fixtures(SOCCER_LEAGUES, args.date, 0)
    _, soccer = totals.dna3_ticket(fixtures, board)
    for row in soccer:
        selections.append({
            "eventId": row["eventId"], "marketId": row["marketId"], "specifier": row["specifier"],
            "outcomeId": row["outcomeId"], "odds": row["odds"],
        })
        notes.append(f"soccer {row['selection']:<22} {row['home']} v {row['away']} @ {row['odds']}")
    print(f"SOCCER {len(soccer)} of {len(fixtures)} fixtures", flush=True)

    # 2) NBA, NFL, NHL: ESPN form lean mapped to the Sporty winner/total market.
    day = args.date.replace("-", "")
    for key in ("nba", "nfl", "nhl"):
        spec = SPORTS[key]
        sport_id, winner_mid, total_mid = SPORT_KEYS[key]
        sporty = sporty_events(sport_id, [winner_mid, total_mid])
        payload = espn._get(f"https://site.api.espn.com/apis/site/v2/sports/{spec['path']}/scoreboard?dates={day}")
        picked = 0
        for event in payload.get("events") or []:
            comp = (event.get("competitions") or [{}])[0]
            sides = {}
            for side in comp.get("competitors") or []:
                team = side.get("team") or {}
                sides[str(side.get("homeAway"))] = {"id": str(team.get("id") or ""), "name": str(team.get("shortDisplayName") or team.get("displayName") or "")}
            home, away = sides.get("home"), sides.get("away")
            if not home or not away or not home["id"] or not away["id"]:
                continue
            hp = profile(spec["path"], home["id"])
            ap = profile(spec["path"], away["id"])
            if hp["n"] < 3 or ap["n"] < 3:
                continue
            home_wins = hp["net"] + spec["home_edge"] >= ap["net"]
            lean = home["name"] if home_wins else away["name"]
            grid = match_event(sporty, home["name"], away["name"])
            if grid is None:
                notes.append(f"{key} {home['name']} v {away['name']}: no Sporty match")
                continue
            want = "Home" if home_wins else "Away"
            if grid.get("_flipped"):
                # Our home team is listed as the away side on Sporty.
                want = "Away" if want == "Home" else "Home"
            pick = outcome(grid, winner_mid, want)
            if pick is None or float(pick["odds"]) < 1.30:
                expected = (hp["pf"] + ap["pa"]) / 2 + (ap["pf"] + hp["pa"]) / 2
                lines = sorted({totals._line(str(m.get("specifier") or "")) for m in grid["markets"]
                                if str(m.get("id")) == total_mid and totals._line(str(m.get("specifier") or "")) is not None})
                if not lines:
                    continue
                nearest = min(lines, key=lambda value: abs(value - expected))
                side = "Over" if expected > nearest else "Under"
                pick = outcome(grid, total_mid, side, nearest)
                if pick is None:
                    continue
            selections.append({
                "eventId": grid["eventId"], "marketId": winner_mid if pick["desc"] in ("Home", "Away") else total_mid,
                "specifier": pick["specifier"], "outcomeId": pick["outcomeId"], "odds": pick["odds"],
            })
            picked += 1
            notes.append(f"{key:<3} {pick['desc']:<10} {grid['home']} v {grid['away']} @ {pick['odds']}")
        print(f"{key.upper()} {picked} selections", flush=True)

    print("\n".join(notes))
    product = 1.0
    for row in selections:
        product *= float(row["odds"])
    print(f"\nLEGS {len(selections)} COMBINED {product:,.2f}")
    if args.no_book:
        print(json.dumps(selections, indent=1))
        return 0
    result = book_share(config, selections)
    code = ((result.get("data") or {}).get("shareCode") or result.get("shareCode"))
    ok = str(result.get("bizCode")) == "10000" and bool(code)
    print(json.dumps({"shareCode": code if ok else None, "bizCode": result.get("bizCode"), "message": result.get("message"), "n": len(selections), "stake": False}, indent=1))
    return 0 if ok else 5


if __name__ == "__main__":
    raise SystemExit(main())
