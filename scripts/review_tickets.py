#!/usr/bin/env python3
"""Grade every booked ticket leg against ESPN results and find what works.

Reads tickets.json (one entry per booked share code), pulls final scoreboards
from ESPN for each ticket date, grades Over/Under totals, team-goals and
double-chance legs, then reports win rates by algorithm, market and line.
Saves review_report.json next to the repo root. Read-only: it never books.

    python3 scripts/review_tickets.py
"""

from __future__ import annotations

import json
import sys
import time
from collections import defaultdict
from datetime import date, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from linecraft.espn import BASE, EspnError, _get  # noqa: E402
from linecraft.totals import _norm, _similar  # noqa: E402

LEAGUES = [
    "eng.1", "eng.2", "eng.3", "eng.4", "eng.league_cup", "eng.fa",
    "esp.1", "esp.2", "esp.copa_del_rey", "ita.1", "ita.2", "ita.coppa_italia",
    "ger.1", "ger.2", "fra.1", "fra.2", "ned.1", "por.1", "bel.1", "tur.1",
    "gre.1", "ksa.1", "rsa.1", "jpn.1", "col.1", "sco.1", "sui.1", "aut.1",
    "den.1", "pol.1", "mex.1", "arg.1", "bra.1", "usa.1",
]
HERE = Path(__file__).resolve().parent
OUT = HERE.parent / "review_report.json"


def scoreboards(day: str) -> list[dict]:
    """Final scores for the seven important leagues on one date."""
    events: list[dict] = []
    for code in LEAGUES:
        url = f"{BASE}/{code}/scoreboard?dates={day.replace('-', '')}"
        try:
            payload = _get(url)
        except EspnError:
            time.sleep(1)
            continue
        for event in payload.get("events") or []:
            comps = event.get("competitions") or []
            if not comps:
                continue
            comp = comps[0]
            status = (comp.get("status") or {}).get("type") or {}
            sides = {}
            for side in comp.get("competitors") or []:
                score = side.get("score")
                if isinstance(score, dict):
                    score = score.get("value")
                try:
                    score = int(float(score))
                except (TypeError, ValueError):
                    score = None
                sides[str(side.get("homeAway"))] = {
                    "name": (side.get("team") or {}).get("displayName") or "",
                    "goals": score,
                }
            if "home" in sides and "away" in sides:
                events.append({
                    "home": sides["home"]["name"],
                    "away": sides["away"]["name"],
                    "hg": sides["home"]["goals"],
                    "ag": sides["away"]["goals"],
                    "finished": bool(status.get("completed")),
                    "status": status.get("name", ""),
                })
        time.sleep(1)
    return events


def find(events: list[dict], home: str, away: str) -> dict | None:
    best = None
    for event in events:
        pair = min(_similar(_norm(home), _norm(event["home"])), _similar(_norm(away), _norm(event["away"])))
        if pair >= 0.8 and (best is None or pair > best[0]):
            best = (pair, event)
    return best[1] if best else None


def grade(leg: list, event: dict | None) -> str:
    if event is None:
        return "unmatched"
    if not event["finished"] or event["hg"] is None or event["ag"] is None:
        return "pending"
    hg, ag = event["hg"], event["ag"]
    total = hg + ag
    market, selection, line = str(leg[2]), str(leg[3]).lower(), leg[4]
    if market == "68":
        # First-half lines need the half-time score, which the final
        # scoreboard does not carry. Say so instead of guessing.
        return "ungraded_half"
    if market == "18":
        if line is not None and total == line:
            return "push"
        if selection.startswith("over"):
            return "win" if total > line else "loss"
        return "win" if total < line else "loss"
    if market == "19":
        if hg == line:
            return "push"
        return "win" if hg > line else "loss"
    if market == "20":
        if ag == line:
            return "push"
        return "win" if ag > line else "loss"
    if market == "10":
        if selection == "home or draw":
            return "win" if hg >= ag else "loss"
        if selection == "draw or away":
            return "win" if ag >= hg else "loss"
        if selection == "home or away":
            return "win" if hg != ag else "loss"
    return "unknown"


def rate(bucket: dict) -> float | None:
    decided = bucket["win"] + bucket["loss"]
    return round(bucket["win"] / decided, 3) if decided else None


def main() -> int:
    ledger = json.loads((HERE / "tickets.json").read_text(encoding="utf-8"))
    cache: dict[str, list[dict]] = {}
    by_algo: dict[str, dict] = defaultdict(lambda: defaultdict(int))
    by_market: dict[str, dict] = defaultdict(lambda: defaultdict(int))
    tickets_out = []
    for ticket in ledger["tickets"]:
        day = str(ticket["date"])
        # A ticket can span several matchdays; default to the day and the next.
        days = [str(x) for x in (ticket.get("dates") or [])]
        if not days:
            days = [day, (date.fromisoformat(day) + timedelta(days=1)).isoformat()]
        events: list[dict] = []
        for stamp in days:
            if stamp not in cache:
                cache[stamp] = scoreboards(stamp)
            events += cache[stamp]
        tally: dict[str, int] = defaultdict(int)
        legs_out = []
        for leg in ticket["legs"]:
            event = find(events, str(leg[0]), str(leg[1]))
            verdict = grade(leg, event)
            tally[verdict] += 1
            market = str(leg[2])
            key = f"{market} {leg[3]} {leg[4]:g}" if leg[4] is not None else f"{market} {leg[3]}"
            by_market[key][verdict] += 1
            by_algo[str(ticket["algo"])][verdict] += 1
            legs_out.append({
                "home": leg[0], "away": leg[1], "market": market, "selection": leg[3],
                "line": leg[4], "odds": leg[5], "verdict": verdict,
                "score": None if event is None else [event["hg"], event["ag"]],
            })
        tickets_out.append({"code": ticket["code"], "algo": ticket["algo"], "date": day, "tally": dict(tally), "legs": legs_out})
    def full(bucket: dict) -> dict:
        out = {key: int(bucket.get(key, 0)) for key in ("win", "loss", "push", "pending", "unmatched", "unknown")}
        out["win_rate"] = rate(bucket)
        return out

    report = {
        "tickets": tickets_out,
        "by_algo": {k: full(v) for k, v in by_algo.items()},
        "by_market": {k: full(v) for k, v in by_market.items()},
    }
    OUT.write_text(json.dumps(report, indent=1), encoding="utf-8")
    print(f"{'ALGO':<10} {'W':>3} {'L':>3} {'PUSH':>5} {'PEND':>5} {'UNM':>4}  rate")
    for algo, stats in sorted(report["by_algo"].items()):
        print(f"{algo:<10} {stats['win']:>3} {stats['loss']:>3} {stats['push']:>5} {stats['pending']:>5} {stats['unmatched']:>4}  {stats['win_rate']}")
    print(f"\n{'MARKET':<26} {'W':>3} {'L':>3} {'PUSH':>5} {'PEND':>5}  rate")
    for key, stats in sorted(report["by_market"].items(), key=lambda kv: -((kv[1]["win"] + kv[1]["loss"]))):
        print(f"{key:<26} {stats['win']:>3} {stats['loss']:>3} {stats['push']:>5} {stats['pending']:>5}  {stats['win_rate']}")
    print(f"\nsaved {OUT.name}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
