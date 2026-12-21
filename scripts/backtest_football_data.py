#!/usr/bin/env python3
"""Backtest the totals rules on real past games with real closing odds.

Downloads football-data.co.uk CSVs (results plus bookmaker odds), replays
them chronologically, and for every candidate rule records picks, wins,
average odds and ROI. Only games with at least four prior results per team
are tested, so no rule sees the future.

    python3 scripts/backtest_football_data.py [--seasons 2324,2425,2526]

Every number is measured, not assumed. The output decides which thresholds
the live algorithms should keep.
"""

from __future__ import annotations

import argparse
import csv
import io
import math
import sys
import urllib.request
from collections import defaultdict
from pathlib import Path

HERE = Path(__file__).resolve().parent
CACHE = HERE.parent / "data" / "football-data"
URL = "https://www.football-data.co.uk/mmz4281/{season}/{league}.csv"
LEAGUES = ["E0", "E1", "D1", "SP1", "I1", "F1", "N1", "P1"]
OU_PAIRS = [("B365>2.5", "B365<2.5"), ("P>2.5", "P<2.5"), ("Avg>2.5", "Avg<2.5"), ("Max>2.5", "Max<2.5")]
ML_PAIRS = [("B365H", "B365D", "B365A"), ("PSCH", "PSD", "PSA"), ("AvgH", "AvgD", "AvgA")]


def fetch(season: str, league: str) -> Path:
    CACHE.mkdir(parents=True, exist_ok=True)
    path = CACHE / f"{season}_{league}.csv"
    if not path.exists():
        with urllib.request.urlopen(URL.format(season=season, league=league), timeout=60) as resp:
            path.write_bytes(resp.read())
    return path


def odds(row: dict, pairs: list[tuple]) -> list[float] | None:
    for keys in pairs:
        try:
            values = [float(row[key]) for key in keys]
        except (KeyError, TypeError, ValueError):
            continue
        if all(value > 1.0 for value in values):
            return values
    return None


def load(seasons: list[str]) -> list[dict]:
    matches: list[dict] = []
    for season in seasons:
        for league in LEAGUES:
            try:
                text = fetch(season, league).read_text(encoding="utf-8-sig", errors="replace")
            except OSError:
                continue
            for row in csv.DictReader(io.StringIO(text)):
                try:
                    hg, ag = int(row["FTHG"]), int(row["FTAG"])
                except (KeyError, TypeError, ValueError):
                    continue
                if not row.get("HomeTeam") or not row.get("AwayTeam"):
                    continue
                matches.append({
                    "home": row["HomeTeam"], "away": row["AwayTeam"], "hg": hg, "ag": ag,
                    "ou": odds(row, OU_PAIRS), "ml": odds(row, ML_PAIRS),
                })
    return matches


