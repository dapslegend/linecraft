import unittest
from unittest.mock import patch

from linecraft import totals


def stats(n, gfa, gaa, over, under):
    return {
        "n": n,
        "gfa": gfa,
        "gaa": gaa,
        "tpg": round(gfa + gaa, 3),
        "over": over,
        "under": under,
        "over_rate": round(over / n, 3) if n else 0.0,
        "under_rate": round(under / n, 3) if n else 0.0,
    }


class TotalsTests(unittest.TestCase):
    def test_under_needs_both_teams_low(self) -> None:
        low = stats(5, 1.0, 1.0, 1, 4)
        mid = stats(5, 1.6, 1.2, 3, 2)
        self.assertEqual(totals.decide(low, low, 2.5), "Under 2.5")
        self.assertIsNone(totals.decide(low, mid, 2.5))

    def test_over_only_at_one_point_five(self) -> None:
        strong = stats(5, 2.0, 1.0, 4, 1)
        one_side = stats(5, 0.8, 1.0, 1, 4)
        self.assertEqual(totals.decide(strong, strong, 1.5), "Over 1.5")
        self.assertIsNone(totals.decide(strong, one_side, 1.5))
        # Total Over 2.5 is banned even when both sides look strong.
        self.assertIsNone(totals.decide(strong, strong, 2.5))

    def test_thin_data_is_skipped(self) -> None:
        strong = stats(5, 2.0, 1.0, 4, 1)
        self.assertIsNone(totals.decide(stats(2, 3.0, 1.0, 2, 0), strong, 2.5))
        self.assertIsNone(totals.decide(stats(0, 0, 0, 0, 0), strong, 2.5))

    def test_mixed_rates_are_not_a_pick(self) -> None:
        mixed = stats(5, 1.4, 1.4, 3, 2)
        self.assertIsNone(totals.decide(mixed, mixed, 2.5))

    def test_grid_attachment_needs_both_names_and_line(self) -> None:
        keep = {
            "eventId": "401",
            "selection": "Under 2.5",
            "specifier": "total=2.5",
            "espnHome": "Manchester City",
            "espnAway": "Chelsea",
            "fact": "f" * 50,
        }
        board = [
            {
                "eventId": "sr:match:9",
                "sport": "Football",
                "home": "Manchester City",
                "away": "Chelsea",
                "markets": [{
                    "id": "18",
                    "specifier": "total=2.5",
                    "outcomes": [
                        {"id": "12", "desc": "Over 2.5", "odds": "2.05"},
                        {"id": "13", "desc": "Under 2.5", "odds": "1.79"},
                    ],
                }],
            }
        ]
        ready = totals.attach_grid([keep], board)
        self.assertEqual(len(ready), 1)
        self.assertEqual(ready[0]["eventId"], "sr:match:9")
        self.assertEqual(ready[0]["outcomeId"], "13")
        self.assertEqual(ready[0]["odds"], "1.79")
        self.assertEqual(ready[0]["marketId"], "18")

    def test_grid_attachment_rejects_banned_over_2_5_and_short_price(self) -> None:
        board = [{
            "eventId": "sr:match:9",
            "sport": "Football",
            "home": "Manchester City",
            "away": "Chelsea",
            "markets": [{
                "id": "18",
                "specifier": "total=2.5",
                "outcomes": [
                    {"id": "12", "desc": "Over 2.5", "odds": "2.05"},
                    {"id": "13", "desc": "Under 2.5", "odds": "1.79"},
                ],
            }],
        }]
        over = {
            "eventId": "401", "selection": "Over 2.5", "specifier": "total=2.5",
            "espnHome": "Manchester City", "espnAway": "Chelsea",
        }
        self.assertEqual(totals.attach_grid([over], board), [])

    def test_unmatched_keep_is_dropped(self) -> None:
        keep = {
            "eventId": "401",
            "selection": "Under 2.5",
            "specifier": "total=2.5",
            "espnHome": "Unknown FC",
            "espnAway": "Nobody United",
        }
        self.assertEqual(totals.attach_grid([keep], []), [])

    def test_name_normalisation_drops_club_noise(self) -> None:
        self.assertEqual(totals._norm("Cagliari FC"), totals._norm("Cagliari"))
        self.assertEqual(totals._norm("AS Roma"), "roma")


