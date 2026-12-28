import asyncio
import io
import logging

from club_api.core.errors import ApiError
from club_api.core.models import parse_date
from club_api.core.outgoing import IMAGE, Pacer, get_bytes, get_html, image_name
from club_api.db.queries import acquire_lock, release_lock
from club_api.modules.checkout.store import digest
from club_api.modules.content.admin import write_content
from club_api.modules.media.service import MAX_IMAGE_BYTES
from club_api.modules.news.article import escape, parse_article
from club_api.modules.news.sources import SOURCES, parse_source

logger = logging.getLogger("club.news")
CRAWL_DELAY_SECONDS = 3
MAX_IMPORTS_PER_RUN = 30
PAGE_HOSTS = {"pravo.hse.ru"}
IMAGE_HOSTS = {"pravo.hse.ru", "www.hse.ru"}
SYNC_LOCK = "news-sync"
MEDIA_KIND = "news"
FAILED = "Не удалось обновить источник. Повторите позже."
FAILURE_ALERT = 3


async def sync_news(state, *, delay=CRAWL_DELAY_SECONDS):
    async with state.database.connection() as connection:
        if not await acquire_lock(connection, SYNC_LOCK, wait=0):
            return {"busy": True, "sources": []}
        try:
            pacer = Pacer(delay)
            return {"busy": False, "sources": [await sync_source(state, pacer, source) for source in SOURCES]}
        finally:
            await release_lock(connection, SYNC_LOCK)


async def sync_source(state, pacer, source):
    try:
        await pacer.wait()
        html = await get_html(state, source["url"], allowed_hosts=PAGE_HOSTS)
        items = await asyncio.to_thread(parse_source, html, source["url"])
        if not items:
            raise ApiError(502, "Публикации не найдены.")
        known = await known_urls(state, [item["source_url"] for item in items])
        fresh = [item for item in items if item["source_url"] not in known][:MAX_IMPORTS_PER_RUN]
        added = sum([await import_item(state, pacer, source["id"], item) for item in fresh])
        await record_success(state, source["id"], len(items), added)
        return {"id": source["id"], "found": len(items), "added": added}
    except Exception as error:
        reason = failure(error)
        logger.warning("Источник новостей не обновлен: %s", reason, extra={"source": source["id"]})
        if await record_failure(state, source["id"], reason) == FAILURE_ALERT:
            await state.notifications.office_text(alert(source, reason))
        return {"id": source["id"], "error": reason}


def alert(source, reason):
    return (
        f"Источник новостей «{source['title']}» не отвечает {FAILURE_ALERT} проверки подряд: {reason} "
        "Новости с него не загружаются. Подробности в панели управления, раздел «Источники новостей»."
    )


def failure(error):
    return error.message if isinstance(error, ApiError) else FAILED


async def known_urls(state, urls=None):
    if urls is not None:
        unique = list(dict.fromkeys(urls))
        if not unique:
            return set()
        async with state.database.connection() as connection:

            def fetch():
                from club_api.db.models import News, NewsInbox

                inbox = set(
                    NewsInbox.objects.filter(source_url__in=unique)
                    .exclude(state="new")
                    .values_list("source_url", flat=True)
                )
                published = set(News.objects.filter(source_url__in=unique).values_list("source_url", flat=True))
                return inbox | published

            return {url for url in await connection.run(fetch) if url}
    rows = await state.database.rows(
        "SELECT source_url FROM club_news_inbox WHERE state<>'new' "
        "UNION SELECT source_url FROM news WHERE source_url IS NOT NULL"
    )
    return {row["source_url"] for row in rows}


async def import_item(state, pacer, source, item):
    saved = []
    try:
        await pacer.wait()
        html = await get_html(state, item["source_url"], allowed_hosts=PAGE_HOSTS)
        article = await asyncio.to_thread(parse_article, html, item["source_url"])
        if not article:
            raise ApiError(502, "Текст новости не найден.")
        if await already_published(state, item["title"], article["published_at"]):
            await remember(state.database, source, item, "dismissed", None, None)
            return False
        cover = await save_image(state, pacer, article["cover"], saved)
        body = await render_body(state, pacer, article["blocks"], saved)
        await publish(state, source, item, {**article, "cover": cover, "body": body})
        return True
    except Exception as error:
        logger.warning("Новость источника не загружена: %s", failure(error), extra={"source": source})
        for id in saved:
            try:
                await state.media.delete(id)
            except Exception:
                logger.warning("Не удалось удалить временный файл новости")
        await remember(state.database, source, item, "new", None, None)
        return False


async def already_published(state, title, published_at):
    if not published_at:
        return False
    day = parse_date(published_at).date()
    rows = await state.store.read("news", filters={"title": {"_eq": title}}, fields=("published_at",), limit=-1)
    return any(row["published_at"] and parse_date(row["published_at"]).date() == day for row in rows)


async def save_image(state, pacer, url, saved):
    if not url:
        return None
    try:
        await pacer.wait()
        data = await get_bytes(state, url, allowed_hosts=IMAGE_HOSTS, max_bytes=MAX_IMAGE_BYTES, accept=IMAGE)
        file = await state.media.save(io.BytesIO(data), filename=image_name(url), kind=MEDIA_KIND)
    except ApiError:
        logger.warning("Изображение новости не загружено")
        return None
    saved.append(file["id"])
    return file["id"]


MAX_ARTICLE_IMAGES = 12


async def render_body(state, pacer, blocks, saved):
    parts, images_saved = [], 0
    for block in blocks:
        if isinstance(block, str):
            parts.append(block)
        elif images_saved < MAX_ARTICLE_IMAGES and (id := await save_image(state, pacer, block[1], saved)):
            images_saved += 1
            parts.append(f"![{escape(block[2])}]({id})")
    return "\n\n".join(parts)


async def publish(state, source, item, article):
    async with state.database.transaction() as connection:
        row = await write_content(
            state,
            "news",
            {
                "title": item["title"],
                "excerpt": article["excerpt"],
                "body": article["body"],
                "cover": article["cover"],
                "source_url": item["source_url"],
                "origin": "faculty",
                "status": "published",
                "published_at": article["published_at"],
            },
            connection=connection,
        )
        moment = parse_date(article["published_at"]) if article["published_at"] else None
        await remember(connection, source, item, "imported", row["id"], moment)


async def remember(target, source, item, state, news_id, published_at):
    await target.execute(
        (
            "INSERT INTO club_news_inbox(id,source_url,sources,title,state,news_id,published_at) "
            "VALUES(%s,%s,%s,%s,%s,%s,%s) ON DUPLICATE KEY UPDATE state=VALUES(state),"
            "news_id=VALUES(news_id),title=VALUES(title),published_at=VALUES(published_at)"
        ),
        (digest(item["source_url"]), item["source_url"], [source], item["title"], state, news_id, published_at),
    )


async def record_success(state, source, found, added):
    await state.database.execute(
        (
            "INSERT INTO club_news_source_runs(source,found,added) VALUES(%s,%s,%s) ON DUPLICATE KEY UPDATE "
            "checked_at=now(),found=VALUES(found),added=VALUES(added),error=NULL,failures=0"
        ),
        (source, found, added),
    )


async def record_failure(state, source, reason):
    await state.database.execute(
        (
            "INSERT INTO club_news_source_runs(source,error,failures) VALUES(%s,%s,1) ON DUPLICATE KEY UPDATE "
            "checked_at=now(),error=VALUES(error),failures=failures+1"
        ),
        (source, reason),
    )
    rows = await state.database.rows("SELECT failures FROM club_news_source_runs WHERE source=%s", (source,))
    return rows[0]["failures"]
