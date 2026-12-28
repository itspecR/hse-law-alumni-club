import re
from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock

from test_community_integration import account

from club_api.modules.events.notifications import announce
from club_api.modules.notifications.mail import CLUB_NAME

EVENT = {
    "id": "event-1",
    "slug": "vstrecha-kluba",
    "title": "Встреча клуба",
    "starts_at": "2026-11-01T12:00:00Z",
    "format": "online",
    "location": None,
    "reg_url": None,
}


async def test_announcement_letter_follows_style():
    sent = []

    async def capture(to, subject, text):
        sent.append((to, subject, text))

    state = SimpleNamespace(
        push=SimpleNamespace(to_all=AsyncMock()),
        database=SimpleNamespace(rows=AsyncMock(return_value=[{"fio": "Анна", "email": "anna@example.test"}])),
        notifications=SimpleNamespace(send_email=capture),
        settings=SimpleNamespace(PUBLIC_URL="https://club.example.test"),
    )
    await announce(state, EVENT)
    [(to, subject, text)] = sent
    assert to == "anna@example.test" and subject == "Новое событие «Встреча клуба» - " + CLUB_NAME
    assert text.startswith("Здравствуйте, Анна!\n\nВ клубе новое событие.\n\nВстреча клуба\n01.11.2026 15:00 · онлайн")
    assert (
        "Записаться и добавить событие в календарь можно на странице события: "
        "https://club.example.test/events/vstrecha-kluba"
    ) in text
    state.push.to_all.assert_awaited_once_with(
        {"title": "Новое событие", "body": "Встреча клуба", "url": "/events/vstrecha-kluba"}
    )
    assert text.endswith("За участие начисляются баллы.\n\n" + CLUB_NAME)
    assert re.findall("[ёЁ–—]", subject + text) == []
    query = state.database.rows.await_args.args[0]
    assert "a.mailing_consent_at IS NOT NULL" in query and "u.status='active'" in query


async def test_announcement_with_external_registration_links_both_pages():
    sent = []

    async def capture(to, subject, text):
        sent.append(text)

    state = SimpleNamespace(
        push=SimpleNamespace(to_all=AsyncMock()),
        database=SimpleNamespace(rows=AsyncMock(return_value=[{"fio": None, "email": "anna@example.test"}])),
        notifications=SimpleNamespace(send_email=capture),
        settings=SimpleNamespace(PUBLIC_URL="https://club.example.test"),
    )
    await announce(state, {**EVENT, "slug": None, "reg_url": "https://reg.example.test/a"})
    [text] = sent
    assert (
        "Регистрация: https://reg.example.test/a\nПодробнее и файл для календаря: https://club.example.test/events/event-1"
        in text
    )
    assert "Записаться" not in text


async def test_announcement_emails_only_verified_members_with_mailing_consent(database_app, monkeypatch):
    with_consent_id, _ = await account(database_app, verified=True)
    await account(database_app, verified=True)
    await database_app.state.database.execute(
        "UPDATE alumni SET mailing_consent_at=%s,mailing_consent_version='2026-04-12' WHERE id=%s",
        (datetime.now(UTC), with_consent_id),
    )
    rows = await database_app.state.database.rows(
        "SELECT u.email FROM alumni a JOIN directus_users u ON u.id=a.user_id WHERE a.id=%s",
        (with_consent_id,),
    )
    expected_email = rows[0]["email"]
    sent = []

    async def capture(to, subject, text):
        sent.append((to, subject, text))
        return True

    monkeypatch.setattr(database_app.state.notifications, "send_email", capture)
    monkeypatch.setattr(database_app.state.push, "to_all", AsyncMock())
    await announce(database_app.state, EVENT)
    assert [to for to, _, _ in sent] == [expected_email]
