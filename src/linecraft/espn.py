"""ESPN form research for over/under goals.

Reads only public ESPN soccer endpoints. It sources each team's last five
finished games (form and goals for/against) so a totals pick is backed by
numbers instead of a web-search narrative. It never stakes and never books.

Sporty remains the bookmaker: its grid supplies outcome ids and odds, and
book_share posts the share code. ESPN is research only.
"""

from __future__ import annotations

import json
import os
import ssl
import urllib.error
import urllib.parse
import urllib.request
from datetime import date, timedelta
from typing import Any

UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/128.0.0.0 Safari/537.36"
)

BASE = os.environ.get("ESPN_BASE_URL", "https://site.api.espn.com/apis/site/v2/sports/soccer").rstrip("/")

# Well-supported top leagues. Key is the ESPN league code.
GOOD_LEAGUES: dict[str, str] = {
    "eng.1": "English Premier League",
    "esp.1": "Spanish LALIGA",
    "ita.1": "Italian Serie A",
    "ger.1": "German Bundesliga",
    "fra.1": "French Ligue 1",
    "ned.1": "Dutch Eredivisie",
    "por.1": "Portuguese Primeira Liga",
    "eng.2": "English League Championship",
    "bel.1": "Belgian Pro League",
    "tur.1": "Turkish Super Lig",
}

DEFAULT_LEAGUES = list(GOOD_LEAGUES)


class EspnError(RuntimeError):
    pass


def _context() -> ssl.SSLContext:
    """Use certifi's CA bundle when present; some environments lack system roots."""
    try:
        import certifi

        return ssl.create_default_context(cafile=certifi.where())
    except Exception:
        return ssl.create_default_context()


_CACHE: dict[str, Any] = {}


def _proxy_get(url: str, timeout: int) -> Any:
    """Fetch through a proxy when ESPN blocks the direct call.

    Keys are read from the environment (SCRAPINGBEE_API_KEY, SCRAPERAPI_KEY)
    and are never stored in the repo. ScrapingBee is tried first, then
    ScraperAPI.
    """
    providers = (
        ("https://app.scrapingbee.com/api/v1/", os.environ.get("SCRAPINGBEE_API_KEY", "")),
        ("https://api.scraperapi.com/", os.environ.get("SCRAPERAPI_KEY", "")),
    )
    for base, key in providers:
        if not key:
            continue
        proxy = base + "?api_key=" + urllib.parse.quote(key, safe="") + "&url=" + urllib.parse.quote(url, safe="")
        req = urllib.request.Request(proxy, headers={"User-Agent": UA, "Accept": "application/json"}, method="GET")
        try:
            with urllib.request.urlopen(req, timeout=max(timeout, 60), context=_context()) as resp:
                return json.loads(resp.read().decode())
        except (urllib.error.HTTPError, urllib.error.URLError, json.JSONDecodeError, TimeoutError):
            continue
    return None


def _mirror(url: str) -> str | None:
    """ESPN's web host serves the same paths when the main host is blocked."""
    if url.startswith("https://site.api.espn.com/"):
        return "https://site.web.api.espn.com/" + url[len("https://site.api.espn.com/"):]
    return None


def _fetch(url: str, timeout: int) -> Any:
    req = urllib.request.Request(
        url,
        headers={"User-Agent": UA, "Accept": "application/json, text/plain, */*"},
        method="GET",
    )
    with urllib.request.urlopen(req, timeout=timeout, context=_context()) as resp:
        return json.loads(resp.read().decode())


def _get(url: str, timeout: int = 30) -> Any:
    if url in _CACHE:
        return _CACHE[url]
    try:
        payload = _fetch(url, timeout)
        _CACHE[url] = payload
        return payload
    except urllib.error.HTTPError as exc:
        if exc.code in (403, 429):
            mirror = _mirror(url)
            if mirror:
                try:
                    payload = _fetch(mirror, timeout)
                    _CACHE[url] = payload
                    return payload
                except (urllib.error.HTTPError, urllib.error.URLError, json.JSONDecodeError):
                    pass
            proxied = _proxy_get(url, timeout)
            if proxied is not None:
                _CACHE[url] = proxied
                return proxied
        raise EspnError(f"HTTP {exc.code} for {url}") from exc
    except urllib.error.URLError as exc:
        raise EspnError(f"network error for {url}: {exc.reason}") from exc
    except json.JSONDecodeError as exc:
        raise EspnError(f"bad JSON from {url}") from exc


def _score(value: Any) -> int | None:
    """ESPN scores are objects with a 'value' on site v2; be tolerant."""
    if isinstance(value, dict):
        value = value.get("value")
    try:
        return int(float(value))
    except (TypeError, ValueError):
        return None


