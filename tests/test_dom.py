"""Integration checks against synthetic HTML, never the user's browser session."""
import unittest
from playwright.sync_api import sync_playwright

from ozon_monitor.collector import EXTRACT
from ozon_monitor.prices import prices, displayed_price


class DomTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.playwright = sync_playwright().start()
        cls.browser = cls.playwright.chromium.launch(channel="chrome", headless=True, chromium_sandbox=True)

    @classmethod
    def tearDownClass(cls):
        cls.browser.close()
        cls.playwright.stop()

    def test_extracts_cards_but_not_recommendations_or_old_prices(self):
        page = self.browser.new_page()
        try:
            page.set_content('''
              <div data-widget="favoriteProducts">
                <article>
                  <a href="https://www.ozon.ru/product/test-123/"><img alt="Товар один"></a>
                  <a href="https://www.ozon.ru/product/test-123/">Товар один</a>
                  <div><span>500 ₽</span><span>с Ozon Картой</span></div>
                  <div><span>600 ₽</span></div>
                  <s><span>1 000 ₽</span></s>
                  <div><span>100 ₽</span> в месяц</div>
                  <span style="display:none">200 ₽</span>
                </article>
                <article>
                  <a href="https://www.ozon.ru/product/test-456/">Товар два</a>
                  <div>Нет в наличии</div>
                </article>
                <div data-widget="recommendations">
                  <article><a href="https://www.ozon.ru/product/999/">Чужой товар</a><span>50 ₽</span></article>
                </div>
              </div>
            ''')
            result = page.evaluate(EXTRACT, None)
            self.assertEqual([p["sku"] for p in result["products"]], ["123", "456"])
            self.assertEqual(prices(result["products"][0]["candidates"]), (60000, 50000))
            self.assertEqual(prices(result["products"][1]["candidates"]), (None, None))
        finally:
            page.close()

    def test_unrecognized_page_is_not_a_favorites_list(self):
        page = self.browser.new_page()
        try:
            page.set_content('<article><a href="https://www.ozon.ru/product/123/">Случайный товар</a><span>100 ₽</span></article>')
            self.assertEqual(page.evaluate(EXTRACT, None)["products"], [])
        finally:
            page.close()

    def test_short_product_title_wins_over_long_promotion_caption(self):
        page = self.browser.new_page()
        try:
            page.set_content('''<div data-widget="favoriteProducts"><article>
              <a href="https://www.ozon.ru/product/123/"><img alt="Фото"><span>0% до 140 дней Распродажа</span></a>
              <a href="https://www.ozon.ru/product/123/"><span class="tsBody500Medium">Чай</span></a>
              <span>100 ₽</span></article></div>''')
            self.assertEqual(page.evaluate(EXTRACT, None)["products"][0]["title"], "Чай")
        finally:
            page.close()

    def test_real_layout_excludes_island_and_inline_substitutes(self):
        page = self.browser.new_page()
        heart = '<button><svg><path fill="#F8104B" d="M12 22c1 1"></path></svg></button>'
        saved = f'''<div class="tile-root"><a href="https://www.ozon.ru/product/123/">Товар избранного</a>
          <span class="tsHeadline500Medium">22 024 ₽</span>
          <span>39 499 ₽</span><s aria-hidden="true">39 499 ₽</s>
          <span>3 и 1 ₽</span><button>+168 ₽ завтра</button>{heart}</div>'''
        try:
            page.set_content(f'''<div data-widget="tabs">Избранное\n1\nПодборки</div>
              <div data-widget="paginator"><div data-widget="tileGridDesktop">{saved}
                <div class="tile-root"><a href="https://www.ozon.ru/product/456/">Нашли такой же</a>
                  <span class="tsHeadline500Medium">300 ₽</span></div>
              </div></div>
              <div data-widget="island"><div data-widget="paginator"><div data-widget="tileGridDesktop">
                <div class="tile-root"><a href="https://www.ozon.ru/product/789/">Рекомендация</a>
                  <span class="tsHeadline500Medium">100 ₽</span>{heart}</div>
              </div></div></div>''')
            result = page.evaluate(EXTRACT, None)
            self.assertEqual(result["expectedCount"], 1)
            self.assertEqual([p["sku"] for p in result["products"]], ["123"])
            candidates = result["products"][0]["candidates"]
            self.assertEqual(displayed_price(candidates), 2202400)
            self.assertEqual(prices(candidates), (None, None))
        finally:
            page.close()