class EdgeTests(unittest.TestCase):
    def _side(self, totals_line, gfa, gaa, over_counts):
        games = [{"total": line + 1} for line, count in over_counts.items() for _ in range(count)]
        games += [{"total": 1.0} for _ in range(5 - len(games))]
        n = len(games)
        under = sum(1 for g in games if g["total"] < 2.5)
        return {
            "n": n,
            "gfa": gfa,
            "gaa": gaa,
            "tpg": round(gfa + gaa, 3),
            "over": sum(1 for g in games if g["total"] > 2.5),
            "under": under,
            "over_rate": round(sum(1 for g in games if g["total"] > 2.5) / n, 3),
            "under_rate": round(under / n, 3),
            "games": games,
        }

    def test_under_only_when_both_are_sure_low(self) -> None:
        low = self._side(2.5, 1.0, 1.0, {})
        high = self._side(2.5, 2.0, 1.4, {2.5: 4})
        self.assertEqual(totals.edge_decide(low, low), "Under 2.5")
        self.assertIsNone(totals.edge_decide(low, high))

    def test_high_scoring_over_is_capped_at_one_point_five(self) -> None:
        high = self._side(2.5, 2.2, 1.8, {2.5: 5, 3.5: 4, 4.5: 3, 5.5: 2})
        self.assertEqual(totals.edge_decide(high, high), "Over 1.5")

    def test_no_over_2_5_or_higher_line(self) -> None:
        mid = self._side(2.5, 1.8, 1.4, {2.5: 4, 3.5: 1})
        self.assertEqual(totals.edge_decide(mid, mid), "Over 1.5")
        self.assertNotIn("2.5", totals.edge_decide(mid, mid) or "")


class TargetOddsTests(unittest.TestCase):
    def test_selects_fewest_highest_odds_legs(self) -> None:
        rows = [{"odds": o} for o in (2.0, 11.0, 7.5, 6.1, 5.1)]
        chosen = totals.select_target(rows, 1000, 10)
        product = 1.0
        for row in chosen:
            product *= row["odds"]
        self.assertEqual([r["odds"] for r in chosen], [11.0, 7.5, 6.1, 5.1])
        self.assertGreaterEqual(product, 1000)

    def test_cap_limits_legs(self) -> None:
        rows = [{"odds": o} for o in (11.0, 7.5, 6.1, 5.1)]
        self.assertEqual(len(totals.select_target(rows, 1000, 2)), 2)

    def test_no_over_2_5_fallback(self) -> None:
        low = {
            "n": 5, "gfa": 1.0, "gaa": 1.0, "tpg": 2.0,
            "under_rate": 1.0, "games": [{"total": 1.0}] * 5,
        }
        self.assertIsNone(totals.target_decide(low, low))


class OptimizeSubsetTests(unittest.TestCase):
    def test_takes_the_higher_probability_combination(self) -> None:
        rows = [
            {"odds": 2.0, "modelP": 0.60},
            {"odds": 2.0, "modelP": 0.55},
            {"odds": 4.0, "modelP": 0.35},
        ]
        # Two 2.0 legs win 0.33 of the time; the single 4.0 leg wins 0.35.
        chosen = totals.optimize_subset(rows, 4.0, 4.2)
        self.assertEqual([row["modelP"] for row in chosen], [0.35])

    def test_each_leg_is_used_at_most_once(self) -> None:
        rows = [{"odds": 2.0, "modelP": 0.6}]
        self.assertEqual(totals.optimize_subset(rows, 3.9, 4.1), [])

    def test_respects_the_upper_bound(self) -> None:
        rows = [{"odds": 3.0, "modelP": 0.9}, {"odds": 2.0, "modelP": 0.8}]
        self.assertEqual(totals.optimize_subset(rows, 5.0, 5.5), [])
        chosen = totals.optimize_subset(rows, 5.5, 6.5)
        self.assertEqual(len(chosen), 2)
        self.assertAlmostEqual(totals.product_of(chosen), 6.0)

    def test_unreachable_band_returns_empty(self) -> None:
        rows = [{"odds": 1.5, "modelP": 0.9}]
        self.assertEqual(totals.optimize_subset(rows, 10.0, 20.0), [])

    def test_never_repeats_an_event(self) -> None:
        # This exact pool made the old parent-chain DP pick one row twice
        # (5 legs, 4 unique), which booked one match 37 times.
        rows = [
            {"eventId": "e0", "odds": 1.981767, "modelP": 0.854606},
            {"eventId": "e1", "odds": 1.372936, "modelP": 0.93388},
            {"eventId": "e2", "odds": 1.319842, "modelP": 0.621793},
            {"eventId": "e3", "odds": 1.667709, "modelP": 0.524944},
            {"eventId": "e4", "odds": 1.103657, "modelP": 0.677733},
            {"eventId": "e5", "odds": 1.838483, "modelP": 0.851936},
            {"eventId": "e6", "odds": 1.89289, "modelP": 0.543138},
            {"eventId": "e7", "odds": 1.232877, "modelP": 0.519932},
            {"eventId": "e8", "odds": 1.858421, "modelP": 0.706211},
            {"eventId": "e9", "odds": 1.218094, "modelP": 0.605487},
            {"eventId": "e10", "odds": 1.897536, "modelP": 0.620446},
            {"eventId": "e11", "odds": 1.727796, "modelP": 0.585466},
            {"eventId": "e12", "odds": 1.690508, "modelP": 0.547522},
            {"eventId": "e13", "odds": 1.797377, "modelP": 0.581209},
            {"eventId": "e14", "odds": 1.50337, "modelP": 0.804495},
            {"eventId": "e15", "odds": 1.45122, "modelP": 0.53669},
            {"eventId": "e16", "odds": 1.860458, "modelP": 0.883486},
            {"eventId": "e17", "odds": 1.895249, "modelP": 0.723686},
            {"eventId": "e18", "odds": 1.862067, "modelP": 0.915973},
            {"eventId": "e19", "odds": 1.57087, "modelP": 0.921014},
        ]
        chosen = totals.optimize_subset(rows, 14.429817225872855, 26.921638367628834)
        ids = [row["eventId"] for row in chosen]
        self.assertEqual(len(ids), len(set(ids)))
        self.assertTrue(14.429817225872855 <= totals.product_of(chosen) <= 26.921638367628834)

    def test_ignores_rows_without_a_price_or_probability(self) -> None:
        rows = [{"odds": 3.0, "modelP": 0.9}, {"odds": 3.0, "modelP": 0}, {"odds": 1.0, "modelP": 0.9}]
        chosen = totals.optimize_subset(rows, 2.5, 3.5)
        self.assertEqual(len(chosen), 1)


