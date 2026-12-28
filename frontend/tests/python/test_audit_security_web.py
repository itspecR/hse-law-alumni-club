import httpx
import pytest
from jinja2 import Environment

from club_web import features
from club_web.catalog import prepare_catalog
from club_web.main import create_app
from club_web.rich_text import plain_text, rich_text


@pytest.fixture
async def web_client():
    async def upstream(request):
        path = request.url.path
        if path == "/auth/registration":
            return httpx.Response(200, json={"enabled": False})
        if path == "/support/config":
            return httpx.Response(200, json={"enabled": True, "version": "2026-12-03", "consent": "Согласие"})
        if path == "/pages/home":
            return httpx.Response(200, json={"slug": "home", "blocks": []})
        if path == "/podcasts":
            return httpx.Response(200, json=[{"id": "1", "slug": "ep-1", "title": "Выпуск"}])
        return httpx.Response(200, json=[])

    async with httpx.AsyncClient(transport=httpx.MockTransport(upstream), base_url="http://api.test") as api:
        app = create_app(api)
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://web.test") as web:
            yield web


@pytest.mark.asyncio
async def test_static_null_byte_404_cache_and_not_found_routes(web_client):
    null_resp = await web_client.get("/assets/a%00b")
    assert null_resp.status_code == 404
    assert null_resp.headers["cache-control"] == "no-store"

    missing_font = await web_client.get("/fonts/missing.woff2")
    assert missing_font.status_code == 404
    assert missing_font.headers["cache-control"] == "no-store"

    bad_podcast = await web_client.get("/podcasts/evil/ep-1", follow_redirects=False)
    assert bad_podcast.status_code == 404


def test_rich_text_image_traversal_plain_text_escaping_and_catalog_url():
    assert "<img" not in str(rich_text("![x](/api/media/../health)"))
    env = Environment(autoescape=True)
    rendered = env.from_string('<a title="{{ val }}">ok</a>').render(val=plain_text('Текст "цитата" <b>x</b>'))
    assert 'title="Текст &#34;цитата&#34; &lt;b&gt;x&lt;/b&gt;"' in rendered

    prepared = prepare_catalog(
        [{"id": "1", "slug": "p1", "title": "Курс", "source_url": "javascript:alert(1)"}],
        {},
    )
    assert prepared["program_data"][0]["source_url"] == ""


@pytest.mark.asyncio
async def test_mini_flag_and_cookies_menu_and_policy_links(web_client, monkeypatch):
    monkeypatch.setattr(features, "MINI_APP_ENABLED", False)
    home = (await web_client.get("/")).text
    assert 'data-mini-enabled="false"' in home
    assert 'id="club-menu"' in home
    menu_start = home.index('id="club-menu"')
    menu_end = home.index("</nav>", menu_start)
    assert 'data-action="cookies"' in home[menu_start:menu_end]

    support_html = (await web_client.get("/support")).text
    assert "Политика обработки персональных данных" in support_html
