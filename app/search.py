"""Understands shop searches such as "laptop under 50k" and suggests new ones."""
import re
from collections import Counter

MAX_WORDS = 10
MAX_SUGGESTIONS = 10
PRICE_LIMIT = re.compile(r"\b(?:under|below)\s*₹?\s*(\d[\d,]{0,11})\s*(k\b)?", re.IGNORECASE)
UNFINISHED_LIMIT = re.compile(r"(?<=\S)\s+(?:under|below)\s*₹?\s*$", re.IGNORECASE)


def parse_search(text):
    """Split a search into its words and an optional highest price."""
    max_price = None
    match = PRICE_LIMIT.search(text)
    if match:
        max_price = int(match.group(1).replace(",", "")) * (1000 if match.group(2) else 1)
        text = f"{text[:match.start()]} {text[match.end():]}"
    else:
        text = UNFINISHED_LIMIT.sub("", text)
    return text.split()[:MAX_WORDS], max_price


def price_breaks(prices, bands=5) -> list:
    """Round prices that split a sorted price list into bands of similar size."""
    breaks = []
    for index in range(1, bands):
        price = round(prices[len(prices) * index // bands])
        # Keep two significant digits: 47,316 becomes 47,000.
        unit = 10 ** max(0, len(str(price)) - 2)
        value = round(price / unit) * unit
        if prices[0] < value < prices[-1] and value not in breaks:
            breaks.append(value)
    return breaks


def complete_last_word(words, names):
    """Turn "gaming lap" into "gaming laptop", using the words in product names."""
    typed = [word.lower() for word in words]
    endings = Counter(
        word
        for name in names
        for word in set(re.findall(r"\w+", name.lower()))
        if word.startswith(typed[-1])
    )
    if endings and typed[-1] not in endings:
        typed[-1] = endings.most_common(1)[0][0]
    return " ".join(typed)


def build_suggestions(text, products):
    """
    Suggest searches for the products that already match `text`.
    `products` holds (name, price, category id, category name, id) rows.
    """
    words, max_price = parse_search(text)
    names = list(dict.fromkeys(name for name, *_ in products))
    base = complete_last_word(words, names) if words else ""
    if base != " ".join(words).lower():
        # The completed word matches fewer products than the letters typed so far.
        matching = [row for row in products if all(word in row[0].lower() for word in base.split())]
    else:
        matching = products
    categories = Counter((row[2], row[3]) for row in matching if row[2]).most_common(3 if words else 6)
    suggestions = []

    if words:
        if matching:
            suggestions.append({"text": base, "category": None})
        if max_price is None and matching:
            for price in price_breaks(sorted(row[1] for row in matching), bands=4):
                suggestions.append({"text": f"{base} under {price}", "category": None})
        suggestions += [
            {"text": f"{base} in {name}", "search": base, "category": category_id}
            for (category_id, name), _ in categories
            if name.lower() != base
        ]
    else:
        suggestions += [
            {"text": name, "search": "", "category": category_id}
            for (category_id, name), _ in categories
        ]
    product_ids = {row[0]: row[4] for row in reversed(products)}
    suggestions += [
        {"text": name.lower(), "category": None, "product": product_ids[name]} for name in names
    ]

    typed = " ".join(text.lower().split())
    unique = {}
    for item in suggestions:
        item.setdefault("search", item["text"])
        if item["text"] != typed:
            key = item["text"].lower()
            if "product" in item and len(names) == 1:
                unique[key] = item  # The only match, so open it directly.
            unique.setdefault(key, item)
    return list(unique.values())[:MAX_SUGGESTIONS] if products else []