class DnaTests(unittest.TestCase):
    def _stats(self, pairs):
        games = [{"gf": gf, "ga": ga, "total": gf + ga, "date": "2026-12-01"} for gf, ga in pairs]
        n = len(games)
        return {"n": n, "gfa": sum(gf for gf, _ in pairs) / n, "gaa": sum(ga for _, ga in pairs) / n, "games": games}

    def test_lockdown_pair_goes_under(self) -> None:
        home = self._stats([(1, 0)] * 10)
        away = self._stats([(0, 0)] * 10)
        spec, rule = totals.dna_decide(home, away)
        self.assertEqual(spec, "under25")
        self.assertEqual(rule, "safe-lockdown")

    def test_oneway_away_scoring_is_team_goals(self) -> None:
        home = self._stats([(1, 2), (0, 3), (1, 2), (1, 1), (0, 2)] * 2)
        away = self._stats([(2, 1), (3, 1), (2, 0), (1, 1), (2, 1)] * 2)
        spec, rule = totals.dna_decide(home, away)
        self.assertEqual(spec, "away_team15")
        self.assertEqual(rule, "safe-oneway-away")

    def test_draw_heavy_pair_takes_dc_with_draw(self) -> None:
        home = self._stats([(2, 1), (1, 1), (1, 1), (0, 1), (2, 1), (1, 1), (0, 2), (1, 0), (2, 1), (1, 1)])
        away = self._stats([(1, 2), (1, 1), (1, 1), (1, 0), (1, 2), (1, 1), (2, 0), (0, 1), (1, 2), (1, 1)])
        spec, rule = totals.dna_decide(home, away)
        self.assertEqual(spec, "dc_1x")
        self.assertEqual(rule, "safe-stalemate-dc")

    def test_decisive_pair_takes_home_or_away(self) -> None:
        home = self._stats([(2, 1), (1, 2)] * 5)
        away = self._stats([(1, 0), (2, 1), (0, 1), (1, 2), (1, 0)] * 2)
        spec, rule = totals.dna_decide(home, away)
        self.assertEqual(spec, "dc_12")
        self.assertEqual(rule, "safe-decisive-dc")


class Dna2Tests(unittest.TestCase):
    def _stats(self, pairs):
        games = [{"gf": gf, "ga": ga, "total": gf + ga, "date": "2026-12-01"} for gf, ga in pairs]
        n = len(games)
        return {"n": n, "gfa": sum(gf for gf, _ in pairs) / n, "gaa": sum(ga for _, ga in pairs) / n, "games": games}

    def test_safe_lockdown_needs_eighty_percent_under(self) -> None:
        home = self._stats([(1, 0)] * 10)
        away = self._stats([(0, 0)] * 10)
        spec, rule = totals.dna2_decide(home, away)
        self.assertEqual(spec, "under25")
        self.assertEqual(rule, "safe-lockdown")

    def test_safe_oneway_needs_seventy_percent_scored2_over_ten(self) -> None:
        home = self._stats([(1, 2), (0, 3), (1, 2), (1, 1), (0, 2)] * 2)
        away = self._stats([(2, 1), (3, 1), (2, 0), (1, 1), (2, 1)] * 2)
        spec, rule = totals.dna2_decide(home, away)
        self.assertEqual(spec, "away_team15")
        self.assertEqual(rule, "safe-oneway-away")

    def test_five_game_streak_alone_no_longer_forces_team_goals(self) -> None:
        # Away scored 2+ in 3/5 recently (DNA one-way) but only 3/10 overall.
        away = self._stats([(2, 1), (2, 1), (2, 0), (1, 1), (0, 1), (1, 0), (0, 1), (1, 0), (0, 2), (1, 0)])
        home = self._stats([(1, 2), (1, 2), (0, 2), (1, 1), (1, 0), (1, 2), (0, 2), (1, 1), (1, 2), (1, 0)])
        spec, _rule = totals.dna2_decide(home, away)
        self.assertEqual(spec, "dc_12")

    def test_dc_never_fades_seventy_percent_unbeaten_side(self) -> None:
        # Legacy DNA+ name now delegates to DNA++: away is 9/10 unbeaten vs
        # home 8/10, so the draw-prone fallback covers the more unbeaten side.
        home = self._stats([(2, 1), (1, 1), (1, 1), (0, 1), (2, 1), (1, 1), (0, 2), (1, 0), (2, 1), (1, 1)])
        away = self._stats([(1, 0), (1, 1), (2, 1), (0, 0), (1, 1), (2, 0), (1, 1), (0, 1), (1, 0), (0, 0)])
        spec, rule = totals.dna2_decide(home, away)
        self.assertEqual(spec, "dc_x2")
        self.assertEqual(rule, "safe-stalemate-dc")


