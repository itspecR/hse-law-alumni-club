import base64
import hashlib
import json
import re
import socket
import threading
import time
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import httpx
import pytest
import uvicorn
from playwright.sync_api import expect, sync_playwright
from test_pages import EPISODE, EVENT, NEWS, PORTFOLIO, PRODUCT, PROFILE, PROGRAM

from club_web.build import build_public
from club_web.formatting import rub
from club_web.main import create_app
from club_web.pages import OFFICE_NAV, PUBLIC_PAGES
from club_web.views import PUBLIC

TELEGRAM_COLORS = (
    "window.telegramColors={};window.Telegram={WebApp:{initData:'test',"
    "setHeaderColor:c=>telegramColors.header=c,setBackgroundColor:c=>telegramColors.background=c,"
    "setBottomBarColor:c=>telegramColors.bar=c,BackButton:{onClick(){}}}};"
)
WORDS_UNBROKEN = """node => {
    const text = node.firstChild;
    return [...text.textContent.matchAll(/\\S+/g)].every(word => {
        const range = document.createRange();
        range.setStart(text, word.index);
        range.setEnd(text, word.index + word[0].length);
        return range.getClientRects().length === 1;
    });
}"""

PROMO_QUOTE = {"discount": 15, "source": "promo", "message": "Промокод применен, скидка 15%."}
NO_DISCOUNT = {"discount": 0, "source": None, "message": None}
CAPTCHA_SALT = "a" * 32 + ".1999999999"
CHALLENGE = {
    "algorithm": "SHA-256",
    "salt": CAPTCHA_SALT,
    "challenge": hashlib.sha256((CAPTCHA_SALT + "7").encode()).hexdigest(),
    "maxnumber": 50000,
    "signature": "f" * 64,
}


COHORTS = [
    {
        "id": "cohort-1",
        "program_id": "club-1",
        "starts_on": "2026-12-01",
        "price": 4500000,
        "capacity": None,
        "seats_left": None,
    },
    {
        "id": "cohort-2",
        "program_id": "club-1",
        "starts_on": "2027-02-01",
        "price": 3900000,
        "capacity": 12,
        "seats_left": 0,
    },
]
COHORT_STARTS = {row["id"]: row["starts_on"] for row in COHORTS}
DONATION_PAYMENT = "https://pay.example.test/checkout"
QR_SVG = "data:image/svg+xml;charset=utf-8,%3Csvg%20xmlns%3D%27http%3A%2F%2Fwww.w3.org%2F2000%2Fsvg%27%20viewBox%3D%270%200%201%201%27%3E%3Crect%20width%3D%271%27%20height%3D%271%27%2F%3E%3C%2Fsvg%3E"
QR_PNG = (
    "data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAAAAAA6fptVAAAACklEQVR4nGNgAAAAAgABSK+kcQAAAABJRU5ErkJggg=="
)
TRANSFER_REPLY = {
    "number": "DON-2026-000002",
    "transfer": {
        "amount": 300000,
        "purpose": "Пожертвование DON-2026-000002 на развитие факультета права НИУ ВШЭ",
        "payee": [
            {"label": "Получатель", "value": "АНО «Вымышленный клуб»"},
            {"label": "Расчетный счет", "value": "40703810000000000006"},
        ],
        "qr_svg": QR_SVG,
        "qr_png": QR_PNG,
    },
}


def is_cart_change(response):
    return response.url.endswith("/api/cart") and response.request.method == "PATCH"


@pytest.fixture(scope="module")
def chromium():
    with sync_playwright() as browser:
        instance = browser.chromium.launch()
        yield instance
        instance.close()


ERROR_COLOR = "rgb(255, 122, 133)"
TOAST_MS = 6000
DELETE_NAME = re.compile(r"^Удалить «")


def open_more(row):
    row.locator(".office-more > summary").click()
    return row.locator(".office-more__menu")


ERROR_LOOK = {"color": ERROR_COLOR, "size": "15px", "background": "rgba(0, 0, 0, 0)", "mark": "18px"}


def error_look(locator):
    return locator.evaluate(
        "node => { const style = getComputedStyle(node); return { color: style.color, size: style.fontSize,"
        " background: style.backgroundColor, mark: getComputedStyle(node, '::before').width }; }"
    )


@pytest.fixture
def site():
    records = {
        "/pages/home": {"blocks": {}},
        "/auth/registration": {"enabled": True},
        "/news": [NEWS],
        "/news/news-one": NEWS,
        "/programs": [PROGRAM],
        "/programs/course-one": PROGRAM,
        "/portfolio": [PORTFOLIO],
        "/portfolio/club-one": PORTFOLIO,
        "/portfolio/challenge": CHALLENGE,
        "/products": [PRODUCT],
        "/events": [EVENT],
        "/podcasts": {"items": [EPISODE], "subscribed": False, "price": 499900},
        "/me": PROFILE,
        "/me/orders": [],
        "/me/classmates": [],
        "/me/events": [],
        "/me/ledger": [],
        "/cart": {"items": [], "subtotal": 0, "count": 0},
        "/auth/admin-session": {"role": "admin"},
        "/support/config": {"enabled": False},
        "/donations/config": {"enabled": True, "card": True, "transfer": False, "min": 100, "max": 500000},
        "/admin/overview": {},
        "/admin/system-health": {"checks": []},
        "/admin/analytics": {"pulse": {}, "series": {}},
        "/admin/podcast-subs": {"items": []},
        "/admin/news-sources": {"items": [], "sources": []},
        "/admin/pages/home": {"blocks": {}},
    }
    writes = []

    def upstream(request):
        path = request.url.path
        if path.startswith(("/me", "/admin", "/auth/admin-session")) and not request.headers.get("authorization"):
            return httpx.Response(401, json={"error": "Войдите в кабинет"})
        if request.method != "GET":
            multipart = request.headers.get("content-type", "").startswith("multipart/")
            body = {"file": True} if multipart else json.loads(request.content) if request.content else {}
            writes.append({"path": path, "method": request.method, "body": body, "headers": dict(request.headers)})
            if path == "/cart":
                line = PRODUCT if body.get("type") == "merch" else PROGRAM
                records[path] = {
                    "items": [
                        {
                            "type": body.get("type"),
                            "ref_id": body.get("ref_id"),
                            "title": line["title"],
                            "price": line["price"],
                            "qty": 1,
                        }
                    ],
                    "subtotal": line["price"],
                    "count": 1,
                }
                return httpx.Response(200, json=records[path])
            if path == "/orders":
                if records.get("order_failure"):
                    return httpx.Response(503, json={"error": "Временно недоступно"})
                if records.get("order_invalid"):
                    return httpx.Response(
                        400, json={"error": "Проверьте данные в форме.", "field": records["order_invalid"]}
                    )
                return httpx.Response(
                    200, json={"number": "ORD-QA", "total_estimate": 300000, "notified": {"ok": True}}
                )
            if path == "/auth/admin-login" and records.get("staff_code"):
                return httpx.Response(200, json={"code_required": True, "sent": records["staff_code"] == "sent"})
            if path == "/auth/admin-code":
                return httpx.Response(200, json={"token": "admin-qa", "role": "admin"})
            if path == "/auth/login" and records.get("member_code"):
                return httpx.Response(200, json={"code_required": True})
            if path == "/auth/login-code":
                return httpx.Response(200, json={"token": "member-qa"})
            if path.endswith("login"):
                return httpx.Response(200, json={"token": "member-qa"})
            if path == "/auth/register":
                return httpx.Response(200, json={"ok": True, "pending": True, "confirm_required": True})
            if path.endswith("/quote"):
                if (body.get("promo_code") or "").upper() != "SPRING-15":
                    return httpx.Response(400, json={"error": "Промокод не найден."})
                total = PORTFOLIO["price"] * body.get("participants", 1) * 85 // 100
                return httpx.Response(200, json=PROMO_QUOTE | {"total": records.get("quote_total", total)})
            if path == "/donations":
                reply = {"number": "DON-2026-000001", "payment_url": DONATION_PAYMENT}
                return httpx.Response(200, json=records.get("donation_reply", reply))
            if path == "/admin/portfolio" and request.method == "POST":
                return httpx.Response(200, json={"ok": True, "id": "club-new", "slug": "club-new"})
            if path == "/admin/media" and request.method == "POST":
                return httpx.Response(201, json={"id": UPLOADED_PHOTO, "filename": "photo.png", "type": "image/png"})
            if path == "/admin/trainers" and request.method == "POST":
                return httpx.Response(200, json={"ok": True, "id": "trainer-new"})
            if path.endswith("/applications") and records.get("application_failure"):
                return httpx.Response(503, json={"error": "Временно недоступно"})
            if path.endswith("/applications"):
                participants = body.get("participants", 1)
                promo = PROMO_QUOTE if body.get("promo_code") else NO_DISCOUNT
                return httpx.Response(
                    200,
                    json={
                        "number": "ALU-2026-000777",
                        "participants": participants,
                        "member_discount": promo["discount"],
                        "discount_source": promo["source"],
                        "message": promo["message"],
                        "total_estimate": records.get(
                            "application_total", PORTFOLIO["price"] * participants * (100 - promo["discount"]) // 100
                        ),
                        "starts_on": COHORT_STARTS.get(body.get("cohort_id")),
                        "notified": {"ok": True},
                    },
                )
            return httpx.Response(200, json={"ok": True})
        if path == "/news/news-one" and records.get("deleted_news"):
            return httpx.Response(404, json={"error": "Новость удалена"})
        if path == "/events" and records.get("unavailable_events"):
            return httpx.Response(503, json={"error": "Сервис временно недоступен"})
        if path == "/pages/home" and records.get("unavailable_home"):
            return httpx.Response(503, json={"error": "Сервис временно недоступен"})
        return httpx.Response(200, json=records.get(path, []))

    build_public(PUBLIC)
    api = httpx.AsyncClient(transport=httpx.MockTransport(upstream), base_url="http://api.test")
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    origin = "http://127.0.0.1:" + str(sock.getsockname()[1])
    server = uvicorn.Server(uvicorn.Config(create_app(api), log_level="critical"))
    thread = threading.Thread(target=server.run, kwargs={"sockets": [sock]}, daemon=True)
    thread.start()
    deadline = time.monotonic() + 10
    while not server.started:
        if time.monotonic() >= deadline:
            raise AssertionError("Не запущен web-стенд")
        time.sleep(0.02)
    yield origin, records, writes
    server.should_exit = True
    thread.join(timeout=5)
    assert not thread.is_alive()
    sock.close()


@pytest.fixture
def page(chromium, site):
    context = chromium.new_context(base_url=site[0], viewport={"width": 1440, "height": 1000}, reduced_motion="reduce")
    context.add_init_script(
        "localStorage.setItem('club_cookie_consent','essential'); Object.defineProperty(navigator,'serviceWorker',{value:undefined});"
    )
    page = context.new_page()
    errors = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    page.route("https://telegram.org/**", lambda route: route.abort())
    yield page
    assert not errors
    context.close()


@pytest.mark.parametrize("width", [1440, 390])
def test_all_sections_in_browser(page, width):
    page.set_viewport_size({"width": width, "height": 1000})
    for path in PUBLIC_PAGES:
        assert page.goto(path).status == 200
        expect(page.locator("#main")).to_be_visible()
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth + 1"), path
    page.add_init_script("localStorage.setItem('club_admin_token','admin-qa');")
    for key, _ in OFFICE_NAV:
        path = "/admin" if key == "overview" else "/admin/" + key
        page.goto(path)
        expect(page.locator(".site-office")).to_be_visible()
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth + 1"), path


def select_four_word_slogan(site):
    site[1]["/pages/home"] = {"blocks": {"hero": {"title_pre": "Объединяем людей Сохраняем традиции"}}}


@pytest.mark.parametrize("width", [1024, 1440])
def test_four_word_slogan_surrounds_centered_themis(page, site, width):
    select_four_word_slogan(site)
    page.set_viewport_size({"width": width, "height": 1000})
    page.goto("/")
    figure = page.locator(".lux-hero__figure").bounding_box()
    left = page.locator(".lux-hero__word--l").bounding_box()
    right = page.locator(".lux-hero__word--r").bounding_box()
    axis = float(page.locator(".lux-home").evaluate("node => getComputedStyle(node).getPropertyValue('--fig-axis')"))
    assert abs(figure["x"] + figure["width"] * axis - width / 2) < 1
    assert left["x"] + left["width"] < figure["x"]
    assert right["x"] > figure["x"] + figure["width"]
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth + 1")


@pytest.mark.parametrize("width", [320, 390, 768])
def test_four_word_slogan_stays_above_themis_on_small_screens(page, site, width):
    select_four_word_slogan(site)
    page.set_viewport_size({"width": width, "height": 900})
    page.goto("/")
    title = page.locator(".lux-hero__title").bounding_box()
    figure = page.locator(".lux-hero__figure").bounding_box()
    assert title["y"] + title["height"] < figure["y"]
    assert page.locator(".lux-hero__word--r").evaluate("node => getComputedStyle(node).position") == "static"
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth + 1")


@pytest.mark.parametrize("width", [320, 768, 1024, 1440])
def test_office_navigation_keyboard_and_screen_sizes(page, width):
    page.set_viewport_size({"width": width, "height": 900})
    page.add_init_script("localStorage.setItem('club_admin_token','admin-qa');")
    page.goto("/admin/news")
    navigation = page.get_by_role("navigation", name="Панель управления", exact=True)
    button = page.locator("[data-action=office-menu]")
    if width <= 900:
        expect(navigation).to_be_hidden()
        expect(page.get_by_role("heading", name="Новости", exact=True)).to_be_in_viewport()
        button.focus()
        page.keyboard.press("Enter")
        expect(button).to_have_attribute("aria-expanded", "true")
        expect(button).to_have_attribute("aria-label", "Закрыть разделы")
        expect(navigation).to_be_visible()
        expect(navigation.locator("a[aria-current=page]")).to_be_focused()
        assert page.locator(".site-office-content").evaluate("node => node.inert")
        page.keyboard.press("Escape")
        assert not page.locator(".site-office-content").evaluate("node => node.inert")
        expect(navigation).to_be_hidden()
        expect(button).to_be_focused()
        button.click()
    else:
        expect(button).to_be_hidden()
        expect(page.get_by_role("button", name="Выйти", exact=True)).to_be_in_viewport()
    expect(navigation.locator("a[aria-current=page]")).to_have_text("Новости")
    navigation.get_by_role("link", name="ДПО", exact=True).click()
    expect(page.get_by_role("heading", name="ДПО", exact=True)).to_be_visible()
    for key, _ in OFFICE_NAV:
        page.goto("/admin" if key == "overview" else "/admin/" + key)
        expect(page.locator(".office-page-header")).to_be_visible()
        if width > 900:
            expect(page.locator("#office-navigation a[aria-current]")).to_be_in_viewport()
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth + 1"), key
    if width <= 900:
        page.get_by_role("button", name="Разделы панели", exact=True).click()
    page.get_by_role("button", name="Выйти", exact=True).click()
    expect(page.get_by_role("button", name="Войти", exact=True)).to_be_visible()


@pytest.mark.parametrize("width", [1440, 390])
def test_office_content_filters_preserve_editing(page, site, width):
    site[1]["/admin/products"] = [
        {**PRODUCT, "status": "published"},
        {**PRODUCT, "id": "draft-product", "title": "Ёлка: сувенир клуба", "status": "draft"},
    ]
    page.set_viewport_size({"width": width, "height": 900})
    page.add_init_script("localStorage.setItem('club_admin_token','admin-qa');")
    page.clock.install()
    page.goto("/admin/products")
    page.get_by_label("Поиск", exact=True).fill("ЕЛКА")
    if width == 390:
        page.locator("form.site-filters").get_by_role("button", name="Фильтры", exact=True).click()
    page.locator("form.site-filters").get_by_label("Статус", exact=True).select_option("draft")
    page.get_by_role("button", name="Показать", exact=True).click()
    expect(page.locator("[data-office-count]")).to_have_text("Показано: 1 из 2")
    expect(page.get_by_role("heading", name=PRODUCT["title"], exact=True)).to_have_count(0)
    row = page.locator("article.office-record")
    row.get_by_text("Изменить", exact=True).click()
    row.get_by_label("Категория", exact=True).fill("Сувениры")

    def slow_refresh(route):
        time.sleep(0.15)
        route.continue_()

    page.route("**/views/admin/products?**", slow_refresh)
    row.get_by_role("button", name="Сохранить", exact=True).click()
    expect(page.locator("#toast")).to_contain_text("Изменения сохранены")
    expect(page.locator("[data-office-count]")).to_have_text("Показано: 1 из 2")
    assert site[2][-1]["body"]["category"] == "Сувениры"
    assert site[2][-1]["path"] == "/admin/products/draft-product"
    assert "status=draft" in page.url
    page.get_by_label("Поиск", exact=True).fill("Нет такого товара")
    page.get_by_role("button", name="Показать", exact=True).click()
    expect(page.get_by_text("По выбранным фильтрам записей нет.", exact=True)).to_be_visible()
    page.get_by_role("link", name="Сбросить", exact=True).click()
    expect(page.locator("article.office-record")).to_have_count(2)
    row = page.locator("article.office-record").last
    row.get_by_text("Изменить", exact=True).click()
    page.route("**/views/admin/products", lambda route: route.fulfill(status=503))
    row.get_by_role("button", name="Сохранить", exact=True).click()
    alarm = page.locator("#toast-error")
    expect(alarm).to_have_attribute("role", "alert")
    expect(alarm).to_contain_text("Не удалось обновить страницу")
    expect(page.locator("#toast")).to_be_hidden()
    assert alarm.evaluate("node => getComputedStyle(node).borderTopColor") == ERROR_COLOR
    assert alarm.evaluate(
        "node => { const box = node.querySelector('p').getBoundingClientRect();"
        " return !node.contains(document.elementFromPoint(box.left + box.width / 2, box.top + box.height / 2)); }"
    )
    close = alarm.get_by_role("button", name="Закрыть сообщение", exact=True)
    assert close.evaluate(
        "node => { const box = node.getBoundingClientRect();"
        " return node.contains(document.elementFromPoint(box.left + box.width / 2, box.top + box.height / 2)); }"
    )
    page.clock.run_for(TOAST_MS + 1000)
    expect(alarm).to_be_visible()
    alarm.get_by_role("button", name="Закрыть сообщение", exact=True).click()
    expect(alarm).to_be_hidden()
    expect(row.get_by_role("button", name="Сохранить", exact=True)).to_be_enabled()


def center_site(page):
    page.context.route(
        "https://dpo.example.test/**",
        lambda route: route.fulfill(content_type="text/html", body="<title>Центр ДПО</title><h1>Программа</h1>"),
    )


def test_catalog_filters_search_and_compare_lead_to_center(dpo, page, site):
    center_site(page)
    page.goto("/dpo?q=нет-такого")
    expect(page.get_by_text("По выбранным фильтрам ничего не найдено.")).to_be_visible()
    page.goto("/dpo")
    expect(page.get_by_role("button", name="В корзину", exact=True)).to_have_count(0)
    page.get_by_role("button", name="Сравнить", exact=True).click()
    page.get_by_role("button", name="Сравнить выбранные программы", exact=True).click()
    dialog = page.get_by_role("dialog", name="Сравнение программ")
    expect(dialog.get_by_role("link", name=PROGRAM["title"], exact=True)).to_have_attribute(
        "href", PROGRAM["source_url"]
    )
    page.get_by_role("button", name="Закрыть сравнение", exact=True).click()
    card = page.locator(".site-catalog-card").filter(has_text=PROGRAM["title"])
    with page.expect_popup() as popup:
        card.get_by_role("link", name=PROGRAM["title"], exact=True).click()
    assert popup.value.url == PROGRAM["source_url"]
    assert not [write for write in site[2] if write["path"] == "/cart"]
    page.goto("/search?q=правовая")
    expect(page.locator("#main")).to_contain_text(PROGRAM["title"])


@pytest.mark.parametrize("width", [390, 1440])
def test_catalog_card_states_and_targets(dpo, page, site, width):
    page.set_viewport_size({"width": width, "height": 900})
    page.goto("/dpo")
    card = page.locator(".site-catalog-card").filter(has_text=PROGRAM["title"])
    expect(card.locator(".site-card-media--empty")).to_have_attribute("aria-hidden", "true")
    more = card.get_by_role(
        "link",
        name="Подробнее о программе «" + PROGRAM["title"] + "» на сайте Центра ДПО, откроется в новой вкладке",
        exact=True,
    )
    expect(more).to_have_attribute("href", PROGRAM["source_url"])
    expect(more).to_have_attribute("target", "_blank")
    compare = card.get_by_role("button", name="Сравнить", exact=True)
    idle = compare.evaluate("node => getComputedStyle(node).backgroundColor")
    compare.click()
    expect(compare).to_have_attribute("aria-pressed", "true")
    page.wait_for_function(
        "([node, idle]) => getComputedStyle(node).backgroundColor !== idle", arg=[compare.element_handle(), idle]
    )
    for target in card.locator(".site-actions :is(a, button)").all():
        assert target.bounding_box()["height"] >= 44
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth + 1")


@pytest.mark.parametrize("width", [390, 1440])
def test_dpo_finder_starts_and_shareable_comparison(dpo, page, site, width):
    page.set_viewport_size({"width": width, "height": 900})
    rows = [
        {
            **PROGRAM,
            "id": f"p-{i}",
            "slug": f"program-{i}",
            "title": f"Программа {i}: актуальные вопросы корпоративного и договорного права",
            "document": "Диплом" if i % 2 else "Удостоверение",
            "dates": {"start": "24 октября 2099"},
            "format": "online" if i % 2 else "offline",
        }
        for i in range(4)
    ]
    rows[0]["dates"] = {"start": "19 октября 2000"}
    rows[2]["enrollment"] = "nonactual"
    site[1]["/programs"] = rows
    page.goto("/dpo")
    expect(page.locator("[data-program-start]")).to_have_count(2)
    page.locator(".dpo-picker summary").click()
    picker = page.locator("[data-dpo-picker]")
    picker.get_by_label("2. Какой документ об обучении нужен?").select_option("Диплом")
    picker.get_by_label("3. Как вам удобно учиться?").select_option("online")
    picker.get_by_role("button").click()
    expect(page.locator("[data-catalog-row]")).to_have_count(2)
    expect(page.locator("#main")).to_have_attribute("data-catalog-ready", "true")
    page.locator("[data-action='compare']").first.click()
    expect(page).to_have_url(re.compile("compare=program-1"))
    page.reload()
    expect(page.locator("[data-action='compare']").first).to_have_attribute("aria-pressed", "true")
    page.locator("[data-action='compare']").nth(1).click()
    page.locator("[data-action='show-compare']").click()
    dialog = page.get_by_role("dialog", name="Сравнение программ")
    expect(dialog.get_by_role("cell", name="Диплом", exact=True)).to_have_count(2)
    expect(dialog.get_by_role("cell", name="онлайн", exact=True)).to_have_count(2)
    page.evaluate("() => { navigator.clipboard.writeText = () => Promise.reject(new Error('denied')); }")
    dialog.get_by_role("button", name="Скопировать ссылку на сравнение").click()
    share = dialog.get_by_label("Ссылка для копирования").input_value()
    assert "compare=program-1%2Cprogram-3" in share
    page.keyboard.press("Escape")
    expect(page.locator("[data-action='show-compare']")).to_be_focused()
    page.goto(share)
    expect(page.locator("[data-action='compare'][aria-pressed='true']")).to_have_count(2)
    page.locator("[data-action='compare']").first.click()
    page.locator("[data-action='compare']").nth(2).click()
    expect(page.locator("#toast")).to_contain_text("до трех программ")
    expect(page.locator("[data-action='compare'][aria-pressed='true']")).to_have_count(3)
    if width == 390:
        assert page.locator("#program-compare").bounding_box()["height"] <= 220
        chips = page.locator("[data-compare-selected] button").all()
        assert len({round(chip.bounding_box()["y"]) for chip in chips}) == 1
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")


def test_dpo_shows_notice_when_every_start_has_passed(dpo, page, site):
    site[1]["/programs"] = [{**PROGRAM, "dates": {"start": "24 октября 2099"}}]
    page.clock.install(time=datetime(2100, 1, 1))
    page.goto("/dpo")
    expect(page.locator("#main")).to_have_attribute("data-catalog-ready", "true")
    expect(page.locator("[data-program-start]:visible")).to_have_count(0)
    expect(page.locator("[data-starts-empty]")).to_be_visible()


def test_checkout_error_keeps_contacts_and_replay_key(page, site):
    page.goto("/merch/" + PRODUCT["slug"])
    page.get_by_role("button", name="В корзину", exact=True).click()
    page.goto("/cart")
    page.get_by_label("ФИО", exact=True).fill("Тестовый выпускник")
    page.get_by_label("Телефон", exact=True).fill("+7 000 000-00-00")
    page.get_by_label("Почта", exact=True).fill("test@example.com")
    page.locator("input[name=consent_pdn]").check()
    site[1]["order_failure"] = True
    page.get_by_role("button", name="Отправить заявку", exact=True).click()
    expect(page.locator("form[data-checkout] [data-error]")).to_contain_text("Временно недоступно")
    assert error_look(page.locator("form[data-checkout] [data-error]")) == ERROR_LOOK
    submit = page.get_by_role("button", name="Отправить заявку", exact=True)
    expect(submit).to_be_focused()
    expect(submit).not_to_have_attribute("aria-disabled", "true")
    expect(page.get_by_label("ФИО", exact=True)).to_have_value("Тестовый выпускник")
    site[1]["order_failure"] = False
    page.get_by_role("button", name="Отправить заявку", exact=True).click()
    expect(page.get_by_role("heading", name=re.compile(r"^Заявка .+ принята$"))).to_be_visible()
    orders = [write for write in site[2] if write["path"] == "/orders"]
    assert len(orders) == 2 and orders[0]["headers"]["idempotency-key"] == orders[1]["headers"]["idempotency-key"]
    assert all(order["body"]["captcha"]["number"] == 7 for order in orders)


def tone_color(locator, variable=None):
    if variable is None:
        return locator.evaluate("node => getComputedStyle(node).color")
    return locator.evaluate(
        "(node, name) => { const probe = document.createElement('span'); probe.style.color = `var(${name})`;"
        " node.append(probe); const color = getComputedStyle(probe).color; probe.remove(); return color; }",
        variable,
    )


@pytest.mark.parametrize("width", [390, 1440])
def test_cabinet_order_chips_show_status_and_payment_tones(page, site, width):
    site[1]["/me/orders"] = [
        {**CLUB_ORDER, "status": "confirmed", "payment_status": "succeeded"},
        {**CLUB_ORDER, "number": "ALU-2026-000102", "status": "new", "payment_status": "pending"},
        {**CLUB_ORDER, "number": "ALU-2026-000103", "status": "canceled"},
    ]
    page.set_viewport_size({"width": width, "height": 900})
    page.add_init_script("localStorage.setItem('club_token','member-qa');")
    page.goto("/lk#orders")
    orders = page.locator("#orders article")
    expect(orders.locator(".cabinet-chip")).to_have_count(6)
    chips = [
        [(chip.text_content(), chip.get_attribute("data-tone")) for chip in order.locator(".cabinet-chip").all()]
        for order in orders.all()
    ]
    assert chips == [
        [("Подтверждена", "ok"), ("Оплачено", "ok")],
        [("Новая", "neutral"), ("Ожидает оплаты", "warn")],
        [("Отменена", "neutral"), ("Не оплачено", "neutral")],
    ]
    assert tone_color(orders.nth(1).locator(".cabinet-chip").nth(1)) == tone_color(
        page.locator("body"), "--c-status-text"
    )
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth + 1")


@pytest.mark.parametrize("width", [390, 1440])
def test_office_delete_asks_in_site_dialog_with_record_name(page, site, width):
    site[1]["/admin/news"] = [{**NEWS, "id": "news-1", "status": "published", "slug": "news-one"}]
    page.set_viewport_size({"width": width, "height": 900})
    page.add_init_script("localStorage.setItem('club_admin_token','admin-qa');")
    page.goto("/admin/news")
    expect(page.locator(".office-create > summary")).to_have_text("Новая новость")
    row = page.locator("article.office-record").first
    row.locator(".office-more > summary").click()
    row.get_by_role("button", name="Удалить «Новость клуба»").click()
    dialog = page.locator("#site-dialog")
    expect(dialog.locator("h2")).to_have_text("Удалить новость «Новость клуба»?")
    expect(dialog.locator("#dialog-content p")).to_have_text("Восстановить ее нельзя.")
    expect(dialog.get_by_role("button", name="Удалить", exact=True)).to_have_class(re.compile("lux-btn--danger"))
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth + 1")
    page.keyboard.press("Escape")
    expect(dialog).to_be_hidden()
    assert not any(write["method"] == "DELETE" for write in site[2])
    row.locator(".office-more").evaluate("node => { node.open = true; }")
    row.get_by_role("button", name="Удалить «Новость клуба»").click()
    with page.expect_response(lambda response: response.url.endswith("/api/admin/news/news-1")):
        confirm_action(page, "Удалить")
    expect(page.locator("#toast")).to_contain_text("Новость удалена.")


def test_office_empty_list_names_section_and_create_button(page, site):
    site[1]["/admin/promo-codes"] = []
    page.add_init_script("localStorage.setItem('club_admin_token','admin-qa');")
    page.goto("/admin/promo-codes")
    expect(page.locator(".office-list .site-empty")).to_contain_text(
        "Промокодов пока нет. Добавьте кнопкой «Новый промокод»."
    )
    expect(page.locator(".office-create > summary")).to_have_text("Новый промокод")


@pytest.mark.parametrize("width", [390, 1440])
def test_office_row_keeps_rare_actions_in_more_menu(page, site, width):
    site[1]["/admin/news"] = [{**NEWS, "id": "news-1", "status": "published", "slug": "news-one"}]
    page.set_viewport_size({"width": width, "height": 900})
    page.add_init_script("localStorage.setItem('club_admin_token','admin-qa');")
    page.goto("/admin/news")
    row = page.locator("article.office-record").first
    menu = row.locator(".office-more__menu")
    toggle = row.locator(".office-more > summary")
    expect(toggle).to_have_attribute("aria-label", "Еще действия: " + NEWS["title"])
    expect(row.get_by_text("Изменить", exact=True)).to_be_visible()
    expect(menu).to_be_hidden()
    toggle.click()
    expect(menu.get_by_role("link", name="Открыть на сайте ↗")).to_have_attribute("href", "/news/news-one")
    assert toggle.evaluate(
        "node => { const box = node.getBoundingClientRect(); const icon = node.querySelector('svg').getBoundingClientRect();"
        " return Math.abs(icon.x - box.x - (box.right - icon.right)) < 1 && Math.abs(icon.y - box.y - (box.bottom - icon.bottom)) < 1; }"
    )
    expect(menu.get_by_role("button", name="Удалить «" + NEWS["title"] + "»")).to_be_visible()
    page.keyboard.press("Tab")
    page.keyboard.press("Escape")
    expect(menu).to_be_hidden()
    expect(toggle).to_be_focused()
    toggle.click()
    page.locator("main h1").click()
    expect(menu).to_be_hidden()
    box = toggle.bounding_box()
    assert box["width"] >= 44 and box["height"] >= 44
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth + 1")


@pytest.mark.parametrize("width", [390, 1440])
def test_office_marks_past_published_event_and_closed_enrollment(page, site, width):
    site[1]["/admin/events"] = [
        {**EVENT, "id": "event-1"},
        {**EVENT, "id": "event-2", "title": "Будущая встреча", "starts_at": "2099-01-01T12:00:00Z"},
    ]
    site[1]["/admin/portfolio"] = [{**PORTFOLIO_PROGRAM, "enrollment": "nonactual"}]
    page.set_viewport_size({"width": width, "height": 900})
    page.add_init_script("localStorage.setItem('club_admin_token','admin-qa');")
    page.goto("/admin/events")
    rows = page.locator("article.office-record")
    expect(rows).to_have_count(2)
    assert [row.locator(".office-status").all_text_contents() for row in rows.all()] == [
        ["Опубликовано", "Прошло"],
        ["Опубликовано"],
    ]
    expect(rows.first.locator(".office-status").nth(1)).to_have_attribute("data-tone", "neutral")
    page.goto("/admin/portfolio")
    closed = page.locator("article.office-program .office-status").filter(has_text="Набор закрыт")
    expect(closed).to_have_attribute("data-tone", "neutral")
    assert tone_color(closed) == tone_color(page.locator("body"), "--c-text-2")


