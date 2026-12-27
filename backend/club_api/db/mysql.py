import asyncio
import functools
import hashlib
import json
import logging
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from uuid import UUID

from django.apps import apps
from django.db import ConnectionHandler, connections, models

from club_api.core.errors import ApiError
from club_api.db.config import database_config

logger = logging.getLogger("club.db")
MAX_CONNECTIONS = 6
POOL_IDLE_SECONDS = 30


@functools.lru_cache(maxsize=1)
def json_fields():
    return frozenset(
        field.column
        for model in apps.get_app_config("club_data").get_models()
        for field in model._meta.local_fields
        if isinstance(field, models.JSONField) and field.column != "tags"
    )


def parameter(value):
    if isinstance(value, UUID):
        return str(value)
    if isinstance(value, datetime) and value.tzinfo:
        return value.astimezone(UTC).replace(tzinfo=None)
    if isinstance(value, list | dict):
        return json.dumps(value, ensure_ascii=False, separators=(",", ":"))
    return value


def record(columns, values):
    row = dict(zip(columns, values, strict=True))
    fields = json_fields()
    for key, value in row.items():
        if isinstance(value, datetime) and value.tzinfo is None:
            row[key] = value.replace(tzinfo=UTC)
        elif key in fields and isinstance(value, str):
            try:
                row[key] = json.loads(value)
            except ValueError:
                pass
    return row


class Cursor:
    def __init__(self, rows, rowcount):
        self.rows, self.rowcount = rows, rowcount

    async def fetchone(self):
        return self.rows.pop(0) if self.rows else None

    async def fetchall(self):
        rows, self.rows = self.rows, []
        return rows


class Connection:
    def __init__(self, config):
        self.config = config
        self.executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="club-database")
        self.connection = None
        self.in_transaction = False

    async def run(self, function, *args, **kwargs):
        return await asyncio.get_running_loop().run_in_executor(self.executor, lambda: function(*args, **kwargs))

    def connect(self):
        self.connection = ConnectionHandler({"default": self.config})["default"]
        connections["default"] = self.connection
        self.connection.ensure_connection()
        with self.connection.cursor() as cursor:
            cursor.execute("SET SESSION max_statement_time=15, innodb_lock_wait_timeout=5")

    def healthy(self):
        if not self.connection or self.connection.connection is None:
            return False
        connections["default"] = self.connection
        return self.connection.is_usable()

    def reset_for_pool(self):
        if not self.connection or self.in_transaction or not self.connection.get_autocommit():
            return False
        connections["default"] = self.connection
        with self.connection.cursor() as cursor:
            cursor.execute("SELECT RELEASE_ALL_LOCKS()")
        return True

    def query(self, query, params):
        with self.connection.cursor() as cursor:
            cursor.execute(query, tuple(map(parameter, params)))
            rows = (
                [record([column[0] for column in cursor.description], row) for row in cursor.fetchall()]
                if cursor.description
                else []
            )
            return Cursor(rows, cursor.rowcount)

    async def execute(self, query, params=()):
        return await self.run(self.query, query, params)

    @asynccontextmanager
    async def transaction(self):
        if self.in_transaction:
            raise RuntimeError("Вложенная транзакция не поддерживается")
        await self.run(self.connection.set_autocommit, False)
        self.in_transaction = True
        failed = False
        try:
            yield self
        except BaseException:
            failed = True
            try:
                await self.run(self.connection.rollback)
            except Exception:
                logger.warning("Не удалось откатить транзакцию базы данных")
            raise
        else:
            await self.run(self.connection.commit)
        finally:
            self.in_transaction = False
            try:
                await self.run(self.connection.set_autocommit, True)
            except Exception:
                if not failed:
                    raise
                logger.warning("Не удалось вернуть autocommit соединения")

    async def lock(self, key, *, wait=5):
        name = hashlib.sha256((self.config["NAME"] + ":" + str(key)).encode()).hexdigest()
        row = await (await self.execute("SELECT GET_LOCK(%s,%s) AS acquired", (name, wait))).fetchone()
        if row["acquired"] != 1 and wait:
            raise ApiError(503, "Данные сейчас изменяются. Повторите действие позже.")
        return row["acquired"] == 1

    async def unlock(self, key):
        name = hashlib.sha256((self.config["NAME"] + ":" + str(key)).encode()).hexdigest()
        await self.execute("SELECT RELEASE_LOCK(%s)", (name,))

    async def close(self):
        try:
            if self.connection:
                await self.run(self.connection.close)
        except Exception:
            logger.warning("Не удалось закрыть соединение базы данных")
        finally:
            self.connection = None
            self.executor.shutdown(wait=False)


class Database:
    def __init__(self, settings):
        url = settings.secret("CHECKOUT_DATABASE_URL")
        self.config = database_config(url)
        self.pool = bool(url)
        self.slots = asyncio.Semaphore(MAX_CONNECTIONS)
        self.idle = []

    async def open(self):
        if self.pool:
            await self.rows("SELECT 1 AS ready")

    async def close(self):
        pooled, self.idle = self.idle, []
        for connection, _ in pooled:
            await connection.close()

    async def acquire(self):
        now = time.monotonic()
        while self.idle:
            connection, returned_at = self.idle.pop()
            if now - returned_at <= POOL_IDLE_SECONDS:
                try:
                    if await connection.run(connection.healthy):
                        return connection
                except Exception:
                    logger.debug("Соединение базы данных из пула недоступно")
            await connection.close()
        connection = Connection(self.config)
        try:
            await connection.run(connection.connect)
        except BaseException:
            await connection.close()
            raise
        return connection

    async def release(self, connection, *, reusable):
        if reusable and len(self.idle) < MAX_CONNECTIONS:
            try:
                if await connection.run(connection.reset_for_pool):
                    self.idle.append((connection, time.monotonic()))
                    return
            except Exception:
                logger.debug("Не удалось вернуть соединение базы данных в пул")
        await connection.close()

    @asynccontextmanager
    async def connection(self):
        if not self.pool:
            raise ApiError(503, "Транзакционное оформление не настроено.")
        async with self.slots:
            connection = await self.acquire()
            failed = False
            try:
                yield connection
            except BaseException:
                failed = True
                raise
            finally:
                await self.release(connection, reusable=not failed)

    @asynccontextmanager
    async def transaction(self):
        async with self.connection() as connection, connection.transaction():
            yield connection

    async def rows(self, query, params=()):
        async with self.connection() as connection:
            return await (await connection.execute(query, params)).fetchall()

    async def execute(self, query, params=()):
        async with self.connection() as connection:
            return (await connection.execute(query, params)).rowcount

    async def orm(self, function):
        async with self.transaction() as connection:
            return await connection.run(function)