class Dna3Tests(unittest.TestCase):
    def _stats(self, pairs):
        games = [{"gf": gf, "ga": ga, "total": gf + ga, "date": "2026-12-01"} for gf, ga in pairs]
        n = len(games)
        return {"n": n, "gfa": sum(gf for gf, _ in pairs) / n, "gaa": sum(ga for _, ga in pairs) / n, "games": games}

    def test_safe_lockdown_needs_eighty_percent_under_form(self) -> None:
        home = self._stats([(1, 0)] * 10)
        away = self._stats([(0, 0)] * 10)
        spec, rule = totals.dna3_decide(home, away)
        self.assertEqual(spec, "under25")
        self.assertEqual(rule, "safe-lockdown")

    def test_open_game_no_longer_takes_over_2_5(self) -> None:
        # Backtest: Over 2.5 loses 5.7-8.5% at every threshold, so an open game
        # must fall through to a double chance, never a goals Over.
        home = self._stats([(3, 1), (1, 2), (2, 1), (1, 2), (3, 1), (1, 2), (2, 1), (1, 1), (3, 1), (1, 2)])
        away = self._stats([(1, 3), (2, 1), (1, 2), (2, 1), (1, 3), (2, 1), (1, 2), (1, 1), (1, 3), (2, 1)])
        spec, _rule = totals.dna3_decide(home, away)
        self.assertFalse(spec.startswith("over"), spec)
        self.assertTrue(spec.startswith("dc"), spec)

    def test_safe_oneway_needs_seventy_percent_scored2_over_ten(self) -> None:
        home = self._stats([(1, 2), (0, 3), (1, 2), (1, 1), (0, 2)] * 2)
        away = self._stats([(2, 1), (3, 1), (2, 0), (1, 1), (2, 1)] * 2)
        spec, rule = totals.dna3_decide(home, away)
        self.assertEqual(spec, "away_team15")
        self.assertEqual(rule, "safe-oneway-away")

    def test_away_oneway_needs_eighty_percent(self) -> None:
        # Booked-leg history: away Over 1.5 hit only 54.5% (18/33) against
        # 75.8% for home, so a 70% away one-way no longer qualifies.
        home = self._stats([(1, 2), (0, 2), (1, 2), (1, 1), (1, 2), (0, 2), (1, 2), (1, 2), (1, 1), (0, 2)])
        away = self._stats([(2, 1), (2, 0), (2, 1), (2, 0), (2, 1), (1, 1), (1, 2), (2, 1), (2, 1), (0, 1)])
        spec, _rule = totals.dna3_decide(home, away)
        self.assertNotEqual(spec, "away_team15")

    def test_dc_covers_the_more_unbeaten_side(self) -> None:
        # Margin-aware backtest (DC price keeps the book's overround): DC is
        # a fallback only and negative everywhere; in draw-prone games
        # covering the more unbeaten side is the least-bad bucket (X2 lead
        # -3.3% vs 1X lead -4.7%). With both sides strong, cover the more
        # unbeaten one.
        home = self._stats([(2, 1), (1, 1), (1, 1), (0, 1), (2, 1), (1, 1), (0, 2), (1, 0), (2, 1), (1, 1)])
        away = self._stats([(1, 0), (1, 1), (2, 1), (0, 0), (1, 1), (2, 0), (1, 1), (0, 1), (1, 0), (0, 0)])
        spec, rule = totals.dna3_decide(home, away)
        self.assertEqual(spec, "dc_x2")  # away is 9/10 unbeaten vs home 8/10
        self.assertEqual(rule, "safe-stalemate-dc")

    def test_dc_takes_home_when_home_is_more_unbeaten(self) -> None:
        home = self._stats([(1, 0), (1, 1), (2, 1), (0, 0), (1, 1), (2, 0), (1, 1), (0, 1), (1, 0), (0, 0)])
        away = self._stats([(2, 1), (1, 1), (1, 1), (0, 1), (2, 1), (1, 1), (0, 2), (1, 0), (2, 1), (1, 1)])
        spec, _rule = totals.dna3_decide(home, away)
        self.assertEqual(spec, "dc_1x")

    def test_draw_prone_oneway_falls_back_to_dc(self) -> None:
        # Home scored 2+ in every game and away conceded 2+ in 7/10, but 35%
        # of the combined games are draws: team goals must not be taken.
        home = self._stats([(2, 2), (2, 1), (3, 0), (2, 0), (2, 2), (2, 1), (2, 0), (2, 2), (2, 1), (2, 0)])
        away = self._stats([(1, 2), (0, 2), (1, 2), (0, 2), (1, 3), (0, 2), (1, 1), (2, 2), (0, 0), (1, 1)])
        spec, rule = totals.dna3_decide(home, away)
        self.assertEqual(spec, "dc_1x")
        self.assertEqual(rule, "safe-stalemate-dc")