@pytest.mark.parametrize("width", [390, 1440])
def test_checkout_error_names_and_marks_the_field(page, site, width):
    page.set_viewport_size({"width": width, "height": 900})
    page.goto("/merch/" + PRODUCT["slug"])
    page.get_by_role("button", name="В корзину", exact=True).click()
    page.goto("/cart")
    page.get_by_label("ФИО", exact=True).fill("Тестовый выпускник")
    page.get_by_label("Телефон", exact=True).fill("+7 000")
    page.get_by_label("Почта", exact=True).fill("test@example.com")
    page.locator("input[name=consent_pdn]").check()
    site[1]["order_invalid"] = "contact_phone"
    page.get_by_role("button", name="Отправить заявку", exact=True).click()
    box = page.locator("form[data-checkout] [data-error]")
    phone = page.get_by_label("Телефон", exact=True)
    expect(box).to_have_text("Проверьте поле «Телефон».")
    expect(phone).to_be_focused()
    expect(phone).to_have_attribute("aria-invalid", "true")
    expect(phone).to_have_attribute("aria-describedby", box.get_attribute("id"))
    assert phone.evaluate("node => getComputedStyle(node).borderTopColor") == ERROR_COLOR
    site[1]["order_invalid"] = "website"
    page.get_by_role("button", name="Отправить заявку", exact=True).click()
    expect(box).to_have_text("Проверьте данные в форме.")
    expect(phone).not_to_have_attribute("aria-invalid", "true")
    expect(phone).not_to_have_attribute("aria-describedby", re.compile("."))


@pytest.mark.parametrize("width", [1440, 390])
def test_cart_update_preserves_checkout_draft(page, site, width):
    page.set_viewport_size({"width": width, "height": 900})
    page.goto("/merch/" + PRODUCT["slug"])
    page.get_by_role("button", name="В корзину", exact=True).click()
    page.goto("/cart")
    form = page.locator("form[data-checkout]")
    form.get_by_label("ФИО", exact=True).fill("Тестовое имя")
    form.get_by_label("Почта", exact=True).fill("test@example.test")
    form.locator("[name=consent_pdn]").check()
    page.get_by_role("button", name="Увеличить количество: " + PRODUCT["title"], exact=True).click()
    expect(page.locator("#toast")).to_contain_text("Корзина обновлена")
    expect(form.get_by_label("ФИО", exact=True)).to_have_value("Тестовое имя")
    expect(form.get_by_label("Почта", exact=True)).to_have_value("test@example.test")
    expect(form.locator("[name=consent_pdn]")).to_be_checked()


@pytest.mark.parametrize("width", [1440, 390])
def test_office_logout_failure_clears_private_view(page, width):
    page.set_viewport_size({"width": width, "height": 900})
    page.add_init_script("localStorage.setItem('club_admin_token','admin-qa');")
    page.goto("/admin")
    expect(page.locator(".site-office")).to_be_visible()
    if width == 390:
        page.get_by_role("button", name="Разделы панели", exact=True).click()
    page.route(
        "**/api/auth/admin-logout",
        lambda route: route.fulfill(status=503, json={"error": "Сервис временно недоступен"}),
    )
    page.get_by_role("button", name="Выйти", exact=True).click()
    expect(page.get_by_role("button", name="Войти", exact=True)).to_be_visible()
    assert page.evaluate("localStorage.getItem('club_admin_token')") is None


def test_checkout_blocks_cart_mutation_and_restores_fields_on_error(page, site):
    page.goto("/merch/" + PRODUCT["slug"])
    page.get_by_role("button", name="В корзину", exact=True).click()
    page.goto("/cart")
    form = page.locator("form[data-checkout]")
    form.get_by_label("ФИО", exact=True).fill("Тестовое имя")
    form.get_by_label("Телефон", exact=True).fill("+7 000 000-00-00")
    form.get_by_label("Почта", exact=True).fill("test@example.test")
    form.locator("[name=consent_pdn]").check()
    pending = []
    page.route("**/api/orders", lambda route: pending.append(route))
    form.get_by_role("button", name="Отправить заявку", exact=True).click()
    expect(form.get_by_label("ФИО", exact=True)).to_be_disabled()
    page.get_by_role("button", name="Увеличить количество: " + PRODUCT["title"], exact=True).click()
    expect(page.locator("#toast-error")).to_contain_text("Дождитесь отправки заявки")
    assert len([write for write in site[2] if write["path"] == "/cart"]) == 1
    assert len(pending) == 1
    pending[0].fulfill(status=503, json={"error": "Сервис временно недоступен"})
    expect(form.get_by_label("ФИО", exact=True)).to_be_enabled()
    expect(form.get_by_label("ФИО", exact=True)).to_have_value("Тестовое имя")


@pytest.mark.parametrize("path", ["/news", "/support", "/tg", "/?pwa=1"])
def test_help_button_and_bot_dialog_are_gone(page, path, mini_app):
    page.goto(path)
    expect(page.locator(".support-launcher, #support-bot, [data-action='support']")).to_have_count(0)
    expect(page.get_by_role("link", name="Помощь", exact=True)).to_have_count(0)


def test_reading_storage_survives_navigation_and_rejects_external_path(dpo, page):
    page.add_init_script(
        "if(!localStorage.getItem('club-reading-v1')) localStorage.setItem('club-reading-v1',JSON.stringify({saved:[{kind:'news',id:'evil',title:'Внешняя ссылка',path:'https://evil.test',at:100}],recent:[],read:[]}));"
    )
    page.goto("/dpo")
    page.get_by_role("button", name="Сохранить", exact=True).click()
    expect(page.get_by_role("button", name="Сохранить", exact=True)).to_have_attribute("aria-pressed", "true")
    expect(page.get_by_role("button", name="Сохранить", exact=True)).to_have_text("Сохранено")
    page.goto("/saved")
    expect(page.locator("[data-reading-list=saved]")).to_contain_text(PROGRAM["title"])
    expect(page.locator("#main")).not_to_contain_text("Внешняя ссылка")
    page.get_by_label("Тип материала", exact=True).select_option("news")
    expect(page.locator("[data-reading-list=saved]")).not_to_contain_text(PROGRAM["title"])


def test_reading_write_failure_has_no_false_success(page):
    page.add_init_script("Storage.prototype.setItem=function(){throw new Error('quota')};")
    page.goto("/news/news-one")
    page.get_by_role("button", name="Сохранить", exact=True).click()
    expect(page.get_by_role("button", name="Сохранить", exact=True)).to_have_attribute("aria-pressed", "false")
    expect(page.locator("#toast-error")).to_contain_text("Хранилище браузера недоступно")


def test_a11y_keeps_previous_storage_format(page):
    page.add_init_script(
        "localStorage.setItem('club_vision',JSON.stringify({on:true,zoom:1.2,scheme:'wb',images:false,serif:true,spacing:true}));"
    )
    page.goto("/news")
    expect(page.locator("html")).to_have_class(re.compile("vis-noimg"))
    expect(page.locator("html")).to_have_attribute("data-vis-scheme", "wb")
    page.get_by_role("button", name="Обычная версия", exact=True).click()
    assert page.evaluate("JSON.parse(localStorage.getItem('club_vision')).on") is False


def test_tab_icon_is_club_themis(page):
    page.goto("/")
    href = page.locator('link[rel="icon"]').get_attribute("href")
    icon = page.evaluate(
        """async source => {
            const image = new Image();
            image.src = "data:image/x-icon;base64," + source;
            await image.decode();
            const canvas = document.createElement("canvas");
            canvas.width = canvas.height = 64;
            const context = canvas.getContext("2d");
            context.drawImage(image, 0, 0, 64, 64);
            const pixels = context.getImageData(0, 0, 64, 64).data;
            let blue = 0;
            for (let index = 0; index < pixels.length; index += 4) if (pixels[index + 2] > pixels[index] + 40) blue += 1;
            return { blue, corner: pixels[3] };
        }""",
        base64.b64encode(page.request.get(href).body()).decode(),
    )
    assert icon["blue"] > 100 and icon["corner"] == 0


@pytest.mark.parametrize("width", [390, 1440])
def test_browser_install_offer_is_suppressed_without_a_button(page, width):
    page.set_viewport_size({"width": width, "height": 900})
    page.goto("/")
    prevented = page.evaluate(
        "() => { const offer = new Event('beforeinstallprompt', { cancelable: true }); window.dispatchEvent(offer); return offer.defaultPrevented; }"
    )
    assert prevented
    expect(page.get_by_text("Установить приложение")).to_have_count(0)
    assert page.evaluate("getComputedStyle(document.documentElement).getPropertyValue('--install-h')") == ""


def test_pwa_uses_phone_layout_and_preserves_navigation(page):
    page.goto("/?pwa=1")
    assert page.locator("#site-stage").bounding_box()["width"] == 430
    expect(page.get_by_role("button", name="Открыть меню", exact=True)).to_be_visible()
    assert page.locator(".lux-hero").bounding_box()["width"] == 430
    page.get_by_role("navigation", name="Основные разделы").get_by_role("link", name="Кабинет", exact=True).click()
    expect(page.locator("html")).to_have_class(re.compile("pwa-shell"))
    expect(page.get_by_role("heading", name="Вход для выпускников", exact=True)).to_be_visible()


def test_telegram_preview_safe_start_and_return(dpo, page, mini_app):
    page.set_viewport_size({"width": 390, "height": 844})
    page.goto("/tg?startapp=dpo")
    expect(page).to_have_url(re.compile(r"/dpo$"))
    page.get_by_role("navigation", name="Основные разделы").get_by_role("link", name="Клуб", exact=True).click()
    expect(page.get_by_text("Предпросмотр мини-приложения", exact=True)).to_be_visible()
    expect(page.get_by_role("button", name="Войти через Telegram", exact=True)).to_be_hidden()
    page.get_by_role("link", name="Вернуться на сайт", exact=True).click()
    expect(page.locator(".lux-hero")).to_be_visible()
    page.goto("/tg?startapp=admin")
    expect(page.locator(".mini-home")).to_be_visible()


def test_telegram_back_returns_to_previous_catalog(page, mini_app):
    page.add_init_script(
        "window.Telegram={WebApp:{initData:'test',BackButton:{onClick:callback=>window.telegramBack=callback}}};"
    )
    page.goto("/merch?q=Сумка")
    page.get_by_role("link", name=PRODUCT["title"], exact=True).click()
    expect(page).to_have_url(re.compile("/merch/bag-one$"))
    page.wait_for_function("() => typeof window.telegramBack==='function'")
    page.evaluate("window.telegramBack()")
    expect(page).to_have_url(re.compile("/merch\\?q="))
    expect(page.get_by_role("searchbox", name="Поиск", exact=True)).to_have_value("Сумка")


def test_telegram_colors_follow_dark_theme(page, mini_app):
    page.add_init_script(TELEGRAM_COLORS)
    page.goto("/tg")
    page.wait_for_function("() => window.telegramColors.bar")
    assert page.evaluate("window.telegramColors") == {"header": "#000000", "background": "#000000", "bar": "#0b0b0c"}


def test_telegram_colors_follow_vision_mode(page, mini_app):
    page.add_init_script(
        TELEGRAM_COLORS + "localStorage.setItem('club_vision', JSON.stringify({on:true,scheme:'bw'}));"
    )
    page.goto("/tg")
    page.wait_for_function("() => window.telegramColors.bar")
    assert page.evaluate("window.telegramColors") == {"header": "#ffffff", "background": "#ffffff", "bar": "#ffffff"}
    page.evaluate("document.querySelector(\"[data-action='vision-scheme']\").click()")
    page.wait_for_function("() => window.telegramColors.header === '#000000'")
    assert page.evaluate("window.telegramColors") == {"header": "#000000", "background": "#000000", "bar": "#000000"}


def test_pwa_page_titles_use_column_width(page):
    page.goto("/saved?pwa=1")
    expect(page.locator("#site-stage")).to_have_css("width", "430px")
    expect(page.locator("main h1").first).to_have_css("font-size", "40px")


def test_mini_home_sections_and_photo(page, mini_app):
    page.set_viewport_size({"width": 390, "height": 844})
    page.goto("/tg")
    image = page.locator(".mini-agenda img")
    image.scroll_into_view_if_needed()
    image.evaluate("image => image.decode()")
    assert image.evaluate(
        "image => image.clientWidth <= image.naturalWidth + 1 && Math.abs(image.clientWidth / image.clientHeight - image.naturalWidth / image.naturalHeight) < .02"
    )
    links = page.locator(".mini-home > .site-catalog a").all()
    assert links
    for link in links:
        assert link.bounding_box()["height"] >= 44
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth + 1")


@pytest.mark.parametrize("width", [390, 1440])
def test_feed_calendar_events_and_headings(page, width):
    page.set_viewport_size({"width": width, "height": 900})
    page.goto("/events?month=2026-11")
    day = page.locator(".site-calendar-grid").get_by_role("link", name="1 ноября: " + EVENT["title"], exact=True)
    box = day.bounding_box()
    assert box["width"] >= 44 and box["height"] >= 44
    event = page.locator(".site-event").first
    assert event.locator(":scope > div").bounding_box()["width"] > event.bounding_box()["width"] / 2
    heading = event.get_by_role("link", name=EVENT["title"], exact=True)
    expect(heading).to_have_css("color", "rgb(245, 245, 247)")
    page.goto("/news/news-one")
    expect(page.locator("#main").get_by_role("link", name="Новости", exact=True)).to_have_attribute("href", "/news")
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth + 1")


def test_support_without_form_points_to_club_mail(page):
    page.goto("/support")
    section = page.locator("section").filter(has=page.get_by_role("heading", name="Написать в поддержку"))
    expect(section).to_contain_text("Форма обращений временно не работает. Напишите нам на club@pravohse.ru.")
    expect(section.get_by_role("link", name="club@pravohse.ru")).to_have_attribute("href", "mailto:club@pravohse.ru")


@pytest.mark.parametrize("width", [390, 1440])
def test_search_page_row_and_support_questions(page, width):
    page.set_viewport_size({"width": width, "height": 900})
    page.goto("/search?q=право")
    field = page.locator("#main").get_by_role("searchbox").bounding_box()
    button = page.locator("#main").get_by_role("button", name="Найти", exact=True).bounding_box()
    heading = page.get_by_role("heading", level=1).bounding_box()
    assert abs(field["y"] + field["height"] / 2 - (button["y"] + button["height"] / 2)) < 2
    assert heading["x"] >= 16 and button["x"] + button["width"] <= width - 16
    page.goto("/support")
    question = page.locator(".support-page details summary").first
    assert question.bounding_box()["height"] >= 56
    question.click()
    expect(page.locator(".support-page details").first).to_have_attribute("open", "")
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth + 1")


def test_corrupt_reading_data_is_not_overwritten(page):
    page.add_init_script("localStorage.setItem('club-reading-v1','broken-json');")
    page.goto("/news/news-one")
    expect(page.locator("#toast-error")).to_contain_text("Сохраненные материалы повреждены")
    assert page.evaluate("localStorage.getItem('club-reading-v1')") == "broken-json"
    page.get_by_role("button", name="Сохранить", exact=True).click()
    assert page.evaluate("localStorage.getItem('club-reading-v1')") == "broken-json"


def test_signed_audio_link_is_renewed_once_without_autoplay(page, site):
    site[1]["/podcasts"]["items"] = [{**EPISODE, "audio_url": "/api/media/old-signed.mp3"}]
    page.route("**/api/media/*.mp3", lambda route: route.abort())
    page.goto("/podcasts/" + EPISODE["id"])
    site[1]["/podcasts"]["items"][0]["audio_url"] = "/api/media/new-signed.mp3"
    page.locator("audio").dispatch_event("error")
    expect(page.locator("audio")).to_have_attribute("src", re.compile("new-signed"))
    assert page.locator("audio").evaluate("element => element.paused")
    page.locator("audio").dispatch_event("error")
    expect(page.locator("[data-audio-error]")).to_be_visible()
    expect(page.get_by_role("button", name="Повторить загрузку")).to_be_visible()


COOKIE_BANNER_MAX_HEIGHT = 160
COOKIE_FONT_READY = "document.fonts.load('400 14px \"HSE Sans\"').then(() => document.fonts.ready).then(() => true)"
COOKIE_BUTTON_LOOK = (
    "node => { const s = getComputedStyle(node); return [s.backgroundColor, s.color, s.boxShadow, s.textTransform]; }"
)


@pytest.mark.parametrize("width,height", [(360, 640), (1440, 900)])
def test_cookie_banner_is_compact_neutral_and_keeps_focus(page, width, height):
    page.set_viewport_size({"width": width, "height": height})
    page.add_init_script("localStorage.removeItem('club_cookie_consent');")
    page.goto("/")
    banner = page.get_by_role("dialog", name="Согласие на использование cookies")
    essential = banner.get_by_role("button", name="Только необходимые", exact=True)
    accept = banner.get_by_role("button", name="Принять все", exact=True)
    expect(banner).to_be_visible()
    page.evaluate(COOKIE_FONT_READY)
    assert essential.evaluate(COOKIE_BUTTON_LOOK) == accept.evaluate(COOKIE_BUTTON_LOOK)
    assert essential.evaluate(COOKIE_BUTTON_LOOK)[3] == "none"
    assert essential.bounding_box()["y"] == accept.bounding_box()["y"]
    assert banner.bounding_box()["height"] <= COOKIE_BANNER_MAX_HEIGHT
    padding = page.evaluate("parseFloat(getComputedStyle(document.documentElement).scrollPaddingBottom)")
    assert padding >= banner.bounding_box()["height"]
    for _ in range(3):
        page.keyboard.press("Tab")
    expect(essential).to_be_focused()
    page.keyboard.press("Enter")
    expect(banner).to_be_hidden()
    expect(page.locator("main h1")).to_be_focused()
    opener = page.locator(".club-footer").get_by_role("button", name="Настройки cookies", exact=True)
    opener.click()
    expect(banner.locator("[data-cookie-choice]")).to_have_text("Сейчас выбрано: только необходимые.")
    expect(essential).to_be_focused()
    accept.click()
    expect(opener).to_be_focused()
    assert page.evaluate("localStorage.getItem('club_cookie_consent')") == "all"


@pytest.mark.parametrize("width", [1440, 390])
def test_legal_pages_and_separate_form_consent(page, width):
    page.set_viewport_size({"width": width, "height": 900})
    for path in ("/terms", "/consent", "/documents", "/requisites"):
        assert page.goto(path).status == 200
        expect(page.locator("main h1")).to_be_visible()
        expect(page.locator("main")).to_contain_text("3 декабря 2026 года")
        expect(page.get_by_role("navigation", name="Правовые документы")).to_be_visible()
        assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
    expect(page.locator(".club-footer").get_by_role("link", name="Документы", exact=True)).to_have_attribute(
        "href", "/documents"
    )
    page.get_by_role("button", name="Настройки cookies", exact=True).click()
    banner = page.get_by_role("dialog", name="Согласие на использование cookies")
    expect(banner).to_be_visible()
    expect(banner.get_by_role("link", name="Подробнее", exact=True)).to_have_attribute("href", "/docs/politika-pdn.pdf")
    page.get_by_role("button", name="Только необходимые", exact=True).click()
    expect(banner).not_to_be_visible()
    page.goto("/documents")
    policy = page.get_by_role("link", name="Политика в отношении обработки персональных данных", exact=True)
    expect(policy).to_have_attribute("href", "/docs/politika-pdn.pdf")
    opened = page.request.get(policy.get_attribute("href"))
    assert opened.status == 200 and opened.headers["content-type"] == "application/pdf"
    page.goto("/join")
    checkbox = page.locator("input[name=consent_pdn]")
    expect(checkbox).not_to_be_checked()
    consent = page.locator(".site-consent", has=checkbox).get_by_role(
        "link", name="согласие на обработку персональных данных", exact=True
    )
    expect(consent).to_have_attribute("href", "/docs/soglasie-registratsiya.pdf")
    expect(consent).to_have_attribute("target", "_blank")
    expect(page.locator(".site-consent", has=checkbox)).not_to_contain_text("соглашение")
    expect(page.locator("input[name=consent_mailing]")).not_to_be_checked()
    page.goto("/merch/" + PRODUCT["slug"])
    page.get_by_role("button", name="В корзину", exact=True).click()
    page.goto("/cart")
    expect(page.locator("input[name=consent_pdn]")).not_to_be_checked()
    expect(page.locator(".site-consent a").first).to_have_attribute("href", "/consent#order")


def test_service_worker_does_not_cache_private_pages_or_api(chromium, site):
    context = chromium.new_context(base_url=site[0], viewport={"width": 390, "height": 1000})
    context.add_init_script(
        "localStorage.setItem('club_cookie_consent','essential');localStorage.setItem('club_token','member-qa');"
    )
    page = context.new_page()
    page.goto("/lk")
    page.evaluate("navigator.serviceWorker.ready")
    page.reload()
    expect(page.locator("#main")).to_contain_text("Тестовый выпускник")
    page.goto("/lk/profile")
    page.goto("/cart")
    paths = page.evaluate(
        "async () => {const keys=await caches.keys();return (await Promise.all(keys.map(async key => (await (await caches.open(key)).keys()).map(request => new URL(request.url).pathname)))).flat();}"
    )
    assert not any(path.startswith(("/api", "/views", "/lk", "/admin", "/cart")) for path in paths)
    context.set_offline(True)
    page.goto("/news")
    expect(page.get_by_role("heading", name="Нет подключения")).to_be_visible()
    context.close()


SAVED_OFFLINE_PAGE = """async path => {
    const keys = (await caches.keys()).filter(key => key.endsWith('-pages'));
    for (const key of keys) {
        const response = await (await caches.open(key)).match(new URL(path, location.origin));
        if (response?.headers.get('X-Club-Saved-At')) return true;
    }
    return false;
}"""
OFFLINE_SAVE_POLLS = 100
OFFLINE_SAVE_POLL_MS = 100


def wait_for_offline_page(page, path):
    for _ in range(OFFLINE_SAVE_POLLS):
        if page.evaluate(SAVED_OFFLINE_PAGE, path):
            return
        page.wait_for_timeout(OFFLINE_SAVE_POLL_MS)
    raise AssertionError("Нет офлайн-копии " + path)


@pytest.mark.parametrize("width", [390, 1440])
def test_public_reading_works_offline_and_refreshes_online(chromium, site, width):
    context = chromium.new_context(base_url=site[0], viewport={"width": width, "height": 1000})
    context.add_init_script("localStorage.setItem('club_cookie_consent','essential');")
    page = context.new_page()
    errors = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    page.goto("/news/news-one")
    page.evaluate("navigator.serviceWorker.ready")
    wait_for_offline_page(page, "/news/news-one")
    wait_for_offline_page(page, "/saved")
    page.get_by_role("button", name="Сохранить", exact=True).click()
    context.set_offline(True)
    page.reload()
    expect(page.get_by_role("heading", name=NEWS["title"], exact=True)).to_be_visible()
    expect(page.locator("#offline-notice")).to_contain_text("Сохраненная копия от")
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth + 1")
    page.goto("/saved")
    saved = page.locator("[data-reading-list='saved']").get_by_role("link", name=NEWS["title"], exact=True)
    expect(saved).to_be_visible()
    saved.click()
    expect(page.get_by_role("heading", name=NEWS["title"], exact=True)).to_be_visible()
    page.goto("/dpo")
    expect(page.get_by_role("heading", name="Нет подключения", exact=True)).to_be_visible()
    assert not errors
    context.set_offline(False)
    site[1]["/news/news-one"] = {**NEWS, "title": "Обновлённая новость"}
    page.goto("/news/news-one")
    expect(page.get_by_role("heading", name="Обновлённая новость", exact=True)).to_be_visible()
    expect(page.locator("#offline-notice")).to_be_hidden()
    context.set_offline(True)
    page.reload()
    expect(page.get_by_role("heading", name="Обновлённая новость", exact=True)).to_be_visible()
    context.close()


def test_expired_offline_copy_is_removed(chromium, site):
    context = chromium.new_context(base_url=site[0])
    page = context.new_page()
    page.goto("/news/news-one")
    page.evaluate("navigator.serviceWorker.ready")
    wait_for_offline_page(page, "/news/news-one")
    page.evaluate(
        """async () => {
            const key = (await caches.keys()).find(key => key.endsWith('-pages'));
            const cache = await caches.open(key);
            const request = new Request(location.href);
            const response = await cache.match(request);
            const headers = new Headers(response.headers);
            headers.set('X-Club-Saved-At', String(Date.now() - 8*24*60*60*1000));
            await cache.put(request, new Response(await response.text(), {headers}));
        }"""
    )
    context.set_offline(True)
    page.reload()
    expect(page.get_by_role("heading", name="Нет подключения", exact=True)).to_be_visible()
    context.close()


def test_offline_catalog_cannot_send_cart_changes(chromium, site):
    context = chromium.new_context(base_url=site[0])
    context.add_init_script("localStorage.setItem('club_cookie_consent','essential');")
    page = context.new_page()
    page.goto("/merch/" + PRODUCT["slug"])
    page.evaluate("navigator.serviceWorker.ready")
    wait_for_offline_page(page, "/merch/" + PRODUCT["slug"])
    context.set_offline(True)
    page.reload()
    page.get_by_role("button", name="В корзину", exact=True).click()
    expect(page.locator("[data-cart] [data-error]")).to_contain_text("Нет подключения к интернету")
    assert not [write for write in site[2] if write["path"] == "/cart"]
    context.close()


def test_removed_news_is_not_kept_for_offline_reading(chromium, site):
    context = chromium.new_context(base_url=site[0])
    page = context.new_page()
    page.goto("/news/news-one")
    page.evaluate("navigator.serviceWorker.ready")
    wait_for_offline_page(page, "/news/news-one")
    site[1]["deleted_news"] = True
    page.reload()
    assert page.locator("h1").inner_text() != NEWS["title"]
    context.set_offline(True)
    page.reload()
    expect(page.get_by_role("heading", name="Нет подключения", exact=True)).to_be_visible()
    context.close()


def test_offline_page_cache_is_bounded(chromium, site):
    context = chromium.new_context(base_url=site[0])
    page = context.new_page()
    page.goto("/news/news-one")
    page.evaluate("navigator.serviceWorker.ready")
    wait_for_offline_page(page, "/news/news-one")
    for index in range(61):
        site[1]["/news/page-" + str(index)] = {**NEWS, "slug": "page-" + str(index)}
    paths = page.evaluate(
        """async () => {
            for (let index = 0; index < 61; index++) {
                await fetch('/news/page-' + index, {headers: {'x-club-save-page': '1'}});
            }
            const key = (await caches.keys()).find(key => key.endsWith('-pages'));
            return (await (await caches.open(key)).keys()).map(request => new URL(request.url).pathname);
        }"""
    )
    assert len(paths) == 60
    assert "/news/news-one" not in paths
    assert "/news/page-60" in paths
    assert "/" in paths
    assert "/saved" in paths
    context.close()


def test_event_api_outage_keeps_offline_copy(chromium, site):
    context = chromium.new_context(base_url=site[0])
    page = context.new_page()
    page.goto("/events/event-1")
    page.evaluate("navigator.serviceWorker.ready")
    wait_for_offline_page(page, "/events/event-1")
    site[1]["unavailable_events"] = True
    assert page.reload().status == 503
    expect(page.get_by_role("heading", name="Не удалось загрузить страницу", exact=True)).to_be_visible()
    context.set_offline(True)
    page.reload()
    expect(page.get_by_role("heading", name=EVENT["title"], exact=True, level=1)).to_be_visible()
    expect(page.locator("#offline-notice")).to_contain_text("Сохраненная копия от")
    context.close()


def test_pwa_can_start_without_connection(chromium, site):
    context = chromium.new_context(base_url=site[0], viewport={"width": 390, "height": 844})
    context.add_init_script("localStorage.setItem('club_cookie_consent','essential');")
    page = context.new_page()
    page.goto("/?source=pwa")
    page.evaluate("navigator.serviceWorker.ready")
    wait_for_offline_page(page, "/")
    context.set_offline(True)
    page.goto("/?source=pwa")
    expect(page.locator("#main")).to_be_visible()
    expect(page.locator("#offline-notice")).to_be_visible()
    assert page.evaluate("document.documentElement.classList.contains('pwa-shell')")
    assert page.locator("#offline-notice").bounding_box()["width"] <= 430
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth + 1")
    context.close()


def test_search_dialog_keyboard_and_retry(dpo, page):
    page.goto("/news")
    trigger = page.get_by_role("link", name="Поиск", exact=True).first
    trigger.click()
    dialog = page.locator("#search-dialog")
    expect(dialog).to_be_visible()
    field = dialog.get_by_role("searchbox")
    expect(field).to_be_focused()
    field.fill("правовая")
    expect(dialog.locator("[data-search-results]")).to_contain_text(PROGRAM["title"])
    field.press("Enter")
    expect(page).to_have_url(re.compile(r"/news$"))
    field.press("ArrowDown")
    expect(dialog.locator("[data-search-row]").first).to_be_focused()
    page.keyboard.press("Escape")
    expect(dialog).not_to_be_visible()
    expect(trigger).to_be_focused()
    page.route("**/views/search?*", lambda route: route.abort())
    trigger.click()
    field.fill("встреча")
    expect(dialog.locator("[data-search-status]")).to_contain_text("Не удалось выполнить поиск")
    page.unroute("**/views/search?*")
    dialog.get_by_role("button", name="Найти", exact=True).click()
    expect(dialog.locator("[data-search-results]")).to_contain_text(EVENT["title"])


@pytest.mark.parametrize("width", [390, 1440])
@pytest.mark.parametrize("direction", ["ArrowDown", "ArrowUp"])
@pytest.mark.parametrize("move_away", [False, True])
def test_search_keyboard_waits_for_submitted_results(dpo, page, width, direction, move_away):
    page.set_viewport_size({"width": width, "height": 1000})
    page.goto("/news")
    if width < 768:
        page.get_by_role("button", name="Открыть меню", exact=True).click()
    page.get_by_role("link", name="Поиск по сайту" if width < 768 else "Поиск", exact=True).first.click()
    dialog = page.locator("#search-dialog")
    field = dialog.get_by_role("searchbox")
    field.fill("правовая")
    expect(dialog.locator("[data-search-results]")).to_contain_text(PROGRAM["title"])
    pending = []
    page.route("**/views/search?*", lambda route: pending.append(route))
    with page.expect_request("**/views/search?*"):
        field.press("Enter")
    expect(dialog.locator("[data-search-results]")).to_have_attribute("aria-busy", "true")
    field.press(direction)
    if move_away:
        page.keyboard.press("Tab")
        expect(dialog.get_by_role("button", name="Найти", exact=True)).to_be_focused()
    assert len(pending) == 1
    pending[0].continue_()
    expect(dialog.locator("[data-search-results]")).not_to_have_attribute("aria-busy", "true")
    if move_away:
        expect(dialog.get_by_role("button", name="Найти", exact=True)).to_be_focused()
    else:
        links = dialog.locator("[data-search-row]")
        expect(links.first if direction == "ArrowDown" else links.last).to_be_focused()
    page.keyboard.press("Escape")
    expect(dialog).not_to_be_visible()


def test_saved_search_undo_and_recent_limit(dpo, page):
    page.goto("/news/news-one")
    page.get_by_role("button", name="Сохранить", exact=True).click()
    page.goto("/dpo")
    page.get_by_role("button", name="Сохранить", exact=True).click()
    page.goto("/saved")
    search = page.get_by_role("searchbox", name="Поиск в сохраненном")
    search.fill(PROGRAM["title"])
    saved = page.locator("[data-reading-list=saved]")
    expect(saved.get_by_role("link")).to_have_count(1)
    expect(saved.locator(".site-reading-row__meta")).to_have_text(re.compile("^Программа ДПО · сохранено "))
    saved.get_by_role("button", name="Убрать «" + PROGRAM["title"] + "»").click()
    expect(saved).to_contain_text("ничего не найдено")
    page.get_by_role("button", name="Отменить удаление").click()
    expect(saved).to_contain_text(PROGRAM["title"])
    search.fill("")
    expect(saved.get_by_role("link")).to_have_count(2)
    page.evaluate("""() => {
        const data=JSON.parse(localStorage.getItem('club-reading-v1'));
        data.recent=Array.from({length:8},(_,i)=>({kind:'news',id:'n'+i,title:'Новость '+i,path:'/news/n'+i,at:Date.now()}));
        localStorage.setItem('club-reading-v1',JSON.stringify(data));
    }""")
    page.reload()
    expect(page.locator("[data-reading-list=recent] a")).to_have_count(4)


CHANGES_PREPARED = ".changes-page[data-prepared]"


def open_changes(page, path):
    page.goto(path)
    expect(page.locator(CHANGES_PREPARED)).to_be_attached()


