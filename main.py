import os
import shutil
import subprocess
import tempfile
import threading
import time
from datetime import datetime, timezone
from functools import partial
from pathlib import Path
from urllib.parse import urlencode, urlsplit

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from starlette.concurrency import run_in_threadpool
from starlette.middleware.trustedhost import TrustedHostMiddleware
from catalog import BASE, SKU, parse

app = FastAPI(title="API OZON", version="1.0",
              description="Неофициальный API для разбора публичных страниц Ozon. "
                          "Сетевая загрузка зависит от региона и доступности сайта. Кэш 5 минут. "
                          "[Импорт сохранённого HTML](/import).")
app.add_middleware(TrustedHostMiddleware, allowed_hosts=["127.0.0.1", "localhost", "testserver"])
lock = threading.Lock()
cache = {}
next_request = 0.0


def chrome():
    for path in [os.getenv("CHROME_PATH"), shutil.which("google-chrome"), shutil.which("chromium"),
                 r"C:\Program Files\Google\Chrome\Application\chrome.exe",
                 r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"]:
        if path and Path(path).is_file():
            return path
    raise HTTPException(503, "Укажите путь к Chrome в CHROME_PATH")


def fetch(url):
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as profile:
        try:
            proc = subprocess.run([chrome(), "--headless", "--no-first-run",
                "--user-data-dir=" + profile, "--dump-dom", url],
                timeout=35, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        except subprocess.TimeoutExpired:
            raise HTTPException(504, "Ozon не ответил за 35 секунд")
        except OSError:
            raise HTTPException(503, "Не удалось запустить Chrome")
        if proc.returncode or not proc.stdout:
            raise HTTPException(502, "Chrome не загрузил страницу")
        return proc.stdout.decode("utf-8", "replace")


def read_page(html, expected=None, listing=False):
    try:
        return parse(html, expected, listing)
    except (ValueError, RecursionError, TypeError, AttributeError) as e:
        if isinstance(e, ValueError) and str(e).startswith("Ozon ограничил"):
            raise HTTPException(503, "Ozon ограничил гостевой доступ. Можно загрузить сохранённую страницу через /import.")
        raise HTTPException(422, "Не удалось распознать запрошенную страницу каталога")


def live(url, expected=None):
    global next_request
    with lock:
        now = time.monotonic()
        if url in cache and cache[url][0] > now:
            return {**cache[url][1], "cached": True}
        if now < next_request:
            raise HTTPException(429, "Подождите перед следующим запросом", headers={"Retry-After": str(int(next_request-now)+1)})
        next_request = now + 5
        try:
            result = read_page(fetch(url), expected, not expected)
        except HTTPException as e:
            if e.status_code == 503:
                next_request = time.monotonic() + 60
            if e.status_code == 422:
                raise HTTPException(502, e.detail)
            raise
        result.update(source=url, cached=False, fetched_at=datetime.now(timezone.utc).isoformat())
        if len(cache) >= 32:
            cache.pop(next(iter(cache)))
        cache[url] = time.monotonic() + 300, result
        return result


@app.get("/", include_in_schema=False)
def root():
    return RedirectResponse("/docs")


@app.get("/products/{sku}", summary="Карточка по артикулу")
def product(sku: str):
    if not sku.isascii() or not sku.isdigit() or len(sku) > 18:
        raise HTTPException(422, "Нужен числовой артикул")
    return live(BASE + "product/" + sku + "/", sku)


@app.get("/search", summary="Поиск товаров на одной странице выдачи")
def search(q: str = Query(min_length=1, max_length=150), page: int = Query(1, ge=1, le=100)):
    return live(BASE + "search/?" + urlencode({"text": q, "page": page}))


@app.get("/page", summary="Карточка, категория, бренд или продавец по полной ссылке")
def page(url: str = Query(max_length=1500), page: int = Query(1, ge=1, le=100)):
    import re
    try:
        u = urlsplit(url)
    except ValueError:
        raise HTTPException(422, "Некорректная ссылка")
    if u.scheme != "https" or u.netloc not in ("ozon.ru", "www.ozon.ru"):
        raise HTTPException(422, "Нужна ссылка https://www.ozon.ru/")
    if not re.fullmatch(r"/(product|category|seller|brand|highlight)/[\w-]+/?", u.path):
        raise HTTPException(422, "Нужна прямая ссылка на страницу каталога")
    target = BASE + u.path.strip("/") + "/"
    if u.path.startswith("/product/"):
        match = SKU.match(u.path)
        if not match:
            raise HTTPException(422, "Нет артикула")
        return live(target, match[1])
    return live(target + "?page=" + str(page))


@app.get("/import", response_class=HTMLResponse, summary="Открыть форму импорта HTML")
def upload_form():
    return Path(__file__).with_name("import.html").read_text(encoding="utf-8")


@app.post("/parse", summary="Разобрать HTML без обращения к Ozon",
          openapi_extra={"requestBody":{"required":True,"content":{"text/html":{"schema":{"type":"string"}}}}})
async def upload(request: Request):
    if request.headers.get("content-type","").split(";")[0] != "text/html":
        raise HTTPException(415, "Ожидается text/html")
    data = bytearray()
    async for chunk in request.stream():
        if len(data)+len(chunk) > 12*1024*1024:
            raise HTTPException(413, "Максимум 12 МБ")
        data.extend(chunk)
    result = await run_in_threadpool(partial(read_page, data.decode("utf-8", "replace")))
    return {"source":"html", **result}