class Dna3TicketTests(unittest.TestCase):
    def _stats(self, pairs):
        games = [{"gf": gf, "ga": ga, "total": gf + ga, "date": "2026-12-01"} for gf, ga in pairs]
        n = len(games)
        return {"n": n, "gfa": sum(gf for gf, _ in pairs) / n, "gaa": sum(ga for _, ga in pairs) / n, "games": games}

    def _row(self, home_pairs, away_pairs):
        return {
            "home": "Alpha",
            "away": "Beta",
            "home_stats": self._stats(home_pairs),
            "away_stats": self._stats(away_pairs),
            "eventId": "401",
            "leagueCode": "eng.1",
            "league": "Premier League",
            "date": "2026-12-20T15:00:00Z",
        }

    def _board(self, markets):
        return [{
            "eventId": "sr:match:1",
            "sport": "Football",
            "home": "Alpha",
            "away": "Beta",
            "tournament": "Premier League",
            "markets": markets,
        }]

    def _draw_prone(self):
        return (
            [(2, 2), (2, 1), (3, 0), (2, 0), (2, 2), (2, 1), (2, 0), (2, 2), (2, 1), (2, 0)],
            [(1, 2), (0, 2), (1, 2), (0, 2), (1, 3), (0, 2), (1, 1), (2, 2), (0, 0), (1, 1)],
        )

    def test_leg_below_min_odds_is_not_taken(self) -> None:
        home, away = self._draw_prone()
        row = self._row(home, away)
        board = self._board([{
            "id": "10",
            "specifier": "",
            "outcomes": [{"id": "11", "desc": "Home or Draw", "odds": "1.05"}],
        }])
        with patch("linecraft.espn.research_fixtures", return_value=[row]), patch("linecraft.espn.h2h", return_value=[]):
            keeps, ready = totals.dna3_ticket([], board)
        self.assertEqual(keeps, [])
        self.assertEqual(ready, [])

    def test_low_dc_swap_never_uses_over_2_5_and_blends_market_probability(self) -> None:
        home, away = self._draw_prone()
        row = self._row(home, away)
        board = self._board([
            {
                "id": "10",
                "specifier": "",
                "outcomes": [
                    {"id": "11", "desc": "Home or Draw", "odds": "1.12"},
                    {"id": "12", "desc": "Draw or Away", "odds": "6.00"},
                    {"id": "13", "desc": "Home or Away", "odds": "5.50"},
                ],
            },
            {
                "id": "18",
                "specifier": "total=2.5",
                "outcomes": [{"id": "99", "desc": "Over 2.5", "odds": "2.00"}],
            },
        ])
        with patch("linecraft.espn.research_fixtures", return_value=[row]), patch("linecraft.espn.h2h", return_value=[]):
            keeps, ready = totals.dna3_ticket([], board)
        self.assertEqual(len(ready), 1)
        self.assertEqual(ready[0]["marketId"], "10")
        self.assertEqual(ready[0]["selection"], "Home or Draw")
        # Raw observed confidence is 1.0; de-vigged market probability is
        # (1/1.12)/(1/1.12+1/6+1/5.5)=0.719, so blended modelP is ~0.810.
        self.assertLess(ready[0]["modelP"], 0.90)
        self.assertAlmostEqual(ready[0]["modelP"], 0.8097, places=3)

    def test_weak_dc_below_seventy_percent_observed_is_dropped(self) -> None:
        # Both sides are only 6/10 unbeaten with 30% draws; the min-p gate
        # used to allow a 50% DC. Observed support must clear 70%.
        home = [(1, 1)] * 4 + [(1, 0)] * 2 + [(0, 1)] * 4
        away = [(1, 1)] * 2 + [(2, 0)] * 4 + [(1, 2)] * 4
        row = self._row(home, away)
        spec, rule = totals.dna3_decide(row["home_stats"], row["away_stats"])
        self.assertEqual((spec, rule), ("dc_1x", "safe-stalemate-dc"))
        board = self._board([{
            "id": "10",
            "specifier": "",
            "outcomes": [
                {"id": "11", "desc": "Home or Draw", "odds": "1.40"},
                {"id": "12", "desc": "Draw or Away", "odds": "2.50"},
                {"id": "13", "desc": "Home or Away", "odds": "2.00"},
            ],
        }])
        with patch("linecraft.espn.research_fixtures", return_value=[row]), patch("linecraft.espn.h2h", return_value=[]):
            keeps, ready = totals.dna3_ticket([], board)
        self.assertEqual(keeps, [])
        self.assertEqual(ready, [])

    def test_home_or_away_is_never_booked(self) -> None:
        # A decisive profile asks for Home or Away, but that DC dies on a
        # draw (67.5% in booked legs vs 75.8% Home or Draw). With nothing
        # else on the grid the game is skipped, not booked.
        row = self._row([(2, 1), (1, 2)] * 5, [(1, 0), (2, 1), (0, 1), (1, 2), (1, 0)] * 2)
        spec, rule = totals.dna3_decide(row["home_stats"], row["away_stats"])
        self.assertEqual((spec, rule), ("dc_12", "safe-decisive-dc"))
        board = self._board([{
            "id": "10",
            "specifier": "",
            "outcomes": [
                {"id": "13", "desc": "Home or Away", "odds": "1.40"},
            ],
        }])
        with patch("linecraft.espn.research_fixtures", return_value=[row]), patch("linecraft.espn.h2h", return_value=[]):
            keeps, ready = totals.dna3_ticket([], board)
        self.assertEqual(keeps, [])
        self.assertEqual(ready, [])

    def test_team_goals_cover_odds_filter_falls_back_to_dc(self) -> None:
        # Home scored 2+ in 7/10 and away conceded 2+ in 6/10, so the tree
        # asks for home Over 1.5. The opponent's DC cover is 2.80 (>2.60):
        # that is a hopeless underdog spot, so fall back to the DC.
        home = [(2, 0)] * 7 + [(1, 1)] * 3
        away = [(0, 2)] * 6 + [(2, 1)] * 4
        row = self._row(home, away)
        spec, rule = totals.dna3_decide(row["home_stats"], row["away_stats"])
        self.assertEqual((spec, rule), ("home_team15", "safe-oneway-home"))
        board = self._board([
            {
                "id": "19",
                "specifier": "total=1.5",
                "outcomes": [{"id": "21", "desc": "Over 1.5", "odds": "1.80"}],
            },
            {
                "id": "10",
                "specifier": "",
                "outcomes": [
                    {"id": "11", "desc": "Home or Draw", "odds": "2.80"},
                    {"id": "12", "desc": "Draw or Away", "odds": "2.10"},
                    {"id": "13", "desc": "Home or Away", "odds": "2.20"},
                ],
            },
        ])
        with patch("linecraft.espn.research_fixtures", return_value=[row]), patch("linecraft.espn.h2h", return_value=[]):
            keeps, ready = totals.dna3_ticket([], board)
        self.assertEqual(len(ready), 1)
        self.assertEqual(ready[0]["marketId"], "10")
        self.assertEqual(ready[0]["selection"], "Home or Draw")
        self.assertEqual(ready[0]["rule"], "fallback-dc")


