from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch
import unittest

from ozon_monitor.gui import FavoritesApp, visible_items
from ozon_monitor.storage import Product, Store


def product(sku, price, title=None, regular=None):
    return Product(sku, title or f"Товар {sku}", f"https://www.ozon.ru/product/{sku}/", regular=regular, displayed=price)


class FavoritesTests(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.path = Path(self.tmp.name) / "prices.sqlite3"
        self.store = Store(self.path)

    def tearDown(self):
        self.store.close()
        self.tmp.cleanup()

    def seed(self):
        self.store.save([product("1", 10000, "Альфа"), product("2", 10000, "Бета"),
                         product("3", 10000), product("4", 10000), product("9", 10000)])
        self.store.save([product("1", 5000, "Альфа"), product("2", 9500, "Бета"),
                         product("3", 12000), product("4", None), product("5", 100)])

    def test_all_favorites_include_unknown_and_new_but_not_removed(self):
        self.seed()
        items = {i["sku"]: i for i in self.store.favorites()["items"]}
        self.assertEqual(set(items), {"1", "2", "3", "4", "5"})
        self.assertEqual(items["1"]["change_percent"], -50)
        self.assertEqual(items["2"]["change_percent"], -5)
        self.assertEqual(items["3"]["change_percent"], 20)
        self.assertIsNone(items["4"]["price"])
        self.assertEqual(items["4"]["reference_price"], 10000)
        self.assertIsNone(items["4"]["change_percent"])
        self.assertIsNone(items["5"]["reference_price"])
        self.assertIsNone(items["5"]["change_percent"])

    def test_previous_known_price_skips_missing_and_never_mixes_types(self):
        self.store.save([product("1", 10000, regular=50000)])
        self.store.save([product("1", None, regular=40000)])
        self.store.save([product("1", 9500, regular=20000)])
        item = self.store.favorites()["items"][0]
        self.assertEqual(item["reference_price"], 10000)
        self.assertEqual(item["change_percent"], -5)
        self.assertEqual(self.store.favorites("regular")["items"][0]["reference_price"], 40000)

    def test_numeric_sort_in_both_directions_keeps_unknown_last(self):
        self.seed()
        items = self.store.favorites()["items"]
        self.assertEqual([i["sku"] for i in visible_items(items)], ["1", "2", "3", "4", "5"])
        self.assertEqual([i["sku"] for i in visible_items(items, descending=True)], ["3", "2", "1", "4", "5"])
        self.assertEqual([i["sku"] for i in visible_items(items, sort_by="price")], ["5", "1", "2", "3", "4"])
        self.assertEqual([i["sku"] for i in visible_items(items, only_deals=True)], ["1", "2"])
        self.assertEqual([i["sku"] for i in visible_items(items, query="АЛЬФА")], ["1"])

    def test_empty_database(self):
        self.assertEqual(self.store.favorites()["items"], [])
        with self.assertRaises(ValueError):
            self.store.favorites("invalid")

    def test_window_search_sort_refresh_and_layout(self):
        self.seed()
        app = FavoritesApp(self.path, auto_refresh=False, baseline="previous")
        try:
            app.root.update()
            self.assertEqual(list(app.tree.get_children()), ["1", "2", "3", "4", "5"])
            self.assertEqual(app.tree.item("1", "values")[3], "−50,00%")
            app.sort("change_percent")
            self.assertEqual(app.tree.get_children()[0], "3")
            app.search.set("БЕТА")
            self.assertEqual(list(app.tree.get_children()), ["2"])
            app.search.set("Нет такого товара")
            self.assertEqual(app.tree.get_children(), ())
            self.assertEqual(str(app.open_button["state"]), "disabled")
            app.search.set("")
            self.store.save([product("7", 20000, "Новый список")])
            app.reload()
            self.assertEqual(list(app.tree.get_children()), ["7"])
            for size in ("1280x760", "920x520"):
                app.root.geometry(size)
                app.root.update()
                for widget in (app.refresh_button, app.open_button, app.history_button, app.search_entry):
                    self.assertTrue(widget.winfo_ismapped())
                    self.assertLessEqual(widget.winfo_rooty() + widget.winfo_height(), app.root.winfo_rooty() + app.root.winfo_height())
                    self.assertLessEqual(widget.winfo_rootx() + widget.winfo_width(), app.root.winfo_rootx() + app.root.winfo_width())
        finally:
            app.close()

    def test_first_baseline_and_colors_survive_repeated_identical_checks(self):
        self.seed()
        self.store.save([product("1", 5000, "Альфа"), product("2", 12000, "Бета")])
        first = {i["sku"]: i for i in self.store.favorites(baseline="first")["items"]}
        self.assertEqual(first["1"]["reference_price"], 10000)
        self.assertEqual(first["1"]["change_percent"], -50)
        self.assertEqual(first["2"]["change_percent"], 20)
        self.assertEqual(self.store.favorites()["items"][0]["change_percent"], 0)
        app = FavoritesApp(self.path, auto_refresh=False)
        try:
            self.assertEqual(app.baseline, "first")
            self.assertEqual(app.tree.item("1", "tags"), ("down",))
            self.assertEqual(app.tree.item("2", "tags"), ("up",))
            self.store.save([product("1", 5000), product("2", 12000)])
            app.reload()
            self.assertEqual(app.tree.item("1", "tags"), ("down",))
            self.assertEqual(app.tree.item("2", "tags"), ("up",))
            app.baseline_label.set("Предыдущей проверкой")
            app.change_baseline()
            self.assertEqual(app.tree.item("1", "values")[3], "0,00%")
        finally:
            app.close()
        reopened = FavoritesApp(self.path, auto_refresh=False)
        try:
            self.assertEqual(reopened.baseline, "previous")
        finally:
            reopened.close()

    def test_refresh_runs_scan_without_blocking_and_updates_membership(self):
        self.seed()
        app = FavoritesApp(self.path, auto_refresh=False)
        child = Mock()
        child.poll.return_value = None
        try:
            with patch("ozon_monitor.gui.subprocess.Popen", return_value=child) as launch:
                app.refresh_from_ozon()
                args = launch.call_args.args[0]
                self.assertIn("scan", args)
                self.assertIn("--notify", args)
                self.assertEqual(str(app.refresh_button["state"]), "disabled")
                app.refresh_from_ozon()
                self.assertEqual(launch.call_count, 1)
                # The background scan saves the fresh Ozon membership.
                self.store.save([product("1", 5000), product("7", 2000)])
                child.poll.return_value = 0
                app.root.after_cancel(app.scan_timer)
                app.check_scan()
                self.assertEqual(set(app.tree.get_children()), {"1", "7"})
                self.assertIn("удалено: 4", app.operation.get())
                self.assertIn("Добавлено: 1", app.operation.get())
                self.assertEqual(str(app.refresh_button["state"]), "normal")
                self.assertEqual(app.tree.item("1", "tags"), ("down",))
        finally:
            app.close()

    def test_failed_scan_shows_error_and_keeps_saved_rows(self):
        self.seed()
        app = FavoritesApp(self.path, auto_refresh=False)
        child = Mock()
        child.poll.return_value = None
        try:
            with patch("ozon_monitor.gui.subprocess.Popen", return_value=child):
                app.refresh_from_ozon()
            app.scan_path.write_text("Ошибка: Ozon недоступен\n", encoding="utf-8")
            child.poll.return_value = 1
            app.root.after_cancel(app.scan_timer)
            app.check_scan()
            self.assertEqual(len(app.tree.get_children()), 5)
            self.assertIn("Ozon недоступен", app.operation.get())
            self.assertEqual(str(app.refresh_button["state"]), "normal")
        finally:
            app.close()