def dc_odds(ml: list[float], key: str) -> float | None:
    """Double-chance price built from 1X2 odds, keeping the book's margin.

    Real DC markets carry their own overround; de-vigging the 1X2 first and
    quoting fair odds overstates the DC price by several percent, which is
    enough to turn a losing DC rule into a fake positive ROI. Summing raw
    implied probabilities keeps the book's margin instead.
    """
    home, draw, away = (1 / value for value in ml)
    raw = {"1x": home + draw, "x2": draw + away, "12": home + away}[key]
    return 1 / raw if raw > 0 else None


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Backtest totals rules on real past games. Read-only.")
    parser.add_argument("--seasons", default="2324,2425,2526")
    args = parser.parse_args(argv)
    matches = load([s.strip() for s in args.seasons.split(",") if s.strip()])
    print(f"loaded {len(matches)} matches with results")
    buckets: dict[str, dict[str, float]] = defaultdict(lambda: {"picks": 0, "wins": 0, "odds": 0.0, "profit": 0.0})
    history: dict[str, list[tuple[int, int]]] = defaultdict(list)
    over15_base = [0, 0]
    over15_thresholds = (0.70, 0.80, 0.90)
    over15_buckets = {threshold: [0, 0] for threshold in over15_thresholds}
    # Model calibration for the Over 1.5 gate: raw last-five Poisson against
    # the live observed+0.10 (0.90) cap, on the 80%+ form bucket only.
    cal = {"n": 0, "hits": 0, "raw": 0.0, "capped": 0.0, "brier_raw": 0.0, "brier_capped": 0.0}

    def record(rule: str, won: bool, price: float) -> None:
        bucket = buckets[rule]
        bucket["picks"] += 1
        bucket["wins"] += 1 if won else 0
        bucket["odds"] += price
        bucket["profit"] += (price - 1) if won else -1

    for match in matches:
        hg, ag = match["hg"], match["ag"]
        total = hg + ag
        home_hist = history[match["home"]][:10]
        away_hist = history[match["away"]][:10]
        if len(home_hist) >= 4 and len(away_hist) >= 4:
            n = len(home_hist) + len(away_hist)
            under_rate = sum(1 for g in home_hist + away_hist if sum(g) < 2.5) / n
            over_rate = sum(1 for g in home_hist + away_hist if sum(g) > 2.5) / n
            btts_rate = sum(1 for g in home_hist + away_hist if g[0] >= 1 and g[1] >= 1) / n
            avg_total = sum(sum(g) for g in home_hist + away_hist) / n
            # History is stored team-oriented as (goals for, goals against),
            # so g[0] >= g[1] means unbeaten for either side.
            home_unbeaten = sum(1 for g in home_hist if g[0] >= g[1]) / len(home_hist)
            away_unbeaten = sum(1 for g in away_hist if g[0] >= g[1]) / len(away_hist)
            if match["ou"]:
                over_odds, under_odds = match["ou"][0], match["ou"][1]
                for t in (0.60, 0.65, 0.70, 0.75, 0.80):
                    if under_rate >= t and avg_total <= 2.2:
                        record(f"under2.5 rate>={t:.2f}", total < 2.5, under_odds)
                for t in (0.55, 0.60, 0.65, 0.70):
                    if over_rate >= t and avg_total >= 3.0 and btts_rate >= 0.5:
                        record(f"over2.5 rate>={t:.2f}", total > 2.5, over_odds)
            # Over 1.5 has no closing price in these CSVs, so validate it by
            # hit rate only (each 1.5 bet needs 1/1.5 = ~66.7% to break even
            # at a fair 1.50 price; the live gate uses the 80% form bucket).
            over15_rate = sum(1 for g in home_hist + away_hist if sum(g) > 1.5) / n
            over15_base[0] += 1
            over15_base[1] += 1 if total > 1.5 else 0
            for threshold in over15_thresholds:
                if over15_rate >= threshold:
                    over15_buckets[threshold][0] += 1
                    over15_buckets[threshold][1] += 1 if total > 1.5 else 0
            if over15_rate >= 0.80:
                recent = home_hist[:5] + away_hist[:5]
                lam = sum(sum(g) for g in recent) / len(recent)
                raw = 1.0 - sum(
                    math.exp(-lam) * lam ** k / math.factorial(k) for k in range(2)
                )
                capped = min(raw, over15_rate + 0.10, 0.90)
                won = 1.0 if total > 1.5 else 0.0
                cal["n"] += 1
                cal["hits"] += int(won)
                cal["raw"] += raw
                cal["capped"] += capped
                cal["brier_raw"] += (raw - won) ** 2
                cal["brier_capped"] += (capped - won) ** 2
            draw_rate = sum(1 for g in home_hist + away_hist if g[0] == g[1]) / n
            if match["ml"]:
                for t in (0.60, 0.70, 0.75, 0.80):
                    price = dc_odds(match["ml"], "1x")
                    if home_unbeaten >= t and price:
                        record(f"dc 1x unbeaten>={t:.2f}", hg >= ag, price)
                    price = dc_odds(match["ml"], "x2")
                    if away_unbeaten >= t and price:
                        record(f"dc x2 unbeaten>={t:.2f}", ag >= hg, price)
                if draw_rate >= 0.30:
                    # Stalemate games: cover the more unbeaten side with the draw.
                    if home_unbeaten >= away_unbeaten:
                        record("draw lead dc 1x", hg >= ag, dc_odds(match["ml"], "1x"))
                    else:
                        record("draw lead dc x2", ag >= hg, dc_odds(match["ml"], "x2"))
                    if away_unbeaten >= 0.70 and away_unbeaten > home_unbeaten:
                        record("draw x2 lead unbeaten>=.70", ag >= hg, dc_odds(match["ml"], "x2"))
        history[match["home"]].insert(0, (hg, ag))
        # Store the away team's view as (goals for, goals against), not the
        # home side's scoreline; otherwise away "unbeaten" is inverted.
        history[match["away"]].insert(0, (ag, hg))

    print(f"\n{'RULE':<26} {'PICKS':>5} {'WIN%':>6} {'AVG ODDS':>8} {'ROI':>7}")
    for rule, bucket in sorted(buckets.items(), key=lambda kv: -kv[1]["profit"] / max(1, kv[1]["picks"])):
        picks = bucket["picks"]
        print(
            f"{rule:<26} {int(picks):>5} {bucket['wins'] / picks:>6.1%} {bucket['odds'] / picks:>8.2f} "
            f"{bucket['profit'] / picks:>+7.1%}"
        )
    print("\nOVER 1.5 HIT-RATE REPLAY (no 1.5 odds in CSVs, hit rate only)")
    print(f"all games with >=4 prior per team: {over15_base[1]}/{over15_base[0]} = {over15_base[1] / max(1, over15_base[0]):.1%}")
    for threshold in over15_thresholds:
        n_picks, hits = over15_buckets[threshold]
        print(f"over1.5 rate>={threshold:.2f} (last 10): {hits}/{n_picks} = {hits / max(1, n_picks):.1%}")
    if cal["n"]:
        n = cal["n"]
        print("\nOVER 1.5 MODEL CALIBRATION (80%+ form bucket, last-five Poisson)")
        print(
            f"n={n} hit={cal['hits'] / n:.1%} raw_p={cal['raw'] / n:.3f} "
            f"capped_p={cal['capped'] / n:.3f} brier_raw={cal['brier_raw'] / n:.4f} "
            f"brier_capped={cal['brier_capped'] / n:.4f}"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
