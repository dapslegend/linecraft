import importlib.util
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location("backtest_football_data", ROOT / "scripts" / "backtest_football_data.py")
backtest = importlib.util.module_from_spec(SPEC)
assert SPEC.loader is not None
SPEC.loader.exec_module(backtest)


class BacktestOddsTests(unittest.TestCase):
    def test_dc_price_keeps_the_books_margin(self) -> None:
        ml = [1.90, 3.40, 3.80]
        raw_1x = 1 / (1 / 1.90 + 1 / 3.40)
        fair_1x = 1 / ((1 / 1.90 + 1 / 3.40) / (1 / 1.90 + 1 / 3.40 + 1 / 3.80))
        price = backtest.dc_odds(ml, "1x")
        self.assertAlmostEqual(price, raw_1x, places=9)
        self.assertLess(price, fair_1x)
        self.assertAlmostEqual(backtest.dc_odds(ml, "x2"), 1 / (1 / 3.40 + 1 / 3.80), places=9)
        self.assertAlmostEqual(backtest.dc_odds(ml, "12"), 1 / (1 / 1.90 + 1 / 3.80), places=9)


if __name__ == "__main__":
    unittest.main()