class BestPerGameTests(unittest.TestCase):
    def _stats(self, pairs):
        games = [{"gf": gf, "ga": ga, "total": gf + ga, "date": "2026-12-01"} for gf, ga in pairs]
        n = len(games)
        return {
            "n": n,
            "gfa": sum(gf for gf, _ in pairs) / n,
            "gaa": sum(ga for _, ga in pairs) / n,
            "tpg": 2.0,
            "games": games,
        }

    def _row(self, home_pairs, away_pairs):
        return {
            "home": "Alpha",
            "away": "Beta",
            "home_stats": self._stats(home_pairs),
            "away_stats": self._stats(away_pairs),
            "eventId": "401",
            "leagueCode": "eng.1",
            "league": "Premier League",
            "date": "2026-12-20T15:00:00Z",
        }

    def _board(self, outcomes):
        return [{
            "eventId": "sr:match:1",
            "sport": "Football",
            "home": "Alpha",
            "away": "Beta",
            "tournament": "Premier League",
            "markets": [{"id": "18", "specifier": "total=1.5", "outcomes": outcomes}],
        }]

    def test_total_over_1_5_needs_eighty_percent_form_support(self) -> None:
        row = self._row([(2, 1)] * 10, [(1, 1)] * 10)
        board = self._board([
            {"id": "7", "desc": "Over 1.5", "odds": "1.30"},
            {"id": "8", "desc": "Under 1.5", "odds": "3.50"},
        ])
        with patch("linecraft.espn.research_fixtures", return_value=[row]), patch("linecraft.espn.h2h", return_value=[]):
            keeps, ready = totals.best_per_game([], board, rank_by="probability")
        self.assertEqual(len(ready), 1)
        self.assertEqual(ready[0]["selection"], "Over 1.5")
        self.assertEqual(ready[0]["specifier"], "total=1.5")
        # Fact text must report the five-game averages actually used for goals.
        self.assertIn("Alpha 2.0 for/1.0 against", ready[0]["fact"])
        self.assertIn("Beta 1.0 for/1.0 against", ready[0]["fact"])

        low = self._row([(0, 0)] * 10, [(0, 0)] * 10)
        with patch("linecraft.espn.research_fixtures", return_value=[low]), patch("linecraft.espn.h2h", return_value=[]):
            keeps, ready = totals.best_per_game([], board, rank_by="probability")
        self.assertEqual(ready, [])

    def test_total_over_1_5_probability_is_capped_by_observed_form(self) -> None:
        # Both sides hit Over 1.5 in 8/10 (80% form) but their last five
        # average five goals, so raw Poisson says 0.96. The model may not
        # claim more than ten points above the observed rate (0.90), and the
        # reported probability is still the 50/50 blend with the market.
        row = self._row([(3, 2)] * 8 + [(0, 0)] * 2, [(3, 2)] * 8 + [(0, 0)] * 2)
        board = self._board([
            {"id": "7", "desc": "Over 1.5", "odds": "1.12"},
            {"id": "8", "desc": "Under 1.5", "odds": "5.00"},
        ])
        with patch("linecraft.espn.research_fixtures", return_value=[row]), patch("linecraft.espn.h2h", return_value=[]):
            keeps, ready = totals.best_per_game([], board, rank_by="probability")
        self.assertEqual(len(ready), 1)
        self.assertEqual(ready[0]["selection"], "Over 1.5")
        # Market p = (1/1.12)/(1/1.12+1/5) = 0.8170; model cap 0.90 -> 0.8585.
        self.assertAlmostEqual(ready[0]["modelP"], 0.8585, places=3)
        self.assertLess(ready[0]["modelP"], 0.87)

    def test_under_2_5_needs_the_low_average_total_ceiling(self) -> None:
        # 8/10 under 2.5 gives an 80% under rate, but the two 3-3 games push
        # the average total to 2.8; the backtest's 2.2 ceiling rejects it.
        row = self._row([(1, 1)] * 8 + [(3, 3)] * 2, [(1, 1)] * 8 + [(3, 3)] * 2)
        board = [{
            "eventId": "sr:match:1", "sport": "Football", "home": "Alpha", "away": "Beta",
            "tournament": "Premier League",
            "markets": [{"id": "18", "specifier": "total=2.5", "outcomes": [
                {"id": "7", "desc": "Over 2.5", "odds": "2.00"},
                {"id": "8", "desc": "Under 2.5", "odds": "1.80"},
            ]}],
        }]
        with patch("linecraft.espn.research_fixtures", return_value=[row]), patch("linecraft.espn.h2h", return_value=[]):
            keeps, ready = totals.best_per_game([], board, rank_by="probability")
        self.assertEqual(ready, [])

        low = self._row([(1, 1)] * 10, [(1, 1)] * 10)
        with patch("linecraft.espn.research_fixtures", return_value=[low]), patch("linecraft.espn.h2h", return_value=[]):
            keeps, ready = totals.best_per_game([], board, rank_by="probability")
        self.assertEqual(len(ready), 1)
        self.assertEqual(ready[0]["selection"], "Under 2.5")
        self.assertEqual(ready[0]["specifier"], "total=2.5")

    def test_goals_first_uses_dc_only_when_no_goal_pick_is_supported(self) -> None:
        # Supported Over 1.5 goals AND a supported Home or Draw paying 2.50
        # (> 1.30): goals stay first, the higher DC price does not override.
        row = self._row([(2, 1)] * 10, [(0, 2)] * 10)
        board = [
            {
                "eventId": "sr:match:1", "sport": "Football", "home": "Alpha", "away": "Beta",
                "tournament": "Premier League",
                "markets": [
                    {"id": "18", "specifier": "total=1.5", "outcomes": [
                        {"id": "7", "desc": "Over 1.5", "odds": "1.30"},
                        {"id": "8", "desc": "Under 1.5", "odds": "3.50"},
                    ]},
                    {"id": "19", "specifier": "total=1.5", "outcomes": [
                        {"id": "21", "desc": "Over 1.5", "odds": "1.30"},
                    ]},
                    {"id": "10", "specifier": "", "outcomes": [
                        {"id": "11", "desc": "Home or Draw", "odds": "2.50"},
                    ]},
                ],
            },
        ]
        with patch("linecraft.espn.research_fixtures", return_value=[row]), patch("linecraft.espn.h2h", return_value=[]):
            keeps, ready = totals.best_per_game([], board, rank_by="goals_first")
        self.assertEqual(len(ready), 1)
        self.assertEqual(ready[0]["selection"], "Over 1.5")
        self.assertIn(ready[0]["marketId"], ("18", "19"))
        # No goals qualify (0% Over 1.5, nobody scores 2+): the draw-covering
        # Home or Draw is the fallback.
        fallback = self._row([(1, 0)] * 7 + [(0, 0)] * 3, [(0, 1)] * 7 + [(0, 0)] * 3)
        with patch("linecraft.espn.research_fixtures", return_value=[fallback]), patch("linecraft.espn.h2h", return_value=[]):
            keeps, ready = totals.best_per_game([], board, rank_by="goals_first")
        self.assertEqual(len(ready), 1)
        self.assertEqual(ready[0]["marketId"], "10")
        self.assertEqual(ready[0]["selection"], "Home or Draw")

    def test_team_goals_use_the_same_score_scale_and_report_observed_form(self) -> None:
        # A supported home Over 1.5 (8/10 scored 2+) against a weaker total:
        # its score includes the same form bonus as a total, so it wins.
        row = self._row([(3, 1)] * 8 + [(1, 1)] * 2, [(0, 2)] * 8 + [(1, 1)] * 2)
        board = [
            {
                "eventId": "sr:match:1", "sport": "Football", "home": "Alpha", "away": "Beta",
                "tournament": "Premier League",
                "markets": [
                    {"id": "18", "specifier": "total=1.5", "outcomes": [
                        {"id": "7", "desc": "Over 1.5", "odds": "1.30"},
                        {"id": "8", "desc": "Under 1.5", "odds": "3.50"},
                    ]},
                    {"id": "19", "specifier": "total=1.5", "outcomes": [
                        {"id": "21", "desc": "Over 1.5", "odds": "1.30"},
                    ]},
                ],
            },
        ]
        with patch("linecraft.espn.research_fixtures", return_value=[row]), patch("linecraft.espn.h2h", return_value=[]):
            keeps, ready = totals.best_per_game([], board)
        self.assertEqual(len(ready), 1)
        self.assertEqual(ready[0]["marketId"], "19")
        self.assertEqual(ready[0]["selection"], "Over 1.5")
        self.assertAlmostEqual(ready[0]["formRate"], 0.8, places=3)

    def test_draw_or_away_only_when_draw_prone_and_away_is_more_unbeaten(self) -> None:
        base = [{
            "id": "10",
            "specifier": "",
            "outcomes": [
                {"id": "11", "desc": "Home or Draw", "odds": "1.50"},
                {"id": "12", "desc": "Draw or Away", "odds": "2.00"},
                {"id": "13", "desc": "Home or Away", "odds": "1.40"},
            ],
        }]
        board = [{
            "eventId": "sr:match:1",
            "sport": "Football",
            "home": "Alpha",
            "away": "Beta",
            "markets": base,
        }]
        # Away unbeaten 10/10 but only 20% combined draws -> X2 loses money
        # overall in the corrected backtest, so skip it.
        away_wins = self._row([(0, 1)] * 6 + [(1, 0)] * 4, [(2, 0)] * 6 + [(1, 1)] * 4)
        with patch("linecraft.espn.research_fixtures", return_value=[away_wins]), patch("linecraft.espn.h2h", return_value=[]):
            keeps, ready = totals.best_per_game([], board, rank_by="probability")
        self.assertEqual(ready, [])

        draw_prone = self._row([(1, 1)] * 4 + [(0, 1)] * 6, [(2, 0)] * 6 + [(1, 1)] * 4)
        with patch("linecraft.espn.research_fixtures", return_value=[draw_prone]), patch("linecraft.espn.h2h", return_value=[]):
            keeps, ready = totals.best_per_game([], board, rank_by="probability")
        self.assertEqual(len(ready), 1)
        self.assertEqual(ready[0]["selection"], "Draw or Away")

    def test_home_or_away_is_never_selected(self) -> None:
        # Decisive profile (few draws) with only Home or Away priced: the old
        # rule took it below 25% draws, but it is the only draw-fatal DC.
        row = self._row([(2, 1), (1, 2)] * 5, [(1, 0), (2, 1), (0, 1), (1, 2), (1, 0)] * 2)
        board = [{
            "eventId": "sr:match:1",
            "sport": "Football",
            "home": "Alpha",
            "away": "Beta",
            "markets": [{
                "id": "10",
                "specifier": "",
                "outcomes": [{"id": "13", "desc": "Home or Away", "odds": "1.40"}],
            }],
        }]
        with patch("linecraft.espn.research_fixtures", return_value=[row]), patch("linecraft.espn.h2h", return_value=[]):
            keeps, ready = totals.best_per_game([], board, rank_by="probability")
        self.assertEqual(keeps, [])
        self.assertEqual(ready, [])


