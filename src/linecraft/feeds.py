"""Pull upcoming games from Sporty, 1xBet, or a generic JSON feed.

This module only reads public lines. It does not place a stake.
"""

from __future__ import annotations

import json
import os
import ssl
import time
import urllib.error
import urllib.request
from typing import Any

UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/128.0.0.0 Safari/537.36"
)


class FeedError(RuntimeError):
    pass


def ssl_context() -> ssl.SSLContext:
    """Prefer certifi's CA bundle when the host has no system roots."""
    try:
        import certifi

        return ssl.create_default_context(cafile=certifi.where())
    except Exception:
        return ssl.create_default_context()


def _via() -> str:
    """How to reach Sporty: auto (direct, then r.jina.ai), direct, or jina."""
    value = os.environ.get("SPORTY_VIA", "auto").strip().lower()
    return value if value in {"auto", "direct", "jina"} else "auto"


def _get_jina(url: str, timeout: int = 90) -> Any:
    """Fetch a GET feed through r.jina.ai when this IP is geo-blocked.

    Jina returns the upstream body as text; Sporty answers JSON, so parse it.
    Only GET feeds go through here -- booking is a POST and is never proxied.
    """
    last: Exception | None = None
    for attempt in range(3):
        req = urllib.request.Request(
            "https://r.jina.ai/" + url,
            headers={"User-Agent": UA, "Accept": "text/plain", "x-respond-with": "text"},
            method="GET",
        )
        try:
            with urllib.request.urlopen(req, timeout=timeout, context=ssl_context()) as resp:
                text = resp.read().decode("utf-8", "replace")
            try:
                return json.loads(text)
            except json.JSONDecodeError as exc:
                raise FeedError(f"jina returned non-JSON for {url}") from exc
        except urllib.error.HTTPError as exc:
            last = exc
            if exc.code in (429, 500, 502, 503, 504) and attempt < 2:
                time.sleep(4.0 * (attempt + 1))
                continue
            raise FeedError(f"jina HTTP {exc.code} for {url}") from exc
        except urllib.error.URLError as exc:
            last = exc
            if attempt < 2:
                time.sleep(3.0 * (attempt + 1))
                continue
            raise FeedError(f"jina network error for {url}: {exc.reason}") from exc
    raise FeedError(f"jina failed for {url}: {last}")


def _get(url: str, timeout: int = 40) -> Any:
    if not url:
        raise FeedError("feed URL is empty")
    via = _via()
    if via == "jina":
        return _get_jina(url, timeout)
    origin = os.environ.get("SPORTY_ORIGIN", "https://www.sportybet.com").rstrip("/")
    region = (os.environ.get("SPORTY_REGION", "ng").strip().lower() or "ng")
    last: Exception | None = None
    for attempt in range(3):
        req = urllib.request.Request(
            url,
            headers={
                "User-Agent": UA,
                "Accept": "application/json, text/plain, */*",
                "Current-Country": region.upper(),
                "Origin": origin,
                "Referer": origin + f"/{region}/",
            },
            method="GET",
        )
        try:
            with urllib.request.urlopen(req, timeout=timeout, context=ssl_context()) as resp:
                return json.loads(resp.read().decode())
        except urllib.error.HTTPError as exc:
            last = exc
            # Sporty answers bursts with 403 (not just 429); pace and retry.
            if exc.code in (403, 429, 500, 502, 503):
                time.sleep(3.0 * (attempt + 1))
                continue
            raise FeedError(f"HTTP {exc.code} for {url}") from exc
        except urllib.error.URLError as exc:
            last = exc
            time.sleep(2.0 * (attempt + 1))
    if via == "auto":
        # Direct access is blocked from this IP; the public reader still sees
        # the same public GET feed. If Jina fails too, report the direct error.
        try:
            return _get_jina(url, timeout)
        except FeedError:
            pass
    raise FeedError(f"network error for {url}: {getattr(last, 'reason', last)}")


def sporty_urls() -> dict[str, str]:
    origin = os.environ.get("SPORTY_ORIGIN", "https://www.sportybet.com").rstrip("/")
    region = (os.environ.get("SPORTY_REGION", "ng").strip().lower() or "ng")
    return {
        "upcoming": os.environ.get(
            "SPORTY_UPCOMING_URL", f"{origin}/api/{region}/factsCenter/pcUpcomingEvents"
        ),
        "event": os.environ.get("SPORTY_EVENT_URL", f"{origin}/api/{region}/factsCenter/event"),
        "sports": os.environ.get("SPORTY_SPORTS_URL", f"{origin}/api/{region}/factsCenter/sportList"),
        "share": os.environ.get("SPORTY_SHARE_URL", f"{origin}/api/{region}/orders/share"),
    }


