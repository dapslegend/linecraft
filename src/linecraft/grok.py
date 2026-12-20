"""Grok research. A keep without a sourced fact is discarded.

The model is asked to think and search. This module never places a stake.
"""

from __future__ import annotations

import json
import os
import re
import urllib.error
import urllib.request
from typing import Any

FACT_RE = re.compile(
    r"(\d|injur|suspend|goalie|starter|line-?up|last \d|won \d|lost \d|table|ranked)",
    re.I,
)
BOTH_TEAMS_RE = re.compile(
    r"\b(both|each|neither)\b.{0,40}\b(team|side|club)s?\b|"
    r"\b(home|hosts?).{0,50}\b(away|visitors|guests)\b|"
    r"\b(away|visitors|guests).{0,50}\b(home|hosts?)\b",
    re.I,
)
LOW_SCORE_RE = re.compile(
    r"(low[- ]scor|few goals|shut ?out|clean sheet|scored (only |just )?(0|1|2)\b|"
    r"failed to score|goalless|gpg|goals per game|conceded (only |just )?(0|1|2)\b|"
    r"good defen[cs]|weak attack|bad attack|striker (out|injured|suspended))",
    re.I,
)
def _rates(text: str) -> list[float]:
    blob = text or ""
    rates = [float(m) for m in re.findall(r"(\d+\.\d+|\d+)\s*(?:gpg|goals? per game|ppg|points per game)", blob, re.I)]
    rates += [float(m) for m in re.findall(r"(?:average|avg|averaging)\s*(\d+\.\d+|\d+)", blob, re.I)]
    return rates


def _line_from(text: str):
    found = re.search(r"\b(?:over|under)\s*(\d+\.5)\b", text or "", re.I)
    return float(found.group(1)) if found else None


class GrokError(RuntimeError):
    pass


def grok_settings(config: dict[str, Any]) -> dict[str, Any]:
    grok = dict(config.get("grok") or {})
    grok["enabled"] = bool(grok.get("enabled", True))
    grok["model"] = os.environ.get("GROK_MODEL") or grok.get("model") or "grok-4.7"
    grok["timeout_seconds"] = int(grok.get("timeout_seconds") or 240)
    grok["require_search"] = bool(grok.get("require_search", True))
    grok["api_key"] = os.environ.get("GROK_API_KEY") or ""
    base = os.environ.get("GROK_BASE_URL", "https://api.x.ai/v1").rstrip("/")
    grok["url"] = base + "/responses"
    return grok


def search_count(body: dict[str, Any]) -> int:
    count = 0
    for item in body.get("output") or []:
        if not isinstance(item, dict):
            continue
        kind = str(item.get("type") or "")
        name = str(item.get("name") or "")
        if kind in {"web_search_call", "x_search_call"} or "search" in name:
            count += 1
    usage = body.get("usage") or {}
    return max(count, int(usage.get("num_server_side_tools_used") or 0))


def output_text(body: dict[str, Any]) -> str:
    chunks = []
    for item in body.get("output") or []:
        if not isinstance(item, dict):
            continue
        if item.get("type") in {"message", "output_message"}:
            for part in item.get("content") or []:
                if isinstance(part, dict) and part.get("type") in {"output_text", "text"}:
                    chunks.append(str(part.get("text") or ""))
        if item.get("type") == "output_text" and item.get("text"):
            chunks.append(str(item.get("text")))
    return "\n".join(chunks) or str(body.get("output_text") or "")


IMPORTANCE_RE = re.compile(
    r"\b(importance|stakes|must[- ]win|title race|relegation|play[- ]?off|"
    r"cup final|semi[- ]?final|quarter[- ]?final|derby|dead rubber|nothing to play for|"
    r"already qualified|already relegated|mid[- ]?table|top \d|bottom \d|"
    r"\d+(?:st|nd|rd|th)\b|points from|points gap|six[- ]pointer|promotion)\b",
    re.I,
)
LOW_IMPORTANCE_RE = re.compile(
    r"\b(friendly|dead rubber|nothing to play for|already relegated|"
    r"already qualified|meaningless|low stakes|no stakes|reserve friendly)\b",
    re.I,
)
DRAW_SIDES = {"draw", "home or draw", "draw or away", "home or away"}


def side_of(desc: str) -> str:
    text = (desc or "").strip().lower().replace("/", " or ")
    text = re.sub(r"\s+", " ", text)
    for token in (
        "home or draw", "draw or home", "1x",
        "draw or away", "away or draw", "x2",
        "home or away", "away or home", "12",
        "over", "under", "home", "away", "draw",
    ):
        if text == token or text.startswith(token + " "):
            if token in {"draw or home", "1x"}:
                return "home or draw"
            if token in {"away or draw", "x2"}:
                return "draw or away"
            if token in {"away or home", "12"}:
                return "home or away"
            return token
    return text


