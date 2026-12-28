import json
import logging
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest

from club_api.core.config import Settings
from club_api.core.http import resolve_request_id
from club_api.main import create_app
from club_api.modules.analytics.pageviews import normalize_page_path
from club_api.observability import errors
from club_api.observability.audit import audit
from club_api.observability.health import DATABASE_READY_SQL, build_health
from club_api.observability.logging import JsonFormatter


def test_request_id_validation_and_json_formatter_allowlist():
    assert resolve_request_id({"x-request-id": "req-123.abc_9"}) == "req-123.abc_9"
    generated = resolve_request_id({"x-request-id": "bad id with spaces\r\n"})
    assert len(generated) == 16 and generated.isalnum()

    record = logging.LogRecord("club.http", logging.ERROR, "http.py", 1, "Ошибка", (), None)
    record.created = 100.0
    record.request_id = "req-1"
    record.error_type = "RuntimeError"
    record.status = 500
    record.secret = "must-not-leak"
    parsed = json.loads(JsonFormatter().format(record))
    assert parsed["request_id"] == "req-1"
    assert parsed["error_type"] == "RuntimeError"
    assert parsed["status"] == 500
    assert "secret" not in parsed and "must-not-leak" not in json.dumps(parsed)


def test_sentry_scrub_allows_job_timeout_and_environment():
    assert "job_timeout" in errors.CODES
    event = errors.scrub_event(
        {"message": "job_timeout", "environment": "production", "user": {"email": "leak@example.test"}},
        {},
    )
    assert event["message"] == "job_timeout"
    assert event["environment"] == "production"
    assert "user" not in event


@pytest.mark.asyncio
async def test_health_ready_sql_covers_core_tables_and_uploads_exec_check(tmp_path):
    for table in (
        "orders",
        "products",
        "programs",
        "program_cohorts",
        "events",
        "event_rsvps",
        "news",
        "podcasts",
        "club_campaigns",
        "club_donations",
        "club_fiscal_receipts",
        "club_email_codes",
        "audit_log",
    ):
        assert table in DATABASE_READY_SQL
    state = SimpleNamespace(
        settings=SimpleNamespace(
            UPLOADS_PATH=str(tmp_path),
            SMTP_HOST="",
            VAPID_PUBLIC_KEY="",
            secret=lambda _name: "",
        ),
        database=SimpleNamespace(pool=None),
        started_at=0,
    )
    result = await build_health(state)
    storage = next(item for item in result["checks"] if item["id"] == "storage")
    assert storage["status"] == "ok"


@pytest.mark.asyncio
async def test_audit_uses_direct_insert_when_pool_ready():
    execute = AsyncMock()
    store_create = AsyncMock()
    request = SimpleNamespace(
        META={"REMOTE_ADDR": "127.0.0.1"},
        headers={},
        services=SimpleNamespace(
            database=SimpleNamespace(pool=object(), execute=execute),
            store=SimpleNamespace(create=store_create),
        ),
    )
    await audit(request, "member.patch", actor="admin:1", subject="alumni:2", detail={"ok": True})
    execute.assert_awaited_once()
    assert "INSERT INTO audit_log" in execute.await_args.args[0]
    store_create.assert_not_awaited()


@pytest.mark.asyncio
async def test_request_id_header_returned_on_http_responses():
    app = create_app(Settings(AUTH_SECRET="synthetic-obs-secret-for-tests-only", JOBS_ENABLED="false"))
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        reply = await client.get("/health", headers={"X-Request-ID": "trace-42"})
    assert reply.status_code == 200
    assert reply.headers["x-request-id"] == "trace-42"


def test_pageview_allows_key_public_sections():
    for path in (
        "/portfolio",
        "/portfolio/course-1",
        "/give",
        "/give/intensive",
        "/about",
        "/documents",
        "/saved",
        "/search",
        "/terms",
        "/consent",
    ):
        assert normalize_page_path(path) == path
