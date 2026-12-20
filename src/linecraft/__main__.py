"""Pull the configured book, research form, and share. Never stake.

Sporty supplies the live grid and the share code. Research is either ESPN
last-five goals form (Over/Under only) or Grok web research, per config.
"""

from __future__ import annotations

import argparse
import json
import sys

from linecraft import totals
from linecraft.book import BookError, assert_share_only, book_share
from linecraft.config import load_config
from linecraft.feeds import FeedError, pull_games
from linecraft.grok import GrokError, think


def _side(desc: str) -> str:
    text = (desc or "").strip().lower()
    for token in ("over", "under", "home", "away", "draw"):
        if text == token or text.startswith(token + " "):
            return token
    return text


def _line(spec: str):
    try:
        return float(str(spec).split("=", 1)[1])
    except (IndexError, ValueError):
        return None


def match_keep(keep: dict, fixture: dict) -> dict | None:
    """Copy the live grid outcome. A text pick with no outcome id is not booked."""
    want = _side(str(keep.get("selection") or ""))
    if not want:
        return None
    want_line = _line(str(keep.get("specifier") or ""))
    if want_line is None:
        found = __import__("re").search(r"(\d+\.5)", str(keep.get("selection") or ""))
        want_line = float(found.group(1)) if found else None
    for market in fixture.get("markets") or []:
        if not isinstance(market, dict):
            continue
        mid = str(market.get("id") or market.get("marketId") or fixture.get("marketId") or "")
        spec = str(market.get("specifier") or "")
        line = _line(spec)
        if want_line is not None and line is not None and abs(line - want_line) > 0.01:
            continue
        # Global policy: no 1st-half market 68, Under only 2.5, total Over
        # only 1.5, team goals Over 1.5 only.
        if not totals.selection_allowed(mid, want, line if line is not None else want_line):
            continue
        for outcome in market.get("outcomes") or []:
            if not isinstance(outcome, dict):
                continue
            if _side(str(outcome.get("desc") or outcome.get("name") or "")) != want:
                continue
            oid = outcome.get("id") or outcome.get("outcomeId")
            if not oid or not mid:
                continue
            try:
                odds = float(outcome.get("odds"))
            except (TypeError, ValueError):
                continue
            if odds < totals.MIN_ODDS:
                continue
            return {
                "eventId": fixture.get("eventId"),
                "marketId": mid,
                "specifier": spec,
                "outcomeId": str(oid),
                "odds": f"{odds:.2f}",
            }
    if keep.get("eventId") and keep.get("outcomeId") and keep.get("marketId") and keep.get("odds"):
        try:
            raw_odds = float(keep["odds"])
        except (TypeError, ValueError):
            return None
        if raw_odds < totals.MIN_ODDS:
            return None
        raw_line = want_line
        if raw_line is None:
            found = __import__("re").search(r"(\d+\.5)", str(keep.get("selection") or ""))
            raw_line = float(found.group(1)) if found else None
        if not totals.selection_allowed(str(keep["marketId"]), want, raw_line):
            return None
        return {
            "eventId": keep["eventId"],
            "marketId": str(keep["marketId"]),
            "specifier": str(keep.get("specifier") or ""),
            "outcomeId": str(keep["outcomeId"]),
            "odds": f"{raw_odds:.2f}",
        }
    return None


def selections_from_keeps(keeps: list[dict], fixtures: list[dict] | None = None) -> list[dict]:
    """A share needs a grid outcome id. Research text alone is not enough."""
    by_id = {str(row.get("eventId")): row for row in (fixtures or []) if row.get("eventId")}
    ready = []
    seen = set()
    for row in keeps:
        event_id = str(row.get("eventId") or "")
        if not event_id or event_id in seen:
            continue
        matched = match_keep(row, by_id.get(event_id) or {"eventId": event_id, "markets": []})
        if matched is None:
            continue
        seen.add(event_id)
        ready.append(matched)
    return ready


