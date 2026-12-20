#!/usr/bin/env python3
"""Read a booked Sporty share code back and grade every leg.

Sporty keeps the slip server-side, so `GET /api/ng/orders/share/{code}`
returns the full ticket: teams, market, line, odds, kick-off, live score and
a per-leg `isWinning` flag. That means a booked code can be audited exactly,
with no fuzzy team-name matching against ESPN.

Read-only. It never books, stakes, or posts anything.

    python scripts/share_lookup.py Q3SCB0
    python scripts/share_lookup.py Q3SCB0 YT46F9 --json
    python scripts/share_lookup.py --ledger            # every code in tickets.json
    python scripts/share_lookup.py --ledger --import   # refresh legs/verdicts
"""

from __future__ import annotations

import json
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from linecraft.feeds import UA, ssl_context  # noqa: E402

HERE = Path(__file__).resolve().parent
LEDGER = HERE / "tickets.json"
ORIGIN = "https://www.sportybet.com"

# Markets we book, so the read-back can name the pick in plain words.
MARKET_NAMES = {
    "1": "1X2",
    "10": "Double Chance",
    "18": "Total Goals",
    "19": "Home Team Goals",
    "20": "Away Team Goals",
    "68": "1st Half Goals",
}


class ShareError(RuntimeError):
    pass


class ShareBlocked(ShareError):
    """Sporty is throttling this IP. Stop the batch; do not hammer."""


def fetch_share(code: str, region: str = "ng", retries: int = 6) -> dict[str, Any]:
    """Read one booked share code. Returns the raw payload.

    Sporty answers bursts with HTTP 403, so back off progressively.
    """
    code = code.strip().upper()
    if not code:
        raise ShareError("empty share code")
    url = f"{ORIGIN}/api/{region}/orders/share/{code}"
    last: Exception | None = None
    blocked = 0
    for attempt in range(min(retries, 4)):
        req = urllib.request.Request(
            url,
            headers={
                "User-Agent": UA,
                "Accept": "application/json",
                "Current-Country": region.upper(),
                "Origin": ORIGIN,
                "Referer": f"{ORIGIN}/{region}/",
            },
            method="GET",
        )
        try:
            with urllib.request.urlopen(req, timeout=30, context=ssl_context()) as resp:
                payload = json.loads(resp.read().decode())
        except urllib.error.HTTPError as exc:
            if exc.code == 404:
                raise ShareError(f"{code}: not found") from exc
            last = exc
            # 403/429/5xx are throttling, not a bad code: wait and retry.
            if exc.code in (403, 429, 500, 502, 503):
                blocked += 1
                if blocked >= 3 or attempt + 1 >= min(retries, 4):
                    raise ShareBlocked(
                        "Sporty is refusing requests (HTTP 403/429) — IP throttled. "
                        "Wait a few minutes, or use --via=jina."
                    ) from exc
                time.sleep(5.0 * (attempt + 1))
                continue
            raise ShareError(f"{code}: HTTP {exc.code}") from exc
        except urllib.error.URLError as exc:
            last = exc
            time.sleep(3.0 * (attempt + 1))
            continue
        else:
            if str(payload.get("bizCode")) != "10000":
                raise ShareError(f"{code}: {payload.get('message') or payload.get('innerMsg')}")
            return payload
    if blocked:
        raise ShareBlocked(f"{code}: still throttled (HTTP 403/429)") from last
    raise ShareError(f"{code}: network error ({last})")


# XML rendered from the JSON body (Jina's text view) collapses one-element
# arrays into scalars; these keys must always stay lists.
_LIST_KEYS = {"selections", "markets", "outcomes", "bets", "selectedSystems", "gameScore"}


