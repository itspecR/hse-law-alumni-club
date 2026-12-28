import asyncio
import time
from types import SimpleNamespace

import httpx
import pytest
from pydantic import ValidationError
from request_helpers import request_from_scope as Request

from club_api.core.config import Settings
from club_api.core.http import (
    EDUCATION_BODY_LIMIT,
    SecurityMiddleware,
    body_limit,
    safe_log_path,
    secured_headers,
)
from club_api.core.models import club_moment, guid
from club_api.core.security import LoginAttempts, RateLimits, client_ip
from club_api.db.store import MEDIA_FIELDS, Store
from club_api.main import create_app
from club_api.modules.auth.routes import EmailBody
from club_api.modules.catalog.center import MEDIA as DPO_MEDIA
from club_api.modules.checkout.admin import csv_text
from club_api.modules.checkout.orders import OrderBody
from club_api.modules.media.service import KIND_TYPES, PHOTO_TYPES
from club_api.modules.members.profile import ProfileBody
from club_api.modules.news.article import wrapped
from club_api.modules.notifications.mail import Notifications
from club_api.modules.notifications.push import (
    MAX_PUSH_RESPONSE_BYTES,
    BoundedPushResponse,
    EndpointBody,
    public_ip,
)
from club_api.modules.office.routes import BroadcastBody
from club_api.modules.portfolio.applications import ApplicationBody


def make_settings(tmp_path):
    return Settings(
        AUTH_SECRET="synthetic-session-secret-for-tests-only",
        PUBLIC_URL="https://club.test/",
        UPLOADS_PATH=tmp_path,
    )


def test_security_headers_deduplicate_case_insensitively_and_redact_transfer():
    headers = secured_headers(
        "/media/11111111-1111-1111-1111-111111111111",
        [(b"Content-Security-Policy", b"default-src 'none'; sandbox"), (b"Cache-Control", b"public, max-age=300")],
    )
    names = [key.lower() for key, _ in headers]
    assert names.count(b"content-security-policy") == 1
    assert names.count(b"cache-control") == 1
    mapping = {key.lower(): value for key, value in headers}
    assert mapping[b"content-security-policy"] == b"default-src 'none'; sandbox"
    assert mapping[b"x-frame-options"] == b"DENY"

    for path in ("/cart", "/transfers/secret-token-value", "/donations", "/payments/config"):
        uncached = secured_headers(path, [(b"Cache-Control", b"public, max-age=60")])
        keys = [key.lower() for key, _ in uncached]
        assert keys.count(b"cache-control") == 1
        assert dict((k.lower(), v) for k, v in uncached)[b"cache-control"] == b"no-store"

    preserved = secured_headers("/admin/members/x/education-document", [(b"Cache-Control", b"private, no-store")])
    assert dict((k.lower(), v) for k, v in preserved)[b"cache-control"] == b"private, no-store"

    assert safe_log_path("/transfers/secret-token-value") == "/transfers/<redacted>"
    assert safe_log_path("/news/slug") == "/news/slug"
    assert body_limit("POST", "/me/education-document") == EDUCATION_BODY_LIMIT


def test_rate_limits_and_head_normalization():
    now = [100.0]
    limits = RateLimits(clock=lambda: now[0])
    assert limits.check("k", 1, 60)
    now[0] = 159.0
    assert not limits.check("k", 1, 60)
    now[0] = 161.0
    assert limits.check("k", 1, 60)

    middleware = SecurityMiddleware(
        None,
        Settings(AUTH_SECRET="synthetic-head-secret-for-tests-only"),
        {("GET", "/transfers/{token}"): 2},
    )
    assert not middleware.limited("1.2.3.4", "HEAD", "/transfers/abc")
    assert not middleware.limited("1.2.3.4", "HEAD", "/transfers/abc")
    assert middleware.limited("1.2.3.4", "HEAD", "/transfers/abc")


def test_client_ip_normalizes_ipv4_mapped_and_login_attempts_bounds():
    req = Request(
        {"type": "http", "client": ("172.18.0.2", 80), "headers": [(b"x-forwarded-for", b"::ffff:203.0.113.5")]}
    )
    assert client_ip(req) == "203.0.113.5"

    attempts = LoginAttempts(clock=lambda: 100.0)
    attempts.MAX_ENTRIES = 3
    for idx in range(5):
        attempts.fail(f"user{idx}@example.test", f"198.51.100.{idx}")
    assert len(attempts.email) <= 3
    assert len(attempts.ip) <= 3


def test_guid_canonical_and_moment_bounds():
    upper = "AAAAAAAA-BBBB-4CCC-8DDD-EEEEEEEEEEEE"
    assert guid(upper) == upper.lower()
    with pytest.raises(ValueError):
        club_moment("0001-01-01T00:00:00Z")


