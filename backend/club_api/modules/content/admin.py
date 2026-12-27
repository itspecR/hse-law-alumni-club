from datetime import UTC, datetime
from typing import Annotated, Literal, get_args

from django.http import HttpRequest
from django.urls import path
from pydantic import Field, field_validator

from club_api.core.errors import ApiError
from club_api.core.models import club_moment, guid, partial, touched, web_url, with_slug
from club_api.core.schemas import Body
from club_api.core.views import api_view, defer, endpoint, parse_body
from club_api.modules.auth.service import require_admin
from club_api.modules.catalog.scope import DPO_PROGRAMS
from club_api.modules.content.home_sections import (
    HOME_SLUG,
    SECTIONS,
    HomeSection,
    resolve_sections,
    section_specs,
    unique_sections,
)
from club_api.modules.content.routes import PAGE_TEXTS
from club_api.observability.audit import audit

HERO_SUBTITLE_LIMIT = 200
PAGE_TITLE_LIMIT = 255
PAGE_BODY_LIMIT = 20000
PAGE_META_DESCRIPTION_LIMIT = 300
SLUG_TABLES = ("programs", "products", "news", "podcasts")
DATED_TABLES = (*SLUG_TABLES, "club_campaigns")
DPO_ADMIN_FIELDS = (
    "id",
    "slug",
    "title",
    "direction",
    "format",
    "duration",
    "price",
    "status",
    "enrollment",
    "source_url",
    "dates",
    "document",
    "cover",
)


class NewsBody(Body):
    title: str = Field(min_length=3, max_length=255)
    published_at: str | None = Field(default=None, max_length=64)
    excerpt: str | None = Field(default=None, max_length=2000)
    body: str | None = Field(default=None, max_length=100000)
    cover: str | None = Field(default=None, max_length=255)
    source_url: str | None = Field(default=None, max_length=255)
    origin: Literal["club", "faculty"] = "club"
    status: Literal["draft", "published", "archived"] = "draft"

    @field_validator("published_at")
    @classmethod
    def valid_moment(cls, value):
        return club_moment(value) if value else None

    @field_validator("source_url")
    @classmethod
    def valid_source(cls, value):
        return web_url(value)


class Variant(Body):
    sku: str = Field(min_length=1, max_length=80)
    size: str | None = Field(default=None, max_length=80)
    color: str | None = Field(default=None, max_length=80)
    stock: int = Field(ge=0, le=1000000)


class ProductBody(Body):
    title: str = Field(min_length=3, max_length=255)
    category: str = Field(min_length=2, max_length=100)
    price: int = Field(ge=0, le=9007199254740991)
    stock: int = Field(default=0, ge=0, le=1000000)
    description: str | None = Field(default=None, max_length=50000)
    variants_json: list[Variant] | None = Field(default=None, max_length=100)
    images: list[str] | None = Field(default=None, max_length=30)
    status: Literal["draft", "published", "archived"] = "published"


async def write_content(state, table, data, *, id=None, connection=None):
    data = dict(data)
    if table in SLUG_TABLES:
        data = await with_slug(state.store, table, data, id, connection)
    if table in DATED_TABLES:
        data = touched(data)
    if table == "news" and data.get("published_at") is None:
        data.pop("published_at", None)
    if table == "programs" and "start" in data:
        start = data.pop("start")
        data["dates"] = {"start": start} if start else None
    if table == "products" and data.get("variants_json"):
        skus = [row["sku"] for row in data["variants_json"]]
        if len(skus) != len(set(skus)):
            raise ApiError(400, "Артикулы вариантов должны различаться.")
    if id is not None:
        if table == "products" and any(key in data for key in ("stock", "variants_json")):
            async with state.database.transaction() as connection:
                await product_reservations(connection, id)
                return await state.store.update(table, data, id=id, connection=connection)
        return await state.store.update(table, data, id=id, connection=connection)
    if table == "news":
        data.setdefault("published_at", datetime.now(UTC))
    if table == "podcasts" and data.get("sort") is None:
        rows = await state.store.read(table, fields=("sort",), limit=-1, connection=connection)
        data["sort"] = max((row["sort"] or 0 for row in rows), default=0) + 1
    return await state.store.create(table, data, connection=connection)


