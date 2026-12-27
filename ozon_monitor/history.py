"""Interactive price history drawn in the native desktop app, without dependencies."""
from datetime import datetime
import tkinter as tk
from tkinter import ttk

from .storage import Store


def rub(value):
    return "—" if value is None else f"{value / 100:,.2f} ₽".replace(",", " ")


def timestamp(value):
    return datetime.fromisoformat(value).timestamp()


def chart_layout(points, width, height):
    """Project actual times onto X; retain unknown observations as gaps."""
    left, right, top, bottom = 112, max(150, width - 30), 32, max(80, height - 66)
    known = [p["price"] for p in points if p["price"] is not None]
    if not known:
        return None
    low, high = min(known), max(known)
    padding = max(100, (high - low) * 0.12 if high != low else high * 0.03)
    low, high = max(0, low - padding), high + padding
    times = [timestamp(p["observed_at"]) for p in points]
    start, end = min(times), max(times)
    single_time = start == end
    if single_time:
        start, end = start - 1800, end + 1800
    def x(value):
        return left + (value - start) / (end - start) * (right - left)
    def y(value):
        return bottom - (value - low) / (high - low) * (bottom - top)
    projected = [{"x": x(t), "y": y(p["price"]) if p["price"] is not None else None, "point": p}
                 for t, p in zip(times, points)]
    ticks = [times[0]] if single_time else [start + (end - start) * i / 4 for i in range(5)]
    return {"left": left, "right": right, "top": top, "bottom": bottom, "points": projected,
            "x_ticks": [(x(t), t) for t in ticks],
            "y_ticks": [(y(low + (high - low) * i / 4), low + (high - low) * i / 4) for i in range(5)]}


