import unittest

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

    def test_over_needs_both_teams_strong(self) -> None:
        strong = stats(5, 2.0, 1.0, 4, 1)
        one_side = stats(5, 0.8, 1.0, 1, 4)
        self.assertEqual(totals.decide(strong, strong, 2.5), "Over 2.5")
        self.assertIsNone(totals.decide(strong, one_side, 2.5))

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
            "selection": "Over 2.5",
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
        self.assertEqual(ready[0]["outcomeId"], "12")
        self.assertEqual(ready[0]["odds"], "2.05")
        self.assertEqual(ready[0]["marketId"], "18")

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

    def test_high_scoring_picks_highest_supported_line(self) -> None:
        high = self._side(2.5, 2.2, 1.8, {2.5: 5, 3.5: 4, 4.5: 3, 5.5: 2})
        self.assertEqual(totals.edge_decide(high, high), "Over 5.5")

    def test_no_lazy_over_2_5_fallback(self) -> None:
        mid = self._side(2.5, 1.8, 1.4, {2.5: 4, 3.5: 1})
        self.assertIsNone(totals.edge_decide(mid, mid))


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
        self.assertEqual(rule, "lockdown")

    def test_oneway_away_scoring_is_team_goals(self) -> None:
        home = self._stats([(1, 2), (0, 3), (1, 2), (1, 1), (0, 2)] * 2)
        away = self._stats([(2, 1), (3, 1), (2, 0), (1, 1), (2, 1)] * 2)
        spec, rule = totals.dna_decide(home, away)
        self.assertEqual(spec, "away_team15")
        self.assertEqual(rule, "oneway-away")

    def test_draw_heavy_pair_takes_dc_with_draw(self) -> None:
        home = self._stats([(2, 1), (1, 1), (1, 1), (0, 1), (2, 1), (1, 1), (0, 2), (1, 0), (2, 1), (1, 1)])
        away = self._stats([(1, 2), (1, 1), (1, 1), (1, 0), (1, 2), (1, 1), (2, 0), (0, 1), (1, 2), (1, 1)])
        spec, rule = totals.dna_decide(home, away)
        self.assertEqual(spec, "dc_1x")
        self.assertEqual(rule, "stalemate-dc")

    def test_decisive_pair_takes_home_or_away(self) -> None:
        home = self._stats([(2, 1), (1, 2)] * 5)
        away = self._stats([(1, 0), (2, 1), (0, 1), (1, 2), (1, 0)] * 2)
        spec, rule = totals.dna_decide(home, away)
        self.assertEqual(spec, "dc_12")
        self.assertEqual(rule, "decisive-dc")


class Dna2Tests(unittest.TestCase):
    def _stats(self, pairs):
        games = [{"gf": gf, "ga": ga, "total": gf + ga, "date": "2026-12-01"} for gf, ga in pairs]
        n = len(games)
        return {"n": n, "gfa": sum(gf for gf, _ in pairs) / n, "gaa": sum(ga for _, ga in pairs) / n, "games": games}

    def test_safe_lockdown_needs_sixty_percent_under(self) -> None:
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
        home = self._stats([(2, 1), (1, 1), (1, 1), (0, 1), (2, 1), (1, 1), (0, 2), (1, 0), (2, 1), (1, 1)])
        away = self._stats([(1, 0), (1, 1), (2, 1), (0, 0), (1, 1), (2, 0), (1, 1), (0, 1), (1, 0), (0, 0)])
        spec, rule = totals.dna2_decide(home, away)
        self.assertEqual(spec, "dc_1x")
        self.assertEqual(rule, "safe-stalemate-dc")


class Dna3Tests(unittest.TestCase):
    def _stats(self, pairs):
        games = [{"gf": gf, "ga": ga, "total": gf + ga, "date": "2026-12-01"} for gf, ga in pairs]
        n = len(games)
        return {"n": n, "gfa": sum(gf for gf, _ in pairs) / n, "gaa": sum(ga for _, ga in pairs) / n, "games": games}

    def test_safe_lockdown_needs_sixty_percent_under(self) -> None:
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
        # Backtest: 1X at 70%+ is +1.4% ROI, X2 at 70%+ is +0.5%. With both
        # sides strong, the DC covers whichever is more unbeaten.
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
