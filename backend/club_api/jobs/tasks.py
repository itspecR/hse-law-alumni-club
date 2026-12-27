import logging
from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

from club_api.core.models import parse_date
from club_api.modules.catalog import center
from club_api.modules.donations.service import forget_expired_donors
from club_api.modules.members.service import alumni_email
from club_api.modules.news.schedule import CHECK_MINUTE, scheduled_news
from club_api.modules.notifications.mail import CLUB_NAME, MAIL_RETENTION_DAYS, club_subject
from club_api.modules.portfolio.captcha import forget_expired

logger = logging.getLogger("club.jobs")
EXPIRED_NAME = "срок хранения истек"
RETENTION_BATCH_SIZE = 1000
MAX_RETENTION_BATCHES = 500
PAGE_VIEWS_RETENTION_DAYS = 365
FAQ_EVENTS_RETENTION_DAYS = 365


async def run_batched(database, query, params=()):
    for _ in range(MAX_RETENTION_BATCHES):
        changed = await database.execute(query, params)
        if not changed or changed < RETENTION_BATCH_SIZE:
            break


async def run_retention_step(name, operation):
    try:
        await operation()
    except Exception:
        logger.error("Ошибка очистки данных: %s", name)


async def retention(state):
    db = state.database
    steps = (
        (
            "support_tickets",
            lambda: run_batched(
                db, "DELETE FROM club_support_tickets WHERE expires_at<=now() LIMIT %s", (RETENTION_BATCH_SIZE,)
            ),
        ),
        (
            "orders",
            lambda: run_batched(
                db,
                "UPDATE orders SET contact_fio=%s,contact_phone='-',contact_email='-',address=NULL,comment=NULL,"
                "organization=NULL,office_reason=NULL "
                "WHERE created_at<DATE_SUB(now(),INTERVAL %s DAY) "
                "AND (contact_email IS NULL OR contact_email<>'-' OR organization IS NOT NULL OR office_reason IS NOT NULL) "
                "LIMIT %s",
                (EXPIRED_NAME, state.settings.ORDER_RETENTION_DAYS, RETENTION_BATCH_SIZE),
            ),
        ),
        ("donations", lambda: forget_expired_donors(state)),
        (
            "audit_log",
            lambda: run_batched(
                db,
                "DELETE FROM audit_log WHERE created_at<DATE_SUB(now(),INTERVAL %s DAY) LIMIT %s",
                (state.settings.AUDIT_RETENTION_DAYS, RETENTION_BATCH_SIZE),
            ),
        ),
        (
            "mail_outbox",
            lambda: run_batched(
                db,
                "DELETE FROM club_mail_outbox WHERE status IN ('sent','failed') "
                "AND created_at<DATE_SUB(now(),INTERVAL %s DAY) LIMIT %s",
                (MAIL_RETENTION_DAYS, RETENTION_BATCH_SIZE),
            ),
        ),
        ("captcha", lambda: forget_expired(state)),
        (
            "auth_revocations",
            lambda: run_batched(
                db, "DELETE FROM club_auth_revocations WHERE expires_at<=now() LIMIT %s", (RETENTION_BATCH_SIZE,)
            ),
        ),
        (
            "telegram_links",
            lambda: run_batched(
                db, "DELETE FROM club_telegram_links WHERE expires_at<=now() LIMIT %s", (RETENTION_BATCH_SIZE,)
            ),
        ),
        (
            "email_codes",
            lambda: run_batched(
                db,
                "DELETE FROM club_email_codes WHERE expires_at IS NOT NULL AND expires_at<=now() "
                "AND window_started_at<DATE_SUB(now(),INTERVAL 1 DAY) LIMIT %s",
                (RETENTION_BATCH_SIZE,),
            ),
        ),
        (
            "faq_events",
            lambda: run_batched(
                db,
                "DELETE FROM club_faq_events WHERE created_at<DATE_SUB(now(),INTERVAL %s DAY) LIMIT %s",
                (FAQ_EVENTS_RETENTION_DAYS, RETENTION_BATCH_SIZE),
            ),
        ),
        (
            "page_views",
            lambda: run_batched(
                db,
                "DELETE FROM club_page_views WHERE day<DATE_SUB(CURDATE(),INTERVAL %s DAY) LIMIT %s",
                (PAGE_VIEWS_RETENTION_DAYS, RETENTION_BATCH_SIZE),
            ),
        ),
    )
    for name, operation in steps:
        await run_retention_step(name, operation)


