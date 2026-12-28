import json
import logging
from functools import wraps
from uuid import UUID

from django.core.exceptions import SuspiciousOperation
from django.db import DatabaseError
from django.http import HttpResponseBase, JsonResponse
from pydantic import ValidationError

from club_api.core.errors import ApiError

logger = logging.getLogger("club.api")
DUPLICATE_ENTRY = 1062
FOREIGN_KEY_ERRORS = (1451, 1452)
INVALID_FORM = "Проверьте данные в форме."
BODY_LOCATION = ("body", "payload")


def error_field(error):
    names = []
    for part in error.get("loc", ()):
        if not isinstance(part, str):
            break
        names.append(part)
    names = names[len(BODY_LOCATION) :] if tuple(names[: len(BODY_LOCATION)]) == BODY_LOCATION else names
    return ".".join(names) or None


def invalid_form(errors):
    fields = (error_field(error) for error in errors)
    return ApiError(400, INVALID_FORM, next((field for field in fields if field), None))


def json_body(request):
    try:
        if request.content_type != "application/json":
            raise ValueError
        return json.loads(request.body)
    except ValueError, UnicodeError, RecursionError:
        raise ApiError(400, INVALID_FORM) from None


def parse_body(request, model):
    if getattr(request, "validated_body_model", None) is model:
        return request.validated_body
    try:
        return model.model_validate(json_body(request))
    except ValidationError as error:
        raise invalid_form(error.errors()) from None


def query_integer(request, name, *, minimum, maximum):
    if name not in request.GET:
        return None
    try:
        value = int(request.GET[name])
        if not minimum <= value <= maximum:
            raise ValueError
        return value
    except ValueError:
        raise ApiError(400, "Некорректные параметры.") from None


def parse_uuid(value):
    try:
        return UUID(value)
    except ValueError, AttributeError:
        raise ApiError(400, "Некорректный идентификатор.") from None


def defer(request, function, *args, **kwargs):
    request.background_tasks.append((function, args, kwargs))


def api_view(function=None, *, body=None, permission=None):
    if function is None:
        return lambda target: api_view(target, body=body, permission=permission)

    @wraps(function)
    async def view(request, *args, **kwargs):
        try:
            result = await function(request, *args, **kwargs)
            return result if isinstance(result, HttpResponseBase) else JsonResponse(result, safe=False)
        except ApiError as error:
            request.background_tasks.clear()
            return JsonResponse(error.payload(), status=error.status)
        except SuspiciousOperation:
            request.background_tasks.clear()
            return JsonResponse({"error": "Некорректный запрос."}, status=400)
        except DatabaseError as error:
            request.background_tasks.clear()
            raw_code = error.args[0] if error.args else None
            code = raw_code if isinstance(raw_code, int) else "connection"
            logger.error(
                "Ошибка запроса к базе данных: %s",
                code,
                extra={"request_id": getattr(request, "request_id", None), "error_type": type(error).__name__},
            )
            if code in (DUPLICATE_ENTRY, *FOREIGN_KEY_ERRORS):
                message = (
                    "Такая запись уже существует." if code == DUPLICATE_ENTRY else "Запись связана с другими данными."
                )
                return JsonResponse({"error": message}, status=409)
            from club_api.observability.errors import capture

            capture("database_failed")
            return JsonResponse({"error": "Не удалось сохранить или получить данные. Попробуйте позже."}, status=500)
        except Exception as error:
            request.background_tasks.clear()
            from club_api.observability.errors import capture

            capture("request_failed")
            logger.error(
                "Не удалось обработать запрос",
                extra={"request_id": getattr(request, "request_id", None), "error_type": type(error).__name__},
            )
            return JsonResponse({"error": "Внутренняя ошибка."}, status=500)

    view.body_model = body
    view.permission = permission
    return view


def endpoint(methods):
    async def view(request, **kwargs):
        method = "GET" if request.method == "HEAD" else request.method
        if method not in methods:
            response = JsonResponse({"error": "Метод не поддерживается."}, status=405)
            response.headers["Allow"] = ", ".join(sorted(methods))
            return response
        return await methods[method](request, **kwargs)

    view.methods = tuple(methods)
    view.handlers = methods
    return view


def not_found(request, exception=None):
    return JsonResponse({"error": "Страница не найдена."}, status=404)


def bad_request(request, exception=None):
    return JsonResponse({"error": "Некорректный запрос."}, status=400)


def server_error(request):
    return JsonResponse({"error": "Внутренняя ошибка."}, status=500)
