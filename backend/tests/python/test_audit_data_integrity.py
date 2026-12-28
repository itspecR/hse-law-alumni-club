import asyncio
from datetime import UTC, date, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from club_api.asgi import Application
from club_api.core.config import Settings
from club_api.core.errors import ApiError
from club_api.db.config import READ_TIMEOUT_SECONDS, WRITE_TIMEOUT_SECONDS, database_config
from club_api.db.mysql import json_fields
from club_api.jobs.runner import Jobs
from club_api.modules.analytics.pageviews import MAX_DAILY_PATHS, track_daily_path
from club_api.modules.checkout.cart import CartItem, ChangeQty
from club_api.modules.checkout.payments import Payments
from club_api.modules.donations.service import donation_outcome
from club_api.modules.fiscal.queue import FiscalQueue
from club_api.modules.gamification.service import REVOCABLE_TYPES
from club_api.modules.portfolio.orders import LOCKED_FIELDS, LOCKED_PAYMENT_STATUSES
from club_api.modules.telegram.bot import Telegram, truncate_telegram_html


def test_database_timeouts_and_dynamic_json_fields():
    config = database_config("mariadb://user:pass@localhost/club")
    assert config["OPTIONS"]["read_timeout"] == READ_TIMEOUT_SECONDS
    assert config["OPTIONS"]["write_timeout"] == WRITE_TIMEOUT_SECONDS
    fields = json_fields()
    for expected in ("request", "fiscal", "consents", "amounts", "highlights", "steps", "faq", "competencies"):
        assert expected in fields
    assert "tags" not in fields


def test_cart_variant_sku_normalized_and_locked_fields():
    assert (
        CartItem.model_validate(
            {"type": "merch", "ref_id": "11111111-1111-1111-1111-111111111111", "variant_sku": "   "}
        ).variant_sku
        is None
    )
    assert ChangeQty.model_validate({"type": "merch", "ref_id": "p1", "variant_sku": "", "qty": 2}).variant_sku is None
    assert "payment_status" in LOCKED_FIELDS
    assert {"pending", "waiting_for_capture", "succeeded"} <= set(LOCKED_PAYMENT_STATUSES)
    assert set(REVOCABLE_TYPES) == {"events_attended", "points", "status_level"}


def test_truncate_telegram_html_never_splits_tags():
    lines = [f'<a href="https://club.test/{idx}">Ссылка {idx}</a>' for idx in range(200)]
    truncated = truncate_telegram_html("\n".join(lines), limit=500)
    assert len(truncated) <= 500
    assert truncated.count("<a ") == truncated.count("</a>")
    long_line = "<b>" + ("a" * 5000) + "</b>"
    single = truncate_telegram_html(long_line, limit=100)
    assert len(single) <= 100 and "<" not in single


def test_pageview_daily_path_cap():
    state = SimpleNamespace()
    day = date(2026, 12, 27)
    for idx in range(MAX_DAILY_PATHS):
        assert track_daily_path(state, day, f"/news/item-{idx}")
    assert track_daily_path(state, day, "/news/item-0")
    assert not track_daily_path(state, day, "/news/overflow")
    assert track_daily_path(state, date(2026, 12, 28), "/news/overflow")


@pytest.mark.asyncio
async def test_defer_tracks_and_drains_background_tasks():
    done = []

    async def work():
        await asyncio.sleep(0.01)
        done.append(True)

    app = Application(SimpleNamespace(), Settings(AUTH_SECRET="synthetic-defer-secret-for-tests-only"))
    app.schedule_background([(work, (), {})])
    assert len(app.pending) == 1
    await app.drain_background()
    assert done == [True] and not app.pending


@pytest.mark.asyncio
async def test_telegram_poll_advances_offset_past_poison_update():
    bot = Telegram(SimpleNamespace())
    seen_offsets = []

    async def fake_api(method, body=None, **_kwargs):
        if method == "getWebhookInfo":
            return {"url": ""}
        if method == "getUpdates":
            seen_offsets.append(body["offset"])
            if len(seen_offsets) == 1:
                return [{"update_id": 42, "message": "not-a-dict"}]
            raise asyncio.CancelledError
        return None

    bot.api = fake_api
    with pytest.raises(asyncio.CancelledError):
        await bot.poll()
    assert seen_offsets == [0, 43]


@pytest.mark.asyncio
async def test_jobs_scheduler_survives_tick_exception():
    jobs = Jobs(SimpleNamespace())
    calls = 0

    def broken_tick(_now):
        nonlocal calls
        calls += 1
        if calls == 1:
            raise RuntimeError("transient")
        raise asyncio.CancelledError

    jobs.tick = broken_tick
    with pytest.raises(asyncio.CancelledError):
        await jobs.loop()
    assert calls == 2


def test_donation_outcome_rejects_transfer_and_canceled_regression():
    assert (
        donation_outcome(
            {"id": "d1", "payment_id": None, "status": "awaiting", "method": "transfer", "amount": 50000},
            {"id": "p1", "status": "succeeded", "paid": True, "amount": {"value": "500.00", "currency": "RUB"}},
        )
        == "ignored"
    )
    assert (
        donation_outcome(
            {"id": "d2", "payment_id": "p2", "status": "canceled", "method": "card", "amount": 50000},
            {"id": "p2", "status": "pending", "amount": {"value": "500.00", "currency": "RUB"}},
        )
        == "ignored"
    )


@pytest.mark.asyncio
async def test_payments_prepare_returns_404_for_foreign_order():
    from contextlib import asynccontextmanager

    settings = Settings(
        AUTH_SECRET="synthetic-pay-secret-for-tests-only",
        YOOKASSA_SHOP_ID="123456",
        YOOKASSA_SECRET_KEY="synthetic-key",
    )

    class FakeCursor:
        async def fetchone(self):
            return {"number": "ORD-1", "alumni_id": "other", "status": "new", "total_estimate": 10000}

    class FakeConn:
        async def execute(self, *_args):
            return FakeCursor()

    class FakeDb:
        @asynccontextmanager
        async def transaction(self):
            yield FakeConn()

    state = SimpleNamespace(settings=settings, database=FakeDb())
    payments = Payments(state)
    with pytest.raises(ApiError) as err:
        await payments.prepare("ORD-1", "mine")
    assert err.value.status == 404


@pytest.mark.asyncio
async def test_fiscal_poll_timeout_marks_failed():
    state = SimpleNamespace(
        settings=Settings(AUTH_SECRET="synthetic-fiscal-secret-for-tests-only"),
        bifit=SimpleNamespace(document=AsyncMock(return_value={"status": "PENDING"})),
        notifications=SimpleNamespace(office_text=AsyncMock()),
    )
    fiscal = FiscalQueue(state)
    saved = []

    async def fake_save(pk, **kwargs):
        saved.append((pk, kwargs.get("status"), kwargs.get("last_error")))
        return True

    fiscal.save = fake_save
    old_row = SimpleNamespace(
        pk=1,
        order=None,
        status="registered",
        document_id="doc-1",
        attempts=3,
        created_at=datetime.now(UTC) - timedelta(hours=25),
    )
    outcome = await fiscal.advance(old_row)
    assert outcome == "failed" and saved and saved[0][1] == "failed"
