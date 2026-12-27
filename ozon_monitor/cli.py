import argparse
from datetime import datetime
from decimal import Decimal
import json
import math
import sys
from pathlib import Path
import time

from .storage import Store
from .locking import run_lock

ROOT = Path(__file__).resolve().parent.parent


def configuration(path, args):
    config = json.loads(path.read_text(encoding="utf-8"))
    for flag, key in [("threshold", "threshold_percent"), ("baseline", "baseline"),
                      ("price_kind", "price_kind"), ("interval", "interval_minutes")]:
        value = getattr(args, flag, None)
        if value is not None:
            config[key] = value
    threshold = Decimal(str(config["threshold_percent"]))
    if not threshold.is_finite() or not 0 <= threshold < 100:
        raise ValueError("threshold_percent должен быть от 0 включительно до 100 исключительно")
    if config["baseline"] not in {"previous", "first", "max"}:
        raise ValueError("baseline: previous, first или max")
    if config["price_kind"] not in {"regular", "card", "displayed"}:
        raise ValueError("price_kind: displayed, regular или card")
    for key, minimum in [("history_days", 1), ("interval_minutes", 5), ("max_scrolls", 5)]:
        value = config[key]
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or value < minimum:
            raise ValueError(f"{key} должен быть числом не меньше {minimum}")
    if type(config["max_scrolls"]) is not int:
        raise ValueError("max_scrolls должен быть целым числом")
    if type(config["headless"]) is not bool:
        raise ValueError("headless должен быть true или false")
    if type(config.get("threshold_inclusive", False)) is not bool:
        raise ValueError("threshold_inclusive должен быть true или false")
    if config["browser_channel"] not in {"chrome", "msedge", "chromium"}:
        raise ValueError("browser_channel: chrome, msedge или chromium")
    return config


def rub(value):
    return f"{value / 100:,.2f}".replace(",", " ") + " ₽"


def report(store, config, export=None):
    result = store.top(config["threshold_percent"], config["baseline"],
                       config["price_kind"], config["history_days"], config.get("threshold_inclusive", False))
    result.update({"threshold_percent": config["threshold_percent"], "baseline": config["baseline"],
                   "price_kind": config["price_kind"], "money_unit": "kopecks",
                   "threshold_inclusive": config.get("threshold_inclusive", False)})
    if export:
        export.parent.mkdir(parents=True, exist_ok=True)
        export.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    if not result["observed_at"]:
        print("История пуста. Сначала выполните login, затем scan.")
        return result
    at = datetime.fromisoformat(result["observed_at"]).astimezone().strftime("%d.%m.%Y %H:%M %z")
    label = {"regular": "явно обозначенная обычная", "card": "с Ozon Картой",
             "displayed": "на карточке, без подписи об условиях оплаты"}[config["price_kind"]]
    print(f"\nПоследний снимок: {at}. Товаров: {result['total']}; сравнимых цен: {result['compared']}.")
    rule = "не менее" if result["threshold_inclusive"] else "строго больше"
    print(f"Цена: {label}; база: {config['baseline']}; снижение {rule} {config['threshold_percent']}%.")
    if not result["compared"]:
        print("Для сравнения пока нет истории цен выбранного типа. Нужна следующая проверка.")
    elif not result["deals"]:
        print("Снижений, соответствующих порогу, в последнем снимке нет.")
    for n, deal in enumerate(result["deals"], 1):
        print(f"\n{n}. −{deal['drop_percent']:.2f}% | {rub(deal['reference_price'])} → {rub(deal['price'])}")
        print(f"   {deal['title']}\n   Экономия: {rub(deal['saving'])}\n   {deal['url']}")
    return result


def scan(store, config, data_dir):
    from .collector import collect
    products = collect(data_dir / "browser-profile", config)
    kind = config["price_kind"]
    missing = sum(getattr(p, kind) is None for p in products)
    if missing == len(products):
        raise ValueError(f"Не распознана ни одна цена типа {kind}. История не изменена.")
    store.save(products)
    print(f"Сохранено {len(products)} товаров; без однозначной цены типа {kind}: {missing}.")


def main():
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
        sys.stderr.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description="Мониторинг цен избранного Ozon")
    parser.add_argument("command", choices=["login", "scan", "top", "watch", "test-window", "gui"])
    parser.add_argument("--config", type=Path, default=ROOT / "config.json")
    parser.add_argument("--data-dir", type=Path, default=ROOT / "data")
    parser.add_argument("--threshold", type=float, help="Порог снижения цены в процентах")
    parser.add_argument("--baseline", choices=["previous", "first", "max"])
    parser.add_argument("--price-kind", choices=["displayed", "regular", "card"])
    parser.add_argument("--interval", type=float, help="Минуты между проверками, минимум 5")
    parser.add_argument("--json", type=Path, help="Путь для выгрузки отчёта в JSON")
    parser.add_argument("--notify", action="store_true", help="Показывать окно Windows при найденных снижениях")
    args = parser.parse_args()
    store = None
    try:
        config = configuration(args.config, args)
        if args.command == "gui":
            from .gui import run
            run(args.data_dir, config["price_kind"], config["threshold_percent"], args.config)
            return 0
        if args.command == "test-window":
            from .notifications import demo_payload, launch_window
            launch_window(demo_payload(), args.data_dir)
            print("Тестовое окно открыто. Это пример, не реальные скидки.")
            return 0
        if args.command == "login":
            from .browser import login
            with run_lock(args.data_dir):
                login(args.data_dir / "browser-profile", config["browser_channel"])
            return 0
        store = Store(args.data_dir / "prices.sqlite3")
        if args.command in {"scan", "watch"}:
            while True:
                with run_lock(args.data_dir):
                    if args.notify:
                        from .notifications import deliver_pending, queue_notification
                        deliver_pending(store, args.data_dir)
                    scan(store, config, args.data_dir)
                    result = report(store, config, args.json)
                    if args.notify:
                        queue_notification(store, result)
                        count = deliver_pending(store, args.data_dir)
                        print(f"Окон с новыми снижениями: {count}.")
                if args.command == "scan":
                    break
                print(f"Следующая проверка через {config['interval_minutes']} мин. Остановка: Ctrl+C.", flush=True)
                time.sleep(config["interval_minutes"] * 60)
        else:
            report(store, config, args.json)
        return 0
    except KeyboardInterrupt:
        print("\nМониторинг остановлен.")
        return 0
    except Exception as exc:
        if args.command == "gui":
            from tkinter import messagebox
            messagebox.showerror("Ozon — ошибка открытия", str(exc)[:800])
            return 1
        print(f"Ошибка: {str(exc).split('Call log:')[0].strip()[:1200]}", file=sys.stderr)
        print("История остаётся в data. Для повторного входа закройте окно профиля и выполните login.", file=sys.stderr)
        return 1
    finally:
        if store:
            store.close()
