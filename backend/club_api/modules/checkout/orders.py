import json
import logging
from typing import Literal
from uuid import UUID, uuid4

from django.http import HttpRequest, JsonResponse
from pydantic import Field, field_validator

from club_api.core.errors import ApiError
from club_api.core.names import PersonName
from club_api.core.schemas import SAFE_INTEGER_MAX, Body
from club_api.core.views import api_view, parse_body
from club_api.domain import effective_discount, order_totals, rubles
from club_api.modules.auth.routes import EmailBody, RegisterBody
from club_api.modules.auth.service import require_alumni
from club_api.modules.catalog.lookup import lookup_catalog, variant_label
from club_api.modules.checkout.cart import cart_session, load_cart
from club_api.modules.checkout.payments import secure_payment_url
from club_api.modules.checkout.store import digest
from club_api.modules.notifications.mail import CLUB_NAME, club_subject
from club_api.modules.portfolio.captcha import RETRY_MESSAGE, CaptchaBody, require_captcha
from club_api.modules.portfolio.cohorts import with_starts
from club_api.observability.audit import audit

logger = logging.getLogger("club.orders")
ROUTE_LIMITS = {"/orders": 6}
IDEMPOTENCY_KEY_LENGTH = 36


class OrderBody(Body):
    contact_fio: PersonName
    contact_phone: str = Field(min_length=5, max_length=40)
    contact_email: str = Field(max_length=128)
    fulfillment: Literal["pickup", "delivery"]
    address: str | None = Field(default=None, max_length=500)
    comment: str | None = Field(default=None, max_length=2000)
    consent_pdn: Literal[True]
    website: str = Field(default="", max_length=0)
    captcha: CaptchaBody | None = None

    @field_validator("contact_phone")
    @classmethod
    def valid_phone(cls, value):
        cleaned = value.strip()
        if len(cleaned) < 5:
            raise ValueError("Некорректный телефон")
        return cleaned

    @field_validator("contact_email")
    @classmethod
    def valid_email(cls, value):
        return EmailBody.email_valid(value)

    @field_validator("consent_pdn", mode="before")
    @classmethod
    def explicit_consent(cls, value):
        return RegisterBody.explicit_consent(value)