def _completed(comp: dict[str, Any]) -> bool:
    status = (comp.get("status") or {}).get("type") or {}
    if status.get("completed") is True:
        return True
    name = str(status.get("name") or "").upper()
    # Soccer cup ties that finish in extra time or on penalties are complete;
    # STATUS_END_PERIOD is not a soccer final state and must not leak partial
    # scores into form.
    return name in {"STATUS_FULL_TIME", "STATUS_FINAL", "STATUS_FINAL_PEN", "STATUS_FINAL_AET"}


def _days(day: str, span: int) -> list[str]:
    """ESPN's dates param takes one day (or a month), not a range."""
    start = date.fromisoformat(day)
    return [(start + timedelta(days=i)).strftime("%Y%m%d") for i in range(max(1, span + 1))]


def pull_fixtures(
    leagues: list[str] | None = None,
    day: str | None = None,
    span: int = 1,
) -> list[dict[str, Any]]:
    """Return upcoming ESPN fixtures for the chosen leagues.

    ``day`` is YYYY-MM-DD and defaults to today. ``span`` is how many days
    ahead to include, so a quiet matchday still returns a usable board.
    """
    from datetime import datetime, timezone

    chosen = leagues or DEFAULT_LEAGUES
    day = day or datetime.now(timezone.utc).date().isoformat()
    days = _days(day, span)
    rows: list[dict[str, Any]] = []
    seen: set[str] = set()
    for code in chosen:
        league_name = code
        for stamp in days:
            url = f"{BASE}/{code}/scoreboard?dates={stamp}"
            try:
                payload = _get(url)
            except EspnError:
                continue
            league_name = str((payload.get("leagues") or [{}])[0].get("name") or code)
            for event in payload.get("events") or []:
                if not isinstance(event, dict) or event.get("id") in seen:
                    continue
                comps = event.get("competitions") or []
                if not comps:
                    continue
                comp = comps[0]
                if _completed(comp):
                    continue
                sides = {}
                for side in comp.get("competitors") or []:
                    if not isinstance(side, dict):
                        continue
                    team = side.get("team") or {}
                    role = str(side.get("homeAway") or "")
                    if role in {"home", "away"}:
                        sides[role] = {
                            "id": str(team.get("id") or ""),
                            "name": str(team.get("displayName") or team.get("shortDisplayName") or ""),
                            "short": str(team.get("abbreviation") or ""),
                            "form": str(side.get("form") or ""),
                        }
                home, away = sides.get("home"), sides.get("away")
                if not home or not away or not home["id"] or not away["id"]:
                    continue
                seen.add(str(event.get("id")))
                start = str(event.get("date") or comp.get("date") or "")
                rows.append(
                    {
                        "eventId": str(event.get("id")),
                        "provider": "espn",
                        "league": league_name,
                        "leagueCode": code,
                        "home": home["name"],
                        "away": away["name"],
                        "homeId": home["id"],
                        "awayId": away["id"],
                        "homeForm": home["form"],
                        "awayForm": away["form"],
                        "date": start,
                    }
                )
    rows.sort(key=lambda row: (row["date"], row["league"], row["home"]))
    return rows


def team_last_n(league: str, team_id: str, n: int = 5) -> list[dict[str, Any]]:
    """Return the last ``n`` finished games for one team, newest first.

    Each row carries the team's own goals (``gf``), the opponent's (``ga``)
    and the match total. Cups and league games both count as form.
    """
    url = f"{BASE}/{league}/teams/{team_id}/schedule"
    try:
        payload = _get(url)
    except EspnError:
        return []
    games: list[dict[str, Any]] = []
    for event in payload.get("events") or []:
        if not isinstance(event, dict):
            continue
        comps = event.get("competitions") or []
        if not comps:
            continue
        comp = comps[0]
        if not _completed(comp):
            continue
        sides = comp.get("competitors") or []
        mine = next((s for s in sides if str((s.get("team") or {}).get("id")) == str(team_id)), None)
        if mine is None:
            continue
        theirs = next((s for s in sides if s is not mine), None)
        gf, ga = _score(mine.get("score")), _score(theirs.get("score") if theirs else None)
        if gf is None or ga is None or gf < 0 or ga < 0:
            continue
        games.append(
            {
                "date": str(event.get("date") or comp.get("date") or ""),
                "opponent": str(((theirs or {}).get("team") or {}).get("displayName") or ""),
                "homeAway": str(mine.get("homeAway") or ""),
                "gf": gf,
                "ga": ga,
                "total": gf + ga,
            }
        )
    games.sort(key=lambda row: row["date"], reverse=True)
    return games[:n]