class HistoryWindow:
    def __init__(self, parent, database, item, price_kind="displayed"):
        self.database, self.price_kind = database, price_kind
        self.item, self.points, self.layout = None, [], None
        self.root = tk.Toplevel(parent)
        self.root.title("Ozon — история цены")
        self.root.geometry("1060x620")
        self.root.minsize(760, 460)
        self.root.configure(background="#f3f5f9")
        frame = ttk.Frame(self.root, style="App.TFrame", padding=22)
        frame.pack(fill="both", expand=True)
        frame.columnconfigure(0, weight=1)
        frame.rowconfigure(3, weight=1)
        ttk.Label(frame, text="История цены", style="Title.TLabel").grid(row=0, column=0, sticky="w")
        self.title = tk.StringVar()
        self.title_label = ttk.Label(frame, textvariable=self.title, style="App.TLabel", wraplength=1000)
        self.title_label.grid(row=1, column=0, sticky="ew", pady=(8, 12))
        self.summary = tk.StringVar()
        ttk.Label(frame, textvariable=self.summary, style="App.TLabel").grid(row=2, column=0, sticky="w", pady=(0, 12))
        self.canvas = tk.Canvas(frame, background="white", highlightthickness=1, highlightbackground="#dce3ee")
        self.canvas.grid(row=3, column=0, sticky="nsew")
        self.hover = tk.StringVar(value="Наведите указатель или нажмите на график — появятся дата и точная цена")
        ttk.Label(frame, textvariable=self.hover, style="App.TLabel").grid(row=4, column=0, sticky="w", pady=(10, 8))
        footer = ttk.Frame(frame, style="App.TFrame")
        footer.grid(row=5, column=0, sticky="ew")
        footer.columnconfigure(0, weight=1)
        self.note = ttk.Label(footer, text="Точки — сохранённые проверки. Разрывы — нет цены или товара в избранном.",
                              style="App.TLabel", wraplength=850)
        self.note.grid(row=0, column=0, sticky="w")
        ttk.Button(footer, text="Закрыть", style="App.TButton", command=self.root.destroy).grid(row=0, column=1, padx=(12, 0))
        self.canvas.bind("<Configure>", lambda _: self.draw())
        self.canvas.bind("<Motion>", self.inspect_point)
        self.canvas.bind("<Button-1>", self.inspect_point)
        self.canvas.bind("<Leave>", lambda _: self.canvas.delete("hover"))
        self.root.bind("<Escape>", lambda _: self.root.destroy())
        self.root.bind("<Configure>", self.resized)
        self.set_product(item)

    def resized(self, event):
        if event.widget is self.root:
            self.title_label.configure(wraplength=max(640, event.width - 60))
            self.note.configure(wraplength=max(560, event.width - 160))

    def set_product(self, item):
        changed = self.item is None or self.item["sku"] != item["sku"]
        self.item = item
        label = {"displayed": "Цена на карточке", "regular": "Обычная цена", "card": "Цена с Ozon Картой"}[self.price_kind]
        self.title.set(f"{item['title']}\nSKU {item['sku']}  ·  {label}")
        if changed:
            self.reload()

    def reload(self):
        store = None
        try:
            store = Store(self.database)
            self.points = store.price_history(self.item["sku"], self.price_kind)
        except Exception as exc:
            self.hover.set(f"Не удалось обновить историю: {str(exc)[:120]}")
            return
        finally:
            if store:
                store.close()
        values = [p["price"] for p in self.points if p["price"] is not None]
        if values:
            self.summary.set(f"Последняя: {rub(self.points[-1]['price'])}     Минимум: {rub(min(values))}     "
                             f"Максимум: {rub(max(values))}     Измерений с ценой: {len(values)}")
        else:
            self.summary.set(f"Проверок: {len(self.points)}  ·  Распознанных цен пока нет")
        self.hover.set("Наведите указатель или нажмите на график — появятся дата и точная цена")
        self.draw()

    def draw(self):
        c = self.canvas
        c.delete("all")
        width, height = max(c.winfo_width(), 200), max(c.winfo_height(), 160)
        self.layout = chart_layout(self.points, width, height)
        if self.layout is None:
            c.create_text(width / 2, height / 2, text="В истории пока нет распознанных цен" if self.points else "История товара пока пуста",
                          fill="#64748b", font=("Segoe UI", 12), tags="empty")
            return
        layout = self.layout
        for y, value in layout["y_ticks"]:
            c.create_line(layout["left"], y, layout["right"], y, fill="#e7edf5")
            c.create_text(layout["left"] - 12, y, text=rub(value), anchor="e", fill="#526078", font=("Segoe UI", 9))
        for x, value in layout["x_ticks"]:
            c.create_line(x, layout["bottom"], x, layout["bottom"] + 5, fill="#aab7c9")
            c.create_text(x, layout["bottom"] + 12, text=datetime.fromtimestamp(value).astimezone().strftime("%d.%m.%Y\n%H:%M"),
                          anchor="n", fill="#526078", font=("Segoe UI", 9))
        c.create_line(layout["left"], layout["bottom"], layout["right"], layout["bottom"], fill="#aab7c9")
        prior = None
        for p in layout["points"]:
            if p["y"] is None:
                prior = None
                continue
            if prior is not None:
                c.create_line(prior["x"], prior["y"], p["x"], p["y"], fill="#2463df", width=2, tags="price_line")
            prior = p
        for p in layout["points"]:
            if p["y"] is not None:
                c.create_oval(p["x"]-4, p["y"]-4, p["x"]+4, p["y"]+4,
                              fill="#2463df", outline="white", width=1, tags="price_point")
        if sum(p["y"] is not None for p in layout["points"]) == 1:
            c.create_text((layout["left"]+layout["right"])/2, 14, text="Пока только одно измерение цены", fill="#64748b", font=("Segoe UI", 10))

    def inspect_point(self, event):
        if self.layout is None:
            return
        nearest = min(self.layout["points"], key=lambda p: abs(p["x"] - event.x))
        point = nearest["point"]
        price = rub(point["price"]) if point["price"] is not None else "Цена не распознана" if point["present"] else "Товара не было в избранном"
        date = datetime.fromisoformat(point["observed_at"]).astimezone().strftime("%d.%m.%Y %H:%M:%S")
        self.hover.set(f"{date}  ·  {price}")
        self.canvas.delete("hover")
        self.canvas.create_line(nearest["x"], self.layout["top"], nearest["x"], self.layout["bottom"],
                                fill="#92b3f4", dash=(3, 3), tags="hover")
        if nearest["y"] is not None:
            self.canvas.create_oval(nearest["x"]-6, nearest["y"]-6, nearest["x"]+6, nearest["y"]+6,
                                    fill="white", outline="#2463df", width=2, tags="hover")