def _xml_to_obj(elem: ET.Element) -> Any:
    children = list(elem)
    if not children:
        return (elem.text or "").strip()
    grouped: dict[str, list[ET.Element]] = {}
    for child in children:
        grouped.setdefault(child.tag, []).append(child)
    out: dict[str, Any] = {}
    for tag, items in grouped.items():
        if len(items) == 1 and tag not in _LIST_KEYS:
            out[tag] = _xml_to_obj(items[0])
            continue
        values = [_xml_to_obj(item) for item in items]
        # The XML view wraps each array in an element named after the array
        # (<outcomes><outcomes>...</outcomes>...</outcomes>); unwrap it.
        if len(values) == 1 and isinstance(values[0], dict) and set(values[0]) == {tag}:
            nested = values[0][tag]
            values = nested if isinstance(nested, list) else [nested]
        out[tag] = values
    return out


def fetch_share_jina(code: str, region: str = "ng") -> dict[str, Any]:
    """Read a share through r.jina.ai when Sporty blocks this IP directly."""
    code = code.strip().upper()
    target = f"{ORIGIN}/api/{region}/orders/share/{code}"
    url = "https://r.jina.ai/" + target
    req = urllib.request.Request(
        url,
        headers={"User-Agent": UA, "Accept": "text/plain", "x-respond-with": "text"},
        method="GET",
    )
    try:
        with urllib.request.urlopen(req, timeout=90, context=ssl_context()) as resp:
            text = resp.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as exc:
        raise ShareError(f"{code}: jina HTTP {exc.code}") from exc
    except urllib.error.URLError as exc:
        raise ShareError(f"{code}: jina network error ({exc.reason})") from exc
    start = text.find("<BaseRsp>")
    if start < 0:
        raise ShareError(f"{code}: jina returned no payload ({text[:80]!r})")
    end = text.find("</BaseRsp>", start)
    body = text[start : end + len("</BaseRsp>")] if end > 0 else text[start:]
    try:
        root = ET.fromstring(body)
    except ET.ParseError as exc:
        raise ShareError(f"{code}: jina payload unreadable ({exc})") from exc
    payload = _xml_to_obj(root)
    if str(payload.get("bizCode")) != "10000":
        raise ShareError(f"{code}: {payload.get('message') or payload.get('innerMsg')}")
    return payload


def _market_for(selection: dict[str, Any], outcome: dict[str, Any]) -> dict[str, Any] | None:
    for market in outcome.get("markets") or []:
        if str(market.get("id")) == str(selection.get("marketId")) and str(
            market.get("specifier") or ""
        ) == str(selection.get("specifier") or ""):
            return market
    return None


def _line(specifier: str | None) -> float | None:
    text = str(specifier or "")
    for part in text.split(";"):
        if part.startswith("total="):
            try:
                return float(part.split("=", 1)[1])
            except ValueError:
                return None
    return None


def _verdict(leg: dict[str, Any]) -> str:
    """win / loss / void / pending, straight from Sporty's own state."""
    status = str(leg.get("match_status") or "")
    if leg.get("is_winning") == 1:
        return "win"
    if status.lower() in {"ended", "finished", "full time"}:
        return "loss"
    if status.lower() in {"cancelled", "canceled", "postponed", "abandoned", "interrupted"}:
        return "void"
    return "pending"


