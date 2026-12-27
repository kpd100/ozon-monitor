"""Atomic snapshots and comparison of like-for-like prices (integer kopecks)."""
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
import sqlite3


@dataclass(frozen=True)
class Product:
    sku: str
    title: str
    url: str
    regular: int | None = None
    card: int | None = None
    displayed: int | None = None

    def __post_init__(self):
        if not self.sku.isdigit() or not self.title.strip():
            raise ValueError("Товар должен иметь числовой SKU и название")
        for price in (self.regular, self.card, self.displayed):
            if price is not None and (type(price) is not int or price <= 0):
                raise ValueError("Цена должна быть положительным числом копеек")


class Store:
    def __init__(self, path: Path):
        path.parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(path, timeout=30)
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA foreign_keys = ON")
        self.db.executescript("""
            CREATE TABLE IF NOT EXISTS runs (
                id INTEGER PRIMARY KEY, observed_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS samples (
                run_id INTEGER NOT NULL REFERENCES runs(id),
                sku TEXT NOT NULL, title TEXT NOT NULL, url TEXT NOT NULL,
                regular INTEGER CHECK(regular > 0), card INTEGER CHECK(card > 0),
                PRIMARY KEY(run_id, sku)
            );
            CREATE INDEX IF NOT EXISTS history_by_sku ON samples(sku, run_id);
            CREATE TABLE IF NOT EXISTS notifications (
                event_key TEXT PRIMARY KEY, payload TEXT NOT NULL,
                delivered_at TEXT
            );
        """)
        if "displayed" not in {r[1] for r in self.db.execute("PRAGMA table_info(samples)")}:
            self.db.execute("ALTER TABLE samples ADD COLUMN displayed INTEGER CHECK(displayed > 0)")
            self.db.commit()

    def close(self):
        self.db.close()

    def save(self, products: list[Product], at: datetime | None = None) -> int:
        # Empty/partial/error pages must never replace a valid snapshot.
        if not products or not any(p.regular or p.card or p.displayed for p in products):
            raise ValueError("Нет распознанных цен: снимок не сохранён")
        if len({p.sku for p in products}) != len(products):
            raise ValueError("Повторяющиеся SKU в снимке")
        observed_at = (at or datetime.now(timezone.utc)).astimezone(timezone.utc).isoformat()
        with self.db:
            run_id = self.db.execute(
                "INSERT INTO runs(observed_at) VALUES (?)", (observed_at,)
            ).lastrowid
            self.db.executemany(
                "INSERT INTO samples(run_id,sku,title,url,regular,card,displayed) VALUES (?, ?, ?, ?, ?, ?, ?)",
                [(run_id, p.sku, p.title, p.url, p.regular, p.card, p.displayed) for p in products],
            )
        return run_id

    def top(self, threshold=30, baseline="previous", price_kind="regular", days=30, inclusive=False):
        if baseline not in {"previous", "first", "max"}:
            raise ValueError("Неизвестная база сравнения")
        if price_kind not in {"regular", "card", "displayed"}:
            raise ValueError("Неизвестный тип цены")
        threshold = Decimal(str(threshold))
        if not threshold.is_finite() or not 0 <= threshold < 100:
            raise ValueError("Порог должен быть от 0 включительно до 100 исключительно")
        last = self.db.execute("SELECT * FROM runs ORDER BY id DESC LIMIT 1").fetchone()
        if last is None:
            return {"run_id": None, "observed_at": None, "total": 0, "compared": 0, "deals": []}
        current = self.db.execute("SELECT * FROM samples WHERE run_id=?", (last["id"],)).fetchall()
        cutoff = (datetime.fromisoformat(last["observed_at"]) - timedelta(days=days)).isoformat()
        deals, compared = [], 0
        for row in current:
            price = row[price_kind]
            if price is None:
                continue
            order = {"previous": "s.run_id DESC", "first": "s.run_id ASC",
                     "max": f"s.{price_kind} DESC, s.run_id DESC"}[baseline]
            time_filter = "AND r.observed_at >= ?" if baseline == "max" else ""
            params = [row["sku"], last["id"]] + ([cutoff] if baseline == "max" else [])
            previous = self.db.execute(f"""
                SELECT s.{price_kind} AS price, r.observed_at
                FROM samples s JOIN runs r ON r.id=s.run_id
                WHERE s.sku=? AND s.run_id<? AND s.{price_kind} IS NOT NULL
                {time_filter} ORDER BY {order} LIMIT 1
            """, params).fetchone()
            if previous is None:
                continue
            compared += 1
            drop = Decimal(previous["price"] - price) * 100 / previous["price"]
            if drop > 0 and (drop >= threshold if inclusive else drop > threshold):
                deals.append({"sku": row["sku"], "title": row["title"], "url": row["url"],
                              "price": price, "reference_price": previous["price"],
                              "reference_at": previous["observed_at"], "drop_percent": float(drop),
                              "saving": previous["price"] - price, "price_kind": price_kind})
        deals.sort(key=lambda d: (-d["drop_percent"], -d["saving"], d["sku"]))
        return {"run_id": last["id"], "observed_at": last["observed_at"], "total": len(current),
                "compared": compared, "deals": deals}

    def favorites(self, price_kind="displayed", baseline="previous"):
        """All products in the latest snapshot, including unknown prices.

        Previous means the last recognized price of the same SKU and price kind,
        matching the monitor's `previous` baseline. A missing price is never zero.
        """
        if price_kind not in {"displayed", "regular", "card"}:
            raise ValueError("Неизвестный тип цены")
        if baseline not in {"first", "previous"}:
            raise ValueError("Неизвестная база сравнения таблицы")
        aggregate = "MIN" if baseline == "first" else "MAX"
        comparison = "<=" if baseline == "first" else "<"
        last = self.db.execute("SELECT * FROM runs ORDER BY id DESC LIMIT 1").fetchone()
        if last is None:
            return {"run_id": None, "observed_at": None, "items": []}
        rows = self.db.execute(f"""
            SELECT s.sku, s.title, s.url, s.{price_kind} AS price,
                   p.{price_kind} AS reference_price, r.observed_at AS reference_at
            FROM samples s
            LEFT JOIN samples p ON p.sku=s.sku AND p.run_id=(
                SELECT {aggregate}(prior.run_id) FROM samples prior
                WHERE prior.sku=s.sku AND prior.run_id{comparison}s.run_id
                  AND prior.{price_kind} IS NOT NULL
            )
            LEFT JOIN runs r ON r.id=p.run_id
            WHERE s.run_id=?
        """, (last["id"],)).fetchall()
        items = []
        for row in rows:
            item = dict(row)
            item["change_percent"] = None
            if row["price"] is not None and row["reference_price"] is not None:
                item["change_percent"] = float(Decimal(row["price"] - row["reference_price"]) * 100 / row["reference_price"])
            items.append(item)
        return {"run_id": last["id"], "observed_at": last["observed_at"], "items": items}

    def price_history(self, sku, price_kind="displayed"):
        """Successful checks since the SKU first appeared, with explicit gaps."""
        if price_kind not in {"displayed", "regular", "card"}:
            raise ValueError("Неизвестный тип цены")
        rows = self.db.execute(f"""
            SELECT r.id AS run_id, r.observed_at, s.{price_kind} AS price,
                   (s.sku IS NOT NULL) AS present
            FROM runs r
            LEFT JOIN samples s ON s.run_id=r.id AND s.sku=?
            WHERE r.id >= (SELECT MIN(run_id) FROM samples WHERE sku=?)
            ORDER BY r.observed_at, r.id
        """, (sku, sku)).fetchall()
        return [dict(row) for row in rows]
