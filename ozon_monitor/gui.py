"""Favorites viewer with explicit comparison base and asynchronous Ozon refresh."""
from datetime import datetime
import json
import os
from pathlib import Path
import subprocess
import sys
import tkinter as tk
from tkinter import ttk
import uuid
import webbrowser

from .notifications import valid_product_url
from .storage import Store
from .window import create_root

ROOT = Path(__file__).resolve().parent.parent
BASELINES = {"Первой сохранённой ценой": "first", "Предыдущей проверкой": "previous"}


def money(value):
    return "—" if value is None else f"{value / 100:,.2f} ₽".replace(",", " ")


def percent(value):
    if value is None:
        return "—"
    if value == 0:
        return "0,00%"
    return f"{value:+.2f}%".replace("-", "−").replace(".", ",")


def local_time(value):
    return datetime.fromisoformat(value).astimezone().strftime("%d.%m.%Y %H:%M") if value else "—"


def visible_items(items, query="", only_deals=False, threshold=5, sort_by="change_percent", descending=False):
    query = query.strip().casefold().replace("ё", "е")
    filtered = [item for item in items if query in (item["title"] + " " + item["sku"]).casefold().replace("ё", "е")
                and (not only_deals or (item["change_percent"] is not None and
                                       item["change_percent"] < 0 and item["change_percent"] <= -threshold))]
    known = [item for item in filtered if item[sort_by] is not None]
    missing = [item for item in filtered if item[sort_by] is None]
    # Stable tie order; unknown values stay at the bottom in both directions.
    known.sort(key=lambda item: (item["title"].casefold(), item["sku"]))
    known.sort(key=lambda item: item[sort_by].casefold() if isinstance(item[sort_by], str) else item[sort_by], reverse=descending)
    missing.sort(key=lambda item: (item["title"].casefold(), item["sku"]))
    return known + missing


