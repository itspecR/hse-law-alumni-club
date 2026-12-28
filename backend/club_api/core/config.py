import re
from pathlib import Path
from typing import Literal
from urllib.parse import urlsplit

from pydantic import Field, SecretStr, ValidationError, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from club_api.core import requisites

BIFIT_TEST_HOST = "fp-test.bifit.com"
BIFIT_HOSTS = frozenset(("fp.bifit.com", BIFIT_TEST_HOST))
PAYEE_FIELDS = (
    "PAYEE_NAME",
    "PAYEE_INN",
    "PAYEE_KPP",
    "PAYEE_BANK",
    "PAYEE_BIC",
    "PAYEE_ACCOUNT",
    "PAYEE_CORRESPONDENT_ACCOUNT",
)
PAYEE_CODE_CHECKS = {
    "PAYEE_INN": requisites.valid_inn,
    "PAYEE_KPP": requisites.valid_kpp,
    "PAYEE_BIC": requisites.valid_bic,
}
PAYEE_ACCOUNT_CHECKS = {
    "PAYEE_ACCOUNT": requisites.valid_account,
    "PAYEE_CORRESPONDENT_ACCOUNT": requisites.valid_correspondent_account,
}


PLACEHOLDER = re.compile(r"replace_with|сгенерируйте|changeme|your[_-]?secret|example", re.I)
ADMIN_SECRET_MIN = 32


