import os

import django
from django.conf import settings
from django.core.handlers.asgi import ASGIHandler
from django.http import JsonResponse

from club_web.views import BODY_LIMITS, DEFAULT_BODY_LIMIT


class BodyTooLarge(Exception):
    pass


def initialize_django():
    if not settings.configured:
        os.environ.setdefault("DJANGO_SETTINGS_MODULE", "club_web.django_settings")
        django.setup()


class RequestHandler(ASGIHandler):
    def create_request(self, scope, body_file):
        request, error = super().create_request(scope, body_file)
        if request:
            request.services = scope["club.services"]
        return request, error


class Application:
    def __init__(self, state, lifespan):
        initialize_django()
        self.state, self.lifespan = state, lifespan
        self.handler = RequestHandler()

    async def __call__(self, scope, receive, send):
        if scope["type"] == "lifespan":
            return await self.serve_lifespan(receive, send)
        scope = {**scope, "club.services": self.state}
        path = scope["path"]
        api_path = path.removeprefix("/api/") if path.startswith("/api/") else ""
        maximum = BODY_LIMITS.get(api_path, DEFAULT_BODY_LIMIT)
        size = 0

        async def bounded_receive():
            nonlocal size
            message = await receive()
            size += len(message.get("body", b""))
            if size > maximum:
                raise BodyTooLarge
            return message

        try:

            async def response_send(message):
                if message["type"] == "http.response.start" and scope.get("http_version") in ("1.0", "1.1"):
                    message = {**message, "headers": [*message.get("headers", []), (b"connection", b"close")]}
                await send(message)

            await self.handler(scope, bounded_receive, response_send)
        except BodyTooLarge:
            response = JsonResponse({"error": "Запрос превышает допустимый размер"}, status=413)
            await response_send(
                {
                    "type": "http.response.start",
                    "status": 413,
                    "headers": [(key.lower().encode(), value.encode()) for key, value in response.headers.items()],
                }
            )
            await response_send({"type": "http.response.body", "body": response.content})

    async def serve_lifespan(self, receive, send):
        await receive()
        async with self.lifespan(self):
            await send({"type": "lifespan.startup.complete"})
            await receive()
        await send({"type": "lifespan.shutdown.complete"})
