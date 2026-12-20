import json
import os
import unittest
import urllib.error
from unittest.mock import patch

from linecraft.book import BookError, assert_share_only, share_sporty
from linecraft.config import load_config
from linecraft.feeds import pull_games, sporty_urls
from linecraft.__main__ import selections_from_keeps
from linecraft.grok import draw_form_ok, importance_ok, over_is_strict, result_call, under_is_strict


class BookTests(unittest.TestCase):
    def test_config_refuses_a_stake(self) -> None:
        with self.assertRaises(ValueError):
            with patch("linecraft.config.Path.exists", return_value=True), patch(
                "linecraft.config.Path.read_text",
                return_value=json.dumps({"book": {"stake": True, "mode": "share"}}),
            ):
                load_config("config.example.json")

    def test_default_config_is_share_only_and_grok_on(self) -> None:
        config = load_config(None)
        self.assertEqual(config["provider"], "sporty")
        self.assertTrue(config["grok"]["enabled"])
        self.assertEqual(config["grok"]["model"], "grok-4.7")
        self.assertFalse(config["book"]["stake"])
        assert_share_only(config)

    def test_share_payload_has_string_odds_and_no_stake(self) -> None:
        captured = {}

        class FakeResp:
            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

            def read(self):
                return json.dumps({"bizCode": 10000, "data": {"shareCode": "TEST01"}}).encode()

        def fake_urlopen(req, timeout=0, **kwargs):
            captured["body"] = json.loads(req.data.decode())
            captured["url"] = req.full_url
            return FakeResp()

        with patch("linecraft.book.urllib.request.urlopen", fake_urlopen):
            result = share_sporty(
                [{
                    "eventId": "sr:match:1",
                    "marketId": "18",
                    "specifier": "total=2.5",
                    "outcomeId": "12",
                    "odds": 1.9,
                }]
            )
        self.assertEqual(result["data"]["shareCode"], "TEST01")
        selection = captured["body"]["selections"][0]
        self.assertEqual(selection["odds"], "1.90")
        self.assertNotIn("stake", captured["body"])
        self.assertNotIn("stake", selection)
        self.assertIn("/orders/share", captured["url"])

    def test_share_uses_region_and_retries_throttling(self) -> None:
        calls = []

        class FakeResp:
            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

            def read(self):
                return json.dumps({"bizCode": 10000, "data": {"shareCode": "TEST02"}}).encode()

        def fake_urlopen(req, timeout=0, **kwargs):
            calls.append(req)
            if len(calls) < 3:
                raise urllib.error.HTTPError(req.full_url, 403, "Forbidden", {}, None)
            return FakeResp()

        with patch.dict(os.environ, {"SPORTY_REGION": "ke", "SPORTY_ORIGIN": "https://example.test/"}, clear=False), \
                patch("linecraft.book.urllib.request.urlopen", fake_urlopen), \
                patch("linecraft.book.time.sleep") as sleep:
            result = share_sporty(
                [{
                    "eventId": "sr:match:1",
                    "marketId": "18",
                    "specifier": "total=2.5",
                    "outcomeId": "12",
                    "odds": 1.9,
                }]
            )
        self.assertEqual(result["data"]["shareCode"], "TEST02")
        self.assertEqual(len(calls), 3)
        self.assertEqual(calls[0].full_url, "https://example.test/api/ke/orders/share")
        self.assertEqual(calls[0].headers.get("Current-country"), "KE")
        self.assertEqual(calls[0].headers.get("Referer"), "https://example.test/ke/")
        self.assertEqual(sleep.call_count, 2)

    def test_sporty_urls_normalises_region_and_origin(self) -> None:
        with patch.dict(os.environ, {"SPORTY_REGION": " KE ", "SPORTY_ORIGIN": "https://example.test/"}, clear=False):
            urls = sporty_urls()
        self.assertEqual(urls["share"], "https://example.test/api/ke/orders/share")
        self.assertEqual(urls["upcoming"], "https://example.test/api/ke/factsCenter/pcUpcomingEvents")

    def test_get_falls_back_to_reader_when_direct_is_forbidden(self) -> None:
        from linecraft import feeds

        class Resp:
            def __init__(self, body):
                self.body = body

            def read(self):
                return self.body

            def __enter__(self):
                return self

            def __exit__(self, *exc):
                return False

        calls = []

        def fake_urlopen(req, timeout=None, context=None):
            calls.append(req.full_url)
            if req.full_url.startswith("https://r.jina.ai/"):
                return Resp(b'{"bizCode": 10000, "data": [1]}')
            raise urllib.error.HTTPError(req.full_url, 403, "Forbidden", {}, None)

        with patch.dict(os.environ, {"SPORTY_VIA": "auto"}, clear=False), patch(
            "linecraft.feeds.urllib.request.urlopen", side_effect=fake_urlopen
        ), patch("linecraft.feeds.time.sleep"):
            payload = feeds._get("https://example.test/api/ng/factsCenter/sportList")
        self.assertEqual(payload["bizCode"], 10000)
        self.assertTrue(calls[-1].startswith("https://r.jina.ai/https://example.test/"))

    def test_get_direct_mode_never_uses_the_reader(self) -> None:
        from linecraft import feeds

        def fake_urlopen(req, timeout=None, context=None):
            raise urllib.error.HTTPError(req.full_url, 403, "Forbidden", {}, None)

        with patch.dict(os.environ, {"SPORTY_VIA": "direct"}, clear=False), patch(
            "linecraft.feeds.urllib.request.urlopen", side_effect=fake_urlopen
        ), patch("linecraft.feeds.time.sleep"):
            with self.assertRaises(feeds.FeedError):
                feeds._get("https://example.test/api/ng/factsCenter/sportList")

    def test_unknown_provider_is_refused(self) -> None:
        with self.assertRaises(Exception):
            pull_games({"provider": "stake-now", "sports": []})

    def test_research_without_outcome_id_is_not_booked(self) -> None:
        ready = selections_from_keeps([{"eventId": "1", "selection": "Home", "fact": "x" * 50}])
        self.assertEqual(ready, [])

    def test_assert_share_only_rejects_bet_mode(self) -> None:
        with self.assertRaises(BookError):
            assert_share_only({"book": {"enabled": True, "mode": "bet", "stake": False}})

    def test_default_window_is_1am_to_midnight_and_cap_50(self) -> None:
        config = load_config(None)
        self.assertEqual(config["window"]["start"], "01:00")
        self.assertEqual(config["window"]["end"], "24:00")
        self.assertEqual(config["max_legs"], 50)

    def test_text_pick_matches_live_grid_outcome(self) -> None:
        ready = selections_from_keeps(
            [{"eventId": "sr:match:9", "selection": "Under 2.5", "fact": "x" * 50}],
            [{
                "eventId": "sr:match:9",
                "markets": [{
                    "id": "18",
                    "specifier": "total=2.5",
                    "outcomes": [
                        {"id": "12", "desc": "Over", "odds": "1.91"},
                        {"id": "13", "desc": "Under", "odds": "1.91"},
                    ],
                }],
            }],
        )
        self.assertEqual(ready[0]["outcomeId"], "13")
        self.assertEqual(ready[0]["odds"], "1.91")
        self.assertIsInstance(ready[0]["odds"], str)

    def test_text_pick_rejects_banned_market_and_line(self) -> None:
        fixture = {
            "eventId": "sr:match:9",
            "markets": [
                {
                    "id": "18",
                    "specifier": "total=2.5",
                    "outcomes": [{"id": "12", "desc": "Over 2.5", "odds": "2.10"}],
                },
                {
                    "id": "68",
                    "specifier": "total=0.5",
                    "outcomes": [{"id": "68", "desc": "Over 0.5", "odds": "1.50"}],
                },
                {
                    "id": "18",
                    "specifier": "total=1.5",
                    "outcomes": [{"id": "15", "desc": "Over 1.5", "odds": "1.05"}],
                },
            ],
        }
        for selection in ("Over 2.5", "Over 0.5", "Over 1.5"):
            ready = selections_from_keeps(
                [{"eventId": "sr:match:9", "selection": selection, "fact": "x" * 50}],
                [fixture],
            )
            self.assertEqual(ready, [], selection)

    def test_under_without_both_teams_is_rejected(self) -> None:
        self.assertFalse(under_is_strict("Home scored only 1 in last 5. Away was not confirmed."))
        self.assertTrue(under_is_strict(
            "Both teams are very low scoring. Home scored only 1 in last 5 and away failed to score in 3."
        ))

    def test_over_needs_both_teams_above_the_line(self) -> None:
        h2h = "Diriangen scored 37 goals in 9 meetings with Rancho Santana, 4.11 per game, and 8 of 9 finished over 2.5."
        self.assertFalse(over_is_strict(h2h, "Over 2.5"))
        one_side = "Home average 2.4 goals per game. Away was not confirmed."
        self.assertFalse(over_is_strict(one_side, "Over 2.5"))
        both = "Home average 1.8 goals per game and away average 1.6 goals per game this season."
        self.assertTrue(over_is_strict(both, "Over 2.5"))
        short = "Home average 1.1 goals per game and away average 1.0 goals per game."
        self.assertFalse(over_is_strict(short, "Over 2.5"))

    def test_selection_policy_bans_lines_and_first_half_market(self) -> None:
        from linecraft.grok import selection_policy_ok

        self.assertTrue(selection_policy_ok("18", "Under 2.5", "total=2.5"))
        self.assertTrue(selection_policy_ok("18", "Over", "total=1.5"))
        self.assertTrue(selection_policy_ok("19", "Over 1.5"))
        self.assertFalse(selection_policy_ok("18", "Over 2.5", "total=2.5"))
        self.assertFalse(selection_policy_ok("18", "Over 3.5", "total=3.5"))
        self.assertFalse(selection_policy_ok("18", "Under 1.5", "total=1.5"))
        self.assertFalse(selection_policy_ok("68", "Under 2.5", "total=2.5"))
        self.assertFalse(selection_policy_ok("20", "Over 2.5"))
        self.assertFalse(selection_policy_ok("", "Over 4.5"))
        self.assertFalse(selection_policy_ok("10", "Home or Away"))
        self.assertTrue(selection_policy_ok("10", "Home or Draw"))
        self.assertTrue(selection_policy_ok("10", "Draw or Away"))

    def test_result_needs_a_double_expected_goals_gap(self) -> None:
        close = "Home xG 1.40 and away xG 1.43. Both sides are in the same band."
        self.assertEqual(result_call(close, "home"), "home")
        self.assertEqual(result_call(close, "away"), "away")
        self.assertEqual(result_call(close, "draw"), "skip")
        away_clear = "Home xG 0.80, away xG 1.70. Away expected goals are more than twice home."
        self.assertEqual(result_call(away_clear, "away"), "away")
        self.assertEqual(result_call(away_clear, "home"), "home")
        home_short = "Home xG 1.80 and away xG 1.10. Home is better but not twice away."
        self.assertEqual(result_call(home_short, "home"), "home")
        self.assertEqual(result_call("Cali are 3rd with 25 points from 13 games.", "home"), "home")
        draws = "home 2 draws in last 5. away 3 draws in last 5."
        self.assertTrue(draw_form_ok(draws))
        self.assertEqual(result_call(draws, "draw"), "draw")
        self.assertEqual(result_call(draws, "home or away"), "home or away")
        self.assertEqual(result_call("home 1 draws in last 5. away 3 draws in last 5.", "draw"), "skip")
        self.assertEqual(result_call("home 2 draws in last 5.", "home or draw"), "skip")
        self.assertTrue(importance_ok("Cali are 3rd with 7 points from 4."))
        self.assertFalse(importance_ok("Friendly. Cali are 3rd with 7 points from 4."))
        self.assertFalse(importance_ok("Both teams are low scoring."))


if __name__ == "__main__":
    unittest.main()