def form_stats(games: list[dict[str, Any]], line: float) -> dict[str, Any]:
    """Aggregate goals form. Empty or partial data is reported, never invented."""
    n = len(games)
    if not n:
        return {"n": 0, "gfa": 0.0, "gaa": 0.0, "tpg": 0.0, "over": 0, "under": 0, "over_rate": 0.0, "under_rate": 0.0}
    gf = sum(int(g["gf"]) for g in games) / n
    ga = sum(int(g["ga"]) for g in games) / n
    over = sum(1 for g in games if int(g["total"]) > line)
    under = sum(1 for g in games if int(g["total"]) < line)
    return {
        "n": n,
        "gfa": round(gf, 3),
        "gaa": round(ga, 3),
        "tpg": round(gf + ga, 3),
        "over": over,
        "under": under,
        "over_rate": round(over / n, 3),
        "under_rate": round(under / n, 3),
        "games": games,
    }


def h2h(league: str, event_id: str, n: int = 5) -> list[dict[str, Any]]:
    """Return the last ``n`` completed head-to-head meetings for a fixture.

    The event summary carries a 'head-to-head' season series with scores.
    This is past meetings between these two clubs, not either side's form.
    """
    url = f"{BASE}/{league}/summary?event={event_id}"
    try:
        payload = _get(url)
    except EspnError:
        return []
    series = next(
        (row for row in (payload.get("seasonseries") or []) if str(row.get("type")) == "head-to-head"),
        None,
    )
    if not series:
        return []
    games: list[dict[str, Any]] = []
    for event in series.get("events") or []:
        if not isinstance(event, dict) or not (event.get("statusType") or {}).get("completed"):
            continue
        scores = []
        for side in event.get("competitors") or []:
            try:
                scores.append(int(float(side.get("score"))))
            except (TypeError, ValueError):
                scores.append(0)
        if len(scores) < 2:
            continue
        games.append({
            "date": str(event.get("date") or ""),
            "total": sum(scores[:2]),
            "scores": scores[:2],
            "draw": scores[0] == scores[1],
        })
    games.sort(key=lambda row: row["date"], reverse=True)
    return games[:n]


INDEX_LEAGUES = [
    "eng.1", "eng.2", "eng.3", "eng.4", "esp.1", "esp.2", "ita.1", "ita.2",
    "ger.1", "ger.2", "fra.1", "fra.2", "ned.1", "por.1", "bel.1", "tur.1",
]
_TEAM_LEAGUE: dict[str, str] | None = None


def team_league_index() -> dict[str, str]:
    """team id -> domestic league, so cup fixtures can still find form.

    A cup team's schedule endpoint is scoped to the cup, which returns almost
    nothing. Its league games live under its domestic league, so we build a
    once-per-run index from the /teams endpoints.
    """
    global _TEAM_LEAGUE
    if _TEAM_LEAGUE is None:
        _TEAM_LEAGUE = {}
        for code in INDEX_LEAGUES:
            try:
                payload = _get(f"{BASE}/{code}/teams")
            except EspnError:
                continue
            for sport in payload.get("sports") or []:
                for league in sport.get("leagues") or []:
                    for entry in league.get("teams") or []:
                        team = entry.get("team") or entry
                        team_id = str(team.get("id") or "")
                        if team_id:
                            _TEAM_LEAGUE.setdefault(team_id, code)
    return _TEAM_LEAGUE


def research_fixtures(
    fixtures: list[dict[str, Any]],
    line: float = 2.5,
    last_n: int = 5,
) -> list[dict[str, Any]]:
    """Attach last-five goals form to each fixture. One schedule call per team.

    Cup fixtures fall back to the team's domestic league when the cup's
    schedule has too few games.
    """
    cache: dict[tuple[str, str], list[dict[str, Any]]] = {}
    rows: list[dict[str, Any]] = []
    for fixture in fixtures:
        code = str(fixture.get("leagueCode") or "")
        stats = {}
        for role, key in (("home", "homeId"), ("away", "awayId")):
            team_id = str(fixture.get(key) or "")
            cache_key = (code, team_id)
            if cache_key not in cache:
                games = team_last_n(code, team_id, last_n) if code and team_id else []
                if len(games) < 4 and team_id:
                    alt = team_league_index().get(team_id)
                    if alt and alt != code:
                        games = team_last_n(alt, team_id, last_n) or games
                cache[cache_key] = games
            stats[role] = form_stats(cache[cache_key], line)
        row = dict(fixture)
        row["home_stats"] = stats["home"]
        row["away_stats"] = stats["away"]
        rows.append(row)
    return rows