class Settings(BaseSettings):
    model_config = SettingsConfigDict(case_sensitive=True, extra="ignore", env_file=None)

    API_HOST: str = "0.0.0.0"
    API_PORT: int = Field(default=3000, ge=1, le=65535)
    APP_ENV: Literal["development", "production"] = "development"
    CHECKOUT_DATABASE_URL: SecretStr = SecretStr("")
    UPLOADS_PATH: Path = Path("/data/uploads")
    SUPPORT_ENABLED: Literal["true", "false"] = "false"
    EDUCATION_DOCUMENT_ENABLED: Literal["true", "false"] = "false"
    REGISTRATION_ENABLED: Literal["true", "false"] = "false"
    SUPPORT_OPERATOR_NAME: str = "Автономная некоммерческая организация «Клуб выпускников факультета Права НИУ ВШЭ»"
    SUPPORT_OPERATOR_ADDRESS: str = "107061, г. Москва, ул. Большая Черкизовская, д. 3, к. 2, помещ. 17/1"
    SUPPORT_OPERATOR_CONTACT: str = "Письменное обращение по юридическому адресу оператора"
    SUPPORT_RETENTION_DAYS: int = Field(default=30, ge=1, le=365)
    OFFICE_EMAIL: str = ""
    MAIL_REPLY_TO: str = ""
    AUTH_SECRET: SecretStr = Field(min_length=32)
    ADMIN_AUTH_SECRET: SecretStr = SecretStr("")
    NEWS_SYNC_ENABLED: Literal["true", "false"] = "false"
    JOBS_ENABLED: Literal["true", "false"] = "true"
    DPO_SYNC_ENABLED: Literal["true", "false"] = "true"
    DPO_SITE_URL: str = ""
    DPO_SITE_CERTIFICATE: str = ""
    DPO_SITE_LINK_URL: str = ""
    TELEGRAM_REACTIONS_CHAT_ID: str = Field(default="", pattern=r"^(-[0-9]+)?$")
    TELEGRAM_BOT_TOKEN: SecretStr = SecretStr("")
    TELEGRAM_WEBHOOK_SECRET: SecretStr = SecretStr("")
    TELEGRAM_POLLING: str = ""
    TELEGRAM_BOT_USERNAME: str = "pravohse_alumni_bot"
    CORS_ORIGINS: str = ""
    OFFICE_NOTIFY_CHANNEL: Literal["telegram", "email", "both"] = "telegram"
    OFFICE_TG_BOT_TOKEN: SecretStr = SecretStr("")
    OFFICE_TG_CHAT_ID: str = ""
    SMTP_HOST: str = ""
    SMTP_PORT: int = Field(default=587, ge=1, le=65535)
    SMTP_USER: str = ""
    SMTP_PASS: SecretStr = SecretStr("")
    SMTP_FROM: str = ""
    YOOKASSA_SHOP_ID: str = ""
    YOOKASSA_SECRET_KEY: SecretStr = SecretStr("")
    BIFIT_API_URL: str = ""
    BIFIT_CONNECTOR_TOKEN: SecretStr = SecretStr("")
    PAYEE_NAME: str = ""
    PAYEE_INN: str = ""
    PAYEE_KPP: str = ""
    PAYEE_BANK: str = ""
    PAYEE_BIC: str = ""
    PAYEE_ACCOUNT: str = ""
    PAYEE_CORRESPONDENT_ACCOUNT: str = ""
    PUBLIC_URL: str = "http://localhost"
    VAPID_PUBLIC_KEY: str = ""
    VAPID_PRIVATE_KEY: SecretStr = SecretStr("")
    SENTRY_DSN: SecretStr = SecretStr("")
    SEED_DEMO: str = ""
    ORDER_RETENTION_DAYS: int = Field(default=1095, gt=0)
    AUDIT_RETENTION_DAYS: int = Field(default=365, gt=0)
    RESERVE_TTL_HOURS: int = Field(default=72, ge=0, le=720)
    MAIL_OUTBOX_MAX_ATTEMPTS: int = Field(default=8, ge=1, le=50)
    RATE_LIMIT_MAX: int = Field(default=1000, gt=0)

    @field_validator("PUBLIC_URL")
    @classmethod
    def public_url_clean(cls, value):
        return value.strip().rstrip("/")

    @field_validator("BIFIT_API_URL")
    @classmethod
    def bifit_url(cls, value):
        value = value.strip().rstrip("/")
        if not value:
            return value
        try:
            url = urlsplit(value)
            valid = url.scheme == "https" and url.hostname in BIFIT_HOSTS and url.port is None
            valid = valid and not url.username and not url.password and not url.query and not url.fragment
        except ValueError:
            valid = False
        if not valid:
            raise ValueError("BIFIT_API_URL должен быть адресом фискального процессинга БИФИТ")
        return value

    @field_validator("PAYEE_NAME", "PAYEE_BANK")
    @classmethod
    def payee_text(cls, value, info):
        value = requisites.normalized_text(value)
        if value and not requisites.valid_text(value):
            raise ValueError("Некорректный " + str(info.field_name))
        return value

    @field_validator(*PAYEE_CODE_CHECKS)
    @classmethod
    def payee_code(cls, value, info):
        value = value.strip()
        if value and not PAYEE_CODE_CHECKS[str(info.field_name)](value):
            raise ValueError("Некорректный " + str(info.field_name))
        return value

    @field_validator(*PAYEE_ACCOUNT_CHECKS)
    @classmethod
    def payee_account(cls, value, info):
        value = value.strip()
        if value and not PAYEE_ACCOUNT_CHECKS[str(info.field_name)](info.data.get("PAYEE_BIC", ""), value):
            raise ValueError("Счет " + str(info.field_name) + " не сходится с PAYEE_BIC")
        return value

    @field_validator("OFFICE_EMAIL", "MAIL_REPLY_TO")
    @classmethod
    def mail_address(cls, value, info):
        value = value.strip()
        if value and (len(value) > 128 or not re.fullmatch(r"[^\s@]+@[^\s@]+\.[^\s@]+", value)):
            raise ValueError("Некорректный " + info.field_name)
        return value

    def secret(self, name: str) -> str:
        return getattr(self, name).get_secret_value()

    def payee(self) -> dict[str, str]:
        return {name: getattr(self, name) for name in PAYEE_FIELDS}

    def production_errors(self) -> list[str]:
        if self.APP_ENV != "production":
            return []
        return self.secret_errors() + self.public_url_errors() + self.delivery_errors() + self.integration_errors()

    def secret_errors(self) -> list[str]:
        errors = []
        database = self.secret("CHECKOUT_DATABASE_URL")
        if not database or PLACEHOLDER.search(database):
            errors.append("CHECKOUT_DATABASE_URL должен содержать рабочее подключение")
        auth = self.secret("AUTH_SECRET")
        admin = self.secret("ADMIN_AUTH_SECRET")
        if PLACEHOLDER.search(auth):
            errors.append("AUTH_SECRET содержит шаблонное значение")
        if len(admin) < ADMIN_SECRET_MIN or PLACEHOLDER.search(admin) or admin == auth:
            errors.append("ADMIN_AUTH_SECRET должен быть отдельным случайным секретом длиной не менее 32 символов")
        return errors

    def public_url_errors(self) -> list[str]:
        try:
            url = urlsplit(self.PUBLIC_URL)
            valid = url.scheme == "https" and bool(url.hostname) and not url.username and not url.password
            valid = valid and not url.query and not url.fragment and url.path in ("", "/")
        except ValueError:
            valid = False
        return [] if valid else ["PUBLIC_URL должен быть https://<домен>"]

    def delivery_errors(self) -> list[str]:
        errors = []
        if (
            self.secret("TELEGRAM_BOT_TOKEN")
            and self.TELEGRAM_POLLING != "true"
            and not self.secret("TELEGRAM_WEBHOOK_SECRET")
        ):
            errors.append("Для webhook Telegram нужен TELEGRAM_WEBHOOK_SECRET")
        if not self.SMTP_HOST:
            errors.append("SMTP_HOST обязателен для подтверждения почты и восстановления доступа")
        elif not self.SMTP_FROM and not self.SMTP_USER:
            errors.append("Для SMTP нужен SMTP_FROM или SMTP_USER")
        if self.OFFICE_NOTIFY_CHANNEL in ("email", "both") and not self.OFFICE_EMAIL:
            errors.append("OFFICE_EMAIL обязателен для выбранного канала")
        if self.OFFICE_NOTIFY_CHANNEL in ("telegram", "both") and not (
            self.secret("OFFICE_TG_BOT_TOKEN") and self.OFFICE_TG_CHAT_ID
        ):
            errors.append("Для уведомлений сотрудникам нужны OFFICE_TG_BOT_TOKEN и OFFICE_TG_CHAT_ID")
        return errors

    def integration_errors(self) -> list[str]:
        errors = []
        if bool(self.YOOKASSA_SHOP_ID) != bool(self.secret("YOOKASSA_SECRET_KEY")):
            errors.append("Оба ключа YOOKASSA должны быть заданы вместе")
        if bool(self.VAPID_PUBLIC_KEY) != bool(self.secret("VAPID_PRIVATE_KEY")):
            errors.append("Оба ключа VAPID должны быть заданы вместе")
        if self.SEED_DEMO == "true":
            errors.append("SEED_DEMO=true запрещён в production")
        if bool(self.BIFIT_API_URL) != bool(self.secret("BIFIT_CONNECTOR_TOKEN")):
            errors.append("BIFIT_API_URL и BIFIT_CONNECTOR_TOKEN задаются вместе")
        if urlsplit(self.BIFIT_API_URL).hostname == BIFIT_TEST_HOST:
            errors.append("В production нужен боевой адрес БИФИТ, а не тестовый")
        payee = self.payee().values()
        if any(payee) and not all(payee):
            errors.append("Реквизиты PAYEE_* задаются все вместе или все пустые")
        return errors


def load_settings():
    try:
        return Settings()
    except ValidationError as error:
        fields = sorted({str(item["loc"][0]) for item in error.errors(include_input=False, include_url=False)})
        raise RuntimeError("Некорректная конфигурация: " + ", ".join(fields)) from None