def open_change(page, link):
    identifier = link.get_attribute("data-change-open")
    link.click()
    expect(page).to_have_url(re.compile("/changes/" + re.escape(identifier) + r"\?"))
    expect(page.locator(CHANGES_PREPARED)).to_be_attached()
    return identifier


@pytest.mark.parametrize("width", [360, 390, 768, 1280, 1440])
def test_changes_filters_reader_back_and_copy_fallback(changes_section, page, width):
    page.set_viewport_size({"width": width, "height": 1000})
    open_changes(page, "/changes?view=all&sort=oldest")
    if width < 768:
        page.get_by_role("button", name="Поиск и фильтры").click()
        dialog = page.locator("[data-changes-filters]")
        dialog.get_by_role("searchbox").fill("отменить")
        dialog.get_by_role("button", name="Отмена", exact=True).click()
        expect(page.locator("[data-changes-form] input[name=q]")).to_have_value("")
        expect(page.get_by_role("button", name="Поиск и фильтры")).to_be_focused()
    target = open_change(page, page.locator("[data-change-open]").first)
    expect(page).to_have_url(re.compile(r"/changes/.*\?view=all&sort=oldest"))
    expect(page.locator(".changes-reader")).to_be_visible()
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth + 1")
    page.evaluate("Object.defineProperty(navigator,'clipboard',{value:undefined,configurable:true})")
    page.get_by_role("button", name="Копировать текст").click()
    expect(page.get_by_role("textbox", name="Текст для ручного копирования")).to_be_visible()
    page.get_by_role("link", name="← Все материалы", exact=True).click()
    expect(page).to_have_url(re.compile(r"/changes\?view=all&sort=oldest$"))
    expect(page.locator('[data-change-open="' + target + '"]')).to_be_focused()


def test_changes_reader_navigation_preserves_list_return(changes_section, page):
    open_changes(page, "/changes?view=all")
    open_change(page, page.locator("[data-change-open]").first)
    identifier = open_change(page, page.locator("[data-change-open]").nth(1))
    page.get_by_role("link", name="← Все материалы", exact=True).click()
    expect(page.locator('[data-change-open="' + identifier + '"]')).to_be_focused()


def test_changes_return_focuses_item_opened_before_scripts(changes_section, page):
    page.goto("/changes?view=all")
    page.locator("[data-change-open]").first.click()
    expect(page.locator(".changes-page--reading[data-prepared]")).to_be_attached()
    second = page.locator("[data-change-open]").nth(1)
    identifier = second.get_attribute("data-change-open")
    page.goto(second.get_attribute("href"))
    expect(page.locator(".changes-page--reading[data-prepared]")).to_be_attached()
    page.get_by_role("link", name="← Все материалы", exact=True).click()
    expect(page.locator('[data-change-open="' + identifier + '"]')).to_be_focused()


@pytest.mark.parametrize("width", [390, 1440])
def test_search_escape_from_nonempty_field_returns_to_trigger(dpo, page, width):
    page.set_viewport_size({"width": width, "height": 1000})
    page.goto("/saved")
    if width < 768:
        page.get_by_role("button", name="Открыть меню", exact=True).click()
    trigger = page.get_by_role("link", name="Поиск по сайту" if width < 768 else "Поиск", exact=True)
    trigger.click()
    dialog = page.locator("#search-dialog")
    field = dialog.get_by_role("searchbox")
    field.fill("правовая")
    expect(dialog.locator("[data-search-results]")).to_contain_text(PROGRAM["title"])
    field.press("Escape")
    expect(dialog).not_to_be_visible()
    expect(trigger).to_be_focused()