class RatingTests(unittest.TestCase):
    def test_adjust_lambdas_favours_the_stronger_side(self) -> None:
        from linecraft import rating

        strong_h, weak_a = rating.adjust_lambdas(1.5, 1.5, 0.9, 0.2)
        self.assertGreater(strong_h, 1.5)
        self.assertLess(weak_a, 1.5)
        even_h, even_a = rating.adjust_lambdas(1.5, 1.5, 0.5, 0.5)
        self.assertAlmostEqual(even_h, 1.5)
        self.assertAlmostEqual(even_a, 1.5)

    def test_minmax_normalizes_and_handles_flat_input(self) -> None:
        from linecraft import rating

        out = rating._minmax({"a": 1.0, "b": 3.0, "c": 5.0})
        self.assertEqual(out, {"a": 0.0, "b": 0.5, "c": 1.0})
        self.assertEqual(rating._minmax({"a": 2.0, "b": 2.0}), {"a": 0.5, "b": 0.5})

    def test_tier_score_orders_top_league_above_lower(self) -> None:
        from linecraft import rating

        self.assertGreater(rating.tier_score("eng.1"), rating.tier_score("eng.4"))
        self.assertEqual(rating.tier_score("unknown.league"), 0.5)


if __name__ == "__main__":
    unittest.main()
