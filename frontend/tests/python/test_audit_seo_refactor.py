import pytest
from test_seo import head_of, site

from club_web import pages, schema, seo


@pytest.mark.asyncio
async def test_events_month_param_is_noindex_with_clean_canonical_and_nofollow_links():
    async with site() as client:
        response = await client.get("/events?month=2026-11")
    assert response.status_code == 200
    assert 'rel="nofollow" data-calendar-month="previous"' in response.text
    assert 'rel="nofollow" data-calendar-month="next"' in response.text
    meta = await head_of("/events?month=2026-11")
    assert meta["robots"] == "noindex,follow"
    assert meta["canonical"].endswith("/events")


@pytest.mark.asyncio
async def test_legal_pages_have_custom_meta_and_tg_is_hidden():
    assert "/terms" in seo.PAGES and "/consent" in seo.PAGES
    assert "/tg" in seo.HIDDEN_PREFIXES
    for path in ("/terms", "/consent"):
        meta = await head_of(path)
        assert meta["robots"] == "index,follow"
        assert meta["description"] == seo.PAGES[path][1]


def test_event_place_sanitizes_reg_url():
    assert schema.event_place({"format": "online", "reg_url": "javascript:alert(1)"}) is None
    assert schema.event_place({"format": "online", "reg_url": "https://example.org/reg"}) == {
        "@type": "VirtualLocation",
        "url": "https://example.org/reg",
    }


@pytest.mark.asyncio
async def test_public_context_omits_office_dicts_and_404_sets_missing_title():
    class FakeClient:
        pass

    class FakeApi:
        headers = {}
        client = FakeClient()

        async def get(self, endpoint):
            if endpoint == "/auth/registration":
                return {"open": False}
            if endpoint == "/podcasts":
                return {"items": []}
            return []

    home_ctx = await pages.context(FakeApi(), "/about", {}, authorized=False)
    assert "office_fields" not in home_ctx and "metrics" not in home_ctx
    missing_merch = await pages.context(FakeApi(), "/merch/missing-item", {}, authorized=False)
    assert missing_merch["status"] == 404 and missing_merch["title"] == "Страница не найдена"
    missing_pod = await pages.context(FakeApi(), "/podcasts/missing-ep", {}, authorized=False)
    assert missing_pod["status"] == 404 and missing_pod["title"] == "Страница не найдена"


def test_office_pagination_filters_unknown_query_params():
    data = {"records": {"total": 100, "limit": 30}, "rows": []}
    pages.office_pagination(data, {"page": "2", "status": "new", "evil": "x"}, "orders")
    assert "evil" not in data["office_previous"] and "evil" not in data["office_next"]
    assert "status=new" in data["office_next"]
