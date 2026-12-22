import importlib.util
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location("share_lookup", ROOT / "scripts" / "share_lookup.py")
share_lookup = importlib.util.module_from_spec(SPEC)
assert SPEC.loader is not None
SPEC.loader.exec_module(share_lookup)


class LedgerTests(unittest.TestCase):
    def test_reimport_keeps_booked_odds_and_drops_placeholder_odds(self) -> None:
        prior = {
            "tickets": [
                {
                    "code": "BOOK01",
                    "algo": "dna",
                    "date": "2026-12-12",
                    "legs": [
                        ["Alpha", "Beta", "18", "Under", 2.5, 2.15],
                        ["Gamma", "Delta", "10", "Home or Draw", None, 1.30],
                    ],
                },
                {
                    "code": "REC001",
                    "algo": "reconstructed",
                    "date": "2026-12-12",
                    "legs": [
                        ["Epsilon", "Zeta", "18", "Under", 2.5, 17.0],
                        ["Eta", "Theta", "18", "Under", 2.5, 1.50],
                    ],
                },
            ]
        }
        incoming = [
            {
                "shareCode": "BOOK01",
                "createTime": "2026-12-12T09:03:39.267+00:00",
                "tally": {"win": 1, "loss": 2},
                "state": "LOST",
                "legs": [
                    {"home": "Alpha FC", "away": "Beta AFC", "marketId": "18", "selection": "Under 2.5", "line": 2.5, "odds": 1.01, "verdict": "loss"},
                    {"home": "Gamma", "away": "Delta", "marketId": "10", "selection": "Home or Draw", "line": None, "odds": 1.13, "verdict": "win"},
                    {"home": "Iota", "away": "Kappa", "marketId": "18", "selection": "Under 2.5", "line": 2.5, "odds": 19.0, "verdict": "loss"},
                ],
            },
            {
                "shareCode": "REC001",
                "createTime": "2026-12-13T07:34:10.387+00:00",
                "tally": {"loss": 1, "pending": 1},
                "state": "LOST",
                "legs": [
                    {"home": "Epsilon", "away": "Zeta", "marketId": "18", "selection": "Under 2.5", "line": 2.5, "odds": 17.0, "verdict": "loss"},
                    {"home": "Eta", "away": "Theta", "marketId": "18", "selection": "Under 2.5", "line": 2.5, "odds": 1.55, "verdict": "pending"},
                ],
            },
        ]
        with tempfile.TemporaryDirectory() as tmp:
            ledger_path = Path(tmp) / "tickets.json"
            ledger_path.write_text(json.dumps(prior), encoding="utf-8")
            with patch.object(share_lookup, "LEDGER", ledger_path):
                share_lookup.write_ledger(incoming)
            saved = {t["code"]: t for t in json.loads(ledger_path.read_text(encoding="utf-8"))["tickets"]}

        book = saved["BOOK01"]
        self.assertEqual(book["date"], "2026-12-12")
        self.assertEqual(book["legs"][0][5], 2.15)  # real booked odds survive
        self.assertEqual(book["legs"][1][5], 1.30)
        self.assertIsNone(book["legs"][2][5])  # no fake placeholder odds
        self.assertEqual(book["state"], "LOST")

        rec = saved["REC001"]
        self.assertIsNone(rec["legs"][0][5])  # settled reconstructed odds cleared
        self.assertEqual(rec["legs"][1][5], 1.55)  # pending leg keeps live odds
        self.assertEqual(rec["date"], "2026-12-13")

    def test_booked_odds_survive_settlement(self) -> None:
        """A ticket recorded from the live board keeps its real prices."""
        prior = {
            "tickets": [
                {
                    "code": "BOARD1",
                    "algo": "reconstructed",
                    "odds_booked": True,
                    "date": "2026-12-21",
                    "legs": [
                        ["Alpha", "Beta", "18", "Over", 1.5, 1.27],
                        ["Gamma", "Delta", "18", "Over", 1.5, 1.16],
                    ],
                }
            ]
        }
        incoming = [
            {
                "shareCode": "BOARD1",
                "createTime": "2026-12-21T10:00:00.000+00:00",
                "tally": {"win": 1, "loss": 1},
                "state": "LOST",
                "legs": [
                    {"home": "Alpha", "away": "Beta", "marketId": "18", "selection": "Over 1.5", "line": 1.5, "odds": 1.07, "verdict": "win"},
                    {"home": "Gamma", "away": "Delta", "marketId": "18", "selection": "Over 1.5", "line": 1.5, "odds": 17.0, "verdict": "loss"},
                ],
            }
        ]
        with tempfile.TemporaryDirectory() as tmp:
            ledger_path = Path(tmp) / "tickets.json"
            ledger_path.write_text(json.dumps(prior), encoding="utf-8")
            with patch.object(share_lookup, "LEDGER", ledger_path):
                share_lookup.write_ledger(incoming)
            saved = json.loads(ledger_path.read_text(encoding="utf-8"))["tickets"][0]

        self.assertEqual(saved["legs"][0][5], 1.27)  # booked price, not 1.07
        self.assertEqual(saved["legs"][1][5], 1.16)  # booked price, not 17.0
        self.assertTrue(saved["odds_booked"])
        self.assertEqual(saved["state"], "LOST")

    def test_verdict_reads_string_booleans_from_xml_payloads(self) -> None:
        self.assertEqual(share_lookup._verdict({"is_winning": "true", "match_status": "ended"}), "win")
        self.assertEqual(share_lookup._verdict({"is_winning": "1", "match_status": "ended"}), "win")
        self.assertEqual(share_lookup._verdict({"is_winning": 0, "match_status": "ended"}), "loss")
        self.assertEqual(share_lookup._verdict({"is_winning": 0, "match_status": "cancelled"}), "void")
        self.assertEqual(share_lookup._verdict({"is_winning": None, "match_status": "live"}), "pending")


if __name__ == "__main__":
    unittest.main()
