from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest

from ozon_monitor.gui import FavoritesApp
from ozon_monitor.history import chart_layout
from ozon_monitor.storage import Product, Store


def observation(hour, price, present=True):
    at = datetime(2026, 11, 5, 10, tzinfo=timezone.utc) + timedelta(hours=hour)
    return {"observed_at": at.isoformat(), "price": price, "present": present}


class ProjectionTests(unittest.TestCase):
    def test_time_spacing_is_proportional_and_unknown_price_stays_a_gap(self):
        layout = chart_layout([observation(0, 10000), observation(1, None), observation(10, 8000)], 1000, 400)
        a, b, c = layout["points"]
        self.assertAlmostEqual((b["x"] - a["x"]) / (c["x"] - a["x"]), 0.1)
        self.assertIsNone(b["y"])
        self.assertGreater(c["y"], a["y"])

    def test_constant_single_and_empty_series(self):
        self.assertIsNone(chart_layout([], 1000, 400))
        self.assertIsNone(chart_layout([observation(0, None)], 1000, 400))
        layout = chart_layout([observation(0, 10000), observation(1, 10000)], 1000, 400)
        self.assertEqual(layout["points"][0]["y"], layout["points"][1]["y"])
        single = chart_layout([observation(0, 10000)], 1000, 400)
        self.assertEqual(len(single["x_ticks"]), 1)
        self.assertGreater(single["points"][0]["x"], single["left"])


class HistoryTests(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.path = Path(self.tmp.name) / "prices.sqlite3"
        self.store = Store(self.path)

    def tearDown(self):
        self.store.close()
        self.tmp.cleanup()

    def snapshot(self, hour, price, present=True):
        products = [Product("999", "Другой товар", "https://www.ozon.ru/product/999/", displayed=20000)]
        if present:
            products.append(Product("1", "Товар для графика", "https://www.ozon.ru/product/1/", displayed=price, regular=30000))
        self.store.save(products, datetime.fromisoformat(observation(hour, price)["observed_at"]))

    def test_history_retains_missing_and_removed_observations(self):
        self.snapshot(-1, None, present=False)
        self.snapshot(0, 10000)
        self.snapshot(1, None)
        self.snapshot(2, 9000)
        self.snapshot(3, None, present=False)
        self.snapshot(10, 8000)
        history = self.store.price_history("1")
        self.assertEqual([p["price"] for p in history], [10000, None, 9000, None, 8000])
        self.assertEqual([p["present"] for p in history], [1, 1, 1, 0, 1])
        self.assertEqual(self.store.price_history("1", "regular")[1]["price"], 30000)
        self.assertEqual(self.store.price_history("2"), [])
        with self.assertRaises(ValueError):
            self.store.price_history("1", "invalid")

    def test_graph_gaps_hover_switching_and_refresh(self):
        self.snapshot(0, 10000)
        self.snapshot(1, None)
        self.snapshot(2, 9000)
        self.snapshot(10, 8000)
        app = FavoritesApp(self.path, auto_refresh=False)
        try:
            app.tree.selection_set("1")
            app.selection_changed()
            app.show_history()
            app.root.update()
            chart = app.history_window
            chart.draw()
            self.assertEqual(len(chart.canvas.find_withtag("price_point")), 3)
            self.assertEqual(len(chart.canvas.find_withtag("price_line")), 1)
            gap = chart.layout["points"][1]
            chart.inspect_point(SimpleNamespace(x=gap["x"]))
            self.assertIn("Цена не распознана", chart.hover.get())
            chart.inspect_point(SimpleNamespace(x=chart.layout["points"][-1]["x"]))
            self.assertIn("80.00 ₽", chart.hover.get())
            for size in ("1060x620", "760x460"):
                chart.root.geometry(size)
                app.root.update()
                self.assertGreater(chart.canvas.winfo_height(), 100)
                self.assertLessEqual(chart.canvas.winfo_rooty()+chart.canvas.winfo_height(), chart.root.winfo_rooty()+chart.root.winfo_height())
            self.snapshot(11, 7000)
            app.reload()
            self.assertEqual(chart.points[-1]["price"], 7000)
            app.tree.selection_set("999")
            app.selection_changed()
            self.assertEqual(chart.item["sku"], "999")
            self.assertTrue(all(p["price"] == 20000 for p in chart.points))
            app.show_history()
            self.assertIs(app.history_window, chart)
        finally:
            app.close()
