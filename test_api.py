import unittest
from unittest.mock import patch
from fastapi import HTTPException
import main

HTML = """<title>Книга</title><link rel="canonical" href="https://www.ozon.ru/product/book-123/">
<script type="application/ld+json">{"@graph":[{"@type":"Product","sku":"123","name":"Книга",
"offers":{"price":750,"priceCurrency":"RUB"},"image":["photo.jpg"],
"aggregateRating":{"ratingValue":4.9}}]}</script><dl><dt>Вес</dt><dd>320 г</dd></dl>"""


class Tests(unittest.TestCase):
    def setUp(self):
        main.next_request = 0
        main.cache.clear()

    def test_product(self):
        p = main.read_page(HTML)["product"]
        self.assertEqual((p["name"], p["price"], p["rating"]["ratingValue"], p["attributes"]["Вес"]),
                         ("Книга", 750, 4.9, "320 г"))

    def test_listing(self):
        data = main.read_page('<div data-index="1"><a href="/product/a-56/">Книга</a><span>1 234 ₽</span><a href="/product/56/">Фото</a></div>')
        self.assertEqual(len(data["items"]), 1)
        self.assertEqual(data["items"][0]["price"], 1234)

    def test_denied(self):
        with self.assertRaises(HTTPException) as error:
            main.read_page("<title>Похоже, нет соединения</title>")
        self.assertEqual(error.exception.status_code, 503)

    def test_mismatch(self):
        with self.assertRaises(HTTPException):
            main.read_page(HTML, "999")

    def test_url(self):
        for url in ["https://ozon.ru.example.com/product/1/", "file:///etc", "https://ozon.ru/../private"]:
            with self.assertRaises(HTTPException):
                main.page(url, 1)

    @patch("main.fetch", return_value=HTML)
    def test_cache(self, fetch):
        self.assertFalse(main.product("123")["cached"])
        self.assertTrue(main.product("123")["cached"])
        fetch.assert_called_once()
