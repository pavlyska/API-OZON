import json
import re
from urllib.parse import urljoin, urlsplit
from bs4 import BeautifulSoup

BASE = "https://www.ozon.ru/"
SKU = re.compile(r"/product/(?:[^/?#]+-)?([0-9]{1,18})(?:/|$|\?)")


def text(node):
    return node.get_text(" ", strip=True) if node else None


def many(x):
    return x if isinstance(x, list) else ([] if x is None else [x])


def objects(x):
    return [v for v in many(x) if isinstance(v, dict)]


def amount(s):
    m = re.search(r"(\d[\d\s]*([.,]\d+)?)\s*₽", s or "")
    return float("".join(m[1].split()).replace(",", ".")) if m else None


def parse(html, expected=None, listing=False):
    doc = BeautifulSoup(html, "lxml")
    meta = {m.get("property") or m.get("name"): m["content"]
            for m in doc.select("meta[content]")}
    title = text(doc.title) or ""
    if re.search("нет соединения|доступ ограничен|captcha|access denied|проверка браузера|подтвердите, что вы", title, re.I):
        raise ValueError("Ozon ограничил доступ")
    data = []
    for script in doc.select('script[type="application/ld+json"]'):
        try:
            for entry in objects(json.loads(script.get_text())):
                data.extend(objects(entry.get("@graph", entry)))
        except (ValueError, RecursionError):
            continue

    def typed(kind):
        return [v for v in data if kind in many(v.get("@type"))]

    cards = {}
    links = {}
    for a in doc.select("a[href]"):
        url = urljoin(BASE, a["href"])
        part = urlsplit(url)
        if part.netloc not in ("ozon.ru", "www.ozon.ru") or part.scheme != "https":
            continue
        path = part.path
        match = SKU.match(path)
        if not match:
            if path.startswith(("/category/", "/brand/", "/seller/", "/highlight/")) and text(a):
                links[path] = text(a)
            continue
        key = match[1]
        card = cards.setdefault(key, dict(sku=key, url=BASE.rstrip("/") + path))
        box = a.find_parent(attrs={"data-index": True}) or a.find_parent(class_="tile-root") or a
        img = box.select_one("img")
        label = text(box.select_one('[class*="tsBody"],[class*="tsHeadline"]')) or (img and img.get("alt")) or text(a)
        if label and not card.get("name"):
            card["name"] = label
        if img:
            card["image"] = img.get("src")
        if text(box):
            card["text"] = text(box)
            card["price"] = amount(text(box))
    for group in typed("ItemList"):
        for item in objects(group.get("itemListElement")):
            obj = item.get("item", item)
            url = obj.get("url") if isinstance(obj, dict) else obj
            match = SKU.search(str(url))
            if match:
                cards.setdefault(match[1], {"sku": match[1], "url": url, "item": obj})

    result = dict(title=title, links=links, items=list(cards.values()))
    products = typed("Product")
    canonical = doc.select_one('link[rel="canonical"]')
    url = (canonical and canonical.get("href")) or meta.get("og:url", "")
    match = SKU.search(url)
    sku = match[1] if match else expected
    if expected and sku != expected:
        raise ValueError("Ozon открыл другой товар")
    heading = doc.select_one('[data-widget="webProductHeading"]')
    if not sku and heading:
        code = re.search(r"(?:Артикул|Код товара)\s*:?\s*([0-9]{1,18})", text(doc) or "", re.I)
        sku = code[1] if code else None
    if listing or not (sku or products or heading):
        if not cards:
            raise ValueError("На странице нет распознанных товаров")
        return result
    product = next((p for p in products if sku and str(p.get("sku")) == sku),
                   products[0] if len(products) == 1 else {})
    if sku and product.get("sku") and str(product["sku"]) != sku:
        raise ValueError("Артикул в разметке не совпадает")
    sku = sku or str(product.get("sku") or "")
    name = product.get("name") or text(doc.select_one("h1")) or meta.get("og:title") or text(heading)
    if not name or not (product or doc.select_one('[data-widget^="webPrice"],[data-widget="webProductHeading"],[data-widget="webGallery"]') or meta.get("og:type") == "product"):
        raise ValueError("Нет данных карточки. Проверьте доступ и содержимое страницы")
    offers = objects(product.get("offers"))
    offer = next(iter(offers), {})
    props = {str(p["name"]): p.get("value") for p in objects(product.get("additionalProperty")) if p.get("name")}
    for dl in doc.select("dl"):
        if dl.dt and dl.dd:
            props[text(dl.dt)] = text(dl.dd)
    price_text = text(doc.select_one('[data-widget^="webPrice"]'))
    images = [i.get("url") if isinstance(i, dict) else i for i in many(product.get("image"))]
    images += [meta.get("og:image")] + [i["src"] for i in doc.select('[data-widget*="Gallery"] img[src]')]
    result["product"] = dict(
        sku=sku, url=url or (BASE + "product/" + sku + "/" if sku else None), name=name,
        description=product.get("description") or text(doc.select_one('[data-widget*="Description"]')) or meta.get("description"),
        brand=product.get("brand") or text(doc.select_one('a[href*="/brand/"]')),
        price=offer.get("price", meta.get("product:price:amount", amount(price_text))),
        price_text=price_text, currency=offer.get("priceCurrency") or meta.get("product:price:currency") or ("RUB" if "₽" in (price_text or "") else None),
        availability=offer.get("availability"), seller=offer.get("seller") or text(doc.select_one('a[href*="/seller/"]')),
        images=list(dict.fromkeys(i for i in images if isinstance(i, str) and i)),
        attributes=props, rating=product.get("aggregateRating"), reviews=product.get("review", []),
        offers=offers, breadcrumbs=typed("BreadcrumbList"), schema=product,
        sections={w["data-widget"]: text(w) for w in doc.select("[data-widget]")
                  if re.search("Review|Question|Delivery|Seller|Characteristics|RichContent|Annotation|Aspects|Video|Rating|Description|Brand|Price", w["data-widget"]) and text(w)}
    )
    return result
