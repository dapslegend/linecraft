import unittest
from unittest.mock import patch

from linecraft import espn


def fixture_event(event_id, home, away, home_id, away_id, date, completed=False):
    def side(team_id, name, role):
        return {
            "homeAway": role,
            "team": {"id": team_id, "displayName": name, "abbreviation": name[:3].upper()},
            "form": "WWDLW",
        }

    status = {"type": {"name": "STATUS_FULL_TIME" if completed else "STATUS_SCHEDULED", "completed": completed}}
    return {
        "id": event_id,
        "date": date,
        "competitions": [{
            "status": status,
            "competitors": [
                side(home_id, home, "home"),
                side(away_id, away, "away"),
            ],
        }],
    }


def schedule_event(date, mine_id, my_score, their_score):
    def comp(team_id, score):
        return {"team": {"id": team_id, "displayName": "T" + team_id}, "score": {"value": score}}

    return {
        "date": date,
        "competitions": [{
            "status": {"type": {"name": "STATUS_FULL_TIME", "completed": True}},
            "competitors": [comp(mine_id, my_score), comp("9", their_score)],
        }],
    }


class EspnTests(unittest.TestCase):
    def test_pull_fixtures_skips_finished_games(self) -> None:
        board = {
            "leagues": [{"name": "Test League"}],
            "events": [
                fixture_event("1", "Home", "Away", "10", "11", "2026-12-12T15:00Z"),
                fixture_event("2", "Done", "Gone", "12", "13", "2026-12-12T12:00Z", completed=True),
            ],
        }
        with patch("linecraft.espn._get", return_value=board):
            rows = espn.pull_fixtures(["eng.1"], "2026-12-12", 0)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["home"], "Home")
        self.assertEqual(rows[0]["away"], "Away")
        self.assertEqual(rows[0]["homeId"], "10")

    def test_team_last_n_returns_newest_finished_games(self) -> None:
        payload = {"events": [
            schedule_event("2026-12-06T14:00Z", "10", 2, 2),
            schedule_event("2026-12-03T19:00Z", "10", 1, 1),
            {"date": "2026-12-20T14:00Z", "competitions": [{
                "status": {"type": {"name": "STATUS_SCHEDULED", "completed": False}},
                "competitors": [{"team": {"id": "10"}, "score": None}],
            }]},
        ]}
        with patch("linecraft.espn._get", return_value=payload):
            games = espn.team_last_n("eng.1", "10", 5)
        self.assertEqual(len(games), 2)
        self.assertEqual(games[0]["date"], "2026-12-06T14:00Z")
        self.assertEqual(games[0]["gf"], 2)
        self.assertEqual(games[0]["total"], 4)

    def test_form_stats_counts_lines(self) -> None:
        games = [{"gf": 0, "ga": 1, "total": 1}, {"gf": 2, "ga": 2, "total": 4}]
        out = espn.form_stats(games, 2.5)
        self.assertEqual(out["n"], 2)
        self.assertEqual(out["gfa"], 1.0)
        self.assertEqual(out["gaa"], 1.5)
        self.assertEqual(out["over"], 1)
        self.assertEqual(out["under"], 1)

    def test_h2h_parses_past_meeting_scores(self) -> None:
        payload = {"seasonseries": [{
            "type": "head-to-head",
            "events": [
                {"date": "2025-01-01", "statusType": {"completed": True},
                 "competitors": [{"score": "2"}, {"score": "2"}]},
                {"date": "2024-01-01", "statusType": {"completed": True},
                 "competitors": [{"score": "1"}, {"score": "0"}]},
            ],
        }]}
        with patch("linecraft.espn._get", return_value=payload):
            games = espn.h2h("eng.1", "1", 5)
        self.assertEqual(len(games), 2)
        self.assertEqual(games[0]["total"], 4)

    def test_window_uses_single_days(self) -> None:
        self.assertEqual(espn._days("2026-12-12", 1), ["20261212", "20261213"])
        self.assertEqual(espn._days("2026-12-11", 0), ["20261211"])

    def test_completed_accepts_cup_finals_and_rejects_partial_period(self) -> None:
        self.assertTrue(espn._completed({"status": {"type": {"name": "STATUS_FINAL_PEN"}}}))
        self.assertTrue(espn._completed({"status": {"type": {"name": "STATUS_FINAL_AET"}}}))
        self.assertFalse(espn._completed({"status": {"type": {"name": "STATUS_END_PERIOD"}}}))


if __name__ == "__main__":
    unittest.main()