@pytest.mark.asyncio
async def test_education_upload_limit_cors_and_nested_json(tmp_path):
    cfg = make_settings(tmp_path)
    assert cfg.PUBLIC_URL == "https://club.test"
    app = create_app(cfg)
    async with (
        app.lifespan(app),
        httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://api.test") as client,
    ):
        unauth_upload = await client.post("/me/education-document", content=b"x" * (300 * 1024))
        assert unauth_upload.status_code == 401

        evil_preflight = await client.options(
            "/auth/login",
            headers={
                "origin": "https://evil.test",
                "access-control-request-method": "POST",
                "access-control-request-headers": "X-Custom-Header",
            },
        )
        assert evil_preflight.status_code == 400
        assert "access-control-allow-headers" not in evil_preflight.headers
        assert "access-control-allow-methods" not in evil_preflight.headers

        good_preflight = await client.options(
            "/auth/login",
            headers={
                "origin": "https://web.telegram.org",
                "access-control-request-method": "POST",
                "access-control-request-headers": "X-Evil-Header",
            },
        )
        assert good_preflight.status_code == 200
        assert "X-Evil-Header" not in good_preflight.headers["access-control-allow-headers"]

        nested = ("[" * 2500) + ("]" * 2500)
        resp = await client.post("/auth/login", content=nested, headers={"content-type": "application/json"})
        assert resp.status_code == 400
        assert "error" in resp.json() and "detail" not in resp.json()


def test_validation_mail_push_csv_redos_and_store_guards():
    with pytest.raises(ValidationError):
        EmailBody.model_validate({"email": ("a" * 120) + "@example.test"})
    with pytest.raises(ValidationError):
        OrderBody.model_validate(
            {
                "contact_fio": "Иван Иванов",
                "contact_phone": "     ",
                "contact_email": "a@example.test",
                "fulfillment": "pickup",
                "consent_pdn": True,
            }
        )
    with pytest.raises(ValidationError):
        ApplicationBody.model_validate(
            {
                "applicant": "self",
                "contact_fio": "Иван Иванов",
                "contact_phone": "     ",
                "contact_email": "a@example.test",
                "consent_pdn": True,
                "consent_terms": True,
            }
        )
    with pytest.raises(ValidationError):
        ProfileBody.model_validate({"contacts": {"email": "a@example.test, b@example.test"}})
    with pytest.raises(ValidationError):
        BroadcastBody.model_validate({"title": "Заголовок", "body": "Текст", "url": "//evil.example"})

    mailer = Notifications(Settings(AUTH_SECRET="synthetic-mail-secret-for-tests-only"), None, None)
    with pytest.raises(ValueError):
        mailer.letter("a@example.test, b@example.test", "Тема", "Текст")
    msg = mailer.letter("a@example.test", "Тема\r\nBcc: evil@example.test", "Текст")
    assert "\r" not in msg["Subject"] and "\n" not in msg["Subject"]

    for bad_endpoint in (
        "https://push.example.test:8443/sub",
        "https://224.0.0.1/sub",
        "https://[64:ff9b::10.0.0.1]/sub",
    ):
        with pytest.raises(ValidationError):
            EndpointBody.model_validate({"endpoint": bad_endpoint})
    import ipaddress

    assert not public_ip(ipaddress.ip_address("224.0.0.1"))
    assert not public_ip(ipaddress.ip_address("64:ff9b::10.0.0.1"))

    closed = []

    class FakeContent:
        async def read(self, n):
            return b"x" * n

    class FakeResp:
        status = 200
        headers = {}
        reason = "OK"
        content = FakeContent()

        def close(self):
            closed.append(True)

    bounded = BoundedPushResponse(FakeResp())
    body_text = asyncio.run(bounded.text())
    assert len(body_text) == MAX_PUSH_RESPONSE_BYTES and closed == [True]

    assert csv_text([[" =HYPERLINK(1)", "\n=1+1"]]).startswith('\ufeff"\' =HYPERLINK(1)";"\'\n=1+1"')
    assert not DPO_MEDIA.fullmatch("/media/../secret.png")
    assert "club_campaigns" in MEDIA_FIELDS and "pages" in MEDIA_FIELDS
    assert KIND_TYPES["news"] == PHOTO_TYPES and KIND_TYPES["dpo"] == PHOTO_TYPES

    started = time.monotonic()
    node = SimpleNamespace(name="strong")
    out = wrapped(node, "a" + (" " * 20000) + "b", "https://pravo.hse.ru")
    assert time.monotonic() - started < 0.2 and out.startswith("**a")


@pytest.mark.asyncio
async def test_store_rejects_empty_filters_on_write():
    store = Store(None)
    for empty_filter in ({"_and": []}, {"title": {}}, {"_or": [None]}):
        with pytest.raises(ValueError):
            await store.update("news", {"title": "x"}, filters=empty_filter)
        with pytest.raises(ValueError):
            await store.delete("news", filters=empty_filter)


@pytest.mark.asyncio
async def test_member_logout_route_revokes_alumni_and_requires_auth():
    app = create_app(
        Settings(
            AUTH_SECRET="synthetic-member-logout-secret-for-tests",
            ADMIN_AUTH_SECRET="synthetic-admin-logout-secret-for-tests",
        )
    )
    revoked = []
    audited = []

    async def fake_resolve_alumni(request):
        return {"id": "11111111-1111-4111-8111-111111111111"} if request.headers.get("authorization") else None

    async def fake_revoke(alumni_id):
        revoked.append(alumni_id)

    async def fake_audit_create(collection, payload):
        audited.append((collection, payload))

    app.state.auth.resolve_alumni = fake_resolve_alumni
    app.state.auth.revoke_alumni = fake_revoke
    app.state.store.create = fake_audit_create
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        unauth = await client.post("/auth/logout")
        assert unauth.status_code == 401
        ok = await client.post("/auth/logout", headers={"Authorization": "Bearer member-token"})
        assert ok.status_code == 200 and ok.json() == {"ok": True}
    assert revoked == ["11111111-1111-4111-8111-111111111111"]
    assert audited and audited[0][0] == "audit_log" and audited[0][1]["event"] == "member.logout"