@pytest.mark.parametrize("width", [390, 1440])
def test_home_retry_recovers_after_api_failure(page, site, width):
    page.set_viewport_size({"width": width, "height": 1000})
    records = site[1]
    records["unavailable_home"] = True
    page.goto("/")
    expect(page.get_by_role("button", name="Повторить", exact=True)).to_be_visible()
    banner = page.locator(".site-errors").bounding_box()
    gutter = 16 if width <= 600 else 28
    assert round(banner["x"]) == max(gutter, (width - 1180) // 2 + gutter)
    assert page.locator(".site-errors").evaluate("node => getComputedStyle(node).color") == ERROR_COLOR
    records["unavailable_home"] = False
    with page.expect_response(lambda response: response.url.endswith("/views/")) as refreshed:
        page.get_by_role("button", name="Повторить", exact=True).click()
    assert refreshed.value.status == 200
    expect(page.get_by_role("button", name="Повторить", exact=True)).not_to_be_visible()
    expect(page.locator("#main")).to_be_visible()
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth + 1")


@pytest.mark.parametrize("width", [390, 1440])
def test_active_subscriber_can_request_renewal(page, site, width):
    page.set_viewport_size({"width": width, "height": 1000})
    records, writes = site[1:]
    records["/podcasts"].update(subscribed=True, sub_until="2099-01-01T00:00:00Z")
    page.add_init_script("localStorage.setItem('club_token','member-qa');")
    page.goto("/podcasts")
    expect(page.get_by_text("Продление добавит 12 месяцев к текущему сроку подписки.", exact=True)).to_be_visible()
    with page.expect_response("**/api/podcasts/subscribe") as renewed:
        page.get_by_role("button", name="Продлить на год", exact=True).click()
    assert renewed.value.status == 200
    assert any(write["path"] == "/podcasts/subscribe" and write["headers"].get("authorization") for write in writes)
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth + 1")


@pytest.mark.parametrize("width", [390, 1440])
@pytest.mark.parametrize("destination", ["?section=orders", "?section=community", "#achievements", "#orders"])
def test_cabinet_deep_link_opens_requested_section_after_authorized_refresh(page, width, destination):
    page.set_viewport_size({"width": width, "height": 800})
    page.add_init_script("localStorage.setItem('club_token','member-qa');")
    page.goto("/lk" + destination)
    expect(page.locator("#main")).to_contain_text("Тестовый выпускник")
    identifier = destination.removeprefix("?section=").removeprefix("#")
    expect(page.locator("#" + identifier + " > h2")).to_be_in_viewport(timeout=3000)


@pytest.mark.parametrize("width", [390, 1440])
@pytest.mark.parametrize("clipboard", ["undefined", "{writeText:async()=>{throw new Error('Permission denied')}}"])
def test_invitation_can_be_copied_manually_when_clipboard_is_unavailable(page, site, width, clipboard):
    page.set_viewport_size({"width": width, "height": 800})
    page.add_init_script("localStorage.setItem('club_token','member-qa');")
    page.goto("/lk")
    page.evaluate("Object.defineProperty(navigator,'clipboard',{value:" + clipboard + ",configurable:true})")
    button = page.get_by_role("button", name="Скопировать ссылку-приглашение", exact=True)
    button.click()
    field = page.get_by_role("textbox", name="Текст для копирования", exact=True)
    expect(field).to_be_visible(timeout=3000)
    expect(field).to_have_value(site[0] + "/join?ref=TEST")
    expect(field).to_be_focused()
    assert field.evaluate("node => node.selectionEnd - node.selectionStart") == len(field.input_value())
    page.keyboard.press("Escape")
    expect(page.locator("#site-dialog")).not_to_be_visible()
    expect(button).to_be_focused()
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth + 1")


@pytest.mark.parametrize("width", [390, 1440])
def test_cart_changes_include_type_when_slugs_match(page, site, width):
    page.set_viewport_size({"width": width, "height": 1000})
    records, writes = site[1:]
    items = [
        {"type": kind, "ref_id": PROGRAM["slug"], "title": title, "price": 10000, "qty": 1}
        for kind, title in [("dpo", PROGRAM["title"]), ("merch", PRODUCT["title"])]
    ]
    records["/cart"] = {"items": items, "subtotal": 20000, "count": 2}
    page.goto("/cart")
    row = page.locator(".site-cart-row").filter(has=page.get_by_role("heading", name=PRODUCT["title"], exact=True))
    expect(page.locator(".site-cart-row").first.locator(".cart-stepper button")).to_have_count(0)
    with page.expect_response(is_cart_change):
        row.get_by_role("button", name="Увеличить количество: " + PRODUCT["title"], exact=True).click()
    assert writes[-1]["body"] == {"type": "merch", "ref_id": PROGRAM["slug"], "variant_sku": None, "qty": 2}
    records["/cart"] = {"items": items, "subtotal": 20000, "count": 2}
    page.goto("/cart")
    with page.expect_response(is_cart_change):
        row.get_by_role("button", name="Удалить «" + PRODUCT["title"] + "»", exact=True).click()
    assert writes[-1]["body"] == {"type": "merch", "ref_id": PROGRAM["slug"], "variant_sku": None, "qty": 0}
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth + 1")


@pytest.mark.parametrize("width", [390, 1440])
def test_cart_names_variant_and_keeps_total_white(page, site, width):
    page.set_viewport_size({"width": width, "height": 900})
    item = {
        "type": "merch",
        "ref_id": PRODUCT["slug"],
        "title": PRODUCT["title"],
        "price": 420000,
        "qty": 1,
        "variant_sku": "hoodie-graphite-M",
        "variant_label": "Размер M, графит",
    }
    site[1]["/cart"] = {"items": [item], "subtotal": 420000, "count": 1}
    page.goto("/cart")
    row = page.locator(".site-cart-row")
    expect(row).to_contain_text("Размер M, графит · 4 200 ₽")
    expect(row).not_to_contain_text("hoodie-graphite-M")
    expect(row.locator(".cart-stepper__value")).to_have_text("1 шт.")
    remove = row.get_by_role("button", name="Удалить «" + PRODUCT["title"] + "»", exact=True)
    box = remove.bounding_box()
    assert box["width"] >= 44 and box["height"] >= 44
    price = page.locator("aside.site-panel .site-price")
    assert price.evaluate("node => getComputedStyle(node).color") == page.locator("body").evaluate(
        "node => getComputedStyle(node).color"
    )
    assert page.locator("aside.site-panel").evaluate("node => getComputedStyle(node).position") != "sticky"
    expect(page.get_by_role("button", name="Очистить корзину", exact=True)).to_have_attribute(
        "data-confirm", "Очистить корзину?"
    )
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth + 1")


@pytest.mark.parametrize("width", [390, 1440])
def test_product_editor_retains_gallery_during_title_edit(page, site, width):
    page.set_viewport_size({"width": width, "height": 1000})
    records, writes = site[1:]
    images = ["https://example.test/first.jpg", "https://example.test/second.jpg"]
    records["/admin/products"] = [{**PRODUCT, "images": images, "stock": 5, "variants_json": []}]
    page.add_init_script("localStorage.setItem('club_admin_token','admin-qa');")
    page.goto("/admin/products")
    row = page.locator(".office-record").filter(has=page.get_by_role("heading", name=PRODUCT["title"], exact=True))
    row.get_by_text("Изменить", exact=True).click()
    gallery = row.get_by_label("Фотографии: ссылки, каждая с новой строки", exact=True)
    assert gallery.input_value().split("\n") == images
    row.get_by_label("Название", exact=True).fill("Новое название товара")
    with page.expect_response("**/api/admin/products/" + PRODUCT["id"]):
        row.get_by_role("button", name="Сохранить", exact=True).click()
    assert writes[-1]["body"]["images"] == images
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth + 1")


@pytest.mark.parametrize("width", [1440, 390])
def test_home_member_price_follows_selected_level(dpo, page, width):
    page.set_viewport_size({"width": width, "height": 900})
    page.goto("/")
    price = page.locator(".lux-prog").filter(has_text=PROGRAM["title"]).locator("[data-member-price]")
    expect(price).to_have_text(rub(270000))
    expect(page.locator(".lux-home")).to_have_attribute("data-home-ready", "true")
    expect(page.locator("[data-starts-empty]")).to_be_hidden()
    expect(page.locator("input[name='member-level']")).to_have_count(2)
    expect(page.locator(".lux-calc__foot")).to_contain_text(
        re.compile(r"Скидка 15%\sс\sуровня «Знаток», от\s500\sбаллов\.")
    )
    page.get_by_role("radio", name=re.compile("^Знаток")).check()
    expect(price).to_have_text(rub(255000))
    expect(page.locator("[data-level-status]")).to_have_text(
        "Уровень «Знаток»: скидка 15%, цены выпускника пересчитаны."
    )
    page.get_by_role("radio", name=re.compile("^Выпускник")).check()
    expect(price).to_have_text(rub(270000))
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth + 1")


def header_page(chromium, site, viewport, script=""):
    context = chromium.new_context(base_url=site[0], viewport=viewport, reduced_motion="reduce")
    context.add_init_script("localStorage.setItem('club_cookie_consent','essential');" + script)
    page = context.new_page()
    page.goto("/news")
    expect(page.locator(".club-header__cta")).to_have_attribute("data-guest-label", "Вступить")
    return context, page


def test_join_button_reveals_login_on_hover_and_focus(chromium, site):
    context, page = header_page(chromium, site, {"width": 1440, "height": 900})
    join, login = page.locator(".club-header__cta"), page.locator(".club-header__login")
    expect(login).to_be_hidden()
    join.hover()
    expect(login).to_be_visible()
    expect(login).to_have_text("Войти")
    expect(login).to_have_attribute("href", "/lk")
    under, over = login.bounding_box(), join.bounding_box()
    assert (
        under["y"] >= over["y"] + over["height"] and abs(under["x"] + under["width"] - over["x"] - over["width"]) <= 1
    )
    page.mouse.move(over["x"] + over["width"] / 2, (over["y"] + over["height"] + under["y"]) / 2)
    login.hover()
    expect(login).to_be_visible()
    page.mouse.move(10, 400)
    expect(login).to_be_hidden()
    join.focus()
    expect(login).to_be_visible()
    page.keyboard.press("Tab")
    expect(login).to_be_focused()
    page.keyboard.press("Enter")
    expect(page).to_have_url(re.compile("/lk$"))
    context.close()


def test_login_link_waits_in_phone_menu_and_hides_for_members(chromium, site):
    context, page = header_page(chromium, site, {"width": 390, "height": 844})
    page.locator(".club-header__burger").click()
    expect(page.locator("#club-menu").get_by_role("link", name="Войти", exact=True)).to_be_visible()
    context.close()
    context, page = header_page(
        chromium, site, {"width": 1440, "height": 900}, "localStorage.setItem('club_token','member-qa');"
    )
    expect(page.locator(".club-header__cta")).to_have_text("Кабинет")
    page.locator(".club-header__cta").hover()
    expect(page.locator(".club-header__login")).to_be_hidden()
    expect(page.locator("#club-menu [data-guest-only]")).to_be_hidden()
    context.close()


def test_hero_progress_reaches_only_its_readers(chromium, site):
    context = chromium.new_context(
        base_url=site[0], viewport={"width": 1440, "height": 900}, reduced_motion="no-preference"
    )
    context.add_init_script("localStorage.setItem('club_cookie_consent','essential');")
    page = context.new_page()
    page.goto("/")
    assert page.evaluate(
        "document.querySelector('.lux-hero').offsetHeight === document.querySelector('.lux-hero__stage').offsetHeight"
    )
    site[1]["/pages/home"] = {**site[1]["/pages/home"], "blocks": {"hero": {"subtitle": "Сообщество на всю жизнь."}}}
    page.goto("/")
    page.evaluate("scrollTo(0, 400)")
    word = page.locator(".lux-hero__word--l")
    page.wait_for_function(
        "() => parseFloat(getComputedStyle(document.querySelector('.lux-hero__word--l')).getPropertyValue('--p')) > 0"
    )
    assert word.evaluate("node => getComputedStyle(node).transform") != "none"
    assert page.evaluate("document.querySelector('.lux-hero').style.getPropertyValue('--p')") == ""
    for selector in (".lux-hero__title", ".lux-hero__line > span", ".lux-themis"):
        assert page.locator(selector).first.evaluate("node => getComputedStyle(node).getPropertyValue('--p')") == "0", (
            selector
        )
    context.close()


@pytest.mark.parametrize("motion,animated", [("no-preference", True), ("reduce", False)])
def test_links_are_prefetched_and_pages_cross_fade(dpo, chromium, site, motion, animated):
    context = chromium.new_context(base_url=site[0], viewport={"width": 1440, "height": 900}, reduced_motion=motion)
    context.add_init_script(
        "localStorage.setItem('club_cookie_consent','essential');"
        "addEventListener('pageswap', event => sessionStorage.setItem('swapped', String(!!event.viewTransition)));"
    )
    page = context.new_page()
    response = page.goto("/news")
    assert response.headers["speculation-rules"] == '"/speculation-rules.json"'
    rules = page.request.get("/speculation-rules.json")
    assert rules.headers["content-type"] == "application/speculationrules+json"
    excluded = rules.json()["prefetch"][0]["where"]["and"][1]["not"]["href_matches"]
    assert {"/admin/*", "/api/*", "/lk", "/cart", "/logout"} <= set(excluded)
    link = page.locator(".club-header__nav a[href='/dpo']")
    link.hover()
    page.wait_for_timeout(1200)
    link.click()
    page.wait_for_url("**/dpo")
    assert page.evaluate("performance.getEntriesByType('navigation')[0].deliveryType") == "navigational-prefetch"
    assert page.evaluate("sessionStorage.getItem('swapped')") == str(animated).lower()
    context.close()


@pytest.mark.parametrize(
    "path,key,content",
    [
        ("/lk", "club_token", "Тестовый выпускник"),
        ("/admin/news", "club_admin_token", "Новости"),
        ("/cart", "club_cart", "Корзина"),
    ],
)
def test_signed_in_member_sees_skeleton_until_private_page_loads(chromium, site, path, key, content):
    context = chromium.new_context(base_url=site[0], viewport={"width": 390, "height": 844}, is_mobile=True)
    tokens = {"club_token": "member-qa", "club_admin_token": "admin-qa", "club_cart": "cart-qa"}
    context.add_init_script(
        f"localStorage.setItem('club_cookie_consent','essential');localStorage.setItem('{key}','{tokens[key]}');"
    )
    page = context.new_page()
    held = []
    page.route("**/views/**", lambda route: held.append(route))
    page.goto(path)
    expect(page.locator(".club-skeleton")).to_be_visible()
    expect(page.locator("#page")).to_be_hidden()
    assert page.evaluate("document.documentElement.dataset.skeleton") == "panel"
    for _ in range(50):
        if held:
            break
        page.wait_for_timeout(100)
    assert held
    for route in held:
        route.continue_()
    page.unroute("**/views/**")
    expect(page.locator(".club-skeleton")).to_be_hidden()
    expect(page.locator("#page")).to_contain_text(content)
    context.close()


@pytest.mark.parametrize("path,key", [("/lk", None), ("/podcasts", "club_token"), ("/news", "club_token")])
def test_pages_without_private_data_show_content_at_once(chromium, site, path, key):
    context = chromium.new_context(base_url=site[0])
    script = "localStorage.setItem('club_cookie_consent','essential');"
    if key:
        script += f"localStorage.setItem('{key}','member-qa');"
    context.add_init_script(
        script
        + "addEventListener('DOMContentLoaded', () => { window.veiled = 'skeleton' in document.documentElement.dataset; });"
    )
    page = context.new_page()
    page.goto(path)
    assert page.evaluate("window.veiled") is False
    expect(page.locator("#main")).to_be_visible()
    expect(page.locator(".club-skeleton")).to_be_hidden()
    context.close()


SKELETON_STATE = """addEventListener('pageswap', () => {
  const style = selector => getComputedStyle(document.querySelector(selector));
  const parts = ['#page', '.club-skeleton', '.club-skeleton__media', '.club-skeleton__grid'];
  sessionStorage.setItem('skeleton', JSON.stringify({
    kind: document.documentElement.dataset.skeleton || null,
    display: parts.map(selector => style(selector).display),
    pulse: style('.club-skeleton__title').animationName,
  }));
});"""


@pytest.mark.parametrize("motion,pulse", [("no-preference", "club-skeleton-pulse"), ("reduce", "none")])
def test_slow_navigation_shows_skeleton_of_target_page(chromium, site, motion, pulse):
    context = chromium.new_context(
        base_url=site[0], viewport={"width": 1440, "height": 900}, reduced_motion=motion, service_workers="block"
    )
    context.add_init_script("localStorage.setItem('club_cookie_consent','essential');" + SKELETON_STATE)
    page = context.new_page()
    page.goto("/support")
    kinds = page.evaluate(
        "import('/assets/skeleton.js').then(module => ['/news', '/news/news-one', '/lk', '/admin/news', '/']"
        ".map(module.skeletonKind))"
    )
    assert kinds == ["list", "article", "panel", "panel", "list"]
    page.evaluate(
        "document.body.insertAdjacentHTML('beforeend',"
        ' \'<a id=slow data-no-prefetch href="/news/news-one">x</a><a id=hash href="#main">y</a>\')'
    )
    page.locator("#hash").click()
    page.wait_for_timeout(500)
    assert page.evaluate("document.documentElement.dataset.skeleton") is None
    held = []
    page.route("**/news/news-one", lambda route: held.append(route))
    page.locator("#slow").click(no_wait_after=True)
    page.wait_for_timeout(700)
    for route in held:
        route.continue_()
    page.wait_for_url("**/news/news-one")
    state = json.loads(page.evaluate("sessionStorage.getItem('skeleton')"))
    assert state == {"kind": "article", "display": ["none", "block", "block", "none"], "pulse": pulse}
    expect(page.locator(".club-skeleton")).to_be_hidden()
    context.close()


HERO_SETTLED = "() => !document.getAnimations().some(a => /^lux-(themis-in|line-up|rise)$/.test(a.animationName))"
HERO_LAYOUT = """() => {
  const box = selector => [...document.querySelectorAll(selector)].map(node => node.getBoundingClientRect());
  const [stage] = box('.lux-hero__stage');
  const [figure] = box('.lux-themis');
  const parts = [...box('.lux-hero__word'), ...box('.lux-hero__foot > *')];
  const hit = (a, b) => a.left < b.right - 1 && b.left < a.right - 1 && a.top < b.bottom - 1 && b.top < a.bottom - 1;
  return {
    figure: Math.round(figure.height),
    overlaps: parts.filter(part => hit(part, figure)).length,
    clipped: parts.filter(part => part.bottom > stage.bottom + 1).length,
    skip: Math.round(box('.skip')[0].bottom),
  };
}"""


@pytest.mark.parametrize(
    "viewport,mobile",
    [
        ({"width": 130, "height": 221}, True),
        ({"width": 260, "height": 442}, True),
        ({"width": 480, "height": 270}, False),
        ({"width": 1097, "height": 540}, False),
        ({"width": 1440, "height": 810}, False),
    ],
)
def test_zoomed_home_keeps_hero_whole(chromium, site, viewport, mobile):
    context = chromium.new_context(base_url=site[0], viewport=viewport, is_mobile=mobile, has_touch=mobile)
    context.add_init_script("localStorage.setItem('club_cookie_consent','essential');")
    page = context.new_page()
    page.goto("/")
    page.wait_for_function(HERO_SETTLED)
    layout = page.evaluate(HERO_LAYOUT)
    assert layout["figure"] >= 150 and layout["overlaps"] == 0 and layout["clipped"] == 0, layout
    assert layout["skip"] <= 0
    page.keyboard.press("Tab")
    expect(page.locator(".skip")).to_be_focused()
    expect(page.locator(".skip")).to_be_in_viewport()
    context.close()


def test_hero_entrance_releases_animated_layers(chromium, site):
    context = chromium.new_context(base_url=site[0], viewport={"width": 390, "height": 664}, is_mobile=True)
    context.add_init_script("localStorage.setItem('club_cookie_consent','essential');")
    page = context.new_page()
    page.goto("/")
    names = (
        "[...new Set(document.getAnimations().filter(a => a.effect.target.closest('.lux-hero'))"
        ".map(a => a.animationName))].sort()"
    )
    assert {"lux-themis-in", "lux-line-up", "lux-rise"} <= set(page.evaluate(names))
    page.wait_for_function(HERO_SETTLED)
    assert page.evaluate(names) == []
    settled = page.evaluate(
        "[...document.querySelectorAll('.lux-themis, .lux-hero__line > span, .lux-hero__foot > *')]"
        ".map(node => getComputedStyle(node)).map(style => style.opacity + ' ' + style.transform)"
    )
    assert set(settled) == {"1 none"}
    context.close()


@pytest.mark.parametrize(
    "viewport,vision", [({"width": 844, "height": 390}, False), ({"width": 390, "height": 844}, True)]
)
def test_home_hero_stays_usable_without_scroll_scene(chromium, site, viewport, vision):
    context = chromium.new_context(base_url=site[0], viewport=viewport, is_mobile=True, has_touch=True)
    script = "localStorage.setItem('club_cookie_consent','essential');"
    if vision:
        script += "localStorage.setItem('club_vision', JSON.stringify({on:true,scheme:'bw'}));"
    context.add_init_script(script)
    page = context.new_page()
    page.goto("/")
    assert page.locator(".lux-hero__stage").evaluate("node => getComputedStyle(node).position") != "sticky"
    club = page.locator(".lux-hero__foot .lux-hero__club")
    club.scroll_into_view_if_needed()
    expect(page.locator(".lux-hero__foot")).to_have_css("opacity", "1")
    expect(club).to_be_in_viewport()
    for link in page.locator(".club-footer a").all():
        assert link.bounding_box()["height"] >= 44
    context.close()


@pytest.mark.parametrize("zoom,nav", [(None, "flex"), (1.4, "none")])
def test_header_navigation_follows_layout_width(chromium, site, zoom, nav):
    context = chromium.new_context(base_url=site[0], viewport={"width": 1280, "height": 900})
    script = "localStorage.setItem('club_cookie_consent','essential');"
    if zoom:
        script += f"localStorage.setItem('club_vision', JSON.stringify({{on:true,zoom:{zoom},scheme:'bw'}}));"
    context.add_init_script(script)
    page = context.new_page()
    page.goto("/dpo")
    expect(page.locator(".club-header__nav")).to_have_css("display", nav)
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth + 1")
    context.close()


@pytest.mark.parametrize("width", [390, 1440])
def test_cabinet_stats_and_sections(page, site, width):
    site[1]["/me"] = {**PROFILE, "level": {**PROFILE["level"], "next_level": "Друг клуба", "to_next": 100}}
    page.set_viewport_size({"width": width, "height": 900})
    page.add_init_script("localStorage.setItem('club_token','member-qa');")
    page.goto("/lk")
    stats = page.locator(".cabinet-metrics")
    expect(stats.locator("dt")).to_have_text(["Уровень", "Баллы", "Скидка выпускника", "Достижения"])
    expect(stats.locator(".cabinet-metric__note")).to_have_text(
        ["Еще 100 баллов до уровня «Друг клуба»", "на сайте Центра ДПО"]
    )
    for link in page.get_by_role("navigation", name="Разделы кабинета").get_by_role("link").all():
        assert link.bounding_box()["height"] >= 44
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth + 1")


@pytest.mark.parametrize("width", [390, 1440])
def test_cabinet_tabs_show_one_section_and_keep_deep_links(page, site, width):
    page.set_viewport_size({"width": width, "height": 900})
    page.add_init_script("localStorage.setItem('club_token','member-qa');")
    page.goto("/lk?section=points")
    panels = page.locator(".cabinet-panel")
    expect(page.locator("#points")).to_be_visible()
    assert [panel.get_attribute("id") for panel in panels.all() if panel.is_visible()] == ["points"]
    tabs = page.get_by_role("navigation", name="Разделы кабинета")
    expect(tabs.get_by_role("link", name="Баллы")).to_have_attribute("aria-current", "true")
    tabs.get_by_role("link", name="Заявки").click()
    expect(page).to_have_url(re.compile("#orders$"))
    assert [panel.get_attribute("id") for panel in panels.all() if panel.is_visible()] == ["orders"]
    page.locator(".cabinet-metrics").get_by_role("link").click()
    expect(page.locator("#achievements")).to_be_visible()
    expect(page.locator("#achievements").get_by_role("heading", name="Достижения", exact=True)).to_be_focused()
    expect(page.locator("#orders")).to_be_hidden()
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth + 1")


@pytest.mark.parametrize("width", [390, 1440])
def test_cabinet_achievements_fit_in_strip_and_grid(page, site, width):
    text = "Подпишитесь на канал клуба и подключите Telegram в профиле. " * 3
    goals = [
        {"title": f"Цель {number}", "description": text, "current": 0, "target": 3, "earned": False}
        for number in range(7)
    ]
    seal = {"title": "Печать клуба", "description": "Готово", "current": 1, "target": 1, "earned": True}
    site[1]["/me"] = {**PROFILE, "achievements": [*goals, seal]}
    page.set_viewport_size({"width": width, "height": 900})
    page.add_init_script("localStorage.setItem('club_token','member-qa');")
    page.goto("/lk")
    badges = page.locator(".cabinet-badge")
    expect(badges).to_have_count(4)
    expect(badges.first).to_contain_text("Печать клуба")
    page.locator(".cabinet-tabs").get_by_role("link", name="Достижения").click()
    tiles = page.locator(".cabinet-achievement")
    expect(tiles).to_have_count(len(goals) + 1)
    grid = page.locator(".cabinet-achievements").bounding_box()
    boxes = [tile.bounding_box() for tile in tiles.all()]
    assert round(boxes[0]["y"]) == round(boxes[1]["y"])
    assert all(grid["x"] <= box["x"] and box["x"] + box["width"] <= grid["x"] + grid["width"] + 1 for box in boxes)
    description = tiles.nth(1).locator(".cabinet-achievement__text")
    clamped = description.bounding_box()["height"]
    tiles.nth(1).locator("summary").click()
    expect(tiles.nth(1)).to_have_attribute("open", "")
    assert description.bounding_box()["height"] > clamped
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth + 1")


PHONE_METRICS_MAX_HEIGHT = 220


@pytest.mark.parametrize("width", [390, 768])
def test_cabinet_head_keeps_profile_beside_name_and_even_tiles(page, site, width):
    goal = {"title": "Первое событие", "description": "Придите на событие", "current": 0, "target": 1, "earned": False}
    site[1]["/me"] = {**PROFILE, "achievements": [goal]}
    page.set_viewport_size({"width": width, "height": 900})
    page.add_init_script("localStorage.setItem('club_token','member-qa');")
    page.goto("/lk#points")
    head = page.locator(".cabinet-head")
    expect(head.get_by_role("button", name="Выйти")).to_have_count(0)
    name = head.locator("h1").bounding_box()
    profile = head.get_by_role("link", name="Профиль").bounding_box()
    assert profile["y"] < name["y"] + name["height"]
    tiles = [tile.bounding_box() for tile in page.locator(".cabinet-metric").all()]
    assert len({round(tile["width"]) for tile in tiles}) == 1
    if width == 390:
        assert page.locator(".cabinet-metrics").bounding_box()["height"] <= PHONE_METRICS_MAX_HEIGHT
    strip = page.locator(".cabinet-tabs").bounding_box()
    current = page.locator(".cabinet-tabs a[aria-current=true]").bounding_box()
    assert strip["x"] <= current["x"] and current["x"] + current["width"] <= strip["x"] + strip["width"] + 1
    expect(page.locator(".cabinet-badges")).to_have_attribute("tabindex", "0")
    expect(page.locator("#points")).to_contain_text("Баллов пока нет. Их начисляют за участие в событиях")
    expect(page.locator("#points").get_by_role("link", name="Ближайшие события")).to_have_attribute("href", "/events")
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth + 1")


def test_profile_ends_with_logout(page, site):
    page.add_init_script("localStorage.setItem('club_token','member-qa');localStorage.setItem('club_cart','cart-qa');")
    page.goto("/lk/profile")
    logout = page.locator(".profile-logout").get_by_role("button", name="Выйти", exact=True)
    assert page.locator(".profile-page > section").last.get_attribute("class") == "profile-logout"
    logout.click()
    expect(page.get_by_role("heading", name="Вход для выпускников", exact=True)).to_be_visible()
    assert page.evaluate("localStorage.getItem('club_token')") is None
    assert page.evaluate("localStorage.getItem('club_cart')") is None
    calls = [write for write in site[2] if write["path"] == "/auth/logout" and write["method"] == "POST"]
    assert len(calls) == 1 and calls[0]["headers"].get("authorization") == "Bearer member-qa"


@pytest.mark.parametrize("width", [1440, 390])
def test_member_logout_failure_clears_private_view(page, site, width):
    page.set_viewport_size({"width": width, "height": 900})
    page.add_init_script("localStorage.setItem('club_token','member-qa');localStorage.setItem('club_cart','cart-qa');")
    page.goto("/lk/profile")
    page.route(
        "**/api/auth/logout",
        lambda route: route.fulfill(status=503, json={"error": "Сервис временно недоступен"}),
    )
    page.locator(".profile-logout").get_by_role("button", name="Выйти", exact=True).click()
    expect(page.get_by_role("heading", name="Вход для выпускников", exact=True)).to_be_visible()
    assert page.evaluate("localStorage.getItem('club_token')") is None
    assert page.evaluate("localStorage.getItem('club_cart')") is None


@pytest.mark.parametrize("width", [390, 1440])
def test_catalog_styles_stay_on_catalog_pages(page, site, width):
    site[1]["/admin/programs"] = [{**PROGRAM, "status": "published"}]
    site[1]["/programs"] = [
        PROGRAM,
        {**PROGRAM, "id": "program-2", "slug": "course-two", "title": "Длинное название " * 12},
    ]
    site[1]["/podcasts"]["items"] = [{**EPISODE, "description": "Описание выпуска"}]
    page.set_viewport_size({"width": width, "height": 900})
    page.add_init_script("localStorage.setItem('club_admin_token','admin-qa');")
    page.goto("/admin/programs")
    filters = page.locator("form.site-filters")
    field = filters.get_by_label("Поиск", exact=True).bounding_box()
    assert field["x"] - filters.bounding_box()["x"] >= 16
    page.goto("/dpo")
    for node in page.locator(".site-card-media--empty").all():
        empty = node.bounding_box()
        assert abs(empty["width"] / empty["height"] - 4 / 3) < 0.02
    page.goto("/podcasts")
    card = page.locator(".site-catalog-card").first
    gap = card.locator(".save-material").bounding_box()["y"] - card.locator("p").last.bounding_box()["y"]
    assert gap >= card.locator("p").last.bounding_box()["height"] + 8


@pytest.mark.parametrize("width", [390, 1440])
def test_program_panel_actions_have_gap(page, site, width):
    page.set_viewport_size({"width": width, "height": 900})
    page.goto("/portfolio/" + PORTFOLIO["slug"])
    panel = page.locator("aside.site-panel")
    link = panel.locator(".site-primary").bounding_box()
    save = panel.locator(".save-material").bounding_box()
    assert save["y"] - (link["y"] + link["height"]) >= 8
    expect(panel).to_have_css("position", "sticky" if width > 900 else "static")


@pytest.mark.parametrize("width", [320, 360, 390])
def test_program_facts_fit_their_tiles(page, width):
    page.set_viewport_size({"width": width, "height": 900})
    page.goto("/portfolio/" + PORTFOLIO["slug"])
    crowded = page.locator(".portfolio-hero .program-facts > div").evaluate_all(
        "tiles => tiles.filter(tile => [...tile.children].some(part => part.getBoundingClientRect().right"
        " > tile.getBoundingClientRect().right - parseFloat(getComputedStyle(tile).paddingRight) + .5)).length"
    )
    assert crowded == 0


@pytest.mark.parametrize("width", [390, 1440])
def test_member_points_reason_switches_fields_and_sends_program(page, site, width):
    member = {"id": "member-1", "fio": "Вымышленный Выпускник", "verification_status": "verified", "points_cached": 0}
    site[1]["/admin/members"] = {"items": [member], "total": 1}
    site[1]["/admin/point-programs"] = [
        {"id": "club-program", "title": "Переговоры", "catalog": "portfolio"},
        {"id": "dpo-program", "title": "Медиация", "catalog": "dpo"},
    ]
    page.set_viewport_size({"width": width, "height": 900})
    page.add_init_script("localStorage.setItem('club_admin_token','admin-qa');")
    page.goto("/admin/members")
    page.get_by_text("Изменить", exact=True).click()
    page.get_by_text("Начислить или списать баллы", exact=True).click()
    form = page.locator("form.office-points")
    programs = form.locator("[name='program_id']")
    expect(programs).to_have_count(1)
    expect(programs).to_be_hidden()
    expect(form.locator("[name='delta']")).to_be_visible()
    form.locator("[name='reason']").select_option("program")
    expect(form.locator("[name='delta']")).to_be_hidden()
    expect(programs).to_be_visible()
    expect(programs.locator("optgroup")).to_have_count(2)
    programs.select_option("dpo-program")
    with page.expect_response(lambda response: response.url.endswith("/api/admin/members/member-1/points")):
        form.get_by_role("button", name="Применить", exact=True).click()
    write = next(row for row in site[2] if row["path"] == "/admin/members/member-1/points")
    assert write["body"] == {"reason": "program", "program_id": "dpo-program", "comment": ""}
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth + 1")


@pytest.mark.parametrize("width", [390, 1440])
def test_pending_members_lead_with_review_buttons(page, site, width):
    verified = {"id": "member-1", "fio": "Вымышленный Выпускник", "verification_status": "verified", "points_cached": 1}
    pending = {
        "id": "member-2",
        "fio": "Вымышленная Заявительница",
        "verification_status": "pending",
        "points_cached": 0,
        "cohort": 2024,
    }
    site[1]["/admin/members"] = {"items": [verified, pending], "total": 2}
    page.set_viewport_size({"width": width, "height": 900})
    page.add_init_script("localStorage.setItem('club_admin_token','admin-qa');")
    page.goto("/admin/members")
    expect(page.locator(".office-toolbar [data-office-count]")).to_have_text("Показано: 2 из 2")
    rows = page.locator("article.office-record")
    expect(rows.first.locator("h2")).to_have_text(pending["fio"])
    expect(rows.first.locator(".office-meta").first).to_have_text("Выпуск 2024")
    expect(rows.nth(1)).to_contain_text("Баллы: 1")
    expect(rows.first.locator("form.office-edit-grid").first).to_be_hidden()
    expect(rows.nth(1).get_by_role("button", name=re.compile("^Подтвердить"))).to_have_count(0)
    with page.expect_response(lambda response: response.url.endswith("/api/admin/members/member-2")):
        rows.first.get_by_role("button", name="Подтвердить «" + pending["fio"] + "»", exact=True).click()
    write = next(row for row in site[2] if row["path"] == "/admin/members/member-2")
    assert write["method"] == "PATCH" and write["body"] == {"verification_status": "verified"}
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth + 1")


@pytest.mark.parametrize("width", [390, 1440])
def test_member_point_history_fits_and_closes(page, site, width):
    member = {"id": "member-1", "fio": "Вымышленный Выпускник", "verification_status": "verified", "points_cached": 150}
    site[1]["/admin/members"] = {"items": [member], "total": 1}
    site[1]["/admin/members/member-1/points"] = {
        "id": "member-1",
        "fio": member["fio"],
        "points": 150,
        "items": [
            {
                "id": "a",
                "delta": 120,
                "reason": "mentorship",
                "comment": "Наставничество: " + "очень длинный поток " * 6,
            },
            {"id": "b", "delta": 30, "reason": "manual", "comment": "Начисление клуба"},
        ],
    }
    page.set_viewport_size({"width": width, "height": 900})
    page.add_init_script("localStorage.setItem('club_admin_token','admin-qa');")
    page.goto("/admin/members")
    page.get_by_role("link", name="История баллов", exact=True).click()
    history = page.locator(".office-history")
    expect(history.get_by_role("heading", name="История баллов: Вымышленный Выпускник")).to_be_visible()
    expect(history.locator(".office-ledger li")).to_have_count(2)
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth + 1")
    history.get_by_role("link", name="Закрыть", exact=True).click()
    expect(page.locator(".office-history")).to_have_count(0)


@pytest.mark.parametrize("width", [390, 1440])
def test_office_marks_awaiting_transfer_received_after_confirmation(page, site, width):
    awaiting = {
        "number": "DON-2026-000008",
        "created_at": "2026-11-05T10:00:00Z",
        "amount": 300000,
        "status": "awaiting",
        "method": "transfer",
        "name": "Вымышленный Даритель",
        "email": "donor@example.test",
        "alumni_id": None,
        "payment_id": None,
        "paid_at": None,
    }
    site[1]["/admin/donations"] = {
        "items": [awaiting],
        "total": 1,
        "range": "30d",
        "statuses": {"awaiting": "Ожидает перевода"},
        "periods": {"30d": "30 дней"},
        "summary": {"count": 0, "amount": 0},
    }
    page.set_viewport_size({"width": width, "height": 900})
    page.add_init_script("localStorage.setItem('club_admin_token','admin-qa');")
    page.goto("/admin/donations")
    record = page.locator("article.office-record").filter(has_text="DON-2026-000008")
    expect(record).to_contain_text("перевод по реквизитам")
    with page.expect_response(lambda response: response.url.endswith("/api/admin/donations/DON-2026-000008/received")):
        record.get_by_role("button", name="Перевод получен", exact=True).click()
        dialogs = [confirm_action(page, "Перевод получен")]
    assert len(dialogs) == 1 and dialogs[0].startswith("Перевод 3")
    assert dialogs[0].endswith(
        "по пожертвованию DON-2026-000008 поступил на счет клуба? Дарителю уйдет письмо с благодарностью."
    )
    assert any(row["path"] == "/admin/donations/DON-2026-000008/received" for row in site[2])
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth + 1")


@pytest.mark.parametrize("width", [390, 1440])
def test_event_roster_undoes_attendance_after_confirmation(page, site, width):
    site[1]["/admin/events"] = [{**EVENT, "id": "event-1"}]
    site[1]["/admin/events/event-1/rsvps"] = [
        {"id": "rsvp-1", "event_id": "event-1", "alumni_id": "a-1", "fio": "Отмеченный Выпускник", "attended": True},
        {"id": "rsvp-2", "event_id": "event-1", "alumni_id": "a-2", "fio": "Новый Выпускник", "attended": False},
    ]
    page.set_viewport_size({"width": width, "height": 900})
    page.add_init_script("localStorage.setItem('club_admin_token','admin-qa');")
    page.goto("/admin/events?id=event-1")
    roster = page.locator("section.site-panel").filter(has_text="Участники события")
    expect(roster.get_by_role("button", name="Отметить участие", exact=True)).to_have_count(1)
    with page.expect_response(lambda response: response.url.endswith("/api/admin/events/rsvp/rsvp-1/unattend")):
        roster.get_by_role("button", name="Снять отметку", exact=True).click()
        dialogs = [confirm_action(page, "Снять отметку")]
    assert dialogs == ["Снять отметку участия? Баллы за событие будут списаны."]
    assert any(row["path"] == "/admin/events/rsvp/rsvp-1/unattend" for row in site[2])
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth + 1")


HEADER_TARGET = 44


def test_phone_menu_holds_focus_and_returns_it_to_the_button(page):
    page.set_viewport_size({"width": 390, "height": 844})
    page.goto("/news")
    burger = page.locator("[data-action=menu]")
    burger.focus()
    page.keyboard.press("Enter")
    expect(burger).to_have_attribute("aria-label", "Закрыть меню")
    expect(burger.locator(".menu-icon--close")).to_be_visible()
    expect(burger.locator(".menu-icon--open")).to_be_hidden()
    expect(page.locator("#club-menu").get_by_role("link", name="Новости", exact=True)).to_be_focused()
    assert page.evaluate(
        "['#page', '.club-footer', '.mobile-tabs'].every(selector => document.querySelector(selector).inert)"
    )
    for _ in range(20):
        page.keyboard.press("Tab")
        assert not page.evaluate("Boolean(document.activeElement.closest('#page, .club-footer, .mobile-tabs'))")
    page.keyboard.press("Escape")
    expect(page.locator("#club-menu")).to_be_hidden()
    expect(burger).to_be_focused()
    expect(burger).to_have_attribute("aria-label", "Открыть меню")
    assert not page.evaluate("document.querySelector('#page').inert")


def test_header_tools_are_full_size_and_login_hint_closes_on_escape(page):
    page.set_viewport_size({"width": 1280, "height": 900})
    page.goto("/news")
    tools = page.locator(".club-header__tools .club-chrome-icon-btn")
    assert all(tools.nth(index).bounding_box()["width"] >= HEADER_TARGET for index in range(tools.count()))
    expect(page.get_by_role("button", name="Аа, версия для слабовидящих", exact=True)).to_be_visible()
    login = page.locator(".club-header__login")
    page.locator(".club-header__cta").focus()
    expect(login).to_be_visible()
    page.keyboard.press("Escape")
    expect(login).to_be_hidden()


def test_phone_footer_lists_sit_in_two_columns(page):
    page.set_viewport_size({"width": 390, "height": 844})
    page.goto("/news")
    lists = page.locator(".club-footer ul")
    assert lists.nth(0).bounding_box()["x"] < lists.nth(1).bounding_box()["x"]
    assert lists.nth(0).bounding_box()["y"] == lists.nth(1).bounding_box()["y"]


def test_header_keeps_menu_button_on_screen_when_zoomed(page):
    page.set_viewport_size({"width": 187, "height": 600})
    page.goto("/news")
    assert page.locator("[data-action=menu]").bounding_box()["x"] + HEADER_TARGET <= 187


def test_vision_panel_shows_values_and_moves_focus(page):
    page.set_viewport_size({"width": 390, "height": 844})
    page.goto("/news")
    page.locator("[data-action=menu]").click()
    page.locator("#club-menu [data-action=vision]").click()
    panel = page.get_by_role("group", name="Настройки для слабовидящих")
    size = panel.get_by_role("button", name="Размер текста: 100%", exact=True)
    expect(page.locator("#club-menu")).to_be_hidden()
    expect(size).to_be_focused()
    assert panel.evaluate("node => getComputedStyle(node).position") != "sticky"
    size.click()
    expect(panel.get_by_role("button", name="Размер текста: 120%", exact=True)).to_be_visible()
    panel.get_by_role("button", name="Скрыть изображения", exact=True).click()
    expect(panel.get_by_role("button", name="Показать изображения", exact=True)).to_be_visible()
    serif = panel.get_by_role("button", name="Шрифт с засечками", exact=True)
    serif.click()
    expect(serif).to_have_attribute("aria-pressed", "true")
    expect(serif).to_have_css("background-color", "rgb(0, 0, 0)")
    assert (
        page.locator(".mobile-tabs").evaluate("node => getComputedStyle(node).backgroundColor") == "rgb(255, 255, 255)"
    )
    panel.get_by_role("button", name="Обычная версия", exact=True).click()
    expect(panel).to_be_hidden()
    expect(page.locator("[data-action=menu]")).to_be_focused()


TAB_MIN_HEIGHT = 44


def test_calendar_marks_today_and_event_card_reads_once(page):
    page.set_viewport_size({"width": 1440, "height": 900})
    page.goto("/events")
    today = page.locator(".site-calendar-grid [aria-current=date]")
    expect(today).to_have_count(1)
    assert today.locator("span").inner_text() == str(datetime.now(ZoneInfo("Europe/Moscow")).day)
    page.goto("/events/" + EVENT["id"])
    expect(page.locator("#main .lux-back")).to_have_attribute("href", "/events")
    expect(page.get_by_role("heading", name=EVENT["title"], exact=True)).to_have_count(1)
    expect(page.get_by_text("Файл для календаря (.ics)", exact=True)).to_have_count(0)


FIELD_STEP = 16


def test_form_fields_keep_one_step(page):
    page.set_viewport_size({"width": 1440, "height": 900})
    page.goto("/lk")
    fields = page.locator(".cabinet-gate__form .site-field")
    expect(fields.first).to_be_visible()
    assert (
        round(
            fields.nth(1).bounding_box()["y"]
            - (fields.nth(0).bounding_box()["y"] + fields.nth(0).bounding_box()["height"])
        )
        == FIELD_STEP
    )


ARTICLE_TITLE_MAX = 48


@pytest.mark.parametrize("width", [390, 620, 768])
def test_page_edges_follow_one_gutter(page, width):
    page.set_viewport_size({"width": width, "height": 900})
    page.add_init_script("localStorage.setItem('club_token','member-qa');")
    for path in ("/news", "/merch", "/lk"):
        page.goto(path)
        brand = page.locator(".club-header__brand").bounding_box()["x"]
        assert round(
            page.locator("main").first.evaluate("node => node.firstElementChild.getBoundingClientRect().left")
        ) >= round(brand)
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth + 1"), path
    page.goto("/news")
    assert round(page.locator("main h1").bounding_box()["x"]) == round(
        page.locator(".club-header__brand").bounding_box()["x"]
    )


def test_news_title_stays_compact_on_desktop(page):
    page.set_viewport_size({"width": 1440, "height": 900})
    page.goto("/news/" + NEWS["slug"])
    assert (
        float(page.locator("main h1").evaluate("node => parseFloat(getComputedStyle(node).fontSize)"))
        <= ARTICLE_TITLE_MAX
    )


BUTTON_LOOK = (
    "node => { const s = getComputedStyle(node); return [s.borderRadius, s.fontSize, s.fontWeight, s.minHeight]; }"
)


def test_primary_buttons_share_one_look_and_links_keep_touch_size(page):
    page.set_viewport_size({"width": 390, "height": 844})
    page.goto("/about")
    reference = page.locator("#main .lux-btn").first.evaluate(BUTTON_LOOK)
    page.goto("/no-such-page")
    home = page.get_by_role("link", name="На главную", exact=True)
    assert home.evaluate(BUTTON_LOOK) == reference
    assert home.bounding_box()["y"] - page.locator("#main header p").bounding_box()["y"] > TAB_MIN_HEIGHT
    page.goto("/podcasts")
    assert page.locator("#main .site-primary").first.evaluate(BUTTON_LOOK) == reference
    assert page.get_by_role("link", name="Войти в кабинет", exact=True).bounding_box()["height"] >= TAB_MIN_HEIGHT


@pytest.mark.parametrize("width", [390, 900, 1100])
def test_bottom_tabs_share_width_and_mark_current_tab(page, width):
    page.set_viewport_size({"width": width, "height": 900})
    page.goto("/events")
    tabs = page.get_by_role("navigation", name="Основные разделы")
    links = tabs.get_by_role("link")
    expect(page.locator(".club-header__burger")).to_be_visible()
    expect(links).to_have_text(["Клуб", "Обучение", "События", "Кабинет"])
    expect(tabs.get_by_role("link", name="События", exact=True)).to_have_attribute("aria-current", "page")
    expect(tabs.locator("[aria-current]")).to_have_count(1)
    boxes = [links.nth(index).bounding_box() for index in range(links.count())]
    assert len({round(box["width"]) for box in boxes}) == 1
    assert all(box["height"] >= TAB_MIN_HEIGHT for box in boxes)
    page.evaluate("window.scrollTo(0, document.body.scrollHeight)")
    legal = page.locator(".club-footer__legal").bounding_box()
    assert legal["y"] + legal["height"] <= tabs.bounding_box()["y"]


def test_bottom_tabs_give_way_to_header_sections_on_wide_screen(page):
    page.set_viewport_size({"width": 1440, "height": 900})
    page.goto("/merch")
    expect(page.get_by_role("navigation", name="Основные разделы")).to_be_hidden()
    expect(page.locator(".club-header__burger")).to_be_hidden()


def test_program_dock_is_only_for_phone(page):
    page.goto("/portfolio/" + PORTFOLIO["slug"])
    expect(page.locator(".portfolio-dock")).to_be_hidden()


def test_program_dock_keeps_application_in_reach_on_phone(page):
    page.set_viewport_size({"width": 390, "height": 844})
    page.goto("/portfolio/" + PORTFOLIO["slug"])
    dock = page.locator(".portfolio-dock")
    tabs = page.locator(".mobile-tabs").bounding_box()
    expect(dock.get_by_role("link", name="Оставить заявку", exact=True)).to_be_visible()
    assert abs(dock.bounding_box()["y"] + dock.bounding_box()["height"] - tabs["y"]) < 1
    page.locator("#application").scroll_into_view_if_needed()
    page.evaluate("window.scrollBy(0, -200)")
    application = page.locator("#application").bounding_box()
    assert dock.bounding_box()["y"] + dock.bounding_box()["height"] <= application["y"]


def test_pwa_column_uses_phone_gutter(page, mini_app):
    page.set_viewport_size({"width": 1440, "height": 900})
    page.goto("/tg?pwa=1")
    main = page.locator("#main").bounding_box()
    expect(page.locator(".mini-home")).to_have_css("padding-left", "16px")
    assert main["width"] <= 430
    page.goto("/portfolio/" + PORTFOLIO["slug"] + "?pwa=1")
    expect(page.locator(".site-two-col > aside.site-panel")).to_have_css("position", "static")
    page.goto("/join?pwa=1")
    assert page.evaluate(
        "document.querySelector('#site-stage').scrollWidth <= document.querySelector('#site-stage').clientWidth + 1"
    )


@pytest.mark.parametrize("width", [390, 1440])
def test_login_form_tile_and_profile_back_link(page, width):
    page.set_viewport_size({"width": width, "height": 900})
    page.goto("/lk")
    form = page.locator(".cabinet-gate__form:not([hidden])")
    for corner in ("top-left", "top-right", "bottom-left", "bottom-right"):
        assert form.evaluate(f"node => parseFloat(getComputedStyle(node)['border-{corner}-radius'])") > 0
    page.add_init_script("localStorage.setItem('club_token','member-qa');")
    offsets = []
    for path in ("/news/news-one", "/lk/profile"):
        page.goto(path)
        offsets.append(page.locator("#main .lux-back").bounding_box()["y"])
    assert offsets[0] == offsets[1]


def test_focus_keeps_ribbon_items_in_view(dpo, page, site):
    site[1]["/programs"] = [
        {**PROGRAM, "id": f"program-{i}", "slug": f"course-{i}", "dates": {"start": f"2{i} октября 2099"}}
        for i in range(4)
    ]
    page.set_viewport_size({"width": 390, "height": 844})
    page.goto("/dpo")
    ribbon = page.locator(".dpo-starts-grid")
    for index in range(4):
        ribbon.locator("article a").nth(index).focus()
        item = ribbon.locator("article").nth(index).bounding_box()
        box = ribbon.bounding_box()
        assert item["x"] >= box["x"] and item["x"] + item["width"] <= box["x"] + box["width"] + 1
    page.add_init_script("localStorage.setItem('club_token','member-qa');")
    page.goto("/lk")
    nav = page.get_by_role("navigation", name="Разделы кабинета")
    for link in nav.get_by_role("link").all():
        link.focus()
        item, box = link.bounding_box(), nav.bounding_box()
        assert item["x"] >= box["x"] + 6 and item["x"] + item["width"] <= box["x"] + box["width"] - 6
        assert item["y"] - box["y"] >= 6 and box["y"] + box["height"] - item["y"] - item["height"] >= 6


def test_mini_app_focus_rings_are_not_clipped(page, mini_app):
    page.set_viewport_size({"width": 390, "height": 844})
    page.goto("/tg")
    expect(page.locator(".mini-home > .site-catalog")).to_have_css("overflow", "visible")
    agenda = page.locator(".mini-agenda__link")
    agenda.focus()
    expect(agenda).to_have_css("outline-offset", "-5px")


def test_disclosures_and_pressed_buttons_in_vision_mode(dpo, page, site):
    page.add_init_script(
        "localStorage.setItem('club_vision', JSON.stringify({on:true,scheme:'bw'}));"
        "localStorage.setItem('club_token','member-qa');"
    )
    page.goto("/support")
    summary = page.locator(".lux-disclosure > summary").first
    assert summary.evaluate("node => getComputedStyle(node, '::after').color") == "rgb(0, 0, 0)"
    assert summary.evaluate("node => getComputedStyle(node, '::after').transitionDuration") == "0s"
    page.goto("/portfolio/" + PORTFOLIO["slug"])
    for heading in page.locator("#main h2").all():
        expect(heading).to_have_css("font-weight", "400")
    page.goto("/dpo")
    compare = page.locator("[data-action='compare']").first
    compare.click()
    expect(compare).to_have_css("background-color", "rgb(0, 0, 0)")
    expect(compare).to_have_css("color", "rgb(255, 255, 255)")
    page.goto("/lk")
    for node in page.locator("#main h2:visible, .cabinet-metric dd").all():
        expect(node).to_have_css("font-weight", "400")


def moving_themis_page(chromium, site, path, viewport, script=""):
    context = chromium.new_context(base_url=site[0], viewport=viewport, reduced_motion="no-preference")
    context.add_init_script("localStorage.setItem('club_cookie_consent','essential');" + script)
    page = context.new_page()
    errors = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    page.route("https://telegram.org/**", lambda route: route.abort())
    page.goto(path)
    return context, page, errors


def test_mini_app_sign_pauses_off_screen(chromium, site, mini_app):
    context, page, errors = moving_themis_page(chromium, site, "/tg", {"width": 390, "height": 500})
    themis = page.locator(".mini-welcome .lux-themis")
    expect(themis).to_have_class(re.compile("is-moving"))
    page.locator(".mini-home > .site-catalog").last.scroll_into_view_if_needed()
    page.evaluate("scrollTo(0, document.documentElement.scrollHeight)")
    expect(themis).not_to_have_class(re.compile("is-moving"))
    expect(themis).to_have_class(re.compile("is-live"))
    page.evaluate("scrollTo(0, 0)")
    expect(themis).to_have_class(re.compile("is-moving"))
    assert not errors
    context.close()


def test_home_themis_animates_over_page_background(chromium, site):
    context, page, errors = moving_themis_page(chromium, site, "/", {"width": 1440, "height": 900})
    themis = page.locator(".lux-hero .lux-themis")
    expect(themis).to_have_class(re.compile("is-moving"))
    expect(themis.locator(".lux-themis__scene")).to_have_css("opacity", "1")
    expect(themis.locator(".lux-themis__poster")).to_have_css("opacity", "0")
    page.wait_for_timeout(700)
    first = themis.screenshot()
    page.wait_for_timeout(900)
    assert themis.screenshot() != first
    box = themis.bounding_box()
    corner = page.screenshot(clip={"x": box["x"] + 2, "y": box["y"] + 2, "width": 8, "height": 8})
    assert corner == page.screenshot(clip={"x": 2, "y": box["y"] + 2, "width": 8, "height": 8})
    assert not errors
    context.close()


MOVING_RIGHT_AFTER_SCROLL = """() => new Promise(done => {
  const themis = document.querySelector('.lux-hero .lux-themis');
  addEventListener('scroll', () => done(themis.classList.contains('is-moving')), { once: true });
  scrollBy(0, 40);
})"""


def test_home_themis_rests_while_the_page_scrolls(chromium, site):
    context, page, errors = moving_themis_page(chromium, site, "/", {"width": 390, "height": 760})
    themis = page.locator(".lux-hero .lux-themis")
    expect(themis).to_have_class(re.compile("is-moving"))
    assert page.evaluate(MOVING_RIGHT_AFTER_SCROLL) is False
    expect(themis).to_have_class(re.compile("is-live"))
    expect(themis).to_have_class(re.compile("is-moving"))
    assert not errors
    context.close()


ZOOMS = [(960, 600, 1.5), (1800, 1125, 0.8), (480, 300, 3)]
DRAWN_FIGURE_BYTES = 10_000
FIGURE_CLIP = """() => {
  const box = document.querySelector('.lux-hero .lux-themis').getBoundingClientRect();
  return { x: box.x, y: box.y, width: box.width, height: box.height, scale: 1 };
}"""
CANVAS_SIZE = "() => { const c = document.querySelector('.lux-hero canvas'); return [c.width, c.height, c.clientWidth, c.clientHeight]; }"


def test_themis_stays_drawn_while_zooming(chromium, site):
    context, page, errors = moving_themis_page(chromium, site, "/", {"width": 1440, "height": 900})
    expect(page.locator(".lux-hero .lux-themis")).to_have_class(re.compile("is-moving"))
    page.wait_for_function(HERO_SETTLED)
    page.evaluate("window.requestAnimationFrame = () => 0")
    session = context.new_cdp_session(page)
    for width, height, scale in ZOOMS:
        session.send(
            "Emulation.setDeviceMetricsOverride",
            {"width": width, "height": height, "deviceScaleFactor": scale, "mobile": False},
        )
        page.wait_for_timeout(300)
        size = page.evaluate(CANVAS_SIZE)
        ratio = min(scale, 2)
        assert abs(size[0] - size[2] * ratio) <= 1 and abs(size[1] - size[3] * ratio) <= 1, (scale, size)
        shot = session.send("Page.captureScreenshot", {"format": "png", "clip": page.evaluate(FIGURE_CLIP)})
        assert len(base64.b64decode(shot["data"])) > DRAWN_FIGURE_BYTES, (width, scale)
    assert not errors
    context.close()


def test_themis_moves_again_after_returning_home(dpo, chromium, site):
    context, page, errors = moving_themis_page(chromium, site, "/", {"width": 1440, "height": 900})
    expect(page.locator(".lux-themis")).to_have_class(re.compile("is-moving"))
    page.locator(".club-header__nav a[href='/dpo']").click()
    expect(page).to_have_url(re.compile("/dpo$"))
    expect(page.locator(".lux-themis")).to_have_count(0)
    page.go_back()
    expect(page.locator(".lux-themis")).to_have_class(re.compile("is-moving"))
    assert not errors
    context.close()


@pytest.mark.parametrize("script", ["", "localStorage.setItem('club_vision', JSON.stringify({on:true,scheme:'wb'}));"])
def test_themis_stays_still_for_reduced_motion_and_vision(chromium, site, script):
    context = chromium.new_context(
        base_url=site[0],
        viewport={"width": 390, "height": 844},
        reduced_motion="reduce" if not script else "no-preference",
    )
    context.add_init_script("localStorage.setItem('club_cookie_consent','essential');" + script)
    page = context.new_page()
    page.goto("/")
    themis = page.locator(".lux-themis")
    poster = themis.locator(".lux-themis__poster")
    expect(poster).to_be_visible()
    poster.evaluate("image => image.decode()")
    page.wait_for_timeout(300)
    expect(themis).not_to_have_class(re.compile("is-live"))
    expect(poster).to_have_css("opacity", "1")
    expect(themis.locator(".lux-themis__scene")).to_have_css("opacity", "0")
    context.close()


def test_touch_opens_peeking_ribbon_items(dpo, chromium, site):
    site[1]["/programs"] = [
        {
            **PROGRAM,
            "id": f"program-{i}",
            "slug": f"course-{i}",
            "dates": {"start": f"2{i} октября 2099"},
            "source_url": f"https://dpo.example.test/programs/course-{i}.html",
        }
        for i in range(4)
    ]
    context = chromium.new_context(
        base_url=site[0], viewport={"width": 390, "height": 844}, is_mobile=True, has_touch=True
    )
    context.route(
        "https://dpo.example.test/**", lambda route: route.fulfill(content_type="text/html", body="<h1>Программа</h1>")
    )
    context.add_init_script(
        "localStorage.setItem('club_cookie_consent','essential');localStorage.setItem('club_token','member-qa');"
    )
    page = context.new_page()
    page.goto("/dpo")
    page.locator(".dpo-starts-grid").scroll_into_view_if_needed()
    peeking = page.locator(".dpo-starts-grid article").nth(1).bounding_box()
    with page.expect_popup() as popup:
        page.touchscreen.tap(min(peeking["x"] + 40, 380), peeking["y"] + peeking["height"] / 2)
    assert popup.value.url == "https://dpo.example.test/programs/course-1.html"
    page.goto("/lk")
    nav = page.get_by_role("navigation", name="Разделы кабинета")
    nav.scroll_into_view_if_needed()
    links = nav.get_by_role("link").all()
    edge = page.viewport_size["width"]
    peeking = next(
        link
        for link in links
        if link.bounding_box()["x"] < edge < sum(link.bounding_box()[key] for key in ("x", "width"))
    )
    box, target = peeking.bounding_box(), peeking.get_attribute("href")
    page.touchscreen.tap((box["x"] + edge) / 2, box["y"] + box["height"] / 2)
    expect(page).to_have_url(re.compile(target + "$"))
    expect(page.locator(target)).to_be_visible()
    context.close()


def test_changes_list_keeps_its_own_rows(changes_section, page):
    page.goto("/changes?view=all")
    page.locator("[data-change-open]").first.click()
    selected = page.locator(".changes-row.is-selected")
    expect(selected).to_have_css("border-left-color", "rgb(234, 104, 6)")
    expect(selected.locator("h2")).to_have_css("font-weight", "500")
    reset = page.locator("#main .site-filters > a").first
    assert reset.bounding_box()["height"] >= 44


def test_podcast_cards_keep_focus_ring_and_muted_text(page):
    page.goto("/podcasts")
    card = page.locator(".site-catalog-card").first
    expect(card).to_have_css("overflow", "visible")
    expect(card.locator("p").last).to_have_css("color", "rgb(161, 161, 166)")


@pytest.mark.parametrize("width", [390, 700, 1024, 1440])
def test_calendar_days_stay_readable_and_reachable(page, site, width):
    site[1]["/events"] = [EVENT, {**EVENT, "id": "event-2", "title": "Открытая лекция и нетворкинг"}]
    page.set_viewport_size({"width": width, "height": 900})
    page.goto("/events?month=2026-11")
    expect(page.locator(".site-calendar")).to_have_css("overflow", "visible")
    links = page.locator(".site-calendar-grid a")
    if links.first.evaluate("node => getComputedStyle(node).fontSize") == "0px":
        expect(links.nth(1)).to_be_hidden()
        box = links.first.bounding_box()
        target = page.evaluate(
            f"document.elementFromPoint({box['x'] + box['width'] / 2}, {box['y'] + box['height'] / 2}).closest('a')?.textContent"
        )
        assert target == EVENT["title"]
        links.first.focus()
        assert links.first.evaluate("node => getComputedStyle(node.parentElement).zIndex") == "1"
    else:
        for index in range(links.count()):
            assert links.nth(index).evaluate(WORDS_UNBROKEN)
    header = page.locator(".site-calendar > header a")
    assert abs(header.first.bounding_box()["y"] - header.last.bounding_box()["y"]) < 1


@pytest.mark.parametrize("width", [320, 360])
def test_vision_mode_feed_and_account_details(page, site, width):
    page.add_init_script(
        "localStorage.getItem('club_vision') || localStorage.setItem('club_vision', JSON.stringify({on:true,zoom:1.4,scheme:'bb'}));"
    )
    page.set_viewport_size({"width": width, "height": 800})
    page.goto("/events?month=2026-11")
    header = page.locator(".site-calendar > header a")
    assert abs(header.first.bounding_box()["y"] - header.last.bounding_box()["y"]) < 1
    dot = page.locator(".site-calendar-grid a").first
    assert dot.evaluate("node => getComputedStyle(node, '::after').backgroundColor") == "rgb(10, 42, 102)"
    for vision in (
        "{on:true,zoom:1.4,scheme:'bw'}",
        "{on:true,zoom:1,scheme:'bw',spacing:true}",
        "{on:true,zoom:1.4,scheme:'bw',spacing:true}",
        "{on:true,zoom:1.4,scheme:'bw',spacing:true,serif:true}",
    ):
        page.evaluate(f"localStorage.setItem('club_vision', JSON.stringify({vision}))")
        page.goto("/events?month=2026-09")
        expect(page.locator("html")).to_have_class(re.compile("vis-spacing" if "spacing" in vision else "vis"))
        for arrow in header.all():
            size = arrow.evaluate("node => [node.offsetWidth, node.offsetHeight]")
            assert size[0] >= 44 and size[0] == size[1]
        assert page.locator(".site-calendar > header h2").evaluate("node => node.scrollWidth <= node.clientWidth + 1")
    page.evaluate("localStorage.setItem('club_vision', JSON.stringify({on:true,zoom:1.4,scheme:'bb'}))")
    for path in ("/forgot", "/confirm"):
        page.goto(path)
        assert page.locator(".club-auth__card h1").evaluate(WORDS_UNBROKEN)
    page.goto("/join")
    step = page.locator(".club-auth__aside li").first
    assert step.evaluate("node => getComputedStyle(node, '::before').fontWeight") == "400"


def test_calendar_dot_follows_forced_colors(page):
    page.set_viewport_size({"width": 390, "height": 844})
    page.emulate_media(forced_colors="active")
    page.goto("/events?month=2026-11")
    dot = page.locator(".site-calendar-grid a").first.evaluate(
        "node => getComputedStyle(node, '::after').backgroundColor"
    )
    link = page.locator(".site-calendar > header a").first.evaluate("node => getComputedStyle(node).color")
    assert dot == link


def test_disclosure_names_and_vision_focus_rings(dpo, page, site):
    site[1]["/programs"] = [{**PROGRAM, "dates": {"start": "24 октября 2099"}}]
    page.goto("/support")
    summary = page.locator(".lux-disclosure > summary").first
    name = summary.evaluate("node => node.textContent.trim()")
    expect(summary).to_have_accessible_name(name)
    for heading in page.locator("#main section > h2").all():
        expect(heading).to_have_css("font-weight", "200")
    page.add_init_script("localStorage.setItem('club_vision', JSON.stringify({on:true,scheme:'bw'}));")
    page.goto("/dpo")
    page.locator(".dpo-starts-grid article a").first.focus()
    expect(page.locator(".dpo-starts-grid article").first).to_have_css("outline-color", "rgb(0, 0, 0)")


SPACING_STEP = 4


@pytest.mark.parametrize(
    "path,selector",
    [
        ("/join", "[data-registration]"),
        ("/forgot", ".club-auth__card form"),
        ("/lk", ".cabinet-gate__form"),
        ("/merch/bag-one", "aside.site-panel form[data-cart]"),
        ("/dpo", ".dpo-starts-grid article"),
        ("/events?month=2026-11", ".site-calendar-grid a"),
    ],
)
def test_block_spacing_follows_grid(dpo, page, site, path, selector):
    site[1]["/programs"] = [{**PROGRAM, "dates": {"start": "24 октября 2099"}}]
    page.goto(path)
    for value in page.locator(selector).first.evaluate(
        "node => { const style = getComputedStyle(node); return [style.rowGap, style.marginTop, style.marginBottom]; }"
    ):
        assert value == "normal" or float(value.removesuffix("px")) % SPACING_STEP == 0


@pytest.mark.parametrize("width", [390, 1440])
def test_join_for_signed_in_member_points_to_cabinet(page, width):
    page.set_viewport_size({"width": width, "height": 900})
    page.add_init_script("localStorage.setItem('club_token','member-qa');")
    page.goto("/join")
    tile = page.locator("[data-member-only]")
    expect(tile.get_by_role("heading", name="Вы уже в клубе", exact=True)).to_be_visible()
    expect(tile.get_by_role("link", name="Открыть кабинет", exact=True)).to_have_attribute("href", "/lk")
    expect(page.locator("form[data-registration]")).to_be_hidden()
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth + 1")


def test_join_for_guest_keeps_form(page):
    page.goto("/join")
    expect(page.locator("[data-member-only]")).to_be_hidden()
    expect(page.locator("form[data-registration]")).to_be_visible()


def test_low_window_does_not_pin_header_and_tabs(page):
    page.set_viewport_size({"width": 844, "height": 390})
    page.goto("/")
    page.evaluate("document.documentElement.scrollTop = 1200")
    page.wait_for_function("() => scrollY > 1000")
    assert page.evaluate("document.querySelector('.club-header').getBoundingClientRect().bottom") <= 0
    assert page.evaluate("getComputedStyle(document.querySelector('.mobile-tabs')).position") == "static"
    assert page.evaluate("getComputedStyle(document.documentElement).getPropertyValue('--tabs-h').trim()") == "0px"
    page.set_viewport_size({"width": 390, "height": 844})
    page.wait_for_function(
        "() => getComputedStyle(document.documentElement).getPropertyValue('--tabs-h').trim() !== '0px'"
    )
    assert page.evaluate("getComputedStyle(document.querySelector('.mobile-tabs')).position") == "fixed"


def test_login_error_hides_when_fields_change(page):
    page.goto("/lk")
    form = page.locator("form[data-api='/auth/login']")
    form.evaluate(
        "node => { const box = node.querySelector('[data-error]'); box.textContent = 'Ошибка'; box.hidden = false; }"
    )
    form.get_by_label("Почта", exact=True).fill("graduate@example.test")
    expect(form.locator("[data-error]")).to_be_hidden()


@pytest.mark.parametrize("width", [390, 1440])
def test_login_and_join_layout(page, width):
    page.set_viewport_size({"width": width, "height": 900})
    page.goto("/lk")
    expect(page.get_by_text("Почта", exact=True)).to_have_css("text-transform", "none")
    expect(page.locator(".cabinet-gate__title")).to_have_text("Кабинет выпускника")
    expect(page.get_by_role("heading", level=1)).to_have_text("Вход для выпускников")
    expect(page.get_by_label("Почта", exact=True)).to_have_css("font-size", "16px")
    page.goto("/join")
    photo = page.locator(".club-auth__aside img").bounding_box()
    copy = page.locator(".club-auth__aside-copy").bounding_box()
    assert copy["y"] >= photo["y"] + photo["height"] - 1
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth + 1")


@pytest.mark.parametrize("width", [390, 1440])
def test_paused_join_page_keeps_card_layout(page, site, width):
    site[1]["/auth/registration"] = {"enabled": False}
    page.set_viewport_size({"width": width, "height": 900})
    page.goto("/join")
    notice = page.locator("[data-join-paused]")
    expect(notice).to_contain_text("Прием новых заявок временно приостановлен, пока мы обновляем правила клуба.")
    expect(notice.get_by_role("link", name="Telegram")).to_have_attribute("href", "https://t.me/AlumniLawHSE")
    expect(notice.get_by_role("link", name="MAX")).to_have_attribute("href", "https://max.ru/channel_alumni")
    expect(page.locator("form[data-registration]")).to_have_count(0)
    expect(page.locator(".club-auth__aside")).to_have_count(0)
    card = page.locator(".club-auth__card .site-panel").bounding_box()
    assert card["width"] <= 480 and abs(card["x"] + card["width"] / 2 - width / 2) <= 1
    expect(page.get_by_role("link", name="Войти в кабинет", exact=True)).to_be_visible()
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth + 1")


@pytest.mark.parametrize("width", [390, 1440])
@pytest.mark.parametrize("path", ["/forgot", "/reset", "/confirm"])
def test_account_forms_keep_form_width(page, width, path):
    page.set_viewport_size({"width": width, "height": 900})
    page.goto(path)
    card = page.locator(".club-auth__card .site-panel").bounding_box()
    assert card["width"] <= 480
    assert abs(card["x"] + card["width"] / 2 - width / 2) <= 1
    assert page.locator(".club-auth__card h1").evaluate(WORDS_UNBROKEN)
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth + 1")


@pytest.mark.parametrize("width", [390, 1440])
def test_office_login_asks_for_code_from_mail(page, site, width):
    site[1]["staff_code"] = "sent"
    page.set_viewport_size({"width": width, "height": 900})
    page.goto("/admin")
    page.get_by_label("Почта", exact=True).fill("office@example.test")
    page.get_by_label("Пароль", exact=True).fill("synthetic-office-password")
    page.get_by_role("button", name="Войти", exact=True).click()
    code = page.get_by_label("Код из письма, 6 цифр", exact=True)
    expect(code).to_be_focused()
    expect(page.get_by_role("heading", name="Вход в панель", exact=True)).to_be_hidden()
    expect(page.locator("[data-staff-code-note]")).to_have_text(
        "Мы отправили код на почту сотрудника. Введите его, чтобы войти."
    )
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth + 1")
    code.fill("123456")
    page.get_by_role("button", name="Войти", exact=True).click()
    expect(page.locator("#page")).not_to_contain_text("Только для сотрудников клуба")
    write = next(row for row in site[2] if row["path"] == "/auth/admin-code")
    assert write["body"] == {"email": "office@example.test", "code": "123456"}
    assert page.evaluate("localStorage.getItem('club_admin_token')") == "admin-qa"


@pytest.mark.parametrize("width", [390, 1440])
def test_member_login_moves_focus_to_cabinet_heading(page, site, width):
    page.set_viewport_size({"width": width, "height": 900})
    page.goto("/lk")
    page.get_by_label("Почта", exact=True).fill("member@example.test")
    page.get_by_label("Пароль", exact=True).fill("synthetic-member-password")
    page.get_by_label("Пароль", exact=True).press("Enter")
    heading = page.get_by_role("heading", level=1, name=PROFILE["alumni"]["fio"])
    expect(heading).to_be_focused()
    expect(heading).to_have_attribute("tabindex", "-1")
    assert heading.evaluate("node => getComputedStyle(node).outlineStyle") == "none"


@pytest.mark.parametrize("width", [390, 1440])
def test_member_login_asks_for_code_after_many_failures(page, site, width):
    site[1]["member_code"] = True
    page.set_viewport_size({"width": width, "height": 900})
    page.goto("/lk")
    code = page.get_by_label("Код из письма, 6 цифр", exact=True)
    expect(code).to_be_hidden()
    page.get_by_label("Почта", exact=True).fill("member@example.test")
    page.get_by_label("Пароль", exact=True).fill("synthetic-member-password")
    page.get_by_role("button", name="Войти в кабинет", exact=True).click()
    expect(code).to_be_focused()
    expect(page.get_by_role("heading", name="Вход для выпускников", exact=True)).to_be_hidden()
    expect(page.locator("form:not([hidden]) [data-staff-code-note]")).to_have_text(
        "Было несколько неудачных попыток входа. Если пароль верный, мы отправили на почту одноразовый код."
    )
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth + 1")
    code.fill("123456")
    page.get_by_role("button", name="Войти в кабинет", exact=True).click()
    expect(page.locator("#page")).not_to_contain_text("Код из письма")
    write = next(row for row in site[2] if row["path"] == "/auth/login-code")
    assert write["body"] == {"email": "member@example.test", "code": "123456"}
    assert page.evaluate("localStorage.getItem('club_token')") == "member-qa"


def test_office_login_explains_operator_code_when_mail_fails(page, site):
    site[1]["staff_code"] = "failed"
    page.goto("/admin")
    page.get_by_label("Почта", exact=True).fill("office@example.test")
    page.get_by_label("Пароль", exact=True).fill("synthetic-office-password")
    page.get_by_role("button", name="Войти", exact=True).click()
    expect(page.locator("[data-staff-code-note]")).to_have_text(
        "Письмо с кодом не отправилось. Попросите код у администратора сайта."
    )


@pytest.mark.parametrize("width", [390, 1440])
def test_registration_leads_to_code_with_remembered_email(page, site, width):
    page.set_viewport_size({"width": width, "height": 900})
    page.goto("/join")
    form = page.locator("form[data-registration]")
    form.get_by_label("ФИО", exact=True).fill("Вымышленный Выпускник")
    form.get_by_label("Почта", exact=True).fill("graduate@example.test")
    form.get_by_label("Год выпуска", exact=True).fill("2020")
    form.get_by_label("Образовательная программа", exact=True).fill("Право")
    form.get_by_label("Пароль, не меньше 8 символов", exact=True).fill("synthetic-password")
    form.locator("input[name=consent_pdn]").check()
    form.get_by_role("checkbox", name=re.compile("^Получать рассылки")).check()
    form.get_by_role("button", name="Отправить заявку", exact=True).click()
    expect(page).to_have_url(re.compile(r"/confirm$"))
    assert next(row for row in site[2] if row["path"] == "/auth/register")["body"]["consent_mailing"] is True
    expect(page.get_by_label("Почта", exact=True)).to_have_value("graduate@example.test")
    expect(page.get_by_label("Почта для нового кода", exact=True)).to_have_value("graduate@example.test")
    code = page.get_by_label("Код из письма, 6 цифр", exact=True)
    expect(code).to_have_attribute("autocomplete", "one-time-code")
    expect(code).to_have_attribute("inputmode", "numeric")
    code.fill("123456")
    page.get_by_role("button", name="Подтвердить почту", exact=True).click()
    expect(page.get_by_role("heading", name="Почта подтверждена", exact=True)).to_be_focused()
    expect(page.get_by_role("link", name="Войти в кабинет", exact=True).first).to_be_visible()
    expect(page.locator("form[data-api='/auth/confirm']")).to_have_count(0)
    write = next(row for row in site[2] if row["path"] == "/auth/confirm")
    assert write["body"] == {"email": "graduate@example.test", "code": "123456"}
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth + 1")


def test_profile_withdraws_mailing_consent(page, site):
    alumni = {**PROFILE["alumni"], "verification_status": "verified", "mailing_consent": True}
    site[1]["/me"] = {**PROFILE, "alumni": alumni}
    page.add_init_script("localStorage.setItem('club_token','member-qa');")
    page.goto("/lk/profile")
    consent = page.get_by_role("checkbox", name=re.compile("^Получать рассылки"))
    expect(consent).to_be_checked()
    consent.uncheck()
    page.get_by_role("button", name="Сохранить профиль", exact=True).click()
    expect(page.locator("#toast")).to_be_visible()
    write = next(row for row in site[2] if row["path"] == "/me/profile")
    assert write["method"] == "PATCH" and write["body"]["mailing_consent"] is False


@pytest.mark.parametrize("width", [390, 1440])
def test_password_recovery_keeps_email_and_subscription_return(page, site, width):
    page.set_viewport_size({"width": width, "height": 900})
    page.goto("/forgot?next=%2Fpodcasts%23podcast-subscription")
    page.get_by_label("Почта", exact=True).fill("graduate@example.test")
    page.get_by_role("button", name="Получить код", exact=True).click()
    expect(page).to_have_url(re.compile(r"/reset\?next=%2Fpodcasts%23podcast-subscription$"))
    expect(page.get_by_label("Почта", exact=True)).to_have_value("graduate@example.test")
    expect(page.get_by_role("link", name="Получить новый код", exact=True)).to_have_attribute(
        "href", "/forgot?next=/podcasts%23podcast-subscription"
    )
    page.get_by_label("Код из письма, 6 цифр", exact=True).fill("654321")
    page.get_by_label("Новый пароль, не меньше 8 символов", exact=True).fill("synthetic-new-password")
    page.get_by_label("Повторите пароль", exact=True).fill("synthetic-new-password")
    page.get_by_role("button", name="Сохранить пароль", exact=True).click()
    expect(page.locator("#toast")).to_contain_text("Пароль изменен")
    write = next(row for row in site[2] if row["path"] == "/auth/reset")
    assert write["body"] == {"email": "graduate@example.test", "code": "654321", "password": "synthetic-new-password"}
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth + 1")


@pytest.mark.parametrize("path", ["/documents", "/terms"])
def test_page_headings_keep_words_whole_on_small_phone(page, path):
    page.set_viewport_size({"width": 320, "height": 700})
    page.goto(path)
    assert page.locator("#main h1").evaluate(WORDS_UNBROKEN)


def test_home_without_javascript_shows_graduate_prices(dpo, chromium, site):
    context = chromium.new_context(base_url=site[0], viewport={"width": 390, "height": 844}, java_script_enabled=False)
    page = context.new_page()
    page.goto("/")
    expect(page.locator(".lux-calc__levels")).to_be_hidden()
    expect(page.locator(".lux-prog").filter(has_text=PROGRAM["title"]).locator("[data-member-price]")).to_have_text(
        rub(270000)
    )
    context.close()


@pytest.mark.parametrize(
    "width,pwa", [(320, False), (390, False), (768, False), (1024, False), (1440, False), (1440, True)]
)
def test_home_photos_keep_people_in_frame(page, width, pwa):
    page.set_viewport_size({"width": width, "height": 1000})
    page.goto("/?pwa=1" if pwa else "/")
    expect(page.locator(".lux-themis")).to_be_visible()
    for selector in (".lux-join__photo", ".lux-pair .lux-frame", ".lux-voice__photo"):
        frames = page.locator(selector).all()
        assert frames
        for frame in frames:
            frame.scroll_into_view_if_needed()
            image = frame.locator("img")
            image.evaluate("image => image.decode()")
            geometry = image.evaluate(
                "image => ({width:image.clientWidth,height:image.clientHeight,naturalWidth:image.naturalWidth,naturalHeight:image.naturalHeight})"
            )
            assert geometry["width"] > 0 and geometry["height"] > 0
            assert geometry["width"] <= geometry["naturalWidth"] + 1
            assert geometry["width"] / geometry["height"] == pytest.approx(
                geometry["naturalWidth"] / geometry["naturalHeight"], rel=0.01
            )
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth + 1")


@pytest.mark.parametrize("width", [320, 768, 1440])
@pytest.mark.parametrize(
    "teacher_photo",
    ["/assets/teachers/byteva-alisa-vladislavovna.jpg", "/assets/teachers/avakyan-elena-georgievna.jpg"],
)
def test_catalog_and_detail_photos_keep_shape_without_enlargement(dpo, page, site, width, teacher_photo):
    records = site[1]
    cover = "/assets/programs/472681893.jpg"
    page.route(
        "**" + cover,
        lambda route: route.fulfill(path=Path(__file__).resolve().parents[2] / "public" / teacher_photo.lstrip("/")),
    )
    trainer = {"id": "trainer-1", "fio": "Преподаватель", "photo": teacher_photo, "bio": ""}
    records["/programs"] = [{**PROGRAM, "cover": cover}]
    records["/portfolio/club-one"] = {**PORTFOLIO, "cover": cover, "trainers": [trainer]}
    records["/products"] = [{**PRODUCT, "images": ["/assets/merch-hoodie.webp"]}]
    page.set_viewport_size({"width": width, "height": 1000})
    for path, selector in (
        ("/dpo", ".site-card-media img"),
        ("/merch", ".site-card-media img"),
        ("/portfolio/club-one", ".site-program-cover, .site-teacher-photo"),
        ("/merch/bag-one", ".site-product-photo img"),
    ):
        page.goto(path)
        images = page.locator(selector)
        assert images.count() > 0
        for image in images.all():
            image.scroll_into_view_if_needed()
            image.evaluate("image => image.decode()")
            assert image.evaluate("image => image.clientWidth > 0 && image.clientHeight > 0")
            assert image.evaluate("image => image.clientWidth <= image.naturalWidth + 1")
            assert image.evaluate("image => image.clientHeight <= image.naturalHeight + 1")
            if path in ("/dpo", "/merch"):
                assert image.evaluate(
                    "image => image.clientWidth <= image.parentElement.clientWidth + 1 && image.clientHeight <= image.parentElement.clientHeight + 1"
                )
            assert image.evaluate(
                "image => Math.abs(image.clientWidth / image.clientHeight - image.naturalWidth / image.naturalHeight) < .02"
            )
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth + 1"), path


TRAINERS = [
    {"id": "trainer-a", "fio": "Анна Вымышленная", "status": "published", "bio": "Медиатор и преподаватель"},
    {"id": "trainer-b", "fio": "Борис Вымышленный", "status": "draft", "bio": None},
]
PORTFOLIO_PROGRAM = {
    "id": "club-1",
    "slug": "club-1",
    "title": "Переговоры для юристов",
    "format": "blended",
    "duration": "6 недель",
    "price": 4500000,
    "enrollment": "actual",
    "status": "published",
    "document": "Сертификат об обучении",
    "dates": {"start": "1 декабря 2026"},
    "audience": ["Юристы компаний"],
    "competencies": ["Переговоры"],
    "communication": ["Zoom"],
    "capacity": 20,
    "trainer_ids": ["trainer-b", "trainer-a"],
}


@pytest.mark.parametrize("width", [1440, 390])
def test_office_portfolio_form_sends_lists_trainers_and_limit(page, site, width):
    site[1]["/admin/trainers"] = TRAINERS
    site[1]["/admin/portfolio"] = [PORTFOLIO_PROGRAM]
    page.set_viewport_size({"width": width, "height": 900})
    page.add_init_script("localStorage.setItem('club_admin_token','admin-qa');")
    page.goto("/admin/portfolio")
    card = page.locator("article.office-program")
    expect(card.locator(".office-meta")).to_contain_text("Борис Вымышленный, Анна Вымышленная")
    card.get_by_role("link", name="Открыть", exact=True).click()
    expect(page).to_have_url(re.compile(r"/admin/portfolio\?id=club-1$"))
    row = page.locator("[data-program-editor]")
    expect(page.get_by_role("button", name="Удалить программу", exact=True)).to_have_attribute(
        "data-confirm", "Удалить программу? Программу с заявками удалить нельзя, вместо этого переведите ее в архив."
    )
    choices = row.get_by_role("group", name="Тренеры")
    expect(choices.get_by_label("Анна Вымышленная")).to_be_checked()
    choices.get_by_label("Борис Вымышленный · Черновик").uncheck()
    row.get_by_label("Компетенции, каждая с новой строки").fill("Подготовка позиции\n\n  Ведение переговоров  ")
    row.get_by_label("Лимит мест").fill("")
    row.get_by_role("button", name="Сохранить", exact=True).click()
    expect(page.locator("#toast")).to_contain_text("Изменения сохранены")
    expect(page.locator("[data-program-editor]").get_by_role("button", name="Сохранить", exact=True)).to_be_focused()
    write = site[2][-1]
    assert write["path"] == "/admin/portfolio/club-1" and write["method"] == "PATCH"
    assert write["body"]["trainer_ids"] == ["trainer-a"] and write["body"]["capacity"] is None
    assert write["body"]["competencies"] == ["Подготовка позиции", "Ведение переговоров"]
    assert write["body"]["start"] == "1 декабря 2026" and write["body"]["audience"] == ["Юристы компаний"]
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth + 1")


@pytest.mark.parametrize("width", [1440, 390])
def test_office_portfolio_form_edits_course_modules(page, site, width):
    module = {
        "title": "День 1. Архитектура конфликта",
        "points": ["Лекция", "Практикум"],
        "hours": "6 ак. ч.",
        "format": "Лекция",
    }
    site[1]["/admin/trainers"] = TRAINERS
    site[1]["/admin/portfolio"] = [{**PORTFOLIO_PROGRAM, "modules": [module]}]
    page.set_viewport_size({"width": width, "height": 900})
    page.add_init_script("localStorage.setItem('club_admin_token','admin-qa');")
    page.goto("/admin/portfolio?id=club-1")
    row = page.locator("[data-program-editor]")
    editor = row.get_by_role("group", name="Программа курса")
    first = editor.locator("[data-module]").first
    toggle = first.locator('[data-action="module-toggle"]')
    expect(toggle).to_have_attribute("aria-expanded", "false")
    expect(first.get_by_label("Тема")).to_be_hidden()
    toggle.click()
    expect(toggle).to_have_attribute("aria-expanded", "true")
    expect(first.get_by_label("Тема")).to_have_value(module["title"])
    expect(first.get_by_label("Содержание, каждый пункт с новой строки")).to_have_value("Лекция\nПрактикум")
    editor.get_by_role("button", name="Добавить модуль", exact=True).click()
    added = editor.locator("[data-module]").nth(1)
    expect(added.get_by_label("Тема")).to_be_focused()
    added.get_by_label("Часы").fill("2 ак. ч.")
    row.get_by_role("button", name="Сохранить", exact=True).click()
    expect(row.locator("[data-error]")).to_have_text("Укажите тему каждого модуля.")
    assert error_look(row.locator("[data-error]")) == ERROR_LOOK
    added.get_by_label("Тема").fill("Самостоятельная работа")
    added.get_by_label("Содержание, каждый пункт с новой строки").fill("Домашнее задание\n\n")
    added.get_by_label("Формат").fill("Самостоятельно")
    first.get_by_role("button", name="Удалить модуль", exact=True).click()
    editor.get_by_role("button", name="Добавить модуль", exact=True).click()
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth + 1")
    row.get_by_role("button", name="Сохранить", exact=True).click()
    expect(page.locator("#toast")).to_contain_text("Изменения сохранены")
    write = site[2][-1]
    assert write["path"] == "/admin/portfolio/club-1" and write["method"] == "PATCH"
    assert write["body"]["modules"] == [
        {
            "title": "Самостоятельная работа",
            "points": ["Домашнее задание"],
            "hours": "2 ак. ч.",
            "format": "Самостоятельно",
        }
    ]


def test_office_portfolio_without_trainers_points_to_directory(page, site):
    page.add_init_script("localStorage.setItem('club_admin_token','admin-qa');")
    page.goto("/admin/portfolio")
    page.get_by_role("link", name="Новая программа").click()
    expect(page.get_by_role("heading", name="Новая программа", level=1)).to_be_visible()
    form = page.locator("[data-program-editor] form")
    expect(form.get_by_role("link", name="«Спикеры и тренеры»")).to_have_attribute("href", "/admin/trainers")
    form.get_by_label("Название", exact=True).fill("Новая программа клуба")
    form.get_by_label("Продолжительность", exact=True).fill("2 дня")
    form.get_by_role("button", name="Создать программу", exact=True).click()
    expect(page).to_have_url(re.compile(r"/admin/portfolio\?id=club-new$"))
    write = site[2][-1]
    assert write["path"] == "/admin/portfolio" and write["method"] == "POST"
    assert "trainer_ids" not in write["body"] and write["body"]["capacity"] is None
    assert write["body"]["audience"] == [] and write["body"]["format"] == "online"


def test_office_trainers_list_and_delete_warning(page, site):
    site[1]["/admin/trainers"] = TRAINERS
    page.add_init_script("localStorage.setItem('club_admin_token','admin-qa');")
    page.goto("/admin/trainers")
    expect(page.get_by_role("heading", name="Анна Вымышленная", exact=True)).to_be_visible()
    expect(page.locator("article.office-record").last).to_contain_text("Справка не заполнена")
    delete = open_more(page.locator("article.office-record").first).get_by_role("button", name=DELETE_NAME)
    expect(delete).to_have_attribute("data-confirm", "Удалить «Анна Вымышленная»? Он исчезнет из всех программ.")


PROMO = {
    "id": "promo-1",
    "code": "SPRING-15",
    "percent": 15,
    "starts_on": "2026-10-01",
    "ends_on": "2026-11-30",
    "total_limit": 10,
    "per_person_limit": 1,
    "all_programs": False,
    "program_ids": ["club-1"],
    "status": "disabled",
    "note": "Весенняя акция",
    "used": 3,
}


@pytest.mark.parametrize("width", [1440, 390])
def test_office_promo_codes_list_edit_and_create_defaults(page, site, width):
    site[1]["/admin/promo-codes"] = [PROMO]
    site[1]["/admin/portfolio"] = [PORTFOLIO_PROGRAM]
    page.set_viewport_size({"width": width, "height": 900})
    page.add_init_script("localStorage.setItem('club_admin_token','admin-qa');")
    page.goto("/admin/promo-codes")
    row = page.locator("article.office-record")
    expect(row.get_by_role("heading", name="SPRING-15", exact=True)).to_be_visible()
    expect(row.locator(".office-status")).to_have_text("Отключен")
    expect(row.locator("p.office-meta").first).to_have_text(
        "15% · с 1 октября 2026 по 30 ноября 2026 · использовано: 3 из 10 · на человека: 1 · Переговоры для юристов"
    )
    expect(row.locator("p.office-meta").nth(1)).to_have_text("Весенняя акция")
    expect(open_more(row).get_by_role("button", name=DELETE_NAME)).to_have_attribute(
        "data-confirm", "Удалить промокод «SPRING-15»? В отправленных заявках код сохранится."
    )
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth + 1")
    row.get_by_text("Изменить", exact=True).click()
    programs = row.get_by_role("group", name="Программы, если не все")
    expect(programs.get_by_label("Переговоры для юристов")).to_be_checked()
    row.get_by_label("Всего использований. Пусто - без лимита").fill("")
    row.get_by_label("Все программы портфеля").check()
    row.get_by_role("button", name="Сохранить", exact=True).click()
    expect(page.locator("#toast")).to_contain_text("Изменения сохранены")
    write = site[2][-1]
    assert write["path"] == "/admin/promo-codes/promo-1" and write["method"] == "PATCH"
    assert write["body"]["total_limit"] is None and write["body"]["all_programs"] is True
    assert write["body"]["program_ids"] == ["club-1"] and write["body"]["per_person_limit"] == 1
    assert (write["body"]["percent"], write["body"]["starts_on"], write["body"]["status"]) == (
        15,
        "2026-10-01",
        "disabled",
    )
    page.locator("details.office-create summary").click()
    create = page.locator("details.office-create form")
    expect(create.get_by_label("На одного человека. Пусто - без лимита")).to_have_value("1")
    expect(create.get_by_label("Все программы портфеля")).to_be_checked()
    expect(create.get_by_label("Статус")).to_have_value("active")
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth + 1")


def test_office_promo_codes_without_programs_point_to_portfolio(page, site):
    page.add_init_script("localStorage.setItem('club_admin_token','admin-qa');")
    page.goto("/admin/promo-codes")
    page.locator("details.office-create summary").click()
    form = page.locator("details.office-create form")
    expect(form.get_by_role("link", name="«Портфель программ»")).to_have_attribute("href", "/admin/portfolio")
    form.get_by_label("Код: латиница, цифры и дефис").fill("autumn-10")
    form.get_by_label("Скидка, % (до 50)").fill("10")
    form.get_by_label("Действует с").fill("2026-11-01")
    form.get_by_label("Действует по").fill("2026-11-30")
    form.get_by_role("button", name="Создать", exact=True).click()
    expect(page.locator("#toast")).to_be_visible()
    write = site[2][-1]
    assert write["path"] == "/admin/promo-codes" and write["method"] == "POST"
    assert write["body"] == {
        "code": "autumn-10",
        "percent": 10,
        "starts_on": "2026-11-01",
        "ends_on": "2026-11-30",
        "total_limit": None,
        "per_person_limit": 1,
        "all_programs": True,
        "note": "",
        "status": "active",
    }


@pytest.mark.parametrize("width", [1440, 390])
def test_portfolio_promo_preview_and_application(page, site, width):
    page.set_viewport_size({"width": width, "height": 900})
    page.goto("/portfolio/club-one")
    form = page.locator("form[data-application]")
    quote = form.locator("[data-quote]")
    apply = form.get_by_role("button", name="Применить", exact=True)
    apply.click()
    expect(quote).to_have_text("Введите промокод.")
    form.get_by_label("Промокод", exact=True).fill("wrong-1")
    apply.click()
    expect(quote).to_have_text("Промокод не найден.")
    expect(quote).to_have_attribute("data-state", "error")
    form.get_by_label("Промокод", exact=True).fill("spring-15")
    expect(quote).to_be_hidden()
    apply.click()
    expect(quote).to_have_text(re.compile(r"^Промокод применен, скидка 15%\. Предварительная сумма 38\s250\s₽\.$"))
    expect(quote).to_have_attribute("data-state", "ok")
    sent = site[2][-1]
    assert sent["path"] == "/portfolio/club-one/quote"
    assert sent["body"] == {"applicant": "self", "promo_code": "spring-15"}
    form.get_by_label("От организации", exact=True).check()
    expect(quote).to_be_hidden()
    form.get_by_label("Для себя", exact=True).check()
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth + 1")
    form.get_by_label("ФИО", exact=True).fill("Вымышленный Заявитель")
    form.get_by_label("Телефон", exact=True).fill("+70000000000")
    form.get_by_label("Почта", exact=True).fill("applicant@example.test")
    form.get_by_label("Даю согласие на обработку персональных данных").check()
    form.get_by_label("Соглашаюсь с условиями участия").check()
    form.get_by_role("button", name="Отправить заявку", exact=True).click()
    receipt = page.locator(".portfolio-receipt")
    expect(receipt).to_contain_text("Промокод применен, скидка 15%.")
    assert site[2][-1]["body"]["promo_code"] == "spring-15"
    expect(page.locator(".portfolio-buy").get_by_role("button", name="Заявка отправлена", exact=True)).to_be_disabled()
    expect(page.locator(".portfolio-dock")).to_have_count(0)


def test_portfolio_dock_hides_over_application_form(page, site):
    page.set_viewport_size({"width": 390, "height": 800})
    page.goto("/portfolio/club-one")
    dock = page.locator(".portfolio-dock")
    expect(dock).to_be_visible()
    page.locator("#application").scroll_into_view_if_needed()
    expect(dock).to_have_class(re.compile("is-hidden"))
    expect(dock).to_be_hidden()


def test_closed_program_hides_promo_line_and_names_next_intake(page, site):
    site[1]["/portfolio/club-one"] = {**PORTFOLIO, "enrollment": "nonactual", "dates": {}}
    page.goto("/portfolio/club-one")
    panel = page.locator(".portfolio-buy")
    expect(panel).to_contain_text("Набор закрыт")
    expect(panel).not_to_contain_text("Промокод")
    expect(page.locator(".program-facts")).to_contain_text("Следующий набор")
    expect(page.locator(".program-facts")).not_to_contain_text("По мере набора")


def test_portfolio_quote_keeps_kopecks(page, site):
    site[1]["quote_total"] = 3825050
    page.goto("/portfolio/club-one")
    form = page.locator("form[data-application]")
    form.get_by_label("Промокод", exact=True).fill("spring-15")
    form.get_by_role("button", name="Применить", exact=True).click()
    expect(form.locator("[data-quote]")).to_have_text(re.compile(r"Предварительная сумма 38\s250,50\s₽\.$"))


def test_application_retry_reuses_key_only_for_same_data(page, site):
    site[1]["application_failure"] = True
    page.goto("/portfolio/club-one")
    form = page.locator("form[data-application]")
    form.get_by_label("ФИО", exact=True).fill("Вымышленный Заявитель")
    form.get_by_label("Телефон", exact=True).fill("+70000000000")
    form.get_by_label("Почта", exact=True).fill("applicant@example.test")
    form.get_by_label("Даю согласие на обработку персональных данных").check()
    form.get_by_label("Соглашаюсь с условиями участия").check()
    send = form.get_by_role("button", name="Отправить заявку", exact=True)
    keys = []
    for comment in ("", "", "Нужен договор"):
        form.get_by_label("Комментарий", exact=True).fill(comment)
        send.click()
        expect(form.locator("[data-error]")).to_have_text("Временно недоступно")
        expect(send).to_be_enabled()
        keys.append(site[2][-1]["headers"]["idempotency-key"])
    assert keys[0] == keys[1] != keys[2]
    site[1]["application_failure"] = False
    send.click()
    expect(page.locator(".portfolio-receipt")).to_be_visible()
    assert site[2][-1]["headers"]["idempotency-key"] == keys[2]
    assert page.evaluate("localStorage.getItem('club_application:/portfolio/club-one/applications')") is None


def test_portfolio_receipt_without_promo_has_no_discount_line(page, site):
    page.goto("/portfolio/club-one")
    form = page.locator("form[data-application]")
    form.get_by_label("ФИО", exact=True).fill("Вымышленный Заявитель")
    form.get_by_label("Телефон", exact=True).fill("+70000000000")
    form.get_by_label("Почта", exact=True).fill("applicant@example.test")
    form.get_by_label("Даю согласие на обработку персональных данных").check()
    form.get_by_label("Соглашаюсь с условиями участия").check()
    form.get_by_role("button", name="Отправить заявку", exact=True).click()
    receipt = page.locator(".portfolio-receipt")
    expect(receipt).to_contain_text("Заявка ALU-2026-000777 принята")
    expect(receipt).not_to_contain_text("кидк")
    expect(receipt).not_to_contain_text("Промокод")


CLUB_ORDER = {
    "id": "order-1",
    "number": "ALU-2026-000101",
    "type": "portfolio",
    "contact_fio": "Вымышленный Заявитель",
    "contact_email": "applicant@example.test",
    "contact_phone": "+70000000000",
    "status": "new",
    "payment_status": None,
    "subtotal": 13500000,
    "total_estimate": 11475000,
    "member_discount": 15,
    "discount_source": "promo",
    "promo_code": "SPRING-15",
    "office_discount": None,
    "office_reason": None,
    "organization": "ООО «Пример»",
    "participants": 3,
    "items_json": [{"title": "Переговоры для юристов", "qty": 3}],
}


def confirm_action(page, label):
    dialog = page.locator("#site-dialog")
    expect(dialog.get_by_role("button", name="Отмена", exact=True)).to_be_focused()
    question = " ".join(dialog.locator("#dialog-content").locator("h2, p").all_inner_texts())
    dialog.get_by_role("button", name=label, exact=True).click()
    expect(dialog).to_be_hidden()
    return question


def office_orders(page, site, width, *orders):
    site[1]["/admin/orders"] = {"items": list(orders), "total": len(orders)}
    page.set_viewport_size({"width": width, "height": 900})
    page.add_init_script("localStorage.setItem('club_admin_token','admin-qa');")
    page.goto("/admin/orders")
    return page.locator("article.office-record")


@pytest.mark.parametrize("width", [1440, 390])
def test_office_sets_discount_on_club_application(page, site, width):
    closed = {**CLUB_ORDER, "id": "order-2", "number": "ALU-2026-000102", "status": "done"}
    shop = {**CLUB_ORDER, "id": "order-3", "number": "ALU-2026-000103", "type": "merch"}
    rows = office_orders(page, site, width, CLUB_ORDER, closed, shop)
    row = rows.first
    expect(row.locator("h2")).to_have_text("Переговоры для юристов")
    expect(row.locator(".office-order-who")).to_have_text("ALU-2026-000101 · Вымышленный Заявитель")
    expect(row.locator(".office-order-items")).to_have_count(0)
    expect(row.locator("form[data-api$='/discount']")).to_be_hidden()
    expect(row.locator(".office-meta").first).to_contain_text("участников: 3 · промокод SPRING-15 15%")
    row.get_by_text("Изменить условия", exact=True).click()
    form = row.locator("form[data-api$='/discount']")
    expect(form.get_by_role("button", name="Сбросить", exact=True)).to_have_count(0)
    form.get_by_label("Индивидуальная скидка, %").fill("20")
    form.get_by_label("Причина скидки").fill("Корпоративный договор")
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth + 1")
    form.get_by_role("button", name="Применить скидку", exact=True).click()
    confirm_action(page, "Применить скидку")
    expect(page.locator("#toast")).to_contain_text("Изменения сохранены")
    write = site[2][-1]
    assert write["path"] == "/admin/orders/order-1/discount" and write["method"] == "PATCH"
    assert write["body"] == {"discount": 20, "reason": "Корпоративный договор"}
    expect(rows.nth(1).locator("form[data-api$='/discount']")).to_have_count(0)
    expect(rows.nth(2).locator("form[data-api$='/discount']")).to_have_count(0)


@pytest.mark.parametrize("width", [1440, 390])
def test_office_sends_requisites_and_marks_program_payment(page, site, width):
    awaiting = {
        **CLUB_ORDER,
        "id": "order-2",
        "number": "ALU-2026-000102",
        "payment_status": "awaiting",
        "transfer_sent_at": "2026-11-08T10:00:00Z",
    }
    shop = {**CLUB_ORDER, "id": "order-3", "number": "ALU-2026-000103", "type": "merch"}
    rows = office_orders(page, site, width, CLUB_ORDER, awaiting, shop)
    expect(rows.nth(1).locator(".office-meta").first).to_contain_text("реквизиты отправлены")
    expect(rows.nth(2).get_by_role("button", name=re.compile("реквизиты|Оплата получена"))).to_have_count(0)
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth + 1")
    with page.expect_response(lambda response: response.url.endswith("/api/admin/orders/order-1/transfer")):
        rows.first.get_by_role("button", name="Отправить реквизиты", exact=True).click()
        dialogs = [confirm_action(page, "Отправить реквизиты")]
    with page.expect_response(lambda response: response.url.endswith("/api/admin/orders/order-2/transfer-received")):
        rows.nth(1).get_by_role("button", name="Оплата получена", exact=True).click()
        dialogs.append(confirm_action(page, "Оплата получена"))
    assert dialogs[0].startswith("Отправить заявителю реквизиты для оплаты 114")
    assert dialogs[1].startswith("Оплата 114") and "по заявке ALU-2026-000102 поступила на счет клуба?" in dialogs[1]
    paths = [write["path"] for write in site[2] if write["method"] == "POST"]
    assert "/admin/orders/order-1/transfer" in paths and "/admin/orders/order-2/transfer-received" in paths


def test_office_order_status_saves_on_choice(page, site):
    shop = {**CLUB_ORDER, "type": "merch", "items_json": [{"title": "Худи", "qty": 1, "variant_label": "Размер M"}]}
    row = office_orders(page, site, 1440, shop).first
    expect(row.locator(".office-order-items")).to_have_text("Худи × 1 · Размер M")
    expect(row.locator("form[data-api='/admin/orders/order-1'] button")).to_have_count(0)
    with page.expect_response(lambda response: response.url.endswith("/api/admin/orders/order-1")):
        row.get_by_label("Статус", exact=True).select_option("in_progress")
    write = site[2][-1]
    assert write["method"] == "PATCH" and write["body"] == {"status": "in_progress"}


PAY_TOKEN = "A" * 43


@pytest.mark.parametrize("width", [390, 1440])
def test_program_payment_page_shows_qr_and_requisites(chromium, site, width):
    site[1]["/transfers/" + PAY_TOKEN] = {
        "number": "ALU-2026-000101",
        "program": "Переговоры для юристов",
        "paid": False,
        "transfer": {
            **TRANSFER_REPLY["transfer"],
            "amount": 11475000,
            "purpose": "Оплата участия в программе «Переговоры для юристов», заявка ALU-2026-000101",
        },
    }
    context = chromium.new_context(base_url=site[0], viewport={"width": width, "height": 900})
    context.add_init_script("localStorage.setItem('club_cookie_consent','essential');")
    page = context.new_page()
    page.goto("/pay/" + PAY_TOKEN)
    expect(page.get_by_role("heading", level=1)).to_have_text("Оплата заявки")
    expect(page.get_by_role("heading", name=re.compile(r"^Переведите 114\s750 ₽$"))).to_be_visible()
    expect(page.get_by_role("img", name="QR-код для оплаты заявки")).to_have_attribute("src", QR_SVG)
    save = page.get_by_role("link", name="Сохранить QR-код")
    expect(save).to_have_attribute("download", "ALU-2026-000101.png")
    expect(save).to_have_attribute("href", QR_PNG)
    expect(page.locator(".give-requisites dt")).to_have_text(
        ["Получатель", "Расчетный счет", "Сумма", "Назначение платежа"]
    )
    expect(page.locator('meta[name="robots"]')).to_have_attribute("content", "noindex,nofollow")
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth + 1")
    context.close()


def test_office_discount_shows_reason_and_resets(page, site):
    discounted = {**CLUB_ORDER, "office_discount": 20, "office_reason": "Корпоративный договор"}
    row = office_orders(page, site, 1440, discounted).first
    expect(row.locator(".office-meta").first).to_contain_text("индивидуальная скидка 20%")
    expect(row.locator(".office-meta").nth(1)).to_have_text(
        "Причина: Корпоративный договор · до этого промокод SPRING-15 15%"
    )
    row.get_by_text("Изменить условия", exact=True).click()
    form = row.locator("form[data-api$='/discount']")
    expect(form.get_by_label("Индивидуальная скидка, %")).to_have_value("20")
    form.get_by_role("button", name="Сбросить", exact=True).click()
    confirm_action(page, "Сбросить")
    expect(page.locator("#toast")).to_contain_text("Изменения сохранены")
    write = site[2][-1]
    assert write["path"] == "/admin/orders/order-1/discount" and write["body"] == {"discount": None}


OFFICE_COHORTS = [
    {
        "id": "cohort-1",
        "program_id": "club-1",
        "starts_on": "2026-12-01",
        "price": None,
        "capacity": 12,
        "enrollment": "actual",
        "taken": 5,
        "open": True,
    },
    {
        "id": "cohort-2",
        "program_id": "club-1",
        "starts_on": "2026-09-01",
        "price": 3900000,
        "capacity": None,
        "enrollment": "actual",
        "taken": 2,
        "open": False,
    },
    {
        "id": "cohort-3",
        "program_id": "club-9",
        "starts_on": "2027-01-15",
        "price": None,
        "capacity": None,
        "enrollment": "actual",
        "taken": 0,
        "open": True,
    },
]


@pytest.mark.parametrize("width", [1440, 390])
def test_office_cohorts_list_edit_and_create(page, site, width):
    site[1]["/admin/cohorts"] = OFFICE_COHORTS[:2]
    site[1]["/admin/portfolio"] = [PORTFOLIO_PROGRAM]
    page.set_viewport_size({"width": width, "height": 900})
    page.add_init_script("localStorage.setItem('club_admin_token','admin-qa');")
    page.goto("/admin/cohorts")
    rows = page.locator("article.office-record")
    expect(rows.first.get_by_role("heading", level=2)).to_have_text("Переговоры для юристов · старт 1 декабря 2026")
    expect(rows.first.locator(".office-status")).to_have_text("Набор открыт")
    expect(rows.first.locator(".office-status")).to_have_attribute("data-tone", "ok")
    expect(rows.nth(1).locator(".office-status")).to_have_attribute("data-tone", "neutral")
    assert tone_color(rows.first.locator(".office-status")) == tone_color(page.locator("body"), "--c-ok-text")
    expect(rows.first.locator("p.office-meta")).to_have_text("цена программы · подтверждено мест: 5 из 12")
    expect(rows.nth(1).locator(".office-status")).to_have_text("Набор закрыт")
    expect(rows.nth(1).locator("p.office-meta")).to_have_text(
        "39\u00a0000 ₽ · без лимита мест, подтверждено: 2 · старт прошел"
    )
    expect(open_more(rows.first).get_by_role("button", name=DELETE_NAME)).to_have_attribute(
        "data-confirm",
        "Удалить поток «Переговоры для юристов · старт 1 декабря 2026»? Поток с заявками удалить нельзя, вместо этого закройте набор.",
    )
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth + 1")
    rows.first.get_by_text("Изменить", exact=True).click()
    expect(rows.first.get_by_label("Программа")).to_have_value("club-1")
    rows.first.get_by_label("Цена потока, ₽. Пусто - как у программы").fill("35000")
    rows.first.get_by_role("button", name="Сохранить", exact=True).click()
    expect(page.locator("#toast")).to_contain_text("Изменения сохранены")
    write = site[2][-1]
    assert write["path"] == "/admin/cohorts/cohort-1" and write["method"] == "PATCH"
    assert write["body"] == {
        "program_id": "club-1",
        "starts_on": "2026-12-01",
        "price": 3500000,
        "capacity": 12,
        "enrollment": "actual",
    }
    page.locator("details.office-create summary").click()
    create = page.locator("details.office-create form")
    create.get_by_label("Программа").select_option("club-1")
    create.get_by_label("Старт").fill("2027-03-02")
    with page.expect_response(
        lambda response: response.url.endswith("/api/admin/cohorts") and response.request.method == "POST"
    ):
        create.get_by_role("button", name="Создать", exact=True).click()
    expect(page.locator("#toast")).to_contain_text("Изменения сохранены")
    write = site[2][-1]
    assert write["path"] == "/admin/cohorts" and write["method"] == "POST"
    assert write["body"] == {
        "program_id": "club-1",
        "starts_on": "2027-03-02",
        "price": None,
        "capacity": None,
        "enrollment": "actual",
    }
    page.goto("/admin/cohorts?status=closed")
    expect(page.locator("article.office-record")).to_have_count(1)
    expect(page.get_by_label("Статус").first).to_have_value("closed")


@pytest.mark.parametrize("width", [1440, 390])
def test_office_moves_club_application_to_another_cohort(page, site, width):
    site[1]["/admin/cohorts"] = OFFICE_COHORTS
    placed = {**CLUB_ORDER, "program_id": "club-1", "cohort_id": "cohort-1", "starts_on": "2026-12-01"}
    finished = {**placed, "id": "order-2", "number": "ALU-2026-000102", "status": "done"}
    rows = office_orders(page, site, width, placed, finished)
    row = rows.first
    expect(row.locator(".office-meta").first).to_contain_text("промокод SPRING-15 15% · старт потока 1 декабря 2026")
    row.get_by_text("Изменить условия", exact=True).click()
    form = row.locator("form[data-api$='/cohort']")
    expect(form).to_have_attribute(
        "data-confirm", "Перенести заявку в другой поток? Сумма пересчитается по цене потока, заявителю уйдет письмо."
    )
    choice = form.get_by_label("Перенести в поток")
    expect(choice.locator("option")).to_have_text(
        ["Выберите поток", "старт 1 сентября 2026 · 39\u00a0000 ₽ · набор закрыт"]
    )
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth + 1")
    choice.select_option("cohort-2")
    form.get_by_role("button", name="Перенести", exact=True).click()
    confirm_action(page, "Перенести")
    expect(page.locator("#toast")).to_contain_text("Изменения сохранены")
    write = site[2][-1]
    assert write["path"] == "/admin/orders/order-1/cohort" and write["method"] == "PATCH"
    assert write["body"] == {"cohort_id": "cohort-2"}
    expect(rows.nth(1).locator("form[data-api$='/cohort']")).to_have_count(0)


@pytest.mark.parametrize("width", [1440, 390])
def test_cabinet_names_club_application_discount(page, site, width):
    site[1]["/me/orders"] = [
        CLUB_ORDER,
        {
            **CLUB_ORDER,
            "number": "ALU-2026-000104",
            "office_discount": 20,
            "total_estimate": 10800000,
            "starts_on": "2027-02-01",
        },
    ]
    page.set_viewport_size({"width": width, "height": 900})
    page.add_init_script("localStorage.setItem('club_token','member-qa');")
    page.goto("/lk#orders")
    orders = page.locator("#orders article")
    expect(orders.first.locator("h3")).to_have_text("Переговоры для юристов")
    expect(orders.first.locator(".cabinet-order__number")).to_have_text("Заявка ALU-2026-000101")
    expect(orders.first).to_contain_text("Сумма 114 750 ₽ · участников 3 · ООО «Пример»")
    expect(orders.first).to_contain_text("Без скидки 135 000 ₽ · промокод SPRING-15 15%")
    expect(orders.nth(1)).to_contain_text("Сумма 108 000 ₽ · старт потока 1 февраля 2027 · участников 3")
    expect(orders.nth(1)).to_contain_text("Без скидки 135 000 ₽ · индивидуальная скидка 20%")
    expect(orders.first).to_contain_text("Платить на сайте не нужно.")
    expect(orders.first).not_to_contain_text("× 3")
    expect(orders.first).not_to_contain_text("скидка выпускника")
    expect(orders.first).not_to_contain_text("старт потока")
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth + 1")


def test_cabinet_overview_names_next_steps_and_friend_requests(page, site):
    alumni = {**PROFILE["alumni"], "contacts": {"email": "graduate@example.test"}}
    site[1]["/me"] = {**PROFILE, "alumni": alumni}
    site[1]["/events"] = [{**EVENT, "starts_at": "2027-03-01T12:00:00Z", "reg_url": "https://reg.example.test/a"}]
    site[1]["/me/events"] = [
        {"kind": "friend_request", "from_id": "alumni-2", "from_fio": "Вымышленная Коллега"},
        {"kind": "friend_accepted", "by_fio": "Вымышленный Друг"},
        {"kind": "podcast_expiring", "days_left": 5, "until": "2026-11-22T12:00:00Z"},
    ]
    site[1]["/me/classmates"] = [
        {"id": "alumni-3", "fio": "Вымышленный Однокурсник", "cohort": 2020, "friend_status": "incoming"},
        {"id": "alumni-4", "fio": "Вымышленная Однокурсница", "cohort": 2020, "friend_status": "pending"},
    ]
    page.add_init_script("localStorage.setItem('club_token','member-qa');")
    page.goto("/lk")
    notices = page.locator(".cabinet-notices")
    expect(notices).to_contain_text("Заявка в друзья от Вымышленная Коллега.")
    expect(notices).to_contain_text("Вымышленный Друг теперь у вас в друзьях.")
    expect(notices).to_contain_text("Подписка на подкасты закончится 22 ноября 2026.")
    expect(page.locator(".cabinet-callout")).to_contain_text("Добавьте телефон или Telegram")
    expect(page.get_by_role("link", name="Подробнее и регистрация", exact=True)).to_be_visible()
    page.locator(".cabinet-tabs").get_by_role("link", name="Однокурсники").click()
    people = page.locator(".cabinet-person")
    expect(people.first).to_contain_text("Выпуск 2020")
    expect(people.first.get_by_role("button")).to_have_text("Принять заявку в друзья")
    expect(people.nth(1).get_by_role("button")).to_have_text("Отменить заявку в друзья")


def test_cabinet_pending_review_names_what_opens(page, site):
    alumni = {**PROFILE["alumni"], "verification_status": "pending"}
    site[1]["/me"] = {**PROFILE, "alumni": alumni}
    page.add_init_script("localStorage.setItem('club_token','member-qa');")
    page.goto("/lk")
    expect(page.locator(".cabinet-status")).to_contain_text(
        "Мы проверяем статус выпускника. О решении напишем на почту."
    )


def test_profile_uploads_photo_on_choice_and_names_interest_limit(page, site):
    alumni = {**PROFILE["alumni"], "verification_status": "verified", "interests": []}
    site[1]["/me"] = {**PROFILE, "alumni": alumni}
    page.add_init_script("localStorage.setItem('club_token','member-qa');")
    page.goto("/lk/profile")
    photo = page.locator("form.profile-avatar")
    expect(photo.locator(".cabinet-avatar")).to_be_visible()
    expect(photo.get_by_text("Загрузить фото", exact=True)).to_be_visible()
    expect(photo.locator("button")).to_have_count(0)
    with page.expect_request("**/api/me/avatar") as sent:
        photo.locator("input[type=file]").set_input_files(
            {"name": "photo.png", "mimeType": "image/png", "buffer": PHOTO_PNG}
        )
    assert sent.value.method == "POST"
    page.wait_for_load_state("networkidle")
    form = page.locator('form[data-api="/me/profile"]')
    fieldset = form.locator("fieldset[data-max-interests]")
    limit = int(fieldset.get_attribute("data-max-interests"))
    expect(fieldset.locator("legend")).to_have_text(f"Интересы в праве · до {limit}")
    boxes = fieldset.locator("input[name=interests]")
    for index in range(limit):
        boxes.nth(index).check()
    boxes.nth(limit).click()
    expect(boxes.nth(limit)).not_to_be_checked()
    expect(fieldset.locator("[data-interest-limit]")).to_have_text(f"Можно выбрать не больше {limit} интересов.")
    expect(form.get_by_label("Телефон", exact=True)).to_have_attribute("autocomplete", "tel")
    heading = page.locator("main h1").bounding_box()
    assert heading["height"] <= 64


def test_cart_prefills_member_contacts(page, site):
    alumni = {**PROFILE["alumni"], "contacts": {"email": "graduate@example.test", "phone": "+70000000001"}}
    site[1]["/me"] = {**PROFILE, "alumni": alumni}
    page.add_init_script("localStorage.setItem('club_token','member-qa');")
    page.goto("/merch/" + PRODUCT["slug"])
    page.get_by_role("button", name="В корзину", exact=True).click()
    page.goto("/cart")
    form = page.locator("form[data-checkout]")
    expect(form.get_by_label("ФИО", exact=True)).to_have_value(alumni["fio"])
    expect(form.get_by_label("Почта", exact=True)).to_have_value("graduate@example.test")
    expect(form.get_by_label("Телефон", exact=True)).to_have_value("+70000000001")


PODCAST_ORDER = {
    **CLUB_ORDER,
    "number": "ALU-2026-000105",
    "type": "podcast",
    "subtotal": 499900,
    "total_estimate": 499900,
    "member_discount": 0,
    "discount_source": None,
    "promo_code": None,
    "organization": None,
    "participants": None,
    "fulfillment": "pickup",
    "items_json": [{"title": "Подписка на подкаст клуба на 12 месяцев", "qty": 1}],
}


@pytest.mark.parametrize("enabled", [False, True])
def test_cabinet_podcast_order_skips_pickup_and_waits_for_payments(page, site, enabled):
    site[1]["/me/orders"] = [PODCAST_ORDER]
    site[1]["/payments/config"] = {"enabled": enabled}
    page.add_init_script("localStorage.setItem('club_token','member-qa');")
    page.goto("/lk#orders")
    order = page.locator("#orders article").first
    expect(order.locator("h3")).to_have_text("Подписка на подкаст клуба на 12 месяцев")
    expect(order).to_contain_text("Сумма 4 999 ₽")
    expect(order).not_to_contain_text("самовывоз")
    expect(order).not_to_contain_text("До скидки")
    expect(order).not_to_contain_text("× 1")
    pay = order.get_by_role("button", name="Получить ссылку на оплату", exact=True)
    if enabled:
        expect(pay).to_be_visible()
    else:
        expect(pay).to_have_count(0)
        expect(order.locator(".cabinet-order__next")).to_have_text("Мы свяжемся с вами, чтобы подтвердить детали.")


@pytest.mark.parametrize("width", [1440, 390])
def test_club_program_without_price_waits_for_agreement(page, site, width):
    unpriced = {**PORTFOLIO, "price": 0}
    site[1].update(
        {
            "/portfolio": [unpriced],
            "/portfolio/club-one": unpriced,
            "quote_total": 0,
            "application_total": 0,
            "/me/orders": [{**CLUB_ORDER, "subtotal": 0, "total_estimate": 0}],
        }
    )
    page.set_viewport_size({"width": width, "height": 900})
    page.goto("/portfolio")
    expect(page.locator(".site-catalog-card .site-price")).to_have_text("Стоимость уточняется")
    page.goto("/portfolio/club-one")
    expect(page.locator("aside.site-panel .lux-price")).to_have_text("Стоимость уточняется")
    form = page.locator("form[data-application]")
    form.get_by_label("Промокод", exact=True).fill("spring-15")
    form.get_by_role("button", name="Применить", exact=True).click()
    expect(form.locator("[data-quote]")).to_have_text("Промокод применен, скидка 15%. Стоимость уточняется.")
    form.get_by_label("ФИО", exact=True).fill("Вымышленный Заявитель")
    form.get_by_label("Телефон", exact=True).fill("+70000000000")
    form.get_by_label("Почта", exact=True).fill("applicant@example.test")
    form.get_by_label("Даю согласие на обработку персональных данных").check()
    form.get_by_label("Соглашаюсь с условиями участия").check()
    form.get_by_role("button", name="Отправить заявку", exact=True).click()
    expect(page.locator(".portfolio-receipt")).to_contain_text("Участников 1 · стоимость уточняется")
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth + 1")
    page.add_init_script("localStorage.setItem('club_token','member-qa');")
    page.goto("/lk#orders")
    order = page.locator("#orders article").first
    expect(order).to_contain_text("Стоимость уточняется · участников 3")
    expect(order.locator(".cabinet-chip").nth(1)).to_have_text("Не оплачено")
    expect(order).to_contain_text("Без скидки стоимость уточняется · промокод SPRING-15 15%")


def test_portfolio_cards_line_up_with_and_without_cover(page, site):
    cover = {**PORTFOLIO, "cover": "0c7dfa32-12e5-4ba0-801b-97148917eb22"}
    site[1]["/portfolio"] = [cover, {**PORTFOLIO, "id": "club-2", "slug": "club-two"}, {**cover, "slug": "club-3"}]
    site[1]["/portfolio"].append({**PORTFOLIO, "id": "club-4", "slug": "club-four", "enrollment": "nonactual"})
    page.route("**/api/media/**", lambda route: route.fulfill(status=404, body=""))
    page.goto("/portfolio")
    cards = page.locator(".program-card")
    media = [cards.nth(index).locator(".site-card-media").bounding_box() for index in range(4)]
    status = [cards.nth(index).locator(".program-status").bounding_box() for index in range(4)]
    assert abs(media[1]["height"] - media[0]["height"]) < 1 and abs(status[1]["y"] - status[0]["y"]) < 1
    assert media[3]["height"] < media[0]["height"] / 2
    colors = [
        cards.nth(index).locator(".program-status").evaluate("node => getComputedStyle(node).color") for index in (0, 3)
    ]
    assert colors[0] != colors[1]


@pytest.mark.parametrize("width", [1440, 390])
def test_portfolio_pages_fit_and_save_to_reading_list(page, width):
    page.set_viewport_size({"width": width, "height": 900})
    page.goto("/portfolio")
    card = page.locator(".site-catalog-card")
    expect(card).to_have_count(1)
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth + 1")
    card.get_by_role("link", name="Подробнее о программе «" + PORTFOLIO["title"] + "»").click()
    expect(page.get_by_role("heading", name=PORTFOLIO["title"], level=1)).to_be_visible()
    expect(page.get_by_role("heading", name="Тренер", exact=True)).to_be_visible()
    expect(page.locator(".portfolio-hero")).to_contain_text("Мест в группе")
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth + 1")
    page.wait_for_load_state("load")
    page.locator("aside.site-panel").get_by_role("button", name="Сохранить", exact=True).click()
    expect(page.locator("aside.site-panel").get_by_role("button", name="Сохранить", exact=True)).to_have_attribute(
        "aria-pressed", "true"
    )
    page.goto("/saved")
    page.get_by_label("Тип материала", exact=True).select_option("portfolio")
    saved = page.locator("[data-reading-list='saved']")
    expect(saved.get_by_role("link", name=PORTFOLIO["title"], exact=True)).to_have_attribute(
        "href", "/portfolio/club-one"
    )
    recent = page.locator("[data-reading-list='recent']")
    expect(recent.get_by_role("link", name=PORTFOLIO["title"], exact=True)).to_be_visible()


@pytest.mark.parametrize("width", [1440, 390])
def test_portfolio_application_from_organization(page, site, width):
    page.set_viewport_size({"width": width, "height": 900})
    page.goto("/portfolio/club-one")
    page.locator("aside.site-panel").get_by_role("link", name="Оставить заявку", exact=True).click()
    form = page.locator("form[data-application]")
    expect(form.get_by_label("Организация", exact=True)).to_be_hidden()
    note = form.get_by_text("Договор с организацией оформим отдельно.", exact=True)
    expect(note).to_be_hidden()
    form.get_by_label("ФИО", exact=True).fill("Вымышленный Заявитель")
    form.get_by_label("Телефон", exact=True).fill("+70000000000")
    form.get_by_label("Почта", exact=True).fill("applicant@example.test")
    form.get_by_label("От организации", exact=True).check()
    expect(note).to_be_visible()
    form.get_by_label("Организация", exact=True).fill("ООО «Пример»")
    form.get_by_label("Число участников", exact=True).fill("3")
    form.get_by_label("Даю согласие на обработку персональных данных").check()
    form.get_by_label("Соглашаюсь с условиями участия").check()
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth + 1")
    form.get_by_role("button", name="Отправить заявку", exact=True).click()
    receipt = page.locator(".portfolio-receipt")
    expect(receipt).to_contain_text("Заявка ALU-2026-000777 принята")
    expect(receipt).to_contain_text("Участников 3")
    write = site[2][-1]
    assert write["path"] == "/portfolio/club-one/applications" and write["headers"]["idempotency-key"]
    assert write["body"] == {
        "contact_fio": "Вымышленный Заявитель",
        "contact_phone": "+70000000000",
        "contact_email": "applicant@example.test",
        "applicant": "organization",
        "organization": "ООО «Пример»",
        "participants": 3,
        "comment": "",
        "promo_code": "",
        "consent_pdn": True,
        "consent_terms": True,
        "website": "",
        "captcha": {"salt": CAPTCHA_SALT, "number": 7, "signature": "f" * 64},
    }


@pytest.mark.parametrize("width", [1440, 390])
def test_portfolio_application_goes_to_chosen_cohort(page, site, width):
    site[1]["/portfolio"] = [
        {**PORTFOLIO, "cohorts": [{"starts_on": row["starts_on"], "price": row["price"]} for row in COHORTS]}
    ]
    site[1]["/portfolio/club-one"] = {**PORTFOLIO, "cohorts": COHORTS}
    page.set_viewport_size({"width": width, "height": 900})
    page.goto("/portfolio")
    card = page.locator(".site-catalog-card")
    expect(card).to_contain_text("1 декабря 2026")
    expect(card.locator(".site-price")).to_have_text("от 39\u00a0000 ₽")
    page.goto("/portfolio/club-one")
    facts = page.locator(".portfolio-hero .program-facts")
    expect(facts).to_contain_text(re.compile(r"Потоки\s*1 декабря 2026, 1 февраля 2027"))
    expect(page.locator("aside.site-panel .lux-price")).to_have_text("от 39\u00a0000 ₽")
    expect(facts).not_to_contain_text("Мест в группе")
    form = page.locator("form[data-application]")
    cohorts = form.get_by_role("group", name="Поток")
    expect(cohorts.get_by_role("radio")).to_have_count(2)
    expect(cohorts).to_contain_text("мест нет, мы свяжемся, если место освободится")
    expect(page.get_by_text("Мест нет. Заявку можно оставить")).to_have_count(0)
    form.get_by_label("ФИО", exact=True).fill("Вымышленный Заявитель")
    form.get_by_label("Телефон", exact=True).fill("+70000000000")
    form.get_by_label("Почта", exact=True).fill("applicant@example.test")
    form.get_by_label("Даю согласие на обработку персональных данных").check()
    form.get_by_label("Соглашаюсь с условиями участия").check()
    form.get_by_role("button", name="Отправить заявку", exact=True).click()
    assert not [write for write in site[2] if write["path"].endswith("/applications")]
    cohorts.get_by_text("Старт 1 февраля 2027").click()
    form.get_by_label("Промокод", exact=True).fill("spring-15")
    form.get_by_role("button", name="Применить", exact=True).click()
    expect(form.locator("[data-quote]")).to_contain_text("Промокод применен")
    assert site[2][-1]["body"]["cohort_id"] == "cohort-2"
    cohorts.get_by_text("Старт 1 декабря 2026").click()
    expect(form.locator("[data-quote]")).to_be_hidden()
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth + 1")
    form.get_by_role("button", name="Отправить заявку", exact=True).click()
    expect(page.locator(".portfolio-receipt")).to_contain_text("Старт потока 1 декабря 2026")
    assert site[2][-1]["body"]["cohort_id"] == "cohort-1"


def test_portfolio_application_for_self_skips_organization(page, site):
    page.goto("/portfolio/club-one")
    form = page.locator("form[data-application]")
    form.get_by_label("ФИО", exact=True).fill("Вымышленный Заявитель")
    form.get_by_label("Телефон", exact=True).fill("+70000000000")
    form.get_by_label("Почта", exact=True).fill("applicant@example.test")
    form.get_by_label("От организации", exact=True).check()
    form.get_by_label("Для себя", exact=True).check()
    form.get_by_label("Даю согласие на обработку персональных данных").check()
    form.get_by_label("Соглашаюсь с условиями участия").check()
    form.get_by_role("button", name="Отправить заявку", exact=True).click()
    expect(page.locator(".portfolio-receipt")).to_contain_text("Участников 1")
    body = site[2][-1]["body"]
    assert body["applicant"] == "self" and "organization" not in body and "participants" not in body


def test_portfolio_application_requires_both_consents(page, site):
    page.goto("/portfolio/club-one")
    form = page.locator("form[data-application]")
    form.get_by_label("ФИО", exact=True).fill("Вымышленный Заявитель")
    form.get_by_label("Телефон", exact=True).fill("+70000000000")
    form.get_by_label("Почта", exact=True).fill("applicant@example.test")
    form.get_by_label("Даю согласие на обработку персональных данных").check()
    form.get_by_role("button", name="Отправить заявку", exact=True).click()
    expect(page.locator(".portfolio-receipt")).to_have_count(0)
    assert not any(write["path"].endswith("/applications") for write in site[2])


@pytest.mark.parametrize("width", [390, 1440])
def test_give_form_checks_amount_and_opens_payment(chromium, site, width):
    context = chromium.new_context(base_url=site[0], viewport={"width": width, "height": 900})
    context.add_init_script("localStorage.setItem('club_cookie_consent','essential');")
    page = context.new_page()
    page.route(
        "https://pay.example.test/**",
        lambda route: route.fulfill(body="<title>Оплата</title>", content_type="text/html"),
    )
    page.goto("/give")
    form = page.locator("[data-give-form]")
    expect(form.get_by_role("radio", name=re.compile("Каждый месяц"))).to_be_disabled()
    form.get_by_role("radio", name=re.compile(r"^5\s000$")).check()
    expect(form.locator("[data-give-label]")).to_have_text(re.compile(r"^5\s000 ₽$"))
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth + 1")
    other = form.get_by_label("Другая сумма, ₽")
    other.fill("50")
    form.get_by_label("Почта").fill("donor@example.test")
    form.get_by_role("checkbox", name=re.compile("условия оферты")).check()
    form.get_by_role("checkbox", name=re.compile("согласие на обработку")).check()
    form.get_by_role("button", name=re.compile("^Пожертвовать")).click()
    expect(form.get_by_role("alert")).to_have_text(re.compile(r"^Сумма пожертвования от 100 до 500\s000 ₽\.$"))
    assert not [write for write in site[2] if write["path"] == "/donations"]
    other.fill("2 500")
    expect(form.locator("[data-give-label]")).to_have_text(re.compile(r"^2\s500 ₽$"))
    expect(form.get_by_role("alert")).to_be_hidden()
    form.get_by_role("button", name=re.compile("^Пожертвовать")).click()
    page.wait_for_url(DONATION_PAYMENT)
    [sent] = [write["body"] for write in site[2] if write["path"] == "/donations"]
    assert (sent["amount"], sent["email"], sent["name"]) == (2500, "donor@example.test", "")
    assert sent["consent_offer"] is True and sent["consent_pdn"] is True and sent["website"] == ""
    assert sent["captcha"]["number"] == 7 and "period" not in sent and sent["method"] == "card"
    context.close()


SITE_CAMPAIGN = {
    "slug": "intensive",
    "title": "Искусство влияния",
    "subtitle": "Имидж, речь, аудитория",
    "lede": "Клуб собирает средства на оснащение аудитории.",
    "date_text": "Дата уточняется",
    "time_text": "10:00-17:00",
    "place_text": "Москва",
    "duration_text": "6 часов",
    "goal_title": "Оснащение аудитории",
    "goal_text": "Рассказ о цели.",
    "goal_amount": 150000000,
    "raised": 41200000,
    "percent": 27,
    "invite_threshold": 1500000,
    "amounts": [500000, 1500000, 3000000, 5000000],
    "about": "Однодневный интенсив.",
    "highlights": [{"value": "6", "label": "часов практики"}],
    "modules": [
        {"title": "Сильное выступление", "time": "10:00-11:30", "note": "Структура", "points": ["Цель"]},
        {"title": "Самопрезентация", "time": "11:45-12:35", "note": "Минута о себе", "points": ["Формула"]},
    ],
    "results": ["Строить выступление"],
    "steps": [{"title": "Пожертвование", "text": "Любая сумма."}],
    "faq": [{"question": "Это плата за участие?", "answer": "Нет."}],
    "note": "Участие в интенсиве бесплатное.",
    "speakers": [],
}


LONG_HIGHLIGHTS = [
    {"value": "80 %", "label": "практика"},
    {"value": "15 человек", "label": "группа"},
    {"value": "100 %", "label": "эффективность"},
    {"value": "круглосуточно", "label": "поддержка"},
]
HIGHLIGHT_BOXES = """() => [...document.querySelectorAll('.camp-numbers li')].map(card => {
  const value = card.querySelector('b');
  const inner = card.getBoundingClientRect().right - parseFloat(getComputedStyle(card).paddingRight);
  return {
    text: value.textContent,
    fits: value.scrollWidth <= value.clientWidth + 1 && value.getBoundingClientRect().right <= inner + 1,
    size: parseFloat(getComputedStyle(value).fontSize),
    lines: Math.round(value.getBoundingClientRect().height / parseFloat(getComputedStyle(value).fontSize)),
  };
})"""


@pytest.mark.parametrize(("width", "lines"), [(390, 2), (807, 1), (1440, 1)])
def test_campaign_numbers_stay_inside_their_cards(chromium, site, width, lines):
    site[1]["/campaigns/intensive"] = {**SITE_CAMPAIGN, "about": "О встрече", "highlights": LONG_HIGHLIGHTS}
    context = chromium.new_context(base_url=site[0], viewport={"width": width, "height": 900})
    context.add_init_script("localStorage.setItem('club_cookie_consent','essential');")
    page = context.new_page()
    page.goto("/give/intensive")
    page.locator(".camp-numbers").scroll_into_view_if_needed()
    boxes = page.evaluate(HIGHLIGHT_BOXES)
    assert [box["text"] for box in boxes] == [item["value"] for item in LONG_HIGHLIGHTS]
    assert all(box["fits"] for box in boxes), boxes
    assert max(box["lines"] for box in boxes) <= lines
    assert boxes[0]["size"] > boxes[1]["size"] >= boxes[3]["size"]
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth + 1")
    context.close()


@pytest.mark.parametrize("width", [390, 1440])
def test_campaign_page_requires_gift_confirmation_and_sends_campaign(chromium, site, width):
    site[1]["/campaigns/intensive"] = SITE_CAMPAIGN
    context = chromium.new_context(base_url=site[0], viewport={"width": width, "height": 900})
    context.add_init_script("localStorage.setItem('club_cookie_consent','essential');")
    page = context.new_page()
    errors = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    page.route(
        "https://pay.example.test/**",
        lambda route: route.fulfill(body="<title>Оплата</title>", content_type="text/html"),
    )
    page.goto("/give/intensive")
    expect(page.get_by_role("heading", level=1)).to_have_text("Искусство влияния")
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth + 1")
    fill = page.locator(".camp-meter__track:visible span").first
    assert fill.evaluate("node => Math.round(100 * node.offsetWidth / node.parentElement.offsetWidth)") == 27
    page.get_by_role("link", name="Поддержать сбор").click()
    form = page.locator("[data-give-form]")
    expect(form).to_be_in_viewport()
    expect(form.locator("[data-give-label]")).to_have_text(re.compile(r"^15\s000 ₽$"))
    second = page.locator(".camp-day__item").nth(1)
    expect(second.locator("ul")).to_be_hidden()
    second.locator("summary").click()
    expect(second.locator("ul")).to_be_visible()
    form.get_by_label("Почта").fill("donor@example.test")
    form.get_by_role("checkbox", name=re.compile("условия оферты")).check()
    form.get_by_role("checkbox", name=re.compile("согласие на обработку")).check()
    form.get_by_role("button", name=re.compile("^Пожертвовать")).click()
    assert not [write for write in site[2] if write["path"] == "/donations"]
    form.get_by_role("checkbox", name=re.compile("пожертвование безвозмездно")).check()
    form.get_by_role("button", name=re.compile("^Пожертвовать")).click()
    page.wait_for_url(DONATION_PAYMENT)
    [sent] = [write["body"] for write in site[2] if write["path"] == "/donations"]
    assert (sent["amount"], sent["campaign"], sent["consent_gift"]) == (15000, "intensive", True)
    assert sent["consent_offer"] is True and sent["consent_pdn"] is True and sent["method"] == "card"
    assert errors == []
    context.close()


@pytest.mark.parametrize("width", [390, 1440])
def test_home_campaign_block_leads_to_campaign_page(page, site, width):
    teaser = {key: SITE_CAMPAIGN.get(key) for key in ("slug", "title", "subtitle", "lede", "date_text", "place_text")}
    site[1]["/campaigns/current"] = {"campaign": teaser | {"goal_amount": 150000000, "raised": 41200000, "percent": 27}}
    site[1]["/campaigns/intensive"] = SITE_CAMPAIGN
    page.set_viewport_size({"width": width, "height": 900})
    page.goto("/")
    block = page.locator(".camp-teaser")
    expect(block.get_by_role("heading", level=2)).to_have_text("Искусство влияния")
    expect(block.get_by_role("progressbar")).to_have_attribute("aria-valuenow", "27")
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth + 1")
    block.get_by_role("link", name="Подробнее о сборе").click()
    expect(page).to_have_url(re.compile(r"/give/intensive$"))
    expect(page.get_by_role("heading", level=1)).to_have_text("Искусство влияния")


def test_home_has_no_campaign_block_without_campaign(page, site):
    page.goto("/")
    expect(page.locator("#join-steps")).to_be_attached()
    expect(page.locator(".camp-teaser")).to_have_count(0)


def test_plain_give_form_sends_no_campaign(page, site):
    page.route(
        "https://pay.example.test/**",
        lambda route: route.fulfill(body="<title>Оплата</title>", content_type="text/html"),
    )
    page.goto("/give")
    form = page.locator("[data-give-form]")
    form.get_by_label("Почта").fill("donor@example.test")
    form.get_by_role("checkbox", name=re.compile("условия оферты")).check()
    form.get_by_role("checkbox", name=re.compile("согласие на обработку")).check()
    form.get_by_role("button", name=re.compile("^Пожертвовать")).click()
    page.wait_for_url(DONATION_PAYMENT)
    [sent] = [write["body"] for write in site[2] if write["path"] == "/donations"]
    assert "campaign" not in sent and "consent_gift" not in sent


@pytest.mark.parametrize("width", [390, 1440])
def test_give_transfer_shows_qr_requisites_and_saves_code(chromium, site, width):
    site[1]["/donations/config"] = {"enabled": True, "card": True, "transfer": True, "min": 100, "max": 500000}
    site[1]["donation_reply"] = TRANSFER_REPLY
    context = chromium.new_context(base_url=site[0], viewport={"width": width, "height": 900})
    context.add_init_script("localStorage.setItem('club_cookie_consent','essential');")
    page = context.new_page()
    page.goto("/give")
    form = page.locator("[data-give-form]")
    expect(form.locator('[data-give-hint="card"]')).to_be_visible()
    form.get_by_role("radio", name="По QR-коду").check()
    expect(form.locator('[data-give-hint="transfer"]')).to_be_visible()
    expect(form.locator('[data-give-hint="card"]')).to_be_hidden()
    form.get_by_label("Почта").fill("donor@example.test")
    form.get_by_role("checkbox", name=re.compile("условия оферты")).check()
    form.get_by_role("checkbox", name=re.compile("согласие на обработку")).check()
    form.get_by_role("button", name=re.compile("^Пожертвовать")).click()
    block = page.locator("[data-give-transfer]")
    expect(block).to_be_focused()
    expect(form).to_be_hidden()
    expect(block.get_by_role("heading", name=re.compile(r"^Переведите 3\s000 ₽$"))).to_be_visible()
    expect(block.get_by_role("img", name="QR-код для перевода пожертвования")).to_have_attribute("src", QR_SVG)
    save = block.get_by_role("link", name="Сохранить QR-код")
    expect(save).to_have_attribute("href", QR_PNG)
    expect(save).to_have_attribute("download", "DON-2026-000002.png")
    expect(block.locator("dt")).to_have_text(["Получатель", "Расчетный счет", "Сумма", "Назначение платежа"])
    expect(block.locator("dd > span").nth(1)).to_have_text("40703810000000000006")
    expect(block.locator("dd > span").last).to_have_text(TRANSFER_REPLY["transfer"]["purpose"])
    expect(block.get_by_role("button", name="Скопировать: Сумма", exact=True)).to_be_visible()
    assert block.bounding_box()["y"] >= 0
    expect(block.locator("[data-transfer-number]")).to_have_text("DON-2026-000002")
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth + 1")
    [sent] = [write["body"] for write in site[2] if write["path"] == "/donations"]
    assert (sent["method"], sent["amount"]) == ("transfer", 3000)
    context.close()


def test_give_transfer_rejects_reply_without_data_image(chromium, site):
    site[1]["/donations/config"] = {"enabled": True, "card": False, "transfer": True, "min": 100, "max": 500000}
    site[1]["donation_reply"] = {
        "number": "DON-2026-000003",
        "transfer": {**TRANSFER_REPLY["transfer"], "qr_svg": "https://evil.example.test/qr.svg"},
    }
    context = chromium.new_context(base_url=site[0], viewport={"width": 390, "height": 900})
    context.add_init_script("localStorage.setItem('club_cookie_consent','essential');")
    page = context.new_page()
    page.goto("/give")
    form = page.locator("[data-give-form]")
    expect(form.get_by_role("radio", name="По QR-коду")).to_have_count(0)
    expect(form.locator('[data-give-hint="transfer"]')).to_be_visible()
    form.get_by_label("Почта").fill("donor@example.test")
    form.get_by_role("checkbox", name=re.compile("условия оферты")).check()
    form.get_by_role("checkbox", name=re.compile("согласие на обработку")).check()
    form.get_by_role("button", name=re.compile("^Пожертвовать")).click()
    expect(form.get_by_role("alert")).to_have_text("Не удалось получить реквизиты для перевода. Попробуйте позже.")
    expect(page.locator("[data-give-transfer]")).to_be_hidden()
    [sent] = [write["body"] for write in site[2] if write["path"] == "/donations"]
    assert sent["method"] == "transfer"
    context.close()


OFFICE_CAMPAIGN = {
    "id": "camp-1",
    "slug": "intensive",
    "status": "draft",
    "title": "Искусство влияния",
    "goal_amount": 150000000,
    "extra_amount": 0,
    "invite_threshold": 1500000,
    "amounts": [500000, 1500000],
    "modules": [
        {"title": "Сильное выступление", "time": "10:00-11:30", "note": "Структура", "points": ["Цель"]},
        {"title": "Обед 60 минут", "time": None, "note": None, "points": []},
    ],
    "faq": [{"question": "Это плата за участие?", "answer": "Нет."}],
    "highlights": [],
    "steps": [],
    "results": [],
    "trainer_ids": [],
    "raised": 0,
    "percent": 0,
}


UPLOADED_PHOTO = "8b6f2d4e-1c3a-4f5b-9d7e-2a1b3c4d5e6f"
PHOTO_PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg=="
)


