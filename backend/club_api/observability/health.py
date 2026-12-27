import asyncio
import logging
import os
import time
from datetime import UTC, datetime

logger = logging.getLogger("club.health")

DATABASE_READY_SQL = (
    "SELECT c.key_hash,s.id,p.path,o.status,o.owner_user_id,f.kind,t.token_hash,r.token_key,"
    "cm.slug,dn.number,fr.status,ec.purpose,a.id,u.password,l.id,m.filename_disk,"
    "od.number,pr.slug,pg.slug,pc.starts_on,ev.starts_at,er.attended,nw.slug,pd.is_free,al.event "
    "FROM club_checkout_commits c,club_support_tickets s,club_page_views p,club_mail_outbox o,"
    "club_faq_events f,club_telegram_links t,club_auth_revocations r,club_campaigns cm,"
    "club_donations dn,club_fiscal_receipts fr,club_email_codes ec,alumni a,directus_users u,"
    "levels l,directus_files m,orders od,products pr,programs pg,program_cohorts pc,events ev,"
    "event_rsvps er,news nw,podcasts pd,audit_log al LIMIT 0"
)


async def build_health(state):
    start = time.monotonic()
    try:
        if not await asyncio.to_thread(os.access, state.settings.UPLOADS_PATH, os.R_OK | os.W_OK | os.X_OK):
            raise PermissionError
        storage = {"id": "storage", "name": "Файлы сайта", "status": "ok", "detail": "Контрольный запрос выполнен"}
    except OSError as error:
        logger.warning("Проверка хранилища не выполнена", extra={"error_type": type(error).__name__})
        storage = {
            "id": "storage",
            "name": "Файлы сайта",
            "status": "error",
            "detail": "Контрольный запрос не выполнен",
        }
    storage["latency_ms"] = round((time.monotonic() - start) * 1000)
    database = {"id": "database", "name": "База данных"}
    if state.database.pool:
        start = time.monotonic()
        try:
            async with asyncio.timeout(3):
                await state.database.rows(DATABASE_READY_SQL)
            database.update(status="ok", detail="Контрольный запрос выполнен")
        except Exception as error:
            logger.warning("Проверка базы данных не выполнена", extra={"error_type": type(error).__name__})
            database.update(status="error", detail="Контрольный запрос не выполнен")
        database["latency_ms"] = round((time.monotonic() - start) * 1000)
    else:
        database.update(status="disabled", detail="Подключение не настроено; оформление недоступно")
    checks = [{"id": "api", "name": "Сайт", "status": "ok", "detail": "Работает"}, storage, database]
    for id, name, configured, text in (
        (
            "telegram",
            "Telegram-бот",
            bool(state.settings.secret("TELEGRAM_BOT_TOKEN")),
            "Бот настроен, работа не проверялась",
        ),
        (
            "email",
            "Электронная почта",
            bool(state.settings.SMTP_HOST),
            "Почта настроена, отправка не проверялась",
        ),
        (
            "push",
            "Push-уведомления",
            bool(state.settings.VAPID_PUBLIC_KEY and state.settings.secret("VAPID_PRIVATE_KEY")),
            "Уведомления настроены, доставка не проверялась",
        ),
    ):
        checks.append(
            {
                "id": id,
                "name": name,
                "status": "unknown" if configured else "disabled",
                "detail": text if configured else "Не настроено",
            }
        )
    return {
        "checked_at": datetime.now(UTC).isoformat().replace("+00:00", "Z"),
        "uptime_seconds": int(time.monotonic() - state.started_at),
        "status": "degraded" if storage["status"] == "error" or database["status"] != "ok" else "partial",
        "checks": checks,
    }
