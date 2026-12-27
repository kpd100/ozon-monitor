from pathlib import Path
from urllib.parse import urlparse

from .browser import URL, browser
from .prices import prices, displayed_price
from .storage import Product

EXTRACT = Path(__file__).with_name("extract.js").read_text(encoding="utf-8")


class CollectionError(RuntimeError):
    pass


def assert_favorites(page):
    url = urlparse(page.url)
    if url.hostname not in {"ozon.ru", "www.ozon.ru"} or url.path.rstrip("/") != "/my/favorites":
        raise CollectionError("Открыта другая страница. Выполните login и откройте Избранное.")
    body = page.locator("body").inner_text(timeout=15000).lower()
    if "похоже, нет соединения" in body:
        raise CollectionError("Ozon показал «Похоже, нет соединения». Это может быть проверка браузера или сети; "
                              "откройте login в обычном Chrome. Снимок не сохранён.")
    if any(t in body for t in ("доступ ограничен", "подтвердите, что вы не робот",
                               "проверка браузера", "доступ заблокирован", "access denied")):
        raise CollectionError("Ozon показал проверку или ограничил доступ. Откройте login вручную.")
    if "избранное" not in body:
        raise CollectionError("Страница избранного не загрузилась. Выполните login.")


def collect(profile: Path, config: dict) -> list[Product]:
    with browser(profile, config["browser_channel"], config["headless"]) as context:
        page = context.pages[0] if context.pages else context.new_page()
        page.goto(URL, wait_until="domcontentloaded", timeout=60000)
        page.wait_for_timeout(2500)
        products = {}
        visited = {URL}
        for page_number in range(1, 51):
            last_signature, stable = None, 0
            for step in range(config["max_scrolls"]):
                assert_favorites(page)
                batch = page.evaluate(EXTRACT, config.get("favorites_selector"))
                if not batch["roots"]:
                    names = ", ".join(batch["widgets"][:40])
                    raise CollectionError("Не найдена область товаров избранного. Возможно, нужен вход "
                                          "или адаптация разметки. Виджеты: " + names)
                for raw in batch["products"]:
                    regular, card = prices(raw["candidates"])
                    products[raw["sku"]] = Product(raw["sku"], raw["title"], raw["url"], regular, card,
                                                   displayed_price(raw["candidates"]))
                signature = (len(products), batch["height"], batch["bottom"])
                stable = stable + 1 if signature == last_signature and batch["bottom"] else 0
                last_signature = signature
                if batch["expectedCount"] and len(products) == batch["expectedCount"]:
                    break
                if stable >= 4:
                    break
                page.evaluate("end => window.scrollTo(0, Math.min(window.scrollY + window.innerHeight * 0.8, Math.max(0, end - window.innerHeight)))", batch["end"])
                page.wait_for_timeout(1200)
                if step % 10 == 0:
                    print(f"Избранное: {len(products)} из {batch['expectedCount'] or '?'}; рекомендации исключены.", flush=True)
            else:
                raise CollectionError("Достигнут лимит прокрутки. Неполный снимок не сохранён; увеличьте max_scrolls.")
            print(f"Страница {page_number}: найдено {len(products)} товаров.", flush=True)
            next_url = batch["next"]
            if not next_url:
                break
            parsed = urlparse(next_url)
            if (parsed.scheme != "https" or parsed.hostname != "www.ozon.ru" or
                    parsed.path.rstrip("/") != "/my/favorites" or next_url in visited):
                raise CollectionError("Не удалось определить следующую страницу избранного; снимок не сохранён.")
            visited.add(next_url)
            page.goto(next_url, wait_until="domcontentloaded", timeout=60000)
            page.wait_for_timeout(2000)
        else:
            raise CollectionError("Достигнут лимит 50 страниц. Неполный снимок не сохранён.")
        if not products:
            raise CollectionError("Товары не найдены: список пуст, нужен вход или изменилась разметка. История сохранена.")
        if batch["expectedCount"] is None or len(products) != batch["expectedCount"]:
            raise CollectionError(f"Неполное избранное: распознано {len(products)} из {batch['expectedCount']}. "
                                  "Снимок не сохранён. Требуется проверка загрузки списка.")
        return list(products.values())