def test_office_campaign_editor_adds_a_new_person_with_photo(page, site):
    site[1]["/admin/trainers"] = TRAINERS
    site[1]["/admin/campaigns"] = [{**OFFICE_CAMPAIGN, "trainer_ids": [], "trainer_roles": {}}]
    page.add_init_script("localStorage.setItem('club_admin_token','admin-qa');")
    page.goto("/admin/campaigns?id=camp-1")
    people = page.locator("[data-program-editor]").get_by_role("group", name="Спикеры, тренеры и ведущие")
    people.get_by_text("Добавить нового", exact=True).click()
    adding = people.locator("[data-new-person]")
    adding.get_by_label("Фото").set_input_files(
        {"name": "big.png", "mimeType": "image/png", "buffer": b"0" * 6_000_000}
    )
    expect(page.locator("#toast-error")).to_contain_text("Фото больше 5 МБ")
    adding.get_by_label("Фото").set_input_files({"name": "doc.pdf", "mimeType": "application/pdf", "buffer": b"%PDF"})
    expect(page.locator("#toast-error")).to_contain_text("JPEG, PNG или WebP")
    adding.get_by_role("button", name="Добавить", exact=True).click()
    expect(page.locator("#toast-error")).to_contain_text("Укажите ФИО")
    adding.get_by_label("ФИО").fill("Дарья Новая")
    adding.get_by_label("Описание").fill("Ведущая интенсива")
    adding.get_by_label("Фото").set_input_files({"name": "photo.png", "mimeType": "image/png", "buffer": PHOTO_PNG})
    expect(adding.locator("[data-image-preview]")).to_be_visible()
    adding.get_by_role("button", name="Добавить", exact=True).click()
    expect(page.locator("#toast")).to_contain_text("«Дарья Новая» добавлен в список")
    expect(page.locator("#toast-error")).to_be_hidden()
    expect(people.get_by_label("Дарья Новая", exact=True)).to_be_checked()
    people.get_by_label("Роль: Дарья Новая").select_option("host")
    expect(adding.get_by_label("ФИО")).to_have_value("")
    created = [write for write in site[2] if write["path"] in ("/admin/media", "/admin/trainers")]
    assert [write["path"] for write in created] == ["/admin/media", "/admin/trainers"]
    assert created[1]["body"] == {
        "fio": "Дарья Новая",
        "bio": "Ведущая интенсива",
        "photo": UPLOADED_PHOTO,
        "status": "published",
    }
    page.locator("[data-program-editor]").get_by_role("button", name="Сохранить", exact=True).click()
    expect(page.locator("#toast")).to_contain_text("Изменения сохранены")
    body = site[2][-1]["body"]
    assert (body["trainer_ids"], body["trainer_roles"]) == (["trainer-new"], {"trainer-new": "host"})


