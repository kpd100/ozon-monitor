from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
import unittest

from ozon_monitor.locking import run_lock
from ozon_monitor.notifications import build_window, demo_payload, deliver_pending, queue_notification, valid_product_url
from ozon_monitor.storage import Product, Store


class NotificationsTests(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.folder = Path(self.tmp.name)
        self.store = Store(self.folder / "prices.sqlite3")

    def tearDown(self):
        self.store.close()
        self.tmp.cleanup()

    def result(self):
        result = self.store.top(5, price_kind="displayed", inclusive=True)
        result.update(threshold_percent=5, threshold_inclusive=True, price_kind="displayed", baseline="previous")
        return result

    def add_snapshot(self, prices):
        self.store.save([Product(str(n), f"Товар {n}", f"https://www.ozon.ru/product/{n}/", displayed=p)
                         for n, p in enumerate(prices, 1)])

    def test_five_percent_inclusive_and_favorable_only(self):
        self.add_snapshot([10000] * 4)
        self.add_snapshot([9500, 9501, 10000, 11000])
        self.assertEqual([d["sku"] for d in self.result()["deals"]], ["1"])
        self.add_snapshot([9500, 9501, 10000, 11000])
        self.assertEqual(self.result()["deals"], [])
        self.assertEqual(self.store.top(0, price_kind="displayed", inclusive=True)["deals"], [])

    def test_notification_is_delivered_once(self):
        self.add_snapshot([10000])
        self.add_snapshot([9000])
        result = self.result()
        self.assertTrue(queue_notification(self.store, result))
        with patch("ozon_monitor.notifications.launch_window") as show:
            self.assertEqual(deliver_pending(self.store, self.folder), 1)
            self.assertFalse(queue_notification(self.store, result))
            self.assertEqual(deliver_pending(self.store, self.folder), 0)
            show.assert_called_once()

    def test_failure_keeps_pending_report(self):
        self.add_snapshot([10000])
        self.add_snapshot([9000])
        queue_notification(self.store, self.result())
        with patch("ozon_monitor.notifications.launch_window", side_effect=RuntimeError("No desktop")):
            with self.assertRaises(RuntimeError):
                deliver_pending(self.store, self.folder)
        with patch("ozon_monitor.notifications.launch_window") as show:
            self.assertEqual(deliver_pending(self.store, self.folder), 1)
            show.assert_called_once()

    def test_no_window_for_no_deals(self):
        self.add_snapshot([10000])
        self.assertFalse(queue_notification(self.store, self.result()))
        with patch("ozon_monitor.notifications.launch_window") as show:
            self.assertEqual(deliver_pending(self.store, self.folder), 0)
            show.assert_not_called()

    def test_overlapping_scans_rejected_and_lock_released(self):
        with run_lock(self.folder):
            with self.assertRaises(RuntimeError):
                with run_lock(self.folder):
                    pass
        with run_lock(self.folder):
            pass

    def test_only_product_links_can_open(self):
        self.assertTrue(valid_product_url("https://www.ozon.ru/product/123/"))
        for url in ("javascript:alert(1)", "file:///secret", "https://www.ozon.ru.evil.com/product/123/"):
            self.assertFalse(valid_product_url(url))

    def test_window_buttons_fit_at_default_and_minimum_size(self):
        root, tree = build_window(demo_payload())
        try:
            def descendants(widget):
                for child in widget.winfo_children():
                    yield child
                    yield from descendants(child)
            for size in ("1180x560", "850x400"):
                root.geometry(size)
                root.update()
                self.assertEqual(len(tree.get_children()), 2)
                buttons = [w for w in descendants(root) if w.winfo_class() == "TButton"]
                self.assertEqual(len(buttons), 2)
                for button in buttons:
                    self.assertTrue(button.winfo_ismapped())
                    self.assertLessEqual(button.winfo_rooty() + button.winfo_height(),
                                         root.winfo_rooty() + root.winfo_height())
                    self.assertLessEqual(button.winfo_rootx() + button.winfo_width(),
                                         root.winfo_rootx() + root.winfo_width())
        finally:
            root.destroy()