async def save_content(state, table, data, relation, *, id=None):
    if not relation:
        return await write_content(state, table, data, id=id)
    data, links = relation.split(data)
    async with state.database.transaction() as connection:
        data = await relation.prepare(state, data, links, id, connection)
        row = await write_content(state, table, data, id=id, connection=connection) if data or id is None else {}
        if links is not None:
            await relation.save(state, id or row["id"], links, connection)
    return row


async def require_scope(state, table, id, filters):
    if filters and not await state.store.read(table, filters={**filters, "id": {"_eq": id}}, fields=("id",), limit=1):
        raise ApiError(404, "Запись не найдена.")


async def product_reservations(connection, id):
    row = await (await connection.execute("SELECT id FROM products WHERE id=%s FOR UPDATE", (id,))).fetchone()
    if not row:
        raise ApiError(404, "Товар не найден.")
    active = await (
        await connection.execute(
            "SELECT c.order_id FROM club_checkout_commits c JOIN orders o ON o.id=c.order_id WHERE c.released=false AND o.status NOT IN ('done','canceled','expired') AND JSON_CONTAINS(c.reservations,JSON_OBJECT('id',%s)) LIMIT 1",
            (id,),
        )
    ).fetchone()
    if active:
        raise ApiError(409, "Товар зарезервирован в незавершенной заявке. Сначала завершите или отмените ее.")


def content_crud(
    route, table, model, *, sort, fields, subject, notify=None, scope=None, relation=None, guard=None, check=None
):
    patch_model = partial(model)
    scope = scope or {}
    filters = {name: {"_eq": value} for name, value in scope.items()}
    name = route.strip("/").replace("/", "_")

    @api_view(permission=require_admin)
    async def listing(request: HttpRequest):
        await require_admin(request)
        state = request.services
        rows = await state.store.read(table, filters=filters or None, sort=sort, fields=fields, limit=-1)
        return await relation.attach(state, rows) if relation else rows

    @api_view(body=model, permission=require_admin)
    async def create(request: HttpRequest):
        admin = await require_admin(request)
        body = parse_body(request, model)
        data = body.model_dump(exclude_unset=False)
        data = {
            key: value
            for key, value in data.items()
            if value is not None
            or key in body.model_fields_set
            or type(None) in get_args(model.model_fields[key].annotation)
        }
        row = await save_content(request.services, table, {**data, **scope}, relation)
        await audit(
            request,
            subject + ".create",
            actor="admin:" + admin["userId"],
            subject=subject + ":" + row["id"],
            detail={
                key: value
                for key, value in data.items()
                if key in ("title", "year", "price", "stock", "status", "is_free")
            },
        )
        if notify and data.get("status") == "published":
            defer(
                request,
                request.services.push.to_all,
                {"title": notify, "body": data["title"], "url": route.replace("/admin", "")},
            )
        warnings = check(data) if check else []
        return {
            "ok": True,
            "id": row["id"],
            **({"slug": row["slug"]} if table in ("programs", "products") else {}),
            **({"warnings": warnings} if warnings else {}),
        }

    @api_view(body=patch_model, permission=require_admin)
    async def patch(request: HttpRequest, id: str):
        admin = await require_admin(request)
        body = parse_body(request, patch_model)
        data = body.model_dump(exclude_unset=True)
        await require_scope(request.services, table, guid(id), filters)
        await save_content(request.services, table, data, relation, id=guid(id))
        await audit(
            request, subject + ".patch", actor="admin:" + admin["userId"], subject=subject + ":" + id, detail=data
        )
        warnings = check(data) if check else []
        return {"ok": True, **({"warnings": warnings} if warnings else {})}

    @api_view(permission=require_admin)
    async def delete(request: HttpRequest, id: str):
        admin = await require_admin(request)
        state, id = (request.services, guid(id))
        await require_scope(state, table, id, filters)
        if guard:
            async with state.database.transaction() as connection:
                await guard(connection, id)
                await state.store.delete(table, id=id, connection=connection)
        else:
            await state.store.delete(table, id=id)
        await audit(request, subject + ".delete", actor="admin:" + admin["userId"], subject=subject + ":" + id)
        return {"ok": True}

    return [
        path(route.lstrip("/"), endpoint({"GET": listing, "POST": create}), name=name + "_collection"),
        path(route.lstrip("/") + "/<str:id>", endpoint({"PATCH": patch, "DELETE": delete}), name=name + "_item"),
    ]