def pull_sporty(config: dict[str, Any]) -> list[dict[str, Any]]:
    """Pull every configured sport page. Returns normalised fixtures, not bets."""
    urls = sporty_urls()
    sports_payload = _get(urls["sports"])
    time.sleep(1.0)
    listed = {
        str(row.get("name") or ""): str(row.get("id") or "")
        for row in (sports_payload.get("data") or [])
        if isinstance(row, dict)
    }
    pages = config.get("pages") or {}
    markets = config.get("markets") or {}
    fixtures: dict[str, dict[str, Any]] = {}
    for sport in config.get("sports") or []:
        sid = listed.get(str(sport))
        if not sid:
            continue
        for market_id in markets.get(sport) or ["1"]:
            page_count = int(pages.get(sport) or 1)
            for page in range(1, page_count + 1):
                url = (
                    f"{urls['upcoming']}?sportId={sid}&marketId={market_id}"
                    f"&pageSize=100&pageNum={page}"
                )
                payload = _get(url)
                # Sporty rate-limits bursts (bizCode 19411); pace and back off.
                retries = 0
                while isinstance(payload, dict) and str(payload.get("bizCode")) == "19411" and retries < 4:
                    retries += 1
                    time.sleep(2 * retries)
                    payload = _get(url)
                time.sleep(1.0)
                tours = ((payload.get("data") or {}).get("tournaments") or [])
                if not tours:
                    break
                for tour in tours:
                    if not isinstance(tour, dict):
                        continue
                    for event in tour.get("events") or []:
                        if not isinstance(event, dict):
                            continue
                        event_id = str(event.get("eventId") or "")
                        if not event_id:
                            continue
                        row = fixtures.get(event_id)
                        if row is None:
                            row = {
                                "provider": "sporty",
                                "eventId": event_id,
                                "sport": sport,
                                "home": str(event.get("homeTeamName") or ""),
                                "away": str(event.get("awayTeamName") or ""),
                                "tournament": str(tour.get("name") or ""),
                                "startMs": int(event.get("estimateStartTime") or 0),
                                "marketId": str(market_id),
                                "markets": [],
                            }
                            fixtures[event_id] = row
                        # The same event appears once per requested market; merge.
                        # Key must include the specifier: one market id (e.g. 18)
                        # carries many lines (total=0.5 ... total=5.5).
                        def _key(m: dict) -> tuple[str, str]:
                            return (
                                str(m.get("id") or m.get("marketId") or ""),
                                str(m.get("specifier") or ""),
                            )

                        existing_keys = {_key(m) for m in row["markets"] if isinstance(m, dict)}
                        for market in event.get("markets") or []:
                            if isinstance(market, dict) and _key(market) not in existing_keys:
                                row["markets"].append(market)
                                existing_keys.add(_key(market))
    return list(fixtures.values())


def pull_1xbet(config: dict[str, Any]) -> list[dict[str, Any]]:
    """Pull the 1xBet line feed. Share is refused unless ONEXBET_SHARE_URL is set."""
    url = os.environ.get("ONEXBET_LINE_URL", "")
    if not url:
        raise FeedError("ONEXBET_LINE_URL is empty")
    sports = {name.casefold() for name in (config.get("sports") or [])}
    payload = _get(url)
    rows = payload.get("Value") if isinstance(payload, dict) else payload
    if not isinstance(rows, list):
        raise FeedError("1xbet feed did not return a list")
    fixtures = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        sport = str(row.get("SN") or row.get("sport") or "")
        if sports and sport.casefold() not in sports and sport:
            continue
        event_id = str(row.get("CI") or row.get("I") or row.get("id") or "")
        if not event_id:
            continue
        fixtures.append(
            {
                "provider": "1xbet",
                "eventId": event_id,
                "sport": sport or "Unknown",
                "home": str(row.get("O1") or row.get("home") or ""),
                "away": str(row.get("O2") or row.get("away") or ""),
                "tournament": str(row.get("L") or row.get("league") or ""),
                "startMs": int(row.get("S") or row.get("start") or 0) * (1000 if int(row.get("S") or 0) < 10_000_000_000 else 1),
                "marketId": "1",
                "markets": row.get("E") or row.get("markets") or [],
            }
        )
    return fixtures


def pull_generic(config: dict[str, Any]) -> list[dict[str, Any]]:
    """Pull a caller-mapped JSON feed. Expects a list of event objects."""
    url = os.environ.get("GENERIC_EVENTS_URL", "")
    payload = _get(url)
    rows = payload.get("events") if isinstance(payload, dict) else payload
    if not isinstance(rows, list):
        raise FeedError("generic feed must be a list or an object with events")
    fixtures = []
    for row in rows:
        if not isinstance(row, dict) or not row.get("eventId"):
            continue
        fixtures.append(
            {
                "provider": "generic",
                "eventId": str(row.get("eventId")),
                "sport": str(row.get("sport") or "Unknown"),
                "home": str(row.get("home") or ""),
                "away": str(row.get("away") or ""),
                "tournament": str(row.get("tournament") or ""),
                "startMs": int(row.get("startMs") or 0),
                "marketId": str(row.get("marketId") or "1"),
                "markets": row.get("markets") or [],
            }
        )
    return fixtures


def pull_games(config: dict[str, Any]) -> list[dict[str, Any]]:
    """Pull all games for the provider named in config. Default is sporty."""
    provider = str(config.get("provider") or os.environ.get("LINECRAFT_PROVIDER") or "sporty").casefold()
    if provider in {"sporty", "sportybet"}:
        return pull_sporty(config)
    if provider in {"1xbet", "onexbet", "1x"}:
        return pull_1xbet(config)
    if provider in {"generic", "any", "custom"}:
        return pull_generic(config)
    raise FeedError(f"unknown provider: {provider}")