async def event_reminders(state):
    now = datetime.now(UTC)
    rows = await state.store.read(
        "events",
        filters={
            "status": {"_eq": "published"},
            "reminder_sent": {"_eq": False},
            "starts_at": {"_gt": now, "_lte": now + timedelta(days=1)},
        },
        fields=("id", "title", "starts_at", "location", "format", "reminder_sent"),
        limit=-1,
    )
    for event in rows:
        if event["reminder_sent"]:
            continue
        rsvps = await state.store.read(
            "event_rsvps", filters={"event_id": {"_eq": event["id"]}}, fields=("alumni_id",), limit=-1
        )
        when = parse_date(event["starts_at"]).astimezone(ZoneInfo("Europe/Moscow")).strftime("%H:%M")
        place = "онлайн" if event["format"] == "online" else event["location"] or ""
        await state.push.to_many(
            [row["alumni_id"] for row in rsvps],
            {
                "title": "Завтра событие клуба",
                "body": f"{event['title']}, начало в {when}{', ' + place if place else ''}",
                "url": "/events",
            },
        )
        await state.store.update("events", {"reminder_sent": True}, id=event["id"])


async def podcast_reminders(state):
    now = datetime.now(UTC)
    rows = await state.store.read(
        "alumni",
        filters={
            "status": {"_neq": "alumni_left"},
            "podcast_reminder_sent": {"_eq": False},
            "podcast_sub_until": {"_gt": now, "_lte": now + timedelta(days=10)},
        },
        fields=("id", "fio", "podcast_sub_until", "podcast_reminder_sent", "contacts_json"),
        limit=-1,
    )
    due = [row for row in rows if not row["podcast_reminder_sent"]]
    if not due:
        return
    await state.push.to_many(
        [row["id"] for row in due],
        {
            "title": "Подписка на подкасты заканчивается",
            "body": "Осталось меньше 10 дней. Продлите, чтобы не потерять доступ к выпускам.",
            "url": "/podcasts",
        },
    )
    for row in due:
        to = await alumni_email(state, row["id"]) or (row["contacts_json"] or {}).get("email")
        delivered = True
        if to and state.notifications.mail_enabled:
            until = parse_date(row["podcast_sub_until"]).astimezone(ZoneInfo("Europe/Moscow")).strftime("%d.%m.%Y")
            delivered = await state.notifications.send_email(
                to,
                club_subject("Подписка на подкасты заканчивается"),
                f"Здравствуйте{', ' + row['fio'] if row['fio'] else ''}!\n\nВаша подписка на подкасты клуба действует до {until}.\nПосле этой даты выпуски снова закроются.\n\nПродлить можно в разделе «Подкасты» на сайте клуба: {state.settings.PUBLIC_URL}/podcasts\n\n{CLUB_NAME}",
            )
        if delivered:
            await state.store.update("alumni", {"podcast_reminder_sent": True}, id=row["id"])


def scheduled(state):
    return [
        ("dpo-sync", lambda now: center.due(state, now), lambda: center.scheduled_sync(state)),
        ("event-reminders", lambda now: now.hour == 10 and now.minute == 0, lambda: event_reminders(state)),
        ("podcast-reminders", lambda now: now.hour == 11 and now.minute == 0, lambda: podcast_reminders(state)),
        ("retention", lambda now: now.hour == 4 and now.minute == 0, lambda: retention(state)),
        ("reserve-expiry", lambda now: now.minute % 15 == 0, state.checkout.expire_reservations),
        ("mail-outbox", lambda now: now.minute % 5 == 0, state.notifications.drain_mail),
        ("fiscal-receipts", lambda now: True, lambda: state.fiscal.drain()),
        (
            "news-sync",
            lambda now: state.settings.NEWS_SYNC_ENABLED == "true" and now.minute == CHECK_MINUTE,
            lambda: scheduled_news(state),
        ),
    ]
