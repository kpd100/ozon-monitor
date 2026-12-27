"""Durable outbox and detached native Tk window. No external notification service."""
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import time
import uuid
import webbrowser

from .window import create_root

ROOT = Path(__file__).resolve().parent.parent


def valid_product_url(url):
    return bool(re.fullmatch(r"https://www\.ozon\.ru/product/\d+/", url))


def queue_notification(store, result):
    if not result["deals"]:
        return False
    identity = [result["run_id"], result["price_kind"], result["baseline"],
                str(result["threshold_percent"]), result["threshold_inclusive"]]
    key = hashlib.sha256(json.dumps(identity).encode()).hexdigest()
    with store.db:
        cursor = store.db.execute("INSERT OR IGNORE INTO notifications(event_key,payload) VALUES (?,?)",
                                  (key, json.dumps(result, ensure_ascii=False)))
    return cursor.rowcount > 0


def deliver_pending(store, data_dir):
    pending = store.db.execute("SELECT * FROM notifications WHERE delivered_at IS NULL ORDER BY rowid").fetchall()
    for event in pending:
        launch_window(json.loads(event["payload"]), data_dir)
        with store.db:
            store.db.execute("UPDATE notifications SET delivered_at=? WHERE event_key=?",
                             (datetime.now(timezone.utc).isoformat(), event["event_key"]))
    return len(pending)


def launch_window(payload, data_dir):
    folder = data_dir.resolve() / "notifications"
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{uuid.uuid4().hex}.json"
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    python = Path(sys.executable)
    if os.name == "nt":
        python = python.with_name("pythonw.exe")
    kwargs = {"creationflags": subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP} if os.name == "nt" else {"start_new_session": True}
    process = subprocess.Popen([str(python), "-m", "ozon_monitor.notifications", str(path)], cwd=ROOT,
                               stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, **kwargs)
    ready = path.with_suffix(".ready")
    for _ in range(100):
        if ready.exists():
            return path
        if process.poll() is not None:
            break
        time.sleep(0.1)
    raise RuntimeError("Не удалось открыть окно Windows. Отчёт сохранён и будет показан при следующем запуске.")


def build_window(payload):
    import tkinter as tk
    from tkinter import ttk

    demo = payload.get("demo", False)
    root = create_root()
    root.title("Ozon — проверка окна (пример)" if demo else "Ozon — товары подешевели")
    root.geometry("1180x560")
    root.minsize(850, 400)
    root.configure(background="#f4f6fb")
    style = ttk.Style(root)
    style.theme_use("clam")
    style.configure("Treeview", rowheight=36, font=("Segoe UI", 10), background="white", fieldbackground="white")
    style.configure("Treeview.Heading", font=("Segoe UI", 10, "bold"), padding=8)
    frame = ttk.Frame(root, padding=20)
    frame.pack(fill="both", expand=True)
    deals = payload["deals"]
    headline = "Проверка окна — это пример, не реальные скидки" if demo else f"Подешевели {len(deals)} товаров из избранного"
    ttk.Label(frame, text=headline, font=("Segoe UI", 17, "bold")).pack(anchor="w")
    at = datetime.fromisoformat(payload["observed_at"]).astimezone().strftime("%d.%m.%Y %H:%M")
    baseline = {"previous": "предыдущей проверкой", "first": "первой сохранённой ценой", "max": "максимумом за период"}[payload["baseline"]]
    comparison = "от" if payload["threshold_inclusive"] else "больше"
    ttk.Label(frame, text=f"{at}  •  Снижение {comparison} {payload['threshold_percent']:g}% по сравнению с {baseline}",
              font=("Segoe UI", 10)).pack(anchor="w", pady=(6, 14))
    table_frame = ttk.Frame(frame)
    table_frame.pack(fill="both", expand=True)
    columns = ("title", "drop", "before", "now", "saving")
    tree = ttk.Treeview(table_frame, columns=columns, show="headings", selectmode="browse")
    for key, label, width in zip(columns, ("Товар", "Снижение", "Было", "Стало", "Экономия"), (580, 100, 120, 120, 120)):
        tree.heading(key, text=label)
        tree.column(key, width=width, minwidth=70, stretch=key == "title", anchor="w" if key == "title" else "e")
    scroll = ttk.Scrollbar(table_frame, orient="vertical", command=tree.yview)
    tree.configure(yscrollcommand=scroll.set)
    scroll.pack(side="right", fill="y")
    tree.pack(side="left", fill="both", expand=True)
    money = lambda value: f"{value / 100:,.2f} ₽".replace(",", " ")
    for i, deal in enumerate(deals):
        tree.insert("", "end", iid=str(i), values=(deal["title"], f"−{deal['drop_percent']:.2f}%",
                    money(deal["reference_price"]), money(deal["price"]), money(deal["saving"])))
    detail = tk.StringVar()
    detail_label = ttk.Label(frame, textvariable=detail, wraplength=1080, font=("Segoe UI", 10))
    detail_label.pack(side="bottom", anchor="w", pady=12, before=table_frame)
    footer = ttk.Frame(frame)
    footer.pack(side="bottom", fill="x", before=detail_label)
    def selected():
        selection = tree.selection()
        return deals[int(selection[0])] if selection else None
    def show_detail(_=None):
        deal = selected()
        detail.set(deal["title"] if deal else "Выберите товар")
    def open_product(_=None):
        deal = selected()
        if not demo and deal and valid_product_url(deal["url"]):
            webbrowser.open(deal["url"])
    ttk.Button(footer, text="Открыть товар на Ozon", command=open_product, state="disabled" if demo else "normal").pack(side="left")
    ttk.Button(footer, text="Закрыть", command=root.destroy).pack(side="right")
    ttk.Label(footer, text="Цены из последнего снимка. Проверьте условия оплаты на Ozon.").pack(side="left", padx=16)
    tree.bind("<<TreeviewSelect>>", show_detail)
    tree.bind("<Double-1>", open_product)
    root.bind("<Escape>", lambda _: root.destroy())
    if deals:
        tree.selection_set("0")
        show_detail()
    root.lift()
    root.attributes("-topmost", True)
    root.after(2500, lambda: root.attributes("-topmost", False))
    return root, tree


def demo_payload():
    return {"demo": True, "observed_at": datetime.now(timezone.utc).isoformat(),
            "threshold_percent": 5, "threshold_inclusive": True, "baseline": "previous",
            "deals": [{"title": "Пример товара — проверка уведомления", "drop_percent": 10,
                       "reference_price": 100000, "price": 90000, "saving": 10000, "url": ""},
                      {"title": "Пример снижения ровно на 5%", "drop_percent": 5,
                       "reference_price": 200000, "price": 190000, "saving": 10000, "url": ""}]}


def main():
    path = Path(sys.argv[1])
    try:
        root, _ = build_window(json.loads(path.read_text(encoding="utf-8")))
        root.update()
        path.with_suffix(".ready").write_text("window-created", encoding="utf-8")
        root.mainloop()
    except Exception as exc:
        path.with_suffix(".error").write_text(str(exc), encoding="utf-8")
        raise


if __name__ == "__main__":
    main()