class FavoritesApp:
    def __init__(self, database: Path, price_kind="displayed", threshold=5, auto_refresh=True,
                 baseline="first", config_path=None):
        self.database, self.price_kind, self.threshold = database, price_kind, threshold
        self.config_path = Path(config_path or ROOT / "config.json").resolve()
        self.preferences_path = database.parent / "gui-preferences.json"
        try:
            preference = json.loads(self.preferences_path.read_text(encoding="utf-8")).get("baseline")
            if preference in BASELINES.values():
                baseline = preference
        except (OSError, ValueError):
            pass
        self.baseline = baseline
        self.data = {"run_id": None, "observed_at": None, "items": []}
        self.sort_by, self.descending = "change_percent", False
        self.rows = {}
        self.timer = None
        self.scan_timer = None
        self.scan_process = None
        self.scan_log = None
        self.scan_path = None
        self.scan_before = set()
        self.history_window = None
        self.root = create_root()
        self.root.title("Ozon — избранное и цены")
        self.root.geometry("1280x760")
        self.root.minsize(920, 520)
        self.root.configure(background="#f3f5f9")
        self.root.protocol("WM_DELETE_WINDOW", self.close)
        style = ttk.Style(self.root)
        style.theme_use("clam")
        style.configure("App.TFrame", background="#f3f5f9")
        style.configure("App.TLabel", background="#f3f5f9", foreground="#46536a", font=("Segoe UI", 10))
        style.configure("Title.TLabel", background="#f3f5f9", foreground="#17243b", font=("Segoe UI", 22, "bold"))
        style.configure("App.TButton", font=("Segoe UI", 10), padding=(12, 8))
        style.configure("App.TCheckbutton", background="#f3f5f9", font=("Segoe UI", 10))
        style.configure("Prices.Treeview", font=("Segoe UI", 10), rowheight=34,
                        background="white", fieldbackground="white", foreground="#24324a", borderwidth=0)
        style.configure("Prices.Treeview.Heading", font=("Segoe UI", 10, "bold"), background="#e7edf6", padding=(10, 10))
        style.map("Prices.Treeview", background=[("selected", "#dce8ff")], foreground=[("selected", "#123d7b")])
        self.frame = ttk.Frame(self.root, style="App.TFrame", padding=22)
        self.frame.pack(fill="both", expand=True)
        self.frame.columnconfigure(0, weight=1)
        self.frame.rowconfigure(3, weight=1)
        header = ttk.Frame(self.frame, style="App.TFrame")
        header.grid(row=0, column=0, sticky="ew")
        header.columnconfigure(0, weight=1)
        ttk.Label(header, text="Избранное Ozon", style="Title.TLabel").grid(row=0, column=0, sticky="w")
        self.refresh_button = ttk.Button(header, text="Обновить с Ozon", style="App.TButton", command=self.refresh_from_ozon)
        self.refresh_button.grid(row=0, column=1, rowspan=2, sticky="e")
        self.subtitle = tk.StringVar()
        ttk.Label(header, textvariable=self.subtitle, style="App.TLabel").grid(row=1, column=0, sticky="w", pady=(6, 0))
        self.operation = tk.StringVar(value="")
        self.operation_label = ttk.Label(header, textvariable=self.operation, style="App.TLabel", wraplength=1160)
        self.operation_label.grid(row=2, column=0, columnspan=2, sticky="w", pady=(6, 0))
        self.summary = tk.StringVar()
        ttk.Label(self.frame, textvariable=self.summary, style="App.TLabel").grid(row=1, column=0, sticky="w", pady=(16, 14))
        toolbar = ttk.Frame(self.frame, style="App.TFrame")
        toolbar.grid(row=2, column=0, sticky="ew", pady=(0, 12))
        toolbar.columnconfigure(1, weight=1)
        ttk.Label(toolbar, text="Поиск", style="App.TLabel").grid(row=0, column=0, padx=(0, 10))
        self.search = tk.StringVar()
        self.search_entry = ttk.Entry(toolbar, textvariable=self.search, font=("Segoe UI", 11))
        self.search_entry.grid(row=0, column=1, sticky="ew", ipady=6)
        self.only_deals = tk.BooleanVar(value=False)
        ttk.Checkbutton(toolbar, text=f"Снижение от {threshold:g}%", variable=self.only_deals,
                        style="App.TCheckbutton", command=self.render).grid(row=0, column=2, padx=16)
        ttk.Button(toolbar, text="Сначала скидки", style="App.TButton", command=self.discount_sort).grid(row=0, column=3)
        ttk.Label(toolbar, text="Сравнить с", style="App.TLabel").grid(row=1, column=0, sticky="w", padx=(0, 10), pady=(10, 0))
        self.baseline_label = tk.StringVar(value=next(label for label, value in BASELINES.items() if value == self.baseline))
        self.baseline_picker = ttk.Combobox(toolbar, state="readonly", values=list(BASELINES),
                                           textvariable=self.baseline_label, width=29, font=("Segoe UI", 10))
        self.baseline_picker.grid(row=1, column=1, sticky="w", pady=(10, 0))
        self.baseline_picker.bind("<<ComboboxSelected>>", self.change_baseline)
        self.table_frame = ttk.Frame(self.frame)
        self.table_frame.grid(row=3, column=0, sticky="nsew")
        self.table_frame.rowconfigure(0, weight=1)
        self.table_frame.columnconfigure(0, weight=1)
        self.columns = {"title": "Товар", "reference_price": "Предыдущая цена", "price": "Текущая цена", "change_percent": "Изменение, %"}
        self.tree = ttk.Treeview(self.table_frame, columns=tuple(self.columns), show="headings", selectmode="browse", style="Prices.Treeview")
        self.tree.grid(row=0, column=0, sticky="nsew")
        for key in self.columns:
            self.tree.column(key, width=690 if key == "title" else 160, minwidth=260 if key == "title" else 135,
                             stretch=key == "title", anchor="w" if key == "title" else "e")
        vertical = ttk.Scrollbar(self.table_frame, orient="vertical", command=self.tree.yview)
        vertical.grid(row=0, column=1, sticky="ns")
        horizontal = ttk.Scrollbar(self.table_frame, orient="horizontal", command=self.tree.xview)
        horizontal.grid(row=1, column=0, sticky="ew")
        self.tree.configure(yscrollcommand=vertical.set, xscrollcommand=horizontal.set)
        self.tree.tag_configure("down", foreground="#087a4b")
        self.tree.tag_configure("up", foreground="#b6343c")
        self.tree.tag_configure("unknown", foreground="#798396")
        self.empty = ttk.Label(self.table_frame, text="", background="white", foreground="#64748b", font=("Segoe UI", 12))
        self.selected_title = tk.StringVar(value="Выберите товар, чтобы увидеть полное название")
        self.detail = ttk.Label(self.frame, textvariable=self.selected_title, style="App.TLabel", wraplength=1180)
        self.detail.grid(row=4, column=0, sticky="ew", pady=(14, 6))
        footer = ttk.Frame(self.frame, style="App.TFrame")
        footer.grid(row=5, column=0, sticky="ew")
        footer.columnconfigure(0, weight=1)
        self.status = tk.StringVar()
        self.status_label = ttk.Label(footer, textvariable=self.status, style="App.TLabel", wraplength=700)
        self.status_label.grid(row=0, column=0, sticky="w")
        self.history_button = ttk.Button(footer, text="История цены", style="App.TButton", command=self.show_history, state="disabled")
        self.history_button.grid(row=0, column=1, sticky="e", padx=(12, 0))
        self.open_button = ttk.Button(footer, text="Открыть товар на Ozon", style="App.TButton", command=self.open_product, state="disabled")
        self.open_button.grid(row=0, column=2, sticky="e", padx=(12, 0))
        ttk.Label(self.frame, text="− снижение цены   ·   + рост   ·   — нет распознанной цены или истории. Список обновляется автоматически.",
                  style="App.TLabel").grid(row=6, column=0, sticky="w", pady=(12, 0))
        self.search.trace_add("write", lambda *_: self.render())
        self.tree.bind("<<TreeviewSelect>>", self.selection_changed)
        self.tree.bind("<Double-1>", self.open_product)
        self.root.bind("<F5>", lambda _: self.refresh_from_ozon())
        self.root.bind("<Control-f>", lambda _: self.search_entry.focus_set())
        self.root.bind("<Configure>", self.resized)
        self.reload(force=True)
        if auto_refresh:
            self.timer = self.root.after(15000, self.poll)

    def resized(self, event):
        if event.widget is self.root:
            self.detail.configure(wraplength=max(600, event.width - 60))
            self.status_label.configure(wraplength=max(340, event.width - 440))
            self.operation_label.configure(wraplength=max(700, event.width - 60))

    def change_baseline(self, _=None):
        self.baseline = BASELINES[self.baseline_label.get()]
        try:
            self.preferences_path.parent.mkdir(parents=True, exist_ok=True)
            temporary = self.preferences_path.with_name(f"gui-preferences-{uuid.uuid4().hex}.tmp")
            temporary.write_text(json.dumps({"baseline": self.baseline}), encoding="utf-8")
            temporary.replace(self.preferences_path)
        except OSError:
            self.operation.set("База сравнения изменена для этого окна; сохранить настройку не удалось.")
        self.reload(force=True)

    def refresh_from_ozon(self):
        if self.scan_process is not None:
            return
        self.scan_before = {item["sku"] for item in self.data["items"]}
        self.refresh_button.configure(state="disabled", text="Проверяю Ozon…")
        self.operation.set("Получаю избранное и цены с Ozon в фоне…")
        try:
            folder = self.database.parent / "gui-logs"
            folder.mkdir(parents=True, exist_ok=True)
            self.scan_path = folder / f"scan-{uuid.uuid4().hex}.log"
            self.scan_log = self.scan_path.open("w", encoding="utf-8")
            python = Path(sys.executable).with_name("python.exe") if os.name == "nt" else Path(sys.executable)
            args = [str(python), "-u", str(ROOT / "monitor.py"), "scan", "--notify",
                    "--config", str(self.config_path), "--data-dir", str(self.database.parent.resolve()),
                    "--json", str((self.database.parent / "latest.json").resolve())]
            self.scan_process = subprocess.Popen(args, cwd=ROOT, stdin=subprocess.DEVNULL,
                stdout=self.scan_log, stderr=subprocess.STDOUT,
                creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0)
        except Exception as exc:
            if self.scan_log:
                self.scan_log.close()
                self.scan_log = None
            self.scan_process = None
            self.refresh_button.configure(state="normal", text="Обновить с Ozon")
            self.operation.set(f"Не удалось начать обновление: {str(exc)[:180]}")
            return
        self.check_scan()

    def check_scan(self):
        self.scan_timer = None
        if self.scan_process is None:
            return
        code = self.scan_process.poll()
        try:
            output = self.scan_path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            output = ""
        if code is None:
            progress = [line for line in output.splitlines() if line.startswith("Избранное:")]
            if progress:
                self.operation.set("Получаю данные с Ozon… " + progress[-1])
            self.scan_timer = self.root.after(500, self.check_scan)
            return
        self.scan_process = None
        self.scan_log.close()
        self.scan_log = None
        self.refresh_button.configure(state="normal", text="Обновить с Ozon")
        self.reload(force=True)
        if code == 0:
            after = {item["sku"] for item in self.data["items"]}
            self.operation.set(f"Обновлено с Ozon. Товаров: {len(after)}. Добавлено: {len(after-self.scan_before)}, удалено: {len(self.scan_before-after)}.")
        else:
            error = next((line.removeprefix("Ошибка:").strip() for line in output.splitlines() if line.startswith("Ошибка:")), f"Проверка завершилась с кодом {code}")
            self.operation.set("Обновление не завершено: " + error[:220])

    def reload(self, force=False):
        store = None
        try:
            store = Store(self.database)
            data = store.favorites(self.price_kind, self.baseline)
        except Exception as exc:
            self.status.set(f"Не удалось обновить список: {str(exc)[:150]}")
            return
        finally:
            if store:
                store.close()
        if force or data["run_id"] != self.data["run_id"]:
            self.data = data
            basis = "начальной ценой каждого товара" if self.baseline == "first" else "предыдущей известной ценой"
            self.columns["reference_price"] = "Начальная цена" if self.baseline == "first" else "Предыдущая цена"
            self.subtitle.set(f"Последняя проверка: {local_time(data['observed_at'])}  ·  Сравнение с {basis}"
                              if data["observed_at"] else "История пока пуста — выполните первую проверку цен")
            items = data["items"]
            priced = sum(i["price"] is not None for i in items)
            lowered = sum(i["change_percent"] is not None and i["change_percent"] < 0 for i in items)
            increased = sum(i["change_percent"] is not None and i["change_percent"] > 0 for i in items)
            self.summary.set(f"Товаров: {len(items)}     С ценой: {priced}     Подешевели: {lowered}     Подорожали: {increased}     Без цены: {len(items)-priced}")
            self.render()
            if self.history_window and self.history_window.root.winfo_exists():
                self.history_window.reload()

    def poll(self):
        self.reload()
        self.timer = self.root.after(15000, self.poll)

    def sort(self, key):
        self.descending = not self.descending if key == self.sort_by else False
        self.sort_by = key
        self.render()

    def discount_sort(self):
        self.sort_by, self.descending = "change_percent", False
        self.render()

    def render(self):
        selected = self.tree.selection()
        position = self.tree.yview()[0]
        for key, label in self.columns.items():
            arrow = (" ▼" if self.descending else " ▲") if key == self.sort_by else ""
            self.tree.heading(key, text=label + arrow, command=lambda k=key: self.sort(k))
        rows = visible_items(self.data["items"], self.search.get(), self.only_deals.get(), self.threshold, self.sort_by, self.descending)
        self.tree.delete(*self.tree.get_children())
        self.rows = {item["sku"]: item for item in rows}
        for item in rows:
            change = item["change_percent"]
            tag = "unknown" if change is None else "down" if change < 0 else "up" if change > 0 else ""
            self.tree.insert("", "end", iid=item["sku"], values=(item["title"], money(item["reference_price"]), money(item["price"]), percent(change)), tags=(tag,))
        if selected and selected[0] in self.rows:
            self.tree.selection_set(selected[0])
            self.tree.yview_moveto(position)
        elif rows:
            self.tree.selection_set(rows[0]["sku"])
        self.empty.place_forget()
        if not rows:
            self.empty.configure(text="Нет товаров по выбранному фильтру" if self.data["items"] else "Нет сохранённых товаров")
            self.empty.place(relx=0.5, rely=0.5, anchor="center")
        self.selection_changed()

    def selection_changed(self, _=None):
        selected = self.tree.selection()
        item = self.rows.get(selected[0]) if selected else None
        self.selected_title.set(item["title"] if item else "Выберите товар, чтобы увидеть полное название")
        self.open_button.configure(state="normal" if item and valid_product_url(item["url"]) else "disabled")
        self.history_button.configure(state="normal" if item else "disabled")
        if item and self.history_window and self.history_window.root.winfo_exists():
            self.history_window.set_product(item)
        text = f"Показано {len(self.rows)} из {len(self.data['items'])}"
        if item:
            label = "Начальная цена от" if self.baseline == "first" else "Предыдущая цена от"
            text += f"  ·  SKU {item['sku']}  ·  {label}: {local_time(item['reference_at'])}"
        self.status.set(text)

    def open_product(self, _=None):
        selected = self.tree.selection()
        item = self.rows.get(selected[0]) if selected else None
        if item and valid_product_url(item["url"]):
            webbrowser.open(item["url"])

    def show_history(self):
        selected = self.tree.selection()
        item = self.rows.get(selected[0]) if selected else None
        if not item:
            return
        if self.history_window and self.history_window.root.winfo_exists():
            self.history_window.set_product(item)
            self.history_window.root.lift()
        else:
            from .history import HistoryWindow
            self.history_window = HistoryWindow(self.root, self.database, item, self.price_kind)

    def close(self):
        if self.timer is not None:
            self.root.after_cancel(self.timer)
        if self.scan_timer is not None:
            self.root.after_cancel(self.scan_timer)
        if self.scan_log:
            self.scan_log.close()  # The child keeps its own handle and completes the requested check.
        self.root.destroy()


def run(data_dir, price_kind="displayed", threshold=5, config_path=None):
    app = FavoritesApp(data_dir / "prices.sqlite3", price_kind, threshold, config_path=config_path)
    app.root.mainloop()