def parse_share(payload: dict[str, Any]) -> dict[str, Any]:
    """Turn the raw share payload into a leg list with a verdict per leg."""
    data = payload.get("data") or {}
    ticket = data.get("ticket") or {}
    selections = ticket.get("selections") or []
    by_event: dict[str, dict[str, Any]] = {}
    for outcome in data.get("outcomes") or []:
        by_event[str(outcome.get("eventId"))] = outcome

    legs: list[dict[str, Any]] = []
    for selection in selections:
        event_id = str(selection.get("eventId"))
        outcome = by_event.get(event_id) or {}
        market = _market_for(selection, outcome) or {}
        pick = None
        for item in market.get("outcomes") or []:
            if str(item.get("id")) == str(selection.get("outcomeId")):
                pick = item
                break
        market_id = str(selection.get("marketId"))
        line = _line(selection.get("specifier"))
        score = outcome.get("setScore")
        try:
            hg, ag = (int(x) for x in str(score).split(":"))
        except (TypeError, ValueError):
            hg = ag = None
        raw_win = (pick or {}).get("isWinning")
        try:
            is_winning = int(str(raw_win))
        except (TypeError, ValueError):
            is_winning = None
        leg = {
            "eventId": event_id,
            "home": outcome.get("homeTeamName") or "",
            "away": outcome.get("awayTeamName") or "",
            "league": (((outcome.get("sport") or {}).get("category") or {}).get("tournament") or {}).get("name") or "",
            "marketId": market_id,
            "market": MARKET_NAMES.get(market_id, market.get("desc") or market_id),
            "specifier": selection.get("specifier") or "",
            "line": line,
            "selection": (pick or {}).get("desc") or "",
            "outcomeId": str(selection.get("outcomeId")),
            "odds": float((pick or {}).get("odds") or 0) or None,
            "kickoffMs": int(outcome.get("estimateStartTime") or 0),
            "match_status": outcome.get("matchStatus") or "",
            "score": [hg, ag] if hg is not None and ag is not None else None,
            "is_winning": is_winning,
            "booking_status": outcome.get("bookingStatus") or "",
        }
        leg["verdict"] = _verdict(leg)
        legs.append(leg)

    return {
        "shareCode": data.get("shareCode") or payload.get("shareCode"),
        "shareURL": data.get("shareURL"),
        "betType": data.get("betType"),
        "createTime": data.get("createTime"),
        "deadline": data.get("deadline"),
        "totalOdds": ticket.get("displayTotalOdds"),
        "legs": legs,
        "unavailable": len(data.get("unavailableOutcomes") or []),
    }


def summarise(ticket: dict[str, Any]) -> dict[str, Any]:
    tally: dict[str, int] = {}
    for leg in ticket["legs"]:
        tally[leg["verdict"]] = tally.get(leg["verdict"], 0) + 1
    settled = tally.get("win", 0) + tally.get("loss", 0)
    if tally.get("loss"):
        state = "LOST"
    elif tally.get("pending"):
        state = "OPEN"
    elif settled:
        state = "WON"
    else:
        state = "VOID"
    ticket["tally"] = tally
    ticket["state"] = state
    return ticket


def print_ticket(ticket: dict[str, Any]) -> None:
    print(f"\n{ticket['shareCode']}  {ticket['state']}  legs={len(ticket['legs'])}  odds={ticket.get('totalOdds')}")
    for leg in ticket["legs"]:
        score = "-".join(str(x) for x in leg["score"]) if leg["score"] else "-"
        mark = {"win": "WON ", "loss": "LOST", "void": "VOID", "pending": "PEND"}[leg["verdict"]]
        pick = leg["selection"] or f"{leg['market']} {leg['specifier']}"
        print(
            f"  {mark} {leg['home'][:22]:<22} {score:>5} {leg['away'][:22]:<22} "
            f"{leg['market'][:18]:<18} {pick[:14]:<14} @{leg['odds']}"
        )
    print(f"  tally: {ticket['tally']}")


def ledger_codes() -> list[str]:
    if not LEDGER.exists():
        return []
    ledger = json.loads(LEDGER.read_text(encoding="utf-8"))
    return [str(t.get("code")) for t in ledger.get("tickets") or [] if t.get("code")]


def leg_short(pick: str, line: float | None) -> tuple[str, float | None]:
    """'Over 1.5' -> ('Over', 1.5); 'Home or Draw' -> ('Home or Draw', None)."""
    text = (pick or "").strip()
    head = text.split(" ")[0]
    if head in {"Over", "Under"} and line is not None:
        return head, line
    return text, None


