import logging
import uuid
from datetime import timedelta

from django.utils import timezone

from club_api.core.errors import ApiError

logger = logging.getLogger("club.fiscal")
SALE = "sale"
PENDING = "pending"
REGISTERED = "registered"
SUCCESS = "success"
FAILED = "failed"
POLL_SECONDS = 60
RETRY_SECONDS = (60, 300, 900, 3600)
MAX_ATTEMPTS = 8
MAX_POLL_HOURS = 24
DRAIN_LIMIT = 20
FISCAL_FIELDS = ("fiscalDocument", "fiscalSign", "fiscalDrive", "fiscalTime", "fiscalAmount")
REJECTED = "Касса отклонила чек"
TIMED_OUT = "Превышено время ожидания ответа онлайн-кассы"


def receipts():
    from club_api.db.models import FiscalReceipts

    return FiscalReceipts.objects


def retry_delay(attempts):
    return timedelta(seconds=RETRY_SECONDS[min(attempts, len(RETRY_SECONDS)) - 1])


def failure_notice(number, reason):
    return f"Чек по заявке {number or 'без номера'} не прошел в онлайн-кассе: {reason}. Проверьте документ в кабинете БИФИТ."


class FiscalQueue:
    def __init__(self, state):
        self.state = state

    async def enqueue(self, order_id, receipt, kind=SALE):
        if order_id is None:
            raise ApiError(400, "Не указана заявка для фискализации.")
        async with self.state.database.transaction() as connection:
            await connection.lock(f"fiscal:{order_id}:{kind}")

            def create():
                existing = receipts().filter(order_id=order_id, kind=kind).first()
                if existing:
                    return existing.idempotency_key
                key = str(uuid.uuid4())
                receipts().create(order_id=order_id, kind=kind, idempotency_key=key, request=receipt)
                return key

            return await connection.run(create)

    async def due(self, limit):
        async with self.state.database.connection() as connection:
            return await connection.run(
                lambda: list(
                    receipts()
                    .filter(status__in=(PENDING, REGISTERED), next_attempt_at__lte=timezone.now())
                    .order_by("next_attempt_at", "id")
                    .values_list("id", flat=True)[:limit]
                )
            )

    async def load(self, id):
        async with self.state.database.connection() as connection:
            return await connection.run(lambda: receipts().select_related("order").filter(pk=id).first())

    async def save(self, id, *, expected_status=None, **fields):
        def update_row():
            query = receipts().filter(pk=id)
            if expected_status is not None:
                query = query.filter(status=expected_status)
            return query.update(updated_at=timezone.now(), **fields)

        return await self.state.database.orm(update_row)

    async def drain(self, limit=DRAIN_LIMIT):
        result = {"registered": 0, "succeeded": 0, "failed": 0, "waiting": 0}
        if not self.state.database.pool or not self.state.bifit.enabled:
            return result
        async with self.state.database.connection() as lock_conn:
            if not await lock_conn.lock("fiscal.drain", wait=0):
                return result
            try:
                for id in await self.due(limit):
                    try:
                        receipt = await self.load(id)
                        if receipt and receipt.status in (PENDING, REGISTERED):
                            outcome = await self.advance(receipt)
                            if outcome in result:
                                result[outcome] += 1
                    except Exception:
                        logger.error("Ошибка обработки фискального чека")
            finally:
                await lock_conn.unlock("fiscal.drain")
        return result

    async def advance(self, receipt):
        try:
            if receipt.status == PENDING:
                return await self.register(receipt)
            answer = await self.state.bifit.document(receipt.document_id)
        except ApiError as error:
            if 400 <= error.status < 500:
                return await self.fail(receipt, error.message, expected_status=receipt.status)
            return await self.retry(receipt, error.message)
        if answer["status"] == "SUCCESS":
            fiscal = {name: answer.get(name) for name in FISCAL_FIELDS}
            updated = await self.save(
                receipt.pk, expected_status=REGISTERED, status=SUCCESS, fiscal=fiscal, last_error=None
            )
            return "succeeded" if updated else "skipped"
        if answer["status"] == "FAIL":
            return await self.fail(receipt, REJECTED, expected_status=REGISTERED)
        now = timezone.now()
        if receipt.created_at and now - receipt.created_at >= timedelta(hours=MAX_POLL_HOURS):
            return await self.fail(receipt, TIMED_OUT, expected_status=REGISTERED)
        delay = min(3600, POLL_SECONDS * (2 ** min(receipt.attempts, 6)))
        await self.save(
            receipt.pk,
            expected_status=REGISTERED,
            attempts=receipt.attempts + 1,
            next_attempt_at=now + timedelta(seconds=delay),
        )
        return "waiting"

    async def register(self, receipt):
        document = await self.state.bifit.register(receipt.request, receipt.idempotency_key)
        updated = await self.save(
            receipt.pk,
            expected_status=PENDING,
            status=REGISTERED,
            document_id=document,
            attempts=0,
            last_error=None,
            next_attempt_at=timezone.now() + timedelta(seconds=POLL_SECONDS),
        )
        return "registered" if updated else "skipped"

    async def retry(self, receipt, reason):
        attempts = receipt.attempts + 1
        if attempts >= MAX_ATTEMPTS:
            return await self.fail(receipt, reason, expected_status=receipt.status, attempts=attempts)
        await self.save(
            receipt.pk,
            expected_status=receipt.status,
            attempts=attempts,
            last_error=reason,
            next_attempt_at=timezone.now() + retry_delay(attempts),
        )
        return "waiting"

    async def fail(self, receipt, reason, *, expected_status=None, attempts=None):
        fields = {"status": FAILED, "last_error": reason}
        if attempts is not None:
            fields["attempts"] = attempts
        updated = await self.save(receipt.pk, expected_status=expected_status, **fields)
        if updated:
            await self.state.notifications.office_text(failure_notice(receipt.order and receipt.order.number, reason))
            return "failed"
        return "skipped"
