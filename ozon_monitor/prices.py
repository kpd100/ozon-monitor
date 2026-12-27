"""Conservative parsing: ambiguous/old/installment prices are never a current price."""
from decimal import Decimal, InvalidOperation
import re

MONEY = re.compile(r"(?<!\d)(\d[\d\s\u00a0\u2009\u202f]*(?:[,.]\d{1,2})?)\s*₽")


def kopecks(text: str) -> int | None:
    found = MONEY.fullmatch(text.strip())
    if not found:
        return None
    try:
        price = Decimal(re.sub(r"\s", "", found[1]).replace(",", ".")) * 100
        return int(price) if price > 0 and price == price.to_integral_value() else None
    except InvalidOperation:
        return None


def prices(candidates: list[dict]) -> tuple[int | None, int | None]:
    groups: dict[str, set[int]] = {"regular": set(), "card": set()}
    for candidate in candidates:
        if candidate.get("crossed") or candidate.get("installment") or candidate.get("unlabeled"):
            continue
        value = kopecks(candidate["text"])
        if value is not None:
            groups["card" if candidate.get("card") else "regular"].add(value)
    # Never guess between multiple unexplained prices.
    return tuple(next(iter(groups[k])) if len(groups[k]) == 1 else None
                 for k in ("regular", "card"))


def displayed_price(candidates: list[dict]) -> int | None:
    values = {kopecks(c["text"]) for c in candidates if c.get("unlabeled")
              and not c.get("crossed") and not c.get("installment")}
    values.discard(None)
    return next(iter(values)) if len(values) == 1 else None