def test_office_trainer_photo_is_uploaded_as_a_file(page, site):
    site[1]["/admin/trainers"] = TRAINERS
    page.add_init_script("localStorage.setItem('club_admin_token','admin-qa');")
    page.goto("/admin/trainers")
    page.locator(".office-create summary").click()
    form = page.locator(".office-create form")
    form.get_by_label("ФИО", exact=True).fill("Евгений Новый")
    form.get_by_label("Фото").set_input_files({"name": "photo.png", "mimeType": "image/png", "buffer": PHOTO_PNG})
    expect(form.locator("[data-image-preview]")).to_be_visible()
    expect(form.locator("input[name='photo']")).to_have_value(UPLOADED_PHOTO)


def test_office_campaign_editor_saves_a_role_for_each_person(page, site):
    site[1]["/admin/trainers"] = TRAINERS
    site[1]["/admin/campaigns"] = [{**OFFICE_CAMPAIGN, "trainer_ids": [], "trainer_roles": {}}]
    page.add_init_script("localStorage.setItem('club_admin_token','admin-qa');")
    page.goto("/admin/campaigns?id=camp-1")
    people = page.locator("[data-program-editor]").get_by_role("group", name="Спикеры, тренеры и ведущие")
    role = people.get_by_label("Роль: Анна Вымышленная")
    expect(role).to_be_disabled()
    people.get_by_label("Анна Вымышленная", exact=True).check()
    expect(role).to_be_enabled()
    role.select_option("host")
    page.locator("[data-program-editor]").get_by_role("button", name="Сохранить", exact=True).click()
    expect(page.locator("#toast")).to_contain_text("Изменения сохранены")
    body = site[2][-1]["body"]
    assert (body["trainer_ids"], body["trainer_roles"]) == (["trainer-a"], {"trainer-a": "host"})


