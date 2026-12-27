import json
import os
import re

import django
import pytest
from django.http import HttpResponse
from django.test import RequestFactory

from club_web import build, features, middleware, pages, views


@pytest.fixture(autouse=True, scope="module")
def setup_django():
    os.environ.setdefault("DJANGO_SETTINGS_MODULE", "club_web.django_settings")
    django.setup()


def test_middleware_speculation_rules_and_cache_policies():
    factory = RequestFactory()
    html_200 = HttpResponse("<html></html>", content_type="text/html", status=200)
    html_404 = HttpResponse("<html></html>", content_type="text/html", status=404)

    assert (
        middleware.cache_policy(factory.get("/docs/policy.pdf"), HttpResponse(b"%PDF", status=200))
        == middleware.STATIC_ASSET
    )
    assert middleware.cache_policy(factory.get("/manifest.webmanifest"), HttpResponse(b"{}", status=200)) == "no-store"
    assert middleware.cache_policy(factory.get("/llms.txt"), HttpResponse(b"ok", status=200)) == middleware.STATIC_ASSET
    assert middleware.cache_policy(factory.get("/docs/policy.pdf"), HttpResponse(status=304)) == middleware.STATIC_ASSET
    assert middleware.cache_policy(factory.get("/news/missing"), html_404) == "no-store"
    assert middleware.cache_policy(factory.get("/news"), html_200) == "no-store"


@pytest.mark.asyncio
async def test_static_file_returns_etag_and_304(tmp_path, monkeypatch):
    asset = tmp_path / "llms.txt"
    asset.write_text("club info", encoding="utf-8")
    monkeypatch.setattr(views, "PUBLIC", tmp_path)
    factory = RequestFactory()
    first = await views.static_file(factory.get("/llms.txt"), "llms.txt")
    assert first.status_code == 200 and "ETag" in first.headers
    second = await views.static_file(factory.get("/llms.txt", HTTP_IF_NONE_MATCH=first.headers["ETag"]), "llms.txt")
    assert second.status_code == 304 and second.headers["ETag"] == first.headers["ETag"]


def test_build_stamps_dynamic_imports_and_slims_precache(tmp_path):
    build.build_public(tmp_path)
    sw = (tmp_path / "sw.js").read_text(encoding="utf-8")
    assert '"./icon-512.png"' not in sw
    assert "HSESlab-" not in sw
    assert "HSESans-Black" not in sw
    assert "course.js" not in sw
    assert "program-editor.js" not in sw
    site_js = (tmp_path / "assets/site.js").read_text(encoding="utf-8")
    dynamic_imports = re.findall(r'import\("\./[\w-]+\.js(?:\?v=[0-9a-f]+)?"\)', site_js)
    assert dynamic_imports and all("?v=" in item for item in dynamic_imports)
    built_match = re.search(r"const BUILT_ASSETS = (\[.*?\]);", sw)
    assert built_match
    built_list = json.loads(built_match[1])
    assert len(built_list) == len(set(built_list))


@pytest.mark.asyncio
async def test_home_skips_programs_when_dpo_disabled(monkeypatch):
    monkeypatch.setattr(features, "DPO_ENABLED", False)
    called = []

    class FakeClient:
        pass

    class FakeApi:
        headers = {}
        client = FakeClient()

        async def get(self, endpoint):
            called.append(endpoint)
            if endpoint == "/auth/registration":
                return {"open": False}
            if endpoint == "/pages/home":
                return {"blocks": {}, "sections": []}
            if endpoint == "/campaigns/current":
                return {}
            if endpoint == "/podcasts":
                return {"items": []}
            return []

    data = await pages.context(FakeApi(), "/", {}, authorized=False)
    assert "/programs" not in called
    assert data["programs"] == []
