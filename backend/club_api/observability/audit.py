import json
import logging
from uuid import uuid4

from club_api.core.security import client_ip

logger = logging.getLogger("club.audit")


async def audit(request, event, *, actor="system", subject=None, detail=None):
    ip = client_ip(request)
    try:
        database = getattr(request.services, "database", None)
        if database and database.pool:
            payload = json.dumps(detail, ensure_ascii=False, default=str) if detail is not None else None
            await database.execute(
                "INSERT INTO audit_log(id,event,actor,subject,detail,ip) VALUES(%s,%s,%s,%s,%s,%s)",
                (str(uuid4()), event, actor, subject, payload, ip),
            )
            return
        await request.services.store.create(
            "audit_log",
            {"event": event, "actor": actor, "subject": subject, "detail": detail, "ip": ip},
        )
    except Exception as error:
        logger.error("Не удалось сохранить запись аудита", extra={"error_type": type(error).__name__})