def json_string(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def order_key(request, session):
    supplied_key = request.headers.get("idempotency-key")
    if supplied_key is not None:
        try:
            if len(supplied_key) != IDEMPOTENCY_KEY_LENGTH:
                raise ValueError
            UUID(supplied_key)
        except ValueError as error:
            raise ApiError(400, RETRY_MESSAGE) from error
    return digest(session + ":" + (supplied_key or str(uuid4())))


def priced_items(catalog, items):
    unavailable, priced = [], []
    for item in items:
        info = catalog.get(item["type"] + ":" + item["ref_id"])
        if not info:
            unavailable.append(item["title"] or item["ref_id"])
        else:
            label = variant_label(info, item.get("variant_sku"))
            priced.append({**item, "price": info["price"], "title": info["title"], "variant_label": label})
    return priced, list(dict.fromkeys(unavailable))


def unavailable_reply(unavailable):
    return JsonResponse(
        {
            "error": f"Эти позиции больше недоступны: {', '.join(unavailable)}. Удалите их из корзины и оформите заявку заново.",
            "unavailable": unavailable,
        },
        status=409,
        safe=False,
    )


def alumni_discount(alumni):
    if not alumni:
        return effective_discount(False, 0, 0)
    return effective_discount(
        alumni["verification_status"] == "verified", alumni["points_cached"] or 0, alumni["personal_discount"] or 0
    )


def checked_totals(priced, discount):
    totals = order_totals(priced, discount)
    if not all(type(totals[name]) is int and 0 <= totals[name] <= SAFE_INTEGER_MAX for name in ("subtotal", "total")):
        raise ApiError(400, "Некорректная сумма заявки.")
    return totals


def order_type(priced):
    types = {item["type"] for item in priced}
    return "mixed" if len(types) > 1 else next(iter(types))


def order_base(body, alumni, priced, totals, discount, payments_enabled):
    return {
        "alumni_id": alumni["id"] if alumni else None,
        "type": order_type(priced),
        "items_json": priced,
        "subtotal": totals["subtotal"],
        "member_discount": discount,
        "total_estimate": totals["total"],
        "contact_fio": body.contact_fio,
        "contact_phone": body.contact_phone,
        "contact_email": body.contact_email,
        "fulfillment": body.fulfillment,
        "address": body.address,
        "comment": body.comment,
        "consent_pdn": True,
        "status": "new",
        "payment_status": "pending" if payments_enabled and totals["total"] > 0 else None,
    }


def order_summary(priced):
    return "; ".join(
        item["title"]
        + (f" ({item.get('variant_label') or item['variant_sku']})" if item.get("variant_sku") else "")
        + f" ×{item['qty']}"
        for item in priced
    )


async def start_payment(state, number, total, email, receipt):
    try:
        payment = await state.payments.create(
            number, total, f"Заявка {number} · Клуб выпускников факультета права НИУ ВШЭ", email
        )
        await state.payments.record(number, payment)
        if url := secure_payment_url((payment.get("confirmation") or {}).get("confirmation_url")):
            receipt["payment_url"] = url
    except Exception:
        logger.error("Не удалось создать платеж по заявке")
        await state.payments.creation_failed(number)


def receipt_line(body, priced):
    if not any(item["type"] == "merch" for item in priced):
        return ""
    if body.fulfillment == "delivery":
        return f"Получение: доставка по адресу {body.address.strip()}.\n"
    return "Получение: самовывоз.\n"


async def notify_order(state, body, number, priced, totals, discount):
    summary = order_summary(priced)
    notified = await state.notifications.order_notice(number, summary, totals["total"], discount)
    await state.notifications.mail_applicant(
        body.contact_email,
        club_subject(f"Заявка {number} принята"),
        f"Здравствуйте, {body.contact_fio}!\n\nВаша заявка {number} принята.\n{summary}\n"
        f"Предварительная сумма {rubles(totals['total'])}.\n{receipt_line(body, priced)}"
        f"\nМы свяжемся с Вами, чтобы подтвердить детали.\n\n{CLUB_NAME}",
    )
    return notified


@api_view(body=OrderBody)
async def create_order(request: HttpRequest):
    body = parse_body(request, OrderBody)
    state, session = (request.services, cart_session(request))
    if body.fulfillment == "delivery" and (not (body.address or "").strip()):
        raise ApiError(400, "Укажите адрес доставки.")
    alumni = await state.auth.resolve_alumni(request)
    key = order_key(request, session)
    request_hash = digest(
        json_string(
            {
                "body": body.model_dump(exclude_unset=True, exclude={"captcha"}),
                "alumni": alumni["id"] if alumni else None,
            }
        )
    )
    if previous := (await state.checkout.replay(key, request_hash)):
        return previous
    await require_captcha(state, body.captcha)
    cart = await load_cart(state.store, session)
    if not cart or not cart["items"]:
        raise ApiError(400, "Корзина пуста.")
    items = cart["items"]
    priced, unavailable = priced_items(await lookup_catalog(state.store, items), items)
    if unavailable:
        return unavailable_reply(unavailable)
    discount = alumni_discount(alumni)
    totals = checked_totals(priced, discount)
    base = order_base(body, alumni, priced, totals, discount, state.payments.enabled)
    result = await state.checkout.commit(
        session=session, key=key, request_hash=request_hash, cart_id=cart["id"], cart_items=items, base=base
    )
    if result["replay"]:
        return result["replay"]
    if alumni and base["type"] in ("merch", "mixed"):
        await state.gamification.refresh_achievements(alumni["id"])
    number = result["number"]
    receipt = {
        "number": number,
        "status": "new",
        "member_discount": discount,
        "subtotal": totals["subtotal"],
        "total_estimate": totals["total"],
        "notified": False,
    }
    if state.payments.enabled and totals["total"] > 0:
        await start_payment(state, number, totals["total"], body.contact_email, receipt)
    receipt["notified"] = await notify_order(state, body, number, priced, totals, discount)
    await audit(
        request,
        "order.created",
        actor="alumni:" + alumni["id"] if alumni else "guest",
        subject="order:" + number,
        detail={"total": totals["total"], "discount": discount, "type": base["type"]},
    )
    try:
        await state.checkout.save_receipt(key, receipt)
    except Exception:
        logger.error("Не удалось обновить квитанцию после сохранения заявки")
    return receipt


@api_view(permission=require_alumni)
async def my_orders(request: HttpRequest):
    alumni = await require_alumni(request)
    orders = await request.services.store.read(
        "orders",
        filters={"alumni_id": {"_eq": alumni["id"]}},
        sort=("-created_at",),
        limit=50,
        fields=(
            "number",
            "type",
            "status",
            "subtotal",
            "member_discount",
            "total_estimate",
            "created_at",
            "items_json",
            "fulfillment",
            "payment_status",
            "participants",
            "organization",
            "office_discount",
            "discount_source",
            "promo_code",
            "cohort_id",
        ),
    )
    return await with_starts(request.services, orders)
