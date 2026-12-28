import re

import httpx
import pytest

from club_web.main import create_app
from club_web.office import filter_content
from club_web.rich_text import plain_text, rich_text

MEDIA_ID = "3f2a1b4c-1111-2222-3333-444455556666"
FACULTY = {
    "id": "news-2",
    "slug": "faculty-one",
    "title": "Встреча выпускников факультета",
    "excerpt": "Лид новости",
    "body": "## Итоги\n\nПервый абзац с **жирным**.\n\n![Зал](" + MEDIA_ID + ")",
    "published_at": "2026-03-02T09:00:00Z",
    "cover": MEDIA_ID,
    "origin": "faculty",
    "source_url": "https://pravo.hse.ru/news/1133936920.html",
    "status": "published",
}
CLUB = {
    "id": "news-1",
    "slug": "club-one",
    "title": "Черновик клуба",
    "body": "Текст",
    "published_at": "2026-10-01T09:00:00Z",
    "origin": "club",
    "status": "draft",
}
ENDPOINTS = {
    "/news": [FACULTY],
    "/news/faculty-one": FACULTY,
    "/auth/admin-session": {"role": "admin"},
    "/admin/news": [FACULTY, CLUB],
    "/admin/news-sources": {
        "schedule": {
            "enabled": True,
            "interval_hours": 6,
            "allowed": True,
            "next_check": "2026-10-29T15:17:00Z",
            "intervals": [1, 3, 6, 12, 24],
        },
        "sources": [
            {
                "id": "alumni",
                "title": "Страница клуба на сайте факультета",
                "url": "https://pravo.hse.ru/businessandlaw/alumni",
                "checked_at": "2026-10-29T10:00:00Z",
                "found": 2,
                "added": 1,
            },
            {"id": "alumni-tag", "title": "Новости факультета с темой «выпускники»", "error": "Источник недоступен."},
        ],
        "items": [
            {
                "id": "a" * 64,
                "title": "Опубликованная",
                "state": "imported",
                "news_status": "published",
                "news_slug": "faculty-one",
                "source_url": FACULTY["source_url"],
            },
            {"id": "b" * 64, "title": "Удаленная", "state": "imported", "news_status": None},
            {"id": "c" * 64, "title": "Ожидающая", "state": "new"},
            {"id": "d" * 64, "title": "Отключенная", "state": "dismissed"},
        ],
    },
}
ADMIN = {"authorization": "Bearer admin-test"}


@pytest.fixture
async def client():
    async def upstream(request):
        path = request.url.path
        if path in ENDPOINTS:
            return httpx.Response(200, json=ENDPOINTS[path])
        return httpx.Response(200, json=[]) if path.startswith("/admin/") else httpx.Response(404, json={})

    async with httpx.AsyncClient(transport=httpx.MockTransport(upstream), base_url="http://api.test") as api:
        app = create_app(api)
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://web.test") as web:
            yield web


@pytest.mark.parametrize(
    "source,expected",
    [
        ("Один\n\nДва\nстрока", "<p>Один</p>\n<p>Два<br>\nстрока</p>"),
        ("# Крупный\n\n###### Мелкий", "<h2>Крупный</h2>\n<h4>Мелкий</h4>"),
        ("**жирный** и *курсив*", "<p><strong>жирный</strong> и <em>курсив</em></p>"),
        ("- раз\n- два", "<ul>\n<li>раз</li>\n<li>два</li>\n</ul>"),
        ("[сайт](https://pravo.hse.ru)", '<a href="https://pravo.hse.ru" rel="noopener noreferrer">сайт</a>'),
        ("<script>alert(1)</script>", "<p>&lt;script&gt;alert(1)&lt;/script&gt;</p>"),
        ("[ссылка](javascript:alert(1))", "<p>[ссылка](javascript:alert(1))</p>"),
        ("![фото](" + MEDIA_ID + ")", '<img src="/api/media/' + MEDIA_ID + '" alt="фото">'),
        ("`код`", "<p>`код`</p>"),
        ("- раз\n    - вложенный", "<li>раз\n<ul>\n<li>вложенный</li>"),
        ("1. раз\n    1. вложенный", "<li>раз\n<ol>\n<li>вложенный</li>"),
        ("> цитата", "<blockquote>\n<p>цитата</p>\n</blockquote>"),
    ],
)
def test_rich_text_renders_safe_formatting(source, expected):
    assert expected in str(rich_text(source))


