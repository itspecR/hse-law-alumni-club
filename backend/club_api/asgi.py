import asyncio
import logging
import os

import django
from django.conf import settings as django_settings
from django.core.handlers.asgi import ASGIHandler

logger = logging.getLogger("club.api")
BACKGROUND_DRAIN_TIMEOUT = 15


def initialize_django():
    if not django_settings.configured:
        os.environ.setdefault("DJANGO_SETTINGS_MODULE", "club_api.django_settings")
        django.setup()


class RequestHandler(ASGIHandler):
    def create_request(self, scope, body_file):
        request, error = super().create_request(scope, body_file)
        if request:
            request.services = scope["club.services"]
            request.background_tasks = scope["club.background_tasks"]
            request.request_id = scope.get("club.request_id")
        return request, error


class Application:
    def __init__(self, state, lifespan):
        initialize_django()
        self.state, self.lifespan = state, lifespan
        self.handler = RequestHandler()
        self.pending = set()

    def schedule_background(self, tasks):
        scheduled = []
        for function, args, kwargs in tasks:

            async def runner(fn=function, a=args, kw=kwargs):
                try:
                    await fn(*a, **kw)
                except Exception:
                    logger.error("Не удалось выполнить отложенное действие")

            task = asyncio.create_task(runner())
            self.pending.add(task)
            task.add_done_callback(self.pending.discard)
            scheduled.append(task)
        return scheduled

    async def drain_background(self):
        if not self.pending:
            return
        done, waiting = await asyncio.wait(list(self.pending), timeout=BACKGROUND_DRAIN_TIMEOUT)
        for task in waiting:
            task.cancel()
        if waiting:
            await asyncio.gather(*waiting, return_exceptions=True)

    async def __call__(self, scope, receive, send):
        if scope["type"] == "lifespan":
            return await self.serve_lifespan(receive, send)
        tasks = []
        scope = {**scope, "club.services": self.state, "club.background_tasks": tasks}

        async def response_send(message):
            if message["type"] == "http.response.start" and scope.get("http_version") in ("1.0", "1.1"):
                message = {**message, "headers": [*message.get("headers", []), (b"connection", b"close")]}
            await send(message)

        await self.handler(scope, receive, response_send)
        if tasks:
            for task in self.schedule_background(tasks):
                await asyncio.shield(task)

    async def serve_lifespan(self, receive, send):
        await receive()
        started = False
        try:
            async with self.lifespan(self):
                await send({"type": "lifespan.startup.complete"})
                started = True
                await receive()
                await self.drain_background()
        except Exception:
            logger.error("Ошибка жизненного цикла приложения")
            phase = "shutdown" if started else "startup"
            await send({"type": f"lifespan.{phase}.failed", "message": "Ошибка жизненного цикла приложения"})
            raise
        await send({"type": "lifespan.shutdown.complete"})