def test_office_campaign_editor_saves_amounts_and_lists(page, site):
    site[1]["/admin/trainers"] = TRAINERS
    site[1]["/admin/campaigns"] = [OFFICE_CAMPAIGN]
    page.add_init_script("localStorage.setItem('club_admin_token','admin-qa');")
    page.goto("/admin/campaigns?id=camp-1")
    root = page.locator("[data-program-editor]")
    day = root.get_by_role("group", name="Программа по блокам")
    expect(day.locator("[data-modules-total]")).to_have_text("Блоков: 2")
    expect(day.locator(".office-module__meta").first).to_have_text("10:00-11:30")
    faq = root.get_by_role("group", name="Вопросы и ответы")
    faq.get_by_role("button", name="Добавить вопрос").click()
    added = faq.locator("[data-module]").nth(1)
    added.get_by_label("Вопрос", exact=True).fill("Можно пожертвовать меньше?")
    added.get_by_label("Ответ", exact=True).fill("Да, от 100 ₽.")
    expect(added.locator(".office-module__title")).to_have_text("Можно пожертвовать меньше?")
    expect(faq.locator("[data-modules-total]")).to_have_text("Вопросов: 2")
    numbers = root.get_by_role("group", name="Цифры")
    numbers.get_by_role("button", name="Добавить цифру").click()
    numbers.get_by_label("Число или короткое значение").fill("6")
    numbers.get_by_label("Подпись").fill("часов практики")
    expect(numbers.locator(".office-module__meta")).to_have_text("часов практики")
    root.get_by_label("Сумма цели, ₽").fill("2000000.50")
    root.get_by_label("Суммы в форме, ₽, каждая с новой строки").fill("5 000\n15000\n30000,5")
    root.get_by_label("Статус").select_option("published")
    expect(root.locator("[data-program-state]")).to_have_text("Есть несохраненные изменения")
    root.get_by_role("button", name="Сохранить", exact=True).click()
    expect(page.locator("#toast")).to_contain_text("Изменения сохранены")
    write = site[2][-1]
    assert (write["path"], write["method"]) == ("/admin/campaigns/camp-1", "PATCH")
    body = write["body"]
    assert (body["goal_amount"], body["amounts"], body["status"]) == (
        200000050,
        [500000, 1500000, 3000050],
        "published",
    )
    assert body["faq"] == [
        {"question": "Это плата за участие?", "answer": "Нет."},
        {"question": "Можно пожертвовать меньше?", "answer": "Да, от 100 ₽."},
    ]
    assert body["highlights"] == [{"value": "6", "label": "часов практики"}]
    assert body["modules"] == [
        {"title": "Сильное выступление", "time": "10:00-11:30", "note": "Структура", "points": ["Цель"]},
        {"title": "Обед 60 минут", "time": None, "note": None, "points": []},
    ]
    assert (body["steps"], body["results"], body["trainer_ids"]) == ([], [], [])


@pytest.mark.parametrize("width", [390, 1440])
def test_office_sends_campaign_invitation_after_confirmation(page, site, width):
    site[1]["/admin/trainers"] = TRAINERS
    site[1]["/admin/campaigns"] = [OFFICE_CAMPAIGN]
    site[1]["/admin/campaigns/camp-1/donors"] = {
        "threshold": 1500000,
        "letter_ready": True,
        "items": [
            {
                "number": "DON-2026-000011",
                "name": "Вымышленный Даритель",
                "email": "donor@example.test",
                "amount": 1500000,
                "paid_at": "2026-11-05T10:05:00Z",
                "invited_at": None,
            }
        ],
    }
    page.set_viewport_size({"width": width, "height": 900})
    page.add_init_script("localStorage.setItem('club_admin_token','admin-qa');")
    page.goto("/admin/campaigns?id=camp-1")
    block = page.locator("#campaign-invitations")
    expect(block).to_contain_text("DON-2026-000011 · donor@example.test")
    target = "/api/admin/campaigns/camp-1/donors/DON-2026-000011/invite"
    with page.expect_response(lambda response: response.url.endswith(target)):
        block.get_by_role("button", name="Отправить приглашение", exact=True).click()
        dialogs = [confirm_action(page, "Отправить приглашение")]
    assert dialogs == ["Отправить приглашение на donor@example.test? Письмо уйдет один раз."]
    write = site[2][-1]
    assert (write["path"], write["method"]) == ("/admin/campaigns/camp-1/donors/DON-2026-000011/invite", "POST")
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth + 1")


def test_office_campaign_editor_reports_wrong_amounts_and_unnamed_rows(page, site):
    site[1]["/admin/trainers"] = TRAINERS
    site[1]["/admin/campaigns"] = [OFFICE_CAMPAIGN]
    page.add_init_script("localStorage.setItem('club_admin_token','admin-qa');")
    page.goto("/admin/campaigns?id=camp-1")
    root = page.locator("[data-program-editor]")
    writes = len(site[2])
    root.get_by_label("Суммы в форме, ₽, каждая с новой строки").fill("пять тысяч")
    root.get_by_role("button", name="Сохранить", exact=True).click()
    expect(root.locator("[data-error]")).to_have_text("Суммы пишутся числами, каждая с новой строки.")
    root.get_by_label("Суммы в форме, ₽, каждая с новой строки").fill("5000")
    steps = root.get_by_role("group", name="Шаги")
    steps.get_by_role("button", name="Добавить шаг").click()
    steps.get_by_label("Описание").fill("Текст без названия")
    root.get_by_role("button", name="Сохранить", exact=True).click()
    expect(root.locator("[data-error]")).to_have_text("Укажите название каждого шага.")
    assert len(site[2]) == writes


def test_office_course_module_removal_moves_focus_to_next(page, site):
    modules = [
        {"title": "Введение", "points": [], "hours": None, "format": None},
        {"title": "Итоги", "points": [], "hours": None, "format": None},
    ]
    site[1]["/admin/trainers"] = TRAINERS
    site[1]["/admin/portfolio"] = [{**PORTFOLIO_PROGRAM, "modules": modules}]
    page.add_init_script("localStorage.setItem('club_admin_token','admin-qa');")
    page.goto("/admin/portfolio?id=club-1")
    editor = page.locator("[data-program-editor]").get_by_role("group", name="Программа курса")
    first = editor.locator("[data-module]").first
    first.locator('[data-action="module-toggle"]').click()
    first.locator('[data-action="module-remove"]').click()
    expect(editor.locator(".office-module__title")).to_have_text(["Итоги"])
    expect(editor.locator('[data-action="module-toggle"]')).to_be_focused()
    expect(editor.locator("[data-modules-status]")).to_have_text("Удалено: «Введение».")
    editor.locator("[data-module]").first.locator('[data-action="module-toggle"]').click()
    editor.locator('[data-action="module-remove"]').click()
    expect(editor.locator('[data-action="module-add"]')).to_be_focused()


@pytest.mark.parametrize("size", [(390, 844), (812, 375), (1000, 800)])
def test_office_editor_bars_stay_clear_of_panel_chrome(page, site, size):
    site[1]["/admin/trainers"] = TRAINERS
    site[1]["/admin/portfolio"] = [PORTFOLIO_PROGRAM]
    page.set_viewport_size({"width": size[0], "height": size[1]})
    page.add_init_script("localStorage.setItem('club_admin_token','admin-qa');")
    page.goto("/admin/portfolio?id=club-1")
    if size[0] <= 900:
        expect(page.locator("[data-program-editor][data-editor-ready]")).to_have_count(1)
        page.wait_for_load_state("networkidle")
        page.evaluate("document.documentElement.scrollTop = 1600")
        page.wait_for_function("() => scrollY > 1000")
        assert page.evaluate(
            "() => { const bar = document.querySelector('.office-sidebar').getBoundingClientRect();"
            " const nav = document.querySelector('.program-editor__nav').getBoundingClientRect();"
            " return scrollY > 1000 && Math.abs(nav.top - Math.max(bar.bottom, 0)) <= 1; }"
        )
        assert (
            page.locator(".program-editor__nav a").first.evaluate("node => node.getBoundingClientRect().height") >= 44
        )
    else:
        box = page.get_by_role("button", name="Выйти", exact=True).bounding_box()
        hit = page.evaluate(
            "([x, y]) => document.elementFromPoint(x, y)?.closest('button')?.getAttribute('aria-label')",
            [box["x"] + box["width"] / 2, box["y"] + box["height"] / 2],
        )
        assert hit == "Выйти"
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth + 1")


