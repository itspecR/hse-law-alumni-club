import time
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from club_api.core.config import Settings
from club_api.db.mysql import Database
from club_api.modules.auth.service import AuthService
from club_api.modules.campaigns.service import donated_by_campaigns
from club_api.modules.media.service import PUBLISHED_IMAGE_PARAM_COUNT, PUBLISHED_IMAGE_SQL
from club_api.modules.portfolio.cohorts import open_cohorts, with_starts
from club_api.modules.telegram.faq import MAX_QUERY_STEMS, parse_query, program_to_bot, search


def test_faq_search_bounds_stems_and_runs_fast():
    programs = [
        program_to_bot(
            {
                "id": str(i),
                "title": f"Программа правового регулирования корпоративных споров {i}",
                "description": "Подробное описание программы повышения квалификации для юристов " * 10,
                "modules": [{"title": f"Модуль {m} правовой анализ"} for m in range(8)],
                "price": 5000000,
                "format": "онлайн",
            }
        )
        for i in range(60)
    ]
    query = " ".join(f"слово{i}" for i in range(120))
    parsed = parse_query(query)
    assert len(parsed["stems"]) == MAX_QUERY_STEMS
    started = time.perf_counter()
    search(query, programs, parsed=parsed)
    assert (time.perf_counter() - started) < 0.05


@pytest.mark.asyncio
async def test_auth_request_cache_avoids_duplicate_lookups():
    settings = Settings(AUTH_SECRET="synthetic-cache-secret-for-tests-only")
    auth = AuthService(settings, SimpleNamespace(pool=True), SimpleNamespace())
    token = auth.staff_session("11111111-1111-1111-1111-111111111111", "admin", version=1)
    auth.admin_session = AsyncMock(
        return_value={"userId": "11111111-1111-1111-1111-111111111111", "role": "admin", "jti": "j1"}
    )
    request = SimpleNamespace(headers={"authorization": f"Bearer {token}"}, services=SimpleNamespace())
    first = await auth.resolve_admin(request)
    second = await auth.resolve_admin(request)
    assert first == second and auth.admin_session.await_count == 1


@pytest.mark.asyncio
async def test_database_pool_reuses_healthy_connection_and_resets_locks():
    db = Database(
        Settings(
            AUTH_SECRET="synthetic-pool-secret-for-tests-only", CHECKOUT_DATABASE_URL="mariadb://u:p@localhost/club"
        )
    )
    events = []

    class FakeConnection:
        def __init__(self):
            self.closed = False

        async def run(self, fn, *args, **kwargs):
            return fn(*args, **kwargs)

        def connect(self):
            events.append("connect")

        def healthy(self):
            events.append("healthy")
            return True

        def reset_for_pool(self):
            events.append("reset")
            return True

        async def close(self):
            self.closed = True
            events.append("close")

    created = []
    monkey = FakeConnection()
    created.append(monkey)

    async def acquire_first():
        if db.idle:
            conn, _ = db.idle.pop()
            if await conn.run(conn.healthy):
                return conn
        await monkey.run(monkey.connect)
        return monkey

    db.acquire = acquire_first
    async with db.connection():
        pass
    async with db.connection():
        pass
    await db.close()
    assert events == ["connect", "reset", "healthy", "reset", "close"]


@pytest.mark.asyncio
async def test_empty_in_short_circuits_and_media_union_sql():
    store = SimpleNamespace(read=AsyncMock(), aggregate=AsyncMock())
    state = SimpleNamespace(store=store)
    assert await open_cohorts(state, []) == []
    assert await with_starts(state, [{"id": "o1", "cohort_id": None}]) == [
        {"id": "o1", "cohort_id": None, "starts_on": None}
    ]
    assert await donated_by_campaigns(state, []) == {}
    store.read.assert_not_awaited()
    store.aggregate.assert_not_awaited()
    assert "UNION ALL" in PUBLISHED_IMAGE_SQL and PUBLISHED_IMAGE_PARAM_COUNT > 0
