from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from ozon_monitor.prices import kopecks, prices
from ozon_monitor.storage import Product, Store


def product(sku="1", regular=10000, card=None):
    return Product(sku, "Тестовый товар", f"https://www.ozon.ru/product/{sku}/", regular, card)


class PriceTests(unittest.TestCase):
    def test_russian_money(self):
        self.assertEqual(kopecks("1\u2009234,50 ₽"), 123450)
        for value in ("0 ₽", "-100 ₽", "от 200 ₽", "123", "1 000 ₽ / мес"):
            self.assertIsNone(kopecks(value))

    def test_price_types_and_strikethrough(self):
        result = prices([{"text": "500 ₽", "card": True}, {"text": "600 ₽"},
                         {"text": "1000 ₽", "crossed": True},
                         {"text": "100 ₽", "installment": True}])
        self.assertEqual(result, (60000, 50000))

    def test_ambiguous_regular_is_not_a_discount(self):
        self.assertEqual(prices([{"text": "500 ₽"}, {"text": "900 ₽"}]), (None, None))


class HistoryTests(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.store = Store(Path(self.tmp.name) / "prices.sqlite3")

    def tearDown(self):
        self.store.close()
        self.tmp.cleanup()

    def test_first_scan_and_strict_threshold(self):
        self.store.save([product()])
        self.assertEqual(self.store.top()["compared"], 0)
        self.store.save([product(regular=7000)])
        self.assertEqual(self.store.top()["deals"], [])
        self.assertEqual(len(self.store.top(threshold=29)["deals"]), 1)

    def test_ranking_and_missing_removed_new_products(self):
        self.store.save([product("1"), product("2"), product("3"), product("4")])
        self.store.save([product("1", 6000), product("2", 4000),
                         product("3", None), product("5", 100)])
        result = self.store.top()
        self.assertEqual([d["sku"] for d in result["deals"]], ["2", "1"])
        self.assertEqual(result["compared"], 2)
        self.assertEqual(result["total"], 4)

    def test_price_types_never_mixed(self):
        self.store.save([product(regular=10000, card=None)])
        self.store.save([product(regular=None, card=4000)])
        self.assertEqual(self.store.top(price_kind="card")["compared"], 0)
        self.assertEqual(self.store.top()["compared"], 0)

    def test_previous_first_and_max_window(self):
        now = datetime.now(timezone.utc)
        self.store.save([product(regular=20000)], now - timedelta(days=40))
        self.store.save([product(regular=10000)], now - timedelta(days=2))
        self.store.save([product(regular=6000)], now - timedelta(days=1))
        self.store.save([product(regular=6000)], now)
        self.assertEqual(self.store.top()["deals"], [])
        self.assertEqual(self.store.top(baseline="first")["deals"][0]["drop_percent"], 70)
        self.assertEqual(self.store.top(baseline="max")["deals"][0]["drop_percent"], 40)

    def test_invalid_snapshot_does_not_replace_history(self):
        self.store.save([product()])
        for snapshot in ([], [product(regular=None)], [product(), product()]):
            with self.assertRaises(ValueError):
                self.store.save(snapshot)
        self.assertEqual(self.store.db.execute("SELECT COUNT(*) FROM runs").fetchone()[0], 1)


if __name__ == "__main__":
    unittest.main()