def test_office_course_modules_reorder_and_count_hours(page, site):
    modules = [
        {"title": "Введение", "points": [], "hours": "0,5 ак. ч.", "format": "Лекция"},
        {"title": "Практикум", "points": ["Кейс"], "hours": "2 ак. ч.", "format": None},
        {"title": "Итоги", "points": [], "hours": None, "format": "Обсуждение"},
    ]
    site[1]["/admin/trainers"] = TRAINERS
    site[1]["/admin/portfolio"] = [{**PORTFOLIO_PROGRAM, "modules": modules}]
    page.add_init_script("localStorage.setItem('club_admin_token','admin-qa');")
    page.goto("/admin/portfolio?id=club-1")
    row = page.locator("[data-program-editor]")
    editor = row.get_by_role("group", name="Программа курса")
    total = editor.locator("[data-modules-total]")
    expect(total).to_have_text("Модулей: 3 · часов: 2,5 · часы указаны не у всех модулей")
    titles = editor.locator(".office-module__title")
    expect(titles).to_have_text(["Введение", "Практикум", "Итоги"])
    expect(editor.get_by_role("button", name="Поднять «Введение»")).to_be_disabled()
    expect(editor.get_by_role("button", name="Опустить «Итоги»")).to_be_disabled()
    editor.get_by_role("button", name="Поднять «Итоги»").click()
    expect(titles).to_have_text(["Введение", "Итоги", "Практикум"])
    expect(editor.get_by_role("button", name="Поднять «Итоги»")).to_be_focused()
    expect(editor.locator("[data-modules-status]")).to_have_text("«Итоги»: место 2 из 3.")
    editor.get_by_role("button", name="Поднять «Итоги»").click()
    expect(titles).to_have_text(["Итоги", "Введение", "Практикум"])
    expect(editor.get_by_role("button", name="Опустить «Итоги»")).to_be_focused()
    editor.get_by_role("button", name="Опустить «Итоги»").click()
    expect(titles).to_have_text(["Введение", "Итоги", "Практикум"])
    last = editor.locator("[data-module]").nth(1)
    last.locator('[data-action="module-toggle"]').click()
    last.get_by_label("Часы").fill("1 ак. ч.")
    last.get_by_label("Тема").fill("Итоги и рефлексия")
    expect(last.locator(".office-module__title")).to_have_text("Итоги и рефлексия")
    expect(last.locator(".office-module__meta")).to_have_text("1 ак. ч. · Обсуждение")
    expect(total).to_have_text("Модулей: 3 · часов: 3,5")
    row.get_by_label("Цена, ₽").fill("12345.67")
    row.get_by_role("button", name="Сохранить", exact=True).click()
    expect(page.locator("#toast")).to_contain_text("Изменения сохранены")
    write = site[2][-1]
    assert [module["title"] for module in write["body"]["modules"]] == ["Введение", "Итоги и рефлексия", "Практикум"]
    assert write["body"]["modules"][1]["hours"] == "1 ак. ч." and write["body"]["price"] == 1234567


@pytest.mark.parametrize("width", [1440, 390])
def test_office_program_editor_previews_card_and_marks_changes(page, site, width):
    site[1]["/admin/trainers"] = TRAINERS
    site[1]["/admin/portfolio"] = [PORTFOLIO_PROGRAM]
    page.set_viewport_size({"width": width, "height": 900})
    page.add_init_script("localStorage.setItem('club_admin_token','admin-qa');")
    page.goto("/admin/portfolio?id=club-1")
    editor = page.locator("[data-program-editor]")
    preview = editor.locator("[data-program-preview]")
    state = editor.locator("[data-program-state]")
    expect(editor.get_by_role("navigation", name="Блоки программы").get_by_role("link")).to_have_text(
        ["Основное", "Описание", "Программа курса", "Публикация"]
    )
    expect(preview.locator('[data-preview="title"]')).to_have_text("Переговоры для юристов")
    expect(state).to_have_text("Изменений нет")
    editor.get_by_label("Название", exact=True).fill("Переговоры для юристов компаний")
    editor.get_by_label("Цена, ₽").fill("30000")
    editor.get_by_label("Набор").select_option("nonactual")
    expect(preview.locator('[data-preview="title"]')).to_have_text("Переговоры для юристов компаний")
    expect(preview.locator('[data-preview="price"]')).to_have_text(re.compile(r"^30\s000\s₽$"))
    expect(preview.locator('[data-preview="enrollment"]')).to_have_text("Набор закрыт")
    expect(state).to_have_text("Есть несохраненные изменения")
    assert tone_color(state) == tone_color(page.locator("body"), "--c-status-text")
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth + 1")
    save = editor.get_by_role("button", name="Сохранить", exact=True)
    expect(save).to_be_in_viewport()
    save.click()
    expect(page.locator("#toast")).to_contain_text("Изменения сохранены")
    write = site[2][-1]
    assert write["path"] == "/admin/portfolio/club-1" and write["method"] == "PATCH"
    assert write["body"]["title"] == "Переговоры для юристов компаний" and write["body"]["price"] == 3000000
    assert write["body"]["enrollment"] == "nonactual"


def test_office_program_editor_deletes_and_returns_to_list(page, site):
    site[1]["/admin/portfolio"] = [PORTFOLIO_PROGRAM]
    page.add_init_script("localStorage.setItem('club_admin_token','admin-qa');")
    page.goto("/admin/portfolio?id=club-1")
    page.get_by_role("button", name="Удалить программу", exact=True).click()
    confirm_action(page, "Удалить программу")
    expect(page).to_have_url(re.compile(r"/admin/portfolio$"))
    write = site[2][-1]
    assert write["path"] == "/admin/portfolio/club-1" and write["method"] == "DELETE"


@pytest.mark.parametrize("width", [1440, 390])
def test_office_program_list_shows_cards_with_key_facts(page, site, width):
    draft = {
        **PORTFOLIO_PROGRAM,
        "id": "club-2",
        "slug": "club-2",
        "title": "Медиация",
        "status": "draft",
        "price": 0,
        "trainer_ids": [],
    }
    site[1]["/admin/trainers"] = TRAINERS
    site[1]["/admin/portfolio"] = [{**PORTFOLIO_PROGRAM, "modules": [{"title": "День 1"}, {"title": "День 2"}]}, draft]
    page.set_viewport_size({"width": width, "height": 900})
    page.add_init_script("localStorage.setItem('club_admin_token','admin-qa');")
    page.goto("/admin/portfolio")
    cards = page.locator("article.office-program")
    expect(cards).to_have_count(2)
    published, unpublished = cards.nth(0), cards.nth(1)
    expect(published.get_by_role("heading", level=2)).to_have_text("Переговоры для юристов")
    expect(published.locator(".office-program__facts dd")).to_have_text(
        ["Смешанный", "6 недель", re.compile(r"^45\s000\s₽$"), "2"]
    )
    expect(published.get_by_role("link", name="На сайте ↗")).to_have_attribute("href", "/portfolio/club-1")
    expect(unpublished.locator(".office-program__facts dd").nth(2)).to_have_text("Стоимость уточняется")
    expect(unpublished.get_by_role("link", name="На сайте ↗")).to_have_count(0)
    expect(unpublished.locator(".office-meta")).to_have_text("Тренеры не выбраны")
    expect(page.get_by_role("link", name="Новая программа")).to_have_attribute("href", "/admin/portfolio?id=new")
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth + 1")


@pytest.mark.parametrize("width", [390, 1440])
def test_audit_log_speaks_in_words_and_filters_on_server(page, site, width):
    entry = {
        "id": "a2",
        "event": "order.created",
        "actor": "web",
        "subject": "order:ALU-1",
        "detail": {"total": 4500000},
        "created_at": "2026-11-18T11:00:00Z",
    }
    site[1]["/admin/audit"] = {
        "items": [entry],
        "total": 120,
        "page": 1,
        "limit": 50,
        "staff": [{"actor": "admin:1", "label": "staff@example.test"}],
        "events": ["news.delete", "order.created", "support.read"],
    }
    page.set_viewport_size({"width": width, "height": 900})
    page.add_init_script("localStorage.setItem('club_admin_token','admin-qa');")
    page.goto("/admin/audit")
    rows = page.locator("article.site-audit")
    expect(rows).to_have_count(1)
    expect(rows.first.locator("strong")).to_have_text("Новая заявка")
    expect(rows.first.locator("pre")).to_be_hidden()
    rows.first.get_by_text("Подробности", exact=True).click()
    expect(rows.first.locator("pre")).to_contain_text("4500000")
    expect(page.locator("[data-office-count]")).to_have_text("Показано: 1 из 120")
    expect(page.get_by_role("link", name="Следующая страница →")).to_have_attribute("href", "?page=2")
    filters = page.locator("form.site-filters")
    if width < 641:
        filters.get_by_role("button", name=re.compile("^Фильтры")).click()
    filters.get_by_label("Действие", exact=True).select_option(label="Новость удалена")
    filters.get_by_label("Сотрудник", exact=True).select_option(label="staff@example.test")
    filters.get_by_role("button", name="Показать", exact=True).click()
    expect(page).to_have_url(re.compile(r"event=news\.delete&actor=admin%3A1"))
    expect(page.get_by_role("link", name="Сбросить", exact=True)).to_have_attribute("href", "/admin/audit")
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth + 1")


def test_product_price_is_entered_in_rubles(page, site):
    site[1]["/admin/products"] = [{**PRODUCT, "price": 420000, "stock": 5, "variants_json": [], "images": []}]
    page.add_init_script("localStorage.setItem('club_admin_token','admin-qa');")
    page.goto("/admin/products")
    row = page.locator(".office-record").first
    row.get_by_text("Изменить", exact=True).click()
    price = row.get_by_label("Цена, ₽", exact=True)
    expect(price).to_have_value("4200")
    price.fill("4500.5")
    with page.expect_response("**/api/admin/products/" + PRODUCT["id"]):
        row.get_by_role("button", name="Сохранить", exact=True).click()
    assert site[2][-1]["body"]["price"] == 450050


@pytest.mark.parametrize("width", [1440, 390])
def test_product_variants_are_edited_as_rows(page, site, width):
    variant = {"sku": "HOODIE-M", "size": "M", "color": "черный", "stock": 2}
    site[1]["/admin/products"] = [{**PRODUCT, "stock": 0, "variants_json": [variant], "images": []}]
    page.set_viewport_size({"width": width, "height": 900})
    page.add_init_script("localStorage.setItem('club_admin_token','admin-qa');")
    page.goto("/admin/products")
    row = page.locator(".office-record").first
    row.get_by_text("Изменить", exact=True).click()
    editor = row.get_by_role("group", name="Размеры, цвета и остатки")
    expect(editor.locator("[data-modules-total]")).to_have_text("Вариантов: 1")
    expect(editor.locator(".office-module__title")).to_have_text("HOODIE-M")
    expect(editor.locator(".office-module__meta")).to_have_text("M · черный")
    editor.get_by_role("button", name="Добавить вариант", exact=True).click()
    added = editor.locator("[data-module]").nth(1)
    added.get_by_label("Артикул", exact=True).fill("HOODIE-L")
    added.get_by_label("Размер", exact=True).fill("L")
    added.get_by_label("Остаток, шт.", exact=True).fill("4")
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth + 1")
    with page.expect_response("**/api/admin/products/" + PRODUCT["id"]):
        row.get_by_role("button", name="Сохранить", exact=True).click()
    assert site[2][-1]["body"]["variants_json"] == [
        variant,
        {"sku": "HOODIE-L", "size": "L", "color": None, "stock": 4},
    ]


def test_office_filters_fold_behind_button_on_phone(page, site):
    page.set_viewport_size({"width": 390, "height": 800})
    page.add_init_script("localStorage.setItem('club_admin_token','admin-qa');")
    page.goto("/admin/orders?status=new")
    filters = page.locator("form.site-filters")
    toggle = filters.get_by_role("button", name="Фильтры · 1", exact=True)
    expect(toggle).to_have_attribute("aria-expanded", "false")
    expect(filters.get_by_label("Поиск")).to_be_visible()
    expect(filters.locator("select[name=status]")).to_be_hidden()
    toggle.click()
    expect(toggle).to_have_attribute("aria-expanded", "true")
    expect(filters.locator("select[name=status]")).to_be_visible()
    page.set_viewport_size({"width": 1440, "height": 900})
    expect(toggle).to_be_hidden()


PERSON_CARD = """selector => [...document.querySelectorAll(selector)].map(card => {
  const photo = card.querySelector('img, .camp-speakers__photo, .portfolio-trainer__initials');
  return { photo: photo.getBoundingClientRect().width, card: card.getBoundingClientRect().width, list: card.parentElement.getBoundingClientRect().width };
})"""


@pytest.mark.parametrize("width", [390, 1440])
def test_trainer_and_speaker_cards_show_large_photo_one_per_row(page, site, width):
    photo = "/assets/teachers/avakyan-elena-georgievna.jpg"
    trainer = {"id": "trainer-1", "fio": "Анна Ведущая", "photo": photo, "bio": "Практик переговоров."}
    site[1]["/portfolio/club-one"] = {**PORTFOLIO, "trainers": [trainer, {**trainer, "id": "trainer-2", "photo": ""}]}
    speaker = {"fio": "Вера Спикер", "bio": "Адвокат.", "photo": photo, "role": "speaker"}
    site[1]["/campaigns/intensive"] = {**SITE_CAMPAIGN, "speakers": [speaker, {**speaker, "photo": ""}]}
    page.set_viewport_size({"width": width, "height": 900})
    for path, selector in (("/portfolio/club-one", ".portfolio-trainer"), ("/give/intensive", ".camp-speakers li")):
        page.goto(path)
        page.locator(selector).first.scroll_into_view_if_needed()
        cards = page.evaluate(PERSON_CARD, selector)
        assert len(cards) == 2 and all(card["photo"] == pytest.approx(120, abs=1) for card in cards), cards
        assert all(card["card"] == pytest.approx(card["list"], abs=1) for card in cards), cards
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth + 1")


@pytest.mark.parametrize("width", [390, 1440])
def test_office_text_fields_format_with_buttons_and_tab(page, site, width):
    page.set_viewport_size({"width": width, "height": 900})
    page.add_init_script("localStorage.setItem('club_admin_token','admin-qa');")
    page.goto("/admin/news")
    page.locator(".office-create > summary").click()
    field = page.locator(".office-create [data-format-field]").filter(has=page.get_by_label("Текст", exact=True))
    area = field.get_by_label("Текст", exact=True)
    area.fill("Важно")
    area.evaluate("node => node.setSelectionRange(0, node.value.length)")
    field.get_by_role("button", name="Жирный").click()
    expect(area).to_have_value("**Важно**")
    area.fill("Первый\nВторой")
    area.evaluate("node => node.setSelectionRange(0, node.value.length)")
    field.get_by_role("button", name="Маркированный список").click()
    expect(area).to_have_value("- Первый\n- Второй")
    area.evaluate("node => { const start = node.value.indexOf('- Второй'); node.setSelectionRange(start, start); }")
    page.keyboard.press("Tab")
    expect(area).to_have_value("- Первый\n    - Второй")
    expect(area).to_be_focused()
    page.keyboard.press("Shift+Tab")
    expect(area).to_have_value("- Первый\n- Второй")
    area.fill("Абзац")
    area.press("Tab")
    expect(area).not_to_be_focused()
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth + 1")


@pytest.mark.parametrize("width", [390, 1440])
def test_campaign_goal_sits_above_two_column_donation_form(chromium, site, width):
    site[1]["/campaigns/intensive"] = SITE_CAMPAIGN
    context = chromium.new_context(base_url=site[0], viewport={"width": width, "height": 900})
    context.add_init_script("localStorage.setItem('club_cookie_consent','essential');")
    page = context.new_page()
    page.goto("/give/intensive#camp-support")
    goal = page.locator(".camp-goal").bounding_box()
    form = page.locator("[data-give-form]").bounding_box()
    expect(page.locator(".camp-support .camp-panel-head__goal")).to_be_hidden()
    sums = page.locator(".give-seg--sums").bounding_box()
    email = page.get_by_label("Почта").bounding_box()
    assert goal["y"] + goal["height"] <= form["y"] and abs(goal["width"] - form["width"]) <= 1
    if width > 900:
        name = page.get_by_label("Имя, необязательно").bounding_box()
        head = page.locator(".camp-panel-head").bounding_box()
        assert email["y"] < sums["y"] and sums["x"] + sums["width"] <= email["x"]
        assert abs(name["y"] - head["y"]) <= 40
    else:
        assert sums["y"] + sums["height"] <= email["y"]
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth + 1")
    context.close()


@pytest.mark.parametrize("motion", ["no-preference", "reduce"])
@pytest.mark.parametrize("width", [390, 1440])
def test_join_steps_form_one_plate_with_arrows(chromium, site, width, motion):
    context = chromium.new_context(base_url=site[0], viewport={"width": width, "height": 900}, reduced_motion=motion)
    context.add_init_script("localStorage.setItem('club_cookie_consent','essential');")
    page = context.new_page()
    page.goto("/")
    steps = page.locator(".lux-steps")
    steps.scroll_into_view_if_needed()
    expect(page.locator(".lux-step__line")).to_have_count(2)
    line = page.locator(".lux-step__line").first
    drawn = "node => getComputedStyle(node).scale === 'none'"
    if motion == "reduce":
        assert line.evaluate(drawn)
    else:
        assert line.evaluate("node => getComputedStyle(node).transitionProperty") == "scale"
        expect(steps).to_have_class(re.compile(r"\bis-in\b"))
        page.wait_for_function(drawn, arg=line.element_handle())
        page.wait_for_function("node => getComputedStyle(node).transform === 'none'", arg=steps.element_handle())
    marks = [page.locator(".lux-step__num").nth(index).bounding_box() for index in range(3)]
    if width > 760:
        assert abs(marks[0]["y"] - marks[2]["y"]) <= 1 and marks[0]["x"] < marks[1]["x"] < marks[2]["x"]
    else:
        assert abs(marks[0]["x"] - marks[2]["x"]) <= 1 and marks[0]["y"] < marks[1]["y"] < marks[2]["y"]
    expect(page.locator(".lux-step__mark").first).to_have_attribute("aria-hidden", "true")
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth + 1")
    context.close()


HOME_SPECS = [
    {"key": key, "title": key != "campaign", "lede": key in ("join", "trainings", "events", "give")}
    for key in ("goals", "join", "campaign", "trainings", "dpo", "events", "people", "read", "give")
]
HOME_LAYOUT = [
    {"key": spec["key"], "visible": spec["key"] != "read", "title": None, "lede": None} for spec in HOME_SPECS
]


@pytest.mark.parametrize("width", [390, 1440])
def test_office_arranges_home_sections(page, site, width):
    site[1]["/admin/pages/home"] = {
        "blocks": {"cta": {"title": "Старый заголовок"}},
        "sections": HOME_LAYOUT,
        "section_specs": HOME_SPECS,
    }
    page.set_viewport_size({"width": width, "height": 900})
    page.add_init_script("localStorage.setItem('club_admin_token','admin-qa');")
    page.goto("/admin/pages")
    editor = page.get_by_role("group", name="Разделы главной")
    expect(editor.locator("[data-module]")).to_have_count(len(HOME_SPECS))
    editor.get_by_role("button", name="Поднять «Люди»").click()
    expect(editor.get_by_role("button", name="Поднять «Люди»")).to_be_focused()
    rows = editor.locator("[data-module]")
    expect(rows.nth(5)).to_contain_text("Люди")
    goals = rows.nth(0)
    goals.locator('[data-action="module-toggle"]').click()
    goals.get_by_label("Показывать на главной").uncheck()
    join = rows.nth(1)
    join.locator('[data-action="module-toggle"]').click()
    expect(join.get_by_label("Заголовок")).to_have_value("Старый заголовок")
    trainings = rows.nth(3)
    trainings.locator('[data-action="module-toggle"]').click()
    trainings.get_by_label("Заголовок").fill("Наши тренинги.")
    trainings.get_by_label("Вводный текст").fill("Короткие практические курсы.")
    expect(rows.nth(2).get_by_label("Заголовок")).to_have_count(0)
    page.locator('form[data-api="/admin/pages/home"]').get_by_role("button", name="Сохранить").click()
    expect(page.locator("#toast")).to_contain_text("Изменения сохранены")
    write = site[2][-1]
    sections = write["body"]["sections"]
    assert write["path"] == "/admin/pages/home" and [item["key"] for item in sections][5:7] == ["people", "events"]
    assert sections[0] == {"key": "goals", "visible": False, "title": None}
    assert sections[1]["title"] == "Старый заголовок" and write["body"]["cta"]["title"] == ""
    assert sections[3] == {
        "key": "trainings",
        "visible": True,
        "title": "Наши тренинги.",
        "lede": "Короткие практические курсы.",
    }
    assert sections[2] == {"key": "campaign", "visible": True}
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth + 1")


@pytest.mark.parametrize(
    ("path", "section_id"),
    [
        ("/me/orders", "orders"),
        ("/me/ledger", "points"),
        ("/me/events", "club-overview"),
        ("/me/classmates", "community"),
    ],
)
def test_me_shortcuts_open_matching_cabinet_tab(chromium, site, path, section_id):
    context, page = header_page(
        chromium, site, {"width": 1440, "height": 900}, "localStorage.setItem('club_token','member-qa');"
    )
    page.goto(path)
    expect(page).to_have_url(re.compile(rf"/lk#{section_id}$"))
    expect(page.locator(f"#{section_id}")).to_be_visible()
    expect(page.locator(f'.cabinet-tabs a[href="#{section_id}"]')).to_have_attribute("aria-current", "true")
    context.close()


def test_staff_sees_office_link_in_header_and_phone_menu(chromium, site):
    context, page = header_page(chromium, site, {"width": 1440, "height": 900})
    expect(page.locator(".club-header__nav [data-office-only]")).to_be_hidden()
    context.close()

    context, page = header_page(
        chromium, site, {"width": 1440, "height": 900}, "localStorage.setItem('club_admin_token','admin-qa');"
    )
    office_link = page.locator(".club-header__nav [data-office-only]")
    expect(office_link).to_be_visible()
    expect(office_link).to_have_attribute("href", "/admin")
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth + 1")
    context.close()

    context, page = header_page(
        chromium, site, {"width": 390, "height": 844}, "localStorage.setItem('club_admin_token','admin-qa');"
    )
    page.locator(".club-header__burger").click()
    phone_link = page.locator("#club-menu [data-office-only]")
    expect(phone_link).to_be_visible()
    expect(phone_link).to_have_attribute("href", "/admin")
    context.close()


def test_closed_registration_phone_menu_shows_cabinet_for_member(chromium, site):
    site[1]["/auth/registration"] = {"enabled": False}
    context = chromium.new_context(base_url=site[0], viewport={"width": 390, "height": 844}, reduced_motion="reduce")
    context.add_init_script(
        "localStorage.setItem('club_cookie_consent','essential');localStorage.setItem('club_token','member-qa');"
    )
    page = context.new_page()
    page.goto("/news")
    page.locator(".club-header__burger").click()
    member_link = page.locator("#club-menu [data-member-link]")
    expect(member_link).to_be_visible()
    expect(member_link).to_have_text("Кабинет")
    expect(member_link).to_have_attribute("href", "/lk")
    context.close()


def test_office_active_items_use_white_fill_and_vision_keeps_logout_on_screen(chromium, site):
    context = chromium.new_context(base_url=site[0], viewport={"width": 1440, "height": 900}, reduced_motion="reduce")
    context.add_init_script("localStorage.setItem('club_admin_token','admin-qa');")
    page = context.new_page()
    page.goto("/admin/news")
    active = page.locator(".office-nav-group a[aria-current]")
    expect(active).to_be_visible()
    colors = active.evaluate("node => [getComputedStyle(node).backgroundColor, getComputedStyle(node).color]")
    assert colors == ["rgb(245, 245, 247)", "rgb(0, 0, 0)"], colors

    for zoom in ("1", "1.2", "1.4"):
        page.evaluate(
            f"localStorage.setItem('club_vision', JSON.stringify({{on:true,zoom:{zoom},scheme:'bw',noimg:false,serif:false,spacing:false}}));"
        )
        page.reload()
        expect(page.locator("#vision")).to_be_visible()
        box = page.locator('[data-action="logout-office"]').bounding_box()
        assert box and box["y"] + box["height"] <= 901, (zoom, box)
    context.close()


def test_campaign_editor_shows_text_style_warning_after_save(page, site):
    site[1]["/admin/campaigns"] = [
        {
            "id": "camp-1",
            "slug": "intensive",
            "status": "draft",
            "title": "Интенсив",
            "goal_amount": 1000000,
            "extra_amount": 0,
            "invite_threshold": 0,
            "amounts": [],
            "raised": 0,
            "percent": 0,
            "trainer_ids": [],
            "trainer_roles": {},
        }
    ]
    site[1]["/admin/trainers"] = []
    site[1]["/admin/campaigns/camp-1/donors"] = {"items": [], "threshold": 0, "letter_ready": False}
    page.set_viewport_size({"width": 1440, "height": 900})
    page.add_init_script("localStorage.setItem('club_admin_token','admin-qa');")
    page.route(
        "**/api/admin/campaigns/camp-1",
        lambda route: (
            route.fulfill(
                status=200,
                content_type="application/json",
                body='{"ok":true,"warnings":["Сбор сохранен, но в текстах есть нарушения правила «Тексты»: длинное или среднее тире."]}',
            )
            if route.request.method == "PATCH"
            else route.continue_()
        ),
    )
    page.goto("/admin/campaigns?id=camp-1")
    active_block = page.locator(".program-editor__nav a[aria-current]").first
    expect(active_block).to_be_visible()
    colors = active_block.evaluate("node => [getComputedStyle(node).backgroundColor, getComputedStyle(node).color]")
    assert colors == ["rgb(245, 245, 247)", "rgb(0, 0, 0)"], colors
    page.locator('#campaign-form input[name="title"]').fill("Интенсив клуба")
    page.locator("#campaign-form").get_by_role("button", name="Сохранить").click()
    warning = page.locator("[data-style-warning]")
    expect(warning).to_be_visible()
    expect(warning).to_contain_text("длинное или среднее тире")


def test_home_goals_stack_left_with_plain_numbers_and_larger_type(chromium, site):
    context = chromium.new_context(base_url=site[0], viewport={"width": 1440, "height": 900}, reduced_motion="reduce")
    context.add_init_script("localStorage.setItem('club_cookie_consent','essential');")
    page = context.new_page()
    page.goto("/")
    head = page.locator(".lux-about__head").bounding_box()
    goals = page.locator(".lux-goals").bounding_box()
    assert head and goals
    assert goals["y"] >= head["y"] + head["height"] - 1
    assert abs(goals["x"] - head["x"]) <= 2
    size = page.locator(".lux-goals li").first.evaluate("node => parseFloat(getComputedStyle(node).fontSize)")
    assert size >= 20, size
    marker = page.locator(".lux-goals li").first.evaluate("node => getComputedStyle(node, '::before').content")
    assert "decimal-leading-zero" not in marker and "01" not in marker, marker
    context.close()


def test_p0_vision_dialogs_consent_cart_and_campaign_cascade(chromium, site):
    site[1]["/campaigns/intensive"] = SITE_CAMPAIGN
    context = chromium.new_context(base_url=site[0], viewport={"width": 390, "height": 844}, reduced_motion="reduce")
    context.add_init_script("localStorage.setItem('club_cookie_consent','essential');")
    page = context.new_page()
    page.goto("/portfolio/club-one")
    consent = page.locator(".portfolio-application .site-consent").first
    box_input = consent.locator("input").bounding_box()
    box_span = consent.locator("span").bounding_box()
    assert box_input and box_span and box_span["x"] > box_input["x"] + box_input["width"]
    page.goto("/give/intensive")
    day_border = page.locator("details.camp-day__body").first.evaluate("node => getComputedStyle(node).borderTopWidth")
    faq_pad = page.locator(".camp-faq details").first.evaluate("node => getComputedStyle(node).paddingTop")
    assert day_border == "0px" and faq_pad == "0px", (day_border, faq_pad)
    page.set_viewport_size({"width": 1440, "height": 900})
    page.goto("/")
    badge = page.locator(".club-header__cart .club-header__count")
    assert badge.evaluate("node => getComputedStyle(node).display") == "none"
    page.evaluate("document.documentElement.classList.add('vis'); document.documentElement.dataset.visScheme = 'bw';")
    page.locator(".club-header__tools a[href='/search']").click()
    dialog_bg = page.locator("#search-dialog").evaluate("node => getComputedStyle(node).backgroundColor")
    assert dialog_bg == "rgb(255, 255, 255)", dialog_bg
    context.close()


def test_p1_layout_typography_dialogs_saved_and_give_submit(chromium, site):
    site[1]["/campaigns/intensive"] = {
        **SITE_CAMPAIGN,
        "highlights": [
            {"value": "100", "label": "участников"},
            {"value": "5", "label": "лекций"},
            {"value": "1", "label": "день"},
        ],
    }
    site[1]["/events"] = [{**EVENT, "id": "ev-future", "slug": "future-meeting", "starts_at": "2027-06-15T18:00:00Z"}]
    context = chromium.new_context(base_url=site[0], viewport={"width": 390, "height": 844}, reduced_motion="reduce")
    context.add_init_script("localStorage.setItem('club_cookie_consent','essential');")
    page = context.new_page()

    page.goto("/news")
    h1_size = page.locator("main h1").evaluate("node => parseFloat(getComputedStyle(node).fontSize)")
    assert abs(h1_size - 32.0) <= 0.5, h1_size

    page.goto("/saved")
    expect(page.locator("[data-reading-filters]")).to_be_hidden()
    expect(page.locator("[data-action='clear-reading']")).to_be_hidden()

    page.goto("/events/future-meeting")
    ics_deco = page.locator(".site-event .site-actions a[download]").first.evaluate(
        "node => getComputedStyle(node).textDecorationLine"
    )
    assert "underline" in ics_deco, ics_deco

    page.goto("/portfolio/club-one")
    dock_blur = page.locator(".portfolio-dock").evaluate("node => getComputedStyle(node).backdropFilter")
    assert dock_blur in ("none", ""), dock_blur

    page.goto("/give/intensive")
    camp_h1 = page.locator(".camp-hero__title").evaluate("node => parseFloat(getComputedStyle(node).fontSize)")
    assert camp_h1 <= 38.0, camp_h1
    boxes = [
        page.locator(".camp-numbers li").nth(index).bounding_box()
        for index in range(page.locator(".camp-numbers li").count())
    ]
    assert len(boxes) == 3 and boxes[0]["y"] == boxes[1]["y"] and boxes[2]["width"] > boxes[0]["width"] * 1.5, boxes

    page.goto("/give")
    give_h1 = page.locator(".give-hero__title").evaluate("node => parseFloat(getComputedStyle(node).fontSize)")
    assert give_h1 <= 38.0, give_h1
    page.fill("[data-give-form] input[name=name]", "Иван Иванов")
    page.fill("[data-give-form] input[name=email]", "ivan@example.org")
    page.check("[data-give-form] input[name=consent_offer]")
    page.check("[data-give-form] input[name=consent_pdn]")
    page.route("**/api/captcha", lambda route: route.fulfill(status=200, json={"challenge": "0" * 32, "bits": 0}))
    pending = []

    def hold_donation(route):
        pending.append(route)

    page.route("**/api/donations", hold_donation)
    submit_btn = page.locator("[data-give-submit]")
    submit_btn.focus()
    page.keyboard.press("Enter")
    expect(submit_btn).to_have_attribute("aria-disabled", "true")
    assert not submit_btn.evaluate("node => node.disabled")
    expect(submit_btn).to_be_focused()
    for _ in range(50):
        if pending:
            break
        page.wait_for_timeout(20)
    assert pending
    for route in pending:
        route.fulfill(status=500, json={"error": "Тест"})
    expect(submit_btn).not_to_have_attribute("aria-disabled", "true")
    page.unroute("**/api/donations", hold_donation)

    page.set_viewport_size({"width": 1440, "height": 900})
    page.goto("/")
    footer_mt = page.locator(".club-footer").evaluate("node => getComputedStyle(node).marginTop")
    assert footer_mt == "0px", footer_mt

    page.locator(".club-header__tools a[href='/search']").click()
    close_btn = page.locator("[data-search-close]")
    close_box = close_btn.bounding_box()
    assert close_box and close_box["width"] == 44 and close_box["height"] == 44, close_box
    dialog_bg = page.locator("#search-dialog").evaluate("node => getComputedStyle(node).backgroundColor")
    input_bg = page.locator("#search-dialog input[type=search]").evaluate(
        "node => getComputedStyle(node).backgroundColor"
    )
    assert dialog_bg != input_bg, (dialog_bg, input_bg)
    context.close()