def importance_ok(text: str) -> bool:
    """A keep needs a sourced stake. A dead rubber or a friendly is not enough."""
    blob = text or ""
    if LOW_IMPORTANCE_RE.search(blob):
        return False
    return bool(IMPORTANCE_RE.search(blob))


def _draw_counts(text: str):
    """Return (home_draws, away_draws) from the last five, only when both are sourced."""
    blob = text or ""
    home = away = None

    def _take(label, value):
        nonlocal home, away
        if label == "home" and home is None:
            home = value
        elif label == "away" and away is None:
            away = value

    patterns = (
        r"\b(home|hosts?|away|visitors|guests)\b[^.]{0,50}?(\d+)\s+draws?\s+in\s+(?:the\s+)?(?:last|past)\s+5",
        r"\b(home|hosts?|away|visitors|guests)\b[^.]{0,50}?(?:last|past)\s+5[^.]{0,40}?(\d+)\s+draws?",
        r"\b(home|hosts?|away|visitors|guests)\b[^.]{0,30}?(?:drew|drawn)\s+(\d+)\s+of\s+(?:the\s+)?(?:last|past)\s+5",
    )
    for pattern in patterns:
        for match in re.finditer(pattern, blob, re.I):
            label = "home" if match.group(1).lower().startswith("h") else "away"
            _take(label, int(match.group(2)))
    if home is None or away is None:
        return None
    if not (0 <= home <= 5 and 0 <= away <= 5):
        return None
    return home, away


def draw_form_ok(text: str) -> bool:
    """A draw-related pick needs both teams' last-five draw counts. xG is not enough."""
    counts = _draw_counts(text)
    if counts is None:
        return False
    home_draws, away_draws = counts
    return home_draws >= 2 and away_draws >= 2


def under_is_strict(text: str) -> bool:
    blob = (text or "").strip()
    if len(blob) < 40 or not FACT_RE.search(blob):
        return False
    if re.search(r"\b(not confirmed|not checked|unconfirmed|unknown|no data)\b", blob, re.I):
        return False
    return bool(BOTH_TEAMS_RE.search(blob) and LOW_SCORE_RE.search(blob))


XG_BAND = 1.43


def _xg_pair(text: str):
    blob = text or ""
    home = away = None

    def _take(label, value):
        nonlocal home, away
        if label == "home" and home is None:
            home = value
        elif label == "away" and away is None:
            away = value

    for match in re.finditer(
        r"\b(home|hosts?|away|visitors|guests)\b[^.]{0,80}?"
        r"(\d+\.\d+|\d+)\s*(?:gpg|goals? per game|xg|expected goals)",
        blob,
        re.I,
    ):
        label = "home" if match.group(1).lower().startswith("h") else "away"
        _take(label, float(match.group(2)))
    for match in re.finditer(
        r"\b(home|hosts?|away|visitors|guests)\b[^.]{0,40}?"
        r"(?:average|avg|averaging|xg)\s*(\d+\.\d+|\d+)",
        blob,
        re.I,
    ):
        label = "home" if match.group(1).lower().startswith("h") else "away"
        _take(label, float(match.group(2)))
    if home is None or away is None or min(home, away) <= 0:
        return None
    return home, away


def result_call(text: str, selection: str):
    """Grok decides the side. A draw still needs last-five draw counts, not xG."""
    side = side_of(selection)
    if side not in {"home", "away", *DRAW_SIDES}:
        return side
    if side in DRAW_SIDES and not draw_form_ok(text):
        return "skip"
    return side


def over_is_strict(text: str, selection: str = "") -> bool:
    """Over only if both teams' sourced rates clear that line."""
    blob = f"{selection} {text}".strip()
    if len(blob) < 40 or not FACT_RE.search(blob):
        return False
    if re.search(r"\b(not confirmed|not checked|unconfirmed|unknown|no data)\b", blob, re.I):
        return False
    line = _line_from(blob)
    rates = _rates(blob)
    if line is not None and len(rates) >= 2 and (rates[0] + rates[1] > line or min(rates[0], rates[1]) >= line / 2):
        return True
    if line is not None and len(rates) == 1 and rates[0] > line and BOTH_TEAMS_RE.search(blob):
        return True
    return False


def selection_policy_ok(market_id: str, selection: str, specifier: str = "") -> bool:
    """Global line policy for one researcher pick.

    A pick is refused when its market is 68 (1st half), when a total Over is
    not 1.5, when an Under is not 2.5, or when a team-goals pick is not
    Over 1.5. The line is read from the selection text or the specifier.
    """
    from linecraft import totals

    side = side_of(selection)
    line = _line_from(selection)
    if line is None:
        found = re.search(r"total\s*=\s*(\d+(?:\.\d+)?)", specifier or "", re.I)
        line = float(found.group(1)) if found else None
    return totals.selection_allowed(market_id, side, line)