@api_view(permission=require_admin)
async def dpo_programs(request: HttpRequest):
    await require_admin(request)
    return await request.services.store.read(
        "programs", filters=DPO_PROGRAMS, sort=("title",), fields=DPO_ADMIN_FIELDS, limit=-1
    )


urlpatterns = []

urlpatterns += content_crud(
    "/admin/news",
    "news",
    NewsBody,
    sort=("-published_at",),
    fields=("id", "slug", "title", "excerpt", "body", "published_at", "status", "source_url", "cover", "origin"),
    subject="news",
)
urlpatterns.append(path("admin/programs", endpoint({"GET": dpo_programs}), name="admin_programs_collection"))
urlpatterns += content_crud(
    "/admin/products",
    "products",
    ProductBody,
    guard=product_reservations,
    sort=("title",),
    fields=("id", "slug", "title", "category", "price", "stock", "status", "variants_json", "description", "images"),
    subject="product",
)


class HeroBody(Body):
    badge: str = None
    title_pre: str = None
    title_accent: str = None
    subtitle: str = Field(default=None, max_length=HERO_SUBTITLE_LIMIT)
    cta_primary: str = None
    history_eyebrow: str = Field(default=None, max_length=80)
    history_title: str = Field(default=None, max_length=200)
    history_hint: str = Field(default=None, max_length=200)
    marquee: list[Annotated[str, Field(max_length=60)]] = Field(default=None, max_length=20)


class CtaBody(Body):
    title: str = None
    button: str = None


class PageBody(Body):
    hero: HeroBody = None
    cta: CtaBody = None
    title: str = Field(default=None, max_length=PAGE_TITLE_LIMIT)
    body: str = Field(default=None, max_length=PAGE_BODY_LIMIT)
    meta_title: str = Field(default=None, max_length=PAGE_TITLE_LIMIT)
    meta_description: str = Field(default=None, max_length=PAGE_META_DESCRIPTION_LIMIT)
    sections: list[HomeSection] = Field(default=None, max_length=len(SECTIONS))

    @field_validator("sections")
    @classmethod
    def sections_once(cls, value):
        return unique_sections(value)


async def page(store, slug, *, connection=None):
    rows = await store.read(
        "pages",
        filters={"slug": {"_eq": slug}},
        fields=(
            "id",
            "slug",
            "title",
            *PAGE_TEXTS,
            "sections",
            "blocks.collection",
            "blocks.item:block_hero.*",
            "blocks.item:block_cta.*",
        ),
        limit=1,
        connection=connection,
    )
    if not rows:
        raise ApiError(404, "Страница не найдена.")
    return rows[0]


@api_view(permission=require_admin)
async def admin_page(request: HttpRequest, slug: str):
    await require_admin(request)
    row = await page(request.services.store, slug)
    return {
        "slug": row["slug"],
        "title": row["title"],
        **{name: row[name] for name in PAGE_TEXTS},
        **home_layout(row),
        "blocks": {
            block["collection"].removeprefix("block_"): block["item"]
            for block in row["blocks"]
            if block["collection"] and block["item"]
        },
    }


def home_layout(row):
    if row["slug"] != HOME_SLUG:
        return {}
    return {"sections": resolve_sections(row.get("sections")), "section_specs": section_specs()}


@api_view(body=PageBody, permission=require_admin)
async def patch_page(request: HttpRequest, slug: str):
    admin = await require_admin(request)
    body = parse_body(request, PageBody)
    if body.sections is not None and slug != HOME_SLUG:
        raise ApiError(400, "Разделы настраиваются только у главной страницы.")
    state = request.services
    async with state.database.transaction() as connection:
        row = await page(state.store, slug, connection=connection)
        for block in row["blocks"]:
            data = (
                body.hero
                if block["collection"] == "block_hero"
                else body.cta
                if block["collection"] == "block_cta"
                else None
            )
            if data is not None and block["item"]:
                await state.store.update(
                    block["collection"],
                    data.model_dump(exclude_unset=True),
                    id=block["item"]["id"],
                    connection=connection,
                )
        texts = body.model_dump(exclude_unset=True, include={"title", "sections", *PAGE_TEXTS})
        if texts:
            await state.store.update("pages", texts, id=row["id"], connection=connection)
    await audit(
        request,
        "page.patch",
        actor="admin:" + admin["userId"],
        subject="page:" + slug,
        detail={"hero": body.hero is not None, "cta": body.cta is not None, "texts": sorted(texts)},
    )
    return {"ok": True}
