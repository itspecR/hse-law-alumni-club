from asgiref.sync import markcoroutinefunction
from django.http import HttpResponse, JsonResponse
from django.utils.cache import patch_vary_headers

DEFAULT_ORIGINS = frozenset(("https://web.telegram.org", "https://oauth.telegram.org"))
ALLOWED_METHODS = frozenset(("GET", "POST", "PATCH", "DELETE"))
ALLOWED_HEADERS = "Authorization, Content-Type, Idempotency-Key, X-Cart-Session, X-Support-Key"


class CorsMiddleware:
    sync_capable = False
    async_capable = True

    def __init__(self, get_response):
        self.get_response = get_response
        self._raw_origins = None
        self._allowed_origins = DEFAULT_ORIGINS
        markcoroutinefunction(self)

    def allowed_origins(self, configured):
        if configured != self._raw_origins:
            self._raw_origins = configured
            self._allowed_origins = DEFAULT_ORIGINS | frozenset(
                value.strip() for value in configured.split(",") if value.strip()
            )
        return self._allowed_origins

    async def __call__(self, request):
        origin = request.headers.get("origin")
        allowed = self.allowed_origins(request.services.settings.CORS_ORIGINS)
        if request.method == "OPTIONS" and "access-control-request-method" in request.headers:
            valid = origin in allowed and request.headers["access-control-request-method"] in ALLOWED_METHODS
            response = HttpResponse(status=200 if valid else 400)
            if valid:
                response.headers["Access-Control-Allow-Methods"] = "GET, POST, PATCH, DELETE"
                response.headers["Access-Control-Max-Age"] = "600"
                response.headers["Access-Control-Allow-Headers"] = ALLOWED_HEADERS
        else:
            response = await self.get_response(request)
        if response.status_code == 405:
            allowed_methods = ", ".join(
                sorted(
                    method.strip()
                    for method in response.headers.get("Allow", "").split(",")
                    if method.strip() and method.strip() != "HEAD"
                )
            )
            response = JsonResponse({"error": "Метод не поддерживается."}, status=405)
            response.headers["Allow"] = allowed_methods
        if origin in allowed:
            response.headers["Access-Control-Allow-Origin"] = origin
            patch_vary_headers(response, ("Origin",))
        return response
