// Read only product cards. No cookies, requests, or private API calls.
(selector) => {
  const money = /\d[\d\s\u00a0\u2009\u202f]*(?:[,.]\d{1,2})?\s*₽/g;
  const clean = s => (s || '').replace(/\s+/g, ' ').trim();
  const visible = e => e.getClientRects().length > 0 && getComputedStyle(e).visibility !== 'hidden';
  const skuOf = a => {
    try {
      const u = new URL(a.href, location.href);
      if (!['ozon.ru', 'www.ozon.ru'].includes(u.hostname)) return null;
      return u.pathname.match(/^\/product\/(?:.*-)?(\d+)\/?$/)?.[1] || null;
    } catch { return null; }
  };
  const badWidget = /recommend|shelf|recent|similar|advbanner/i;
  const excluded = e => {
    for (let p = e; p; p = p.parentElement) {
      if (badWidget.test(p.getAttribute('data-widget') || '')) return true;
    }
    return false;
  };
  const widgets = [...document.querySelectorAll('[data-widget]')];
  // Ozon also uses tileGridDesktop inside recommendation islands. Only the
  // primary paginator belongs to favorites; never search all grids on the page.
  const paginators = widgets.filter(e => e.getAttribute('data-widget') === 'paginator' &&
    !e.closest('[data-widget="island"]') && !excluded(e));
  const primary = paginators.length === 1 ? paginators[0] : null;
  const roots = selector ? [...document.querySelectorAll(selector)] : primary
    ? [...primary.querySelectorAll('[data-widget="tileGridDesktop"]')]
    : widgets.filter(e => /^(favoriteProducts|favoritesList)$/.test(e.getAttribute('data-widget')) && !excluded(e));
  const expectedText = document.querySelector('[data-widget="tabs"]')?.innerText || '';
  const countMatch = expectedText.match(/Избранное\s+([\d\s]+)/i);
  const expectedCount = countMatch ? Number(countMatch[1].replace(/\s/g, '')) : null;
  const output = new Map();
  for (const root of roots) {
    for (const anchor of root.querySelectorAll('a[href*="/product/"]')) {
      const sku = skuOf(anchor);
      if (!sku || !visible(anchor) || excluded(anchor) || output.has(sku)) continue;
      let card = anchor.closest('.tile-root') || anchor;
      while (card && card !== root) {
        const ids = new Set([...card.querySelectorAll('a[href*="/product/"]')].map(skuOf).filter(Boolean));
        if (ids.size > 1) { card = null; break; }
        const text = card.innerText || '';
        if (ids.size === 1 && (/₽/.test(text) || /нет в наличии|закончился/i.test(text)) &&
            [...card.querySelectorAll('a[href*="/product/"]')].some(a => clean(a.innerText).length > 0)) break;
        card = card.parentElement;
      }
      if (!card || card === root) continue;
      // Inline substitutes ("Нашли такой же") are not necessarily favorites.
      // Observed saved-heart state, scoped to the tile, avoids collecting them.
      if (card.matches('.tile-root') && !card.querySelector('button svg path[fill="#F8104B"][d^="M12 22"]')) continue;
      const titleLinks = [...card.querySelectorAll('a[href*="/product/"]')]
        .filter(a => skuOf(a) === sku && !a.querySelector('img') && !/₽/.test(a.innerText || ''));
      // Image links carry promotion captions, sometimes longer than the name.
      const title = titleLinks.map(a => clean(a.querySelector('.tsBody500Medium')?.innerText)).find(Boolean)
        || titleLinks.map(a => clean(a.innerText)).filter(Boolean).sort((a,b) => b.length-a.length)[0]
        || clean(card.querySelector('img[alt]')?.getAttribute('alt'));
      if (!title) continue;
      const candidates = [];
      const headlinePrices = [...card.querySelectorAll('[class*="tsHeadline"]')]
        .filter(e => visible(e) && (clean(e.textContent).match(money) || []).length === 1);
      // Actual Ozon tiles put the current price in a headline, whereas crossed
      // prices, cashback, and delivery surcharges have different typography.
      const priceElements = card.matches('.tile-root') ? headlinePrices : [...card.querySelectorAll('*')];
      for (const e of priceElements) {
        if (!visible(e)) continue;
        const text = clean(e.textContent);
        const matches = text.match(money) || [];
        if (matches.length !== 1 || [...e.children].some(c => (clean(c.textContent).match(money) || []).length)) continue;
        let crossed = false, isCard = false, isRegular = false, installment = false;
        for (let p = e; p && p !== card; p = p.parentElement) {
          crossed ||= ['S', 'DEL', 'STRIKE'].includes(p.tagName) ||
            getComputedStyle(p).textDecorationLine.includes('line-through');
          const context = clean(p.innerText);
          if ((context.match(money) || []).length === 1) {
            isCard ||= /(?:с|по)\s+(?:ozon|озон)[-\s]*карт|цен[аы]\s+(?:ozon|озон)[-\s]*карт/i.test(context);
            isRegular ||= /без\s+(?:ozon|озон)[-\s]*карт|обычная цена/i.test(context);
            installment ||= /в\s*месяц|\/\s*мес|рассроч|в\s*сплит|частями/i.test(context);
          }
        }
        candidates.push({text: clean(matches[0]), crossed, card: isCard, installment,
          unlabeled: card.matches('.tile-root') && !isCard && !isRegular});
      }
      output.set(sku, {sku, title, url: `https://www.ozon.ru/product/${sku}/`, candidates});
    }
  }
  const scope = primary || roots[0];
  const next = [...(scope?.querySelectorAll('a[href]') || [])].find(a => visible(a) &&
    (a.rel === 'next' || /^(дальше|следующая(?: страница)?)$/i.test(clean(a.innerText || a.getAttribute('aria-label')))));
  const end = scope ? Math.ceil(scope.getBoundingClientRect().bottom + window.scrollY) : 0;
  return {products: [...output.values()], roots: roots.length, expectedCount,
    widgets: [...new Set(widgets.map(e => e.getAttribute('data-widget')))],
    next: next?.href || null,
    height: end, end,
    bottom: window.scrollY + window.innerHeight >= end - 10};
}