def write_ledger(tickets: list[dict[str, Any]]) -> None:
    """Upsert reconstructed tickets into tickets.json (keeping prior fields)."""
    from datetime import datetime, timezone

    ledger = json.loads(LEDGER.read_text(encoding="utf-8")) if LEDGER.exists() else {"tickets": []}
    by_code = {str(t.get("code")): t for t in ledger.get("tickets") or []}
    for ticket in tickets:
        code = str(ticket["shareCode"])
        legs = []
        for leg in ticket["legs"]:
            sel, line = leg_short(leg["selection"], leg["line"])
            legs.append([leg["home"], leg["away"], leg["marketId"], sel, line, leg["odds"]])
        created = ticket.get("createTime")
        day = None
        if isinstance(created, (int, float)) or (isinstance(created, str) and created.isdigit()):
            created = int(created)
            if created > 0:
                stamp = created / 1000 if created > 10_000_000_000 else created
                day = datetime.fromtimestamp(stamp, tz=timezone.utc).date().isoformat()
        elif isinstance(created, str) and len(created) >= 10 and created[:4].isdigit():
            day = created[:10]
        entry = by_code.get(code) or {}
        entry.setdefault("code", code)
        if not entry.get("algo"):
            entry["algo"] = "reconstructed"
        if not entry.get("date") and day:
            entry["date"] = day
        # Sporty returns placeholder odds (e.g. 17.0) for settled legs, so an
        # existing ledger's booked odds are kept; only legs we never stored
        # are filled in from the read-back.
        if not entry.get("legs"):
            entry["legs"] = legs
        entry["reconstructed"] = True
        entry["tally"] = ticket.get("tally")
        entry["state"] = ticket.get("state")
        by_code[code] = entry
    ordered = list(by_code.values())
    ordered.sort(key=lambda t: (str(t.get("date") or ""), str(t.get("code") or "")))
    ledger["tickets"] = ordered
    LEDGER.write_text(json.dumps(ledger, indent=1), encoding="utf-8")


def main(argv: list[str]) -> int:
    codes = [a for a in argv if not a.startswith("-")]
    as_json = "--json" in argv
    use_ledger = "--ledger" in argv
    do_import = "--import" in argv
    if use_ledger:
        codes = ledger_codes() + codes
    if not codes:
        print(__doc__)
        return 2

    via = "auto"
    for arg in argv:
        if arg.startswith("--via="):
            via = arg.split("=", 1)[1]

    def load(code: str) -> dict[str, Any]:
        if via == "jina":
            return fetch_share_jina(code)
        try:
            return fetch_share(code, retries=1 if via == "auto" else 4)
        except ShareError as exc:
            if via == "direct":
                raise
            # Direct IP is throttled or blocked: fall back to the reader.
            print(f"{code}: direct failed ({exc}); trying r.jina.ai", file=sys.stderr)
            return fetch_share_jina(code)

    out = []
    for code in dict.fromkeys(codes):
        try:
            ticket = summarise(parse_share(load(code)))
        except ShareError as exc:
            print(f"{code}: {exc}")
            continue
        out.append(ticket)
        if not as_json:
            print_ticket(ticket)
        time.sleep(2.5)

    if do_import and out:
        write_ledger(out)
        print(f"imported {len(out)} tickets into {LEDGER.name}")
    for arg in argv:
        if arg.startswith("--save="):
            path = Path(arg.split("=", 1)[1])
            path.write_text(json.dumps(out, indent=1), encoding="utf-8")
            print(f"saved {len(out)} tickets to {path}")
    if as_json:
        print(json.dumps(out, indent=1))
    if out:
        won = sum(1 for t in out if t["state"] == "WON")
        lost = sum(1 for t in out if t["state"] == "LOST")
        open_ = sum(1 for t in out if t["state"] == "OPEN")
        legs = sum(len(t["legs"]) for t in out)
        leg_wins = sum(t["tally"].get("win", 0) for t in out)
        leg_losses = sum(t["tally"].get("loss", 0) for t in out)
        print(f"\n{len(out)} tickets: {won} won, {lost} lost, {open_} open")
        print(f"{legs} legs: {leg_wins} won, {leg_losses} lost ({leg_wins / max(1, leg_wins + leg_losses):.1%} leg hit rate)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