def _espn_ready(config: dict, board: list[dict], args) -> tuple[list[dict], list[dict]]:
    """Research Over/Under goals from ESPN form, then bind Sporty grid ids."""
    from linecraft import espn, totals

    settings = dict(config.get("espn") or {})
    if not settings.get("enabled", True):
        return [], []
    leagues = args.leagues.split(",") if args.leagues else list(settings.get("leagues") or espn.DEFAULT_LEAGUES)
    leagues = [code.strip() for code in leagues if code.strip()]
    day = args.date or str(settings.get("day") or "") or None
    span = int(args.span if args.span is not None else (settings.get("span") if settings.get("span") is not None else 1))
    line = float(args.line if args.line is not None else settings.get("line") or 2.5)
    last_n = int(settings.get("last_n") or 5)
    edge = args.edge or bool(settings.get("edge", False))
    target = float(args.target_odds if args.target_odds is not None else settings.get("target_odds") or 0)
    technique = str(args.technique or settings.get("technique") or "hitcount").casefold()
    cap = int(config.get("max_legs") or 10)
    fixtures = espn.pull_fixtures(leagues, day, span)
    print(f"ESPN_FIXTURES {len(fixtures)} leagues={len(leagues)} technique={technique} target={target:g}", flush=True)
    if technique == "dna3":
        keeps, ready = totals.dna3_ticket(fixtures, board)
    elif technique == "dna2":
        keeps, ready = totals.dna2_ticket(fixtures, board)
    elif technique == "dna":
        keeps, ready = totals.dna_ticket(fixtures, board)
    elif technique == "mixed":
        keeps, ready = totals.mixed_ticket(fixtures, board)
    elif technique == "per-game":
        keeps, ready = totals.best_per_game(fixtures, board)
    elif technique == "disciplined":
        keeps, ready = totals.disciplined_picks(
            fixtures, board,
            min_edge=float(settings.get("min_edge") or 0.25),
            min_hit_rate=float(settings.get("min_hit_rate") or 0.6),
            max_picks=int(settings.get("max_picks") or 8),
        )
    elif technique == "h2h":
        keeps, ready = totals.h2h_ticket(fixtures, board, target=target or 1000, cap=cap)
    elif technique == "poisson":
        keeps, ready = totals.poisson_picks(fixtures, board, target=target or 1000, cap=cap)
    else:
        if target > 0:
            keeps = totals.research_target(fixtures, last_n=last_n)
        elif edge:
            keeps = totals.research_edge(fixtures, last_n=last_n, max_picks=int(settings.get("max_picks") or 5))
        else:
            keeps = totals.research(fixtures, line=line, last_n=last_n)
        print(f"ESPN_PICKS {len(keeps)}", flush=True)
        ready = totals.attach_grid(keeps, board)
        print(f"GRID_MATCHED {len(ready)}", flush=True)
        if target > 0:
            ready = totals.select_target(ready, target, cap)
    sure_legs = int(args.sure_legs if args.sure_legs is not None else settings.get("sure_legs") or 0)
    if sure_legs > 0:
        before = len(ready)
        keeps, ready = totals.sure_subset(keeps, ready, sure_legs)
        print(f"SURE_LEGS {len(ready)} of {before}", flush=True)
    if args.h2h_extra or bool(settings.get("h2h_extra", False)):
        used = {str(row.get("espnEventId") or "") for row in ready}
        hkeep, hready = totals.h2h_extra(fixtures, board, exclude_ids=used)
        if hready is not None:
            keeps.append(hkeep)
            ready.append(hready)
            print(f"H2H_EXTRA {hready['selection']} {hready['home']} v {hready['away']} @ {hready['odds']}", flush=True)
    product = 1.0
    for row in ready:
        product *= float(row["odds"])
    print(f"TARGET_ODDS target={target:g} achieved={product:.2f} legs={len(ready)}", flush=True)
    return keeps, ready


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Linecraft share-only booker. Does not stake.")
    parser.add_argument("--config", default="", help="Path to config JSON. Defaults from LINECRAFT_CONFIG.")
    parser.add_argument("--pull-only", action="store_true", help="Print the Sporty fixture board and exit.")
    parser.add_argument("--no-book", action="store_true", help="Research, but do not post a share code.")
    parser.add_argument("--research", choices=["espn", "grok"], default=None, help="Override config research mode.")
    parser.add_argument("--date", help="ESPN matchday YYYY-MM-DD (default today).")
    parser.add_argument("--span", type=int, help="Days ahead to include from --date (default 1).")
    parser.add_argument("--line", type=float, help="Totals line, e.g. 2.5 (default from config).")
    parser.add_argument("--leagues", help="Comma-separated ESPN league codes, or use config good leagues.")
    parser.add_argument("--edge", action="store_true", help="Few high-edge picks: Under 2.5 only, highest supported Over line.")
    parser.add_argument("--target-odds", type=float, help="Build the fewest high-line legs whose odds clear this product (e.g. 1000).")
    parser.add_argument("--technique", choices=["hitcount", "poisson", "h2h", "disciplined", "per-game", "mixed", "dna", "dna2", "dna3"], help="Over/Under research technique.")
    parser.add_argument("--h2h-extra", action="store_true", help="Add one extra leg judged on head-to-head meetings, not last-five form.")
    parser.add_argument("--sure-legs", type=int, help="From a per-game board, keep only the n highest-probability legs.")
    args = parser.parse_args(argv)
    try:
        config = load_config(args.config or None)
        assert_share_only(config)
    except (OSError, ValueError, json.JSONDecodeError, BookError) as exc:
        print(f"CONFIG_FAIL {exc}", file=sys.stderr)
        return 2
    research = args.research or str(config.get("research") or "grok").casefold()
    try:
        board = pull_games(config)
    except FeedError as exc:
        print(f"FEED_FAIL {exc}", file=sys.stderr)
        return 3
    board = board[: int(config.get("max_board") or 24)]
    print(f"BOARD {len(board)} provider={config.get('provider')}", flush=True)
    if args.pull_only:
        print(json.dumps(board, indent=2))
        return 0
    if research == "espn":
        try:
            keeps, ready = _espn_ready(config, board, args)
        except (ValueError, TypeError) as exc:
            print(f"ESPN_FAIL {exc}", file=sys.stderr)
            return 4
    else:
        try:
            keeps = think(board, config)
        except (GrokError, json.JSONDecodeError) as exc:
            print(f"GROK_FAIL {exc}", file=sys.stderr)
            return 4
        ready = selections_from_keeps(keeps, board)
    print(f"KEEPS {len(keeps)}", flush=True)
    cap = int(config.get("max_legs") or 50)
    ready = ready[:cap]
    if args.no_book or not ready:
        print(json.dumps({"keeps": keeps, "selections": ready, "booked": False, "stake": False}, indent=2))
        return 0
    try:
        result = book_share(config, ready)
    except BookError as exc:
        print(f"BOOK_FAIL {exc}", file=sys.stderr)
        return 5
    code = ((result.get("data") or {}).get("shareCode") or result.get("shareCode"))
    ok = str(result.get("bizCode")) == "10000" and bool(code)
    print(json.dumps({
        "shareCode": code if ok else None,
        "bizCode": result.get("bizCode"),
        "message": result.get("message"),
        "n": len(ready),
        "stake": False,
        "notSure": True,
    }, indent=2))
    return 0 if ok else 5


if __name__ == "__main__":
    raise SystemExit(main())