def test_plain_text_keeps_words_without_markup():
    result = plain_text('## Тема\n\n**Жирный** текст\n- пункт <b>x</b> "цитата"')
    assert type(result) is str
    assert result == 'Тема Жирный текст пункт <b>x</b> "цитата"'
    assert plain_text(None) == ""


def test_rich_text_drops_foreign_images_and_empty_text():
    assert "<img" not in str(rich_text("![чужое](https://example.test/a.png)"))
    assert str(rich_text(None)) == ""


async def test_faculty_news_page_shows_cover_formatted_text_and_source(client):
    page = (await client.get("/news/faculty-one")).text
    assert '<img class="news-cover" src="/api/media/' + MEDIA_ID + '"' in page
    assert "<h2>Итоги</h2>" in page and "<strong>жирным</strong>" in page
    assert '<img src="/api/media/' + MEDIA_ID + '" alt="Зал">' in page
    assert "Материал факультета права НИУ ВШЭ." in page
    assert 'href="https://pravo.hse.ru/news/1133936920.html"' in page and "Оригинал на сайте факультета" in page


async def test_news_list_marks_faculty_news_and_shows_cover(client):
    page = (await client.get("/news")).text
    assert '<article class="has-cover">' in page
    assert "</time> · Факультет права</p>" in page
    assert '<img class="news-thumb" src="/api/media/' + MEDIA_ID + '"' in page


async def test_office_news_form_has_all_fields_and_formatting_hint(client):
    page = (await client.get("/views/admin/news", headers=ADMIN)).text
    create = page.split("</details>")[0]
    names = re.findall(r'name="(\w+)"', create)
    assert names == ["title", "published_at", "excerpt", "body", "cover", "origin", "source_url", "status"]
    assert 'data-format="h3" aria-label="Подзаголовок"' in create and "номер файла из «Медиа»" in create
    assert '<option value="archived" >Снята с публикации</option>' in create
    assert '<option value="draft" selected>Черновик</option>' in create
    assert '<option value="faculty" >Факультет права</option>' in create
    assert '<select name="origin" aria-label="Откуда">' in page
    assert page.count("Открыть на сайте") == 1 and 'href="/news/faculty-one"' in page


def test_office_news_filter_by_origin_and_status():
    rows = [FACULTY, CLUB]
    assert filter_content(rows, {"origin": "faculty"}) == [FACULTY]
    assert filter_content(rows, {"origin": "club", "status": "draft"}) == [CLUB]
    assert filter_content(rows, {"origin": "club", "status": "published"}) == []


async def test_news_sources_panel_shows_checks_states_and_actions(client):
    page = (await client.get("/views/admin/news-sources", headers=ADMIN)).text
    assert 'data-api="/admin/news-sources/settings" data-method="PATCH"' in page
    assert '<input type="checkbox" name="enabled" checked><span>Автоматическая проверка</span>' in page
    assert '<option value="6" selected>Раз в 6 часов</option>' in page and "Раз в сутки" in page
    assert "Следующая проверка 29 октября 2026 · 18:17" in page
    assert 'data-api="/admin/news-sources/refresh"' in page and "Проверить сейчас" in page
    assert "найдено: 2 · добавлено: 1" in page and "Еще не проверялся" in page and "Источник недоступен." in page
    rows = dict(re.findall(r'<h2>(\w+)</h2>\s*<span class="office-status" data-status="(\w+)" data-tone="\w+">', page))
    assert rows == {
        "Опубликованная": "published",
        "Удаленная": "deleted",
        "Ожидающая": "new",
        "Отключенная": "dismissed",
    }
    assert "Новость удалена и больше не загружается." in page and "Не загрузилась, повторим" in page
    assert page.count("Не загружать</button>") == 1 and page.count("Вернуть в загрузку</button>") == 1
    assert 'href="/news/faculty-one"' in page


@pytest.mark.parametrize(
    "plan,text",
    [
        ({"allowed": False, "enabled": True}, "выключена в настройках сервера. Включить ее может администратор сайта."),
        ({"allowed": True, "enabled": False}, "Автоматическая проверка выключена."),
    ],
)
async def test_news_sources_panel_explains_why_checks_are_off(client, plan, text):
    sources = ENDPOINTS["/admin/news-sources"]
    ENDPOINTS["/admin/news-sources"] = {**sources, "schedule": {**sources["schedule"], **plan, "next_check": None}}
    try:
        page = (await client.get("/views/admin/news-sources", headers=ADMIN)).text
    finally:
        ENDPOINTS["/admin/news-sources"] = sources
    assert text in page and "Следующая проверка" not in page