def think(fixtures: list[dict[str, Any]], config: dict[str, Any]) -> list[dict[str, Any]]:
    """Ask Grok to keep or drop each fixture. No search or no fact means drop."""
    settings = grok_settings(config)
    if not settings["enabled"]:
        return []
    if not settings["api_key"]:
        raise GrokError("GROK_API_KEY is empty")
    if not fixtures:
        return []
    system = (
        "You are a sports analyst. Think before you pick. "
        "Call web_search at least once per match. Use x_search for injury or lineup news. "
        "Do not invent a stat. If you cannot source a concrete fact, selection must be null. "
        "Pick at most one outcome copied from that match grid. "
        "Totals policy is fixed: Under is only ever 2.5; total Over is only ever 1.5; "
        "never Over 2.5, Over 3.5 or Over 4.5; never the 1st-half market 68; never away team Over 2.5. "
        "UNDER is banned unless both teams are confirmed very low scoring, well defended, or weak in attack. "
        "OVER 1.5 needs both teams' sourced scoring rates to clear 1.5 combined or each around 1.0+ goals per game. "
        "One high-scoring team or a head-to-head note is not enough. "
        "If neither test is sourced, selection must be null. "
        "You decide Home, Away, Draw, or double chance. Expected goals are context, not the decision. "
        "Before any Draw, Home or Draw, Draw or Away, or Home or Away, search the last five finished games for each team. "
        "Write both counts as 'home N draws in last 5' and 'away N draws in last 5'. "
        "A draw-related pick is allowed only if both teams have at least 2 draws in those five. "
        "If either count is missing, or either team has fewer than 2 draws in 5, do not pick Draw or double chance. "
        "Home or Away is a draw-fade. It still needs both last-five draw counts at 2 or more. "
        "A straight Home or Away does not need the draw count. It needs a sourced reason that is not only xG. "
        "Before any keep, write the stake: table place, points gap, relegation, promotion, playoff, cup round, title race, or must-win. "
        "A friendly, a dead rubber, or a match whose stake you cannot source must be null. League name alone is not importance. "
        "Never say sure, lock, 80%, or 100. This is research for a share code, not a stake. "
        'Final message is JSON only: {"picks":[{"eventId":"","selection":null,"marketId":"","outcomeId":"","specifier":"","odds":null,'
        '"fact":"one sourced fact with a number, injury, or lineup"}]}'
    )
    blocks = []
    for row in fixtures:
        prices = row.get("markets") or []
        blocks.append(
            f"MATCH eventId={row.get('eventId')} {row.get('home')} vs {row.get('away')} "
            f"sport={row.get('sport')} league={row.get('tournament')} grid={json.dumps(prices)[:500]}"
        )
    payload = {
        "model": settings["model"],
        "temperature": 0.2,
        "max_output_tokens": 1800,
        "tools": [{"type": "web_search"}, {"type": "x_search"}],
        "tool_choice": "auto",
        "input": [
            {"role": "system", "content": system},
            {"role": "user", "content": "Research every match. Then pick or null.\n\n" + "\n".join(blocks)},
        ],
    }
    req = urllib.request.Request(
        settings["url"],
        data=json.dumps(payload).encode(),
        headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {settings['api_key']}",
            "User-Agent": "linecraft-grok/1.0",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=settings["timeout_seconds"]) as resp:
            body = json.loads(resp.read().decode())
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode()[:180]
        raise GrokError(f"HTTP {exc.code} {detail}") from exc
    except urllib.error.URLError as exc:
        raise GrokError(f"network error: {exc.reason}") from exc
    if settings["require_search"] and search_count(body) < 1:
        return []
    text = output_text(body)
    match = re.search(r"\{.*\}", text, re.S)
    if not match:
        return []
    parsed = json.loads(match.group(0))
    rows = parsed.get("picks") if isinstance(parsed, dict) else parsed
    if not isinstance(rows, list):
        return []
    kept = []
    for row in rows:
        if not isinstance(row, dict) or not row.get("selection"):
            continue
        fact = str(row.get("fact") or "")
        if len(fact) < 40 or not FACT_RE.search(fact):
            continue
        if not importance_ok(fact):
            continue
        side = side_of(str(row.get("selection") or ""))
        selection = str(row.get("selection") or "")
        if not selection_policy_ok(str(row.get("marketId") or ""), selection, str(row.get("specifier") or "")):
            continue
        if side == "under" and not under_is_strict(fact):
            continue
        if side == "over" and not over_is_strict(fact, selection):
            continue
        if side in {"home", "away", *DRAW_SIDES}:
            call = result_call(fact, side)
            if call == "skip" or call != side:
                continue
        kept.append(
            {
                "eventId": str(row.get("eventId") or ""),
                "selection": str(row.get("selection")),
                "marketId": str(row.get("marketId") or ""),
                "outcomeId": str(row.get("outcomeId") or ""),
                "specifier": str(row.get("specifier") or ""),
                "odds": row.get("odds"),
                "fact": fact[:180],
            }
        )
    return kept
