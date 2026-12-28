import json
import logging

ALLOWED_EXTRA = ("job", "status", "duration_ms", "source", "request_id", "error_type")


class JsonFormatter(logging.Formatter):
    def format(self, record):
        event = {
            "time": int(record.created * 1000),
            "level": record.levelno + 10,
            "logger": record.name,
            "msg": record.getMessage(),
        }
        for name in ALLOWED_EXTRA:
            value = getattr(record, name, None)
            if value is not None:
                event[name] = value
        return json.dumps(event, ensure_ascii=False, separators=(",", ":"))
