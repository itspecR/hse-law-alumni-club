import logging
import re
import secrets
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import jwt
from django.http import HttpRequest

from club_api.core.errors import ApiError
from club_api.core.security import LoginAttempts
from club_api.db.queries import acquire_lock
from club_api.db.store import Store
from club_api.domain import DOMAIN
from club_api.modules.auth.codes import (
    ADMIN_PURPOSE,
    CONFIRM_PURPOSE,
    MEMBER_PURPOSE,
    RESET_PURPOSE,
    accept_code,
    issue_code,
    verify_code,
)
from club_api.modules.auth.passwords import hash_password, verify_password
from club_api.modules.members.mailing import mailing_consent
from club_api.resources import shared_data

logger = logging.getLogger("club.auth")
ALUMNI_ROLE = "alumni"
STAFF_ROLES = frozenset(("admin", "Administrator", "editor"))
FULL_ROLES = frozenset(("admin", "Administrator"))
LOGIN_STATUSES = frozenset(("active", "unverified"))
USER_NAME_MAX = 50
DUPLICATE_ACCOUNT = "Аккаунт с этой почтой уже есть. Войдите или восстановите пароль."
REGISTRATION_CLOSED = "Раздел в разработке. Скоро здесь можно будет вступить в клуб и открыть личный кабинет."
REGISTRATION_ON = "true"
PDN_POLICY_VERSION = shared_data("legal-data.json")["version"]
PASSWORD_MIN_LENGTH, PASSWORD_MAX_LENGTH = DOMAIN["limits"]["password_min"], 100
PENDING, VERIFIED = "pending", "verified"
SESSION_CHECK_ATTEMPTS = 2
SESSION_CHECK_FAILED = "Не удалось проверить вход. Повторите через минуту."
ADMIN_CHECK_FAILED = "Не удалось проверить права сотрудника"
ALUMNI_CHECK_FAILED = "Не удалось проверить доступ выпускника"
REFERRAL_PREFIX = "RC-"
ALUMNI_FIELDS = (
    "id",
    "user_id",
    "fio",
    "cohort",
    "verification_status",
    "personal_discount",
    "points_cached",
    "contacts_json",
    "edu_program",
    "edu_level",
    "interests_json",
    "podcast_sub_until",
    "avatar",
    "education_document",
    "referral_code",
    "token_version",
    "telegram_id",
    "mailing_consent_at",
)


def registration_open(settings):
    return settings.REGISTRATION_ENABLED == REGISTRATION_ON


def local_account(user):
    return user and user.get("provider") in (None, "", "default") and (not user.get("tfa_secret"))


def recoverable_alumni(user):
    return local_account(user) and user["role_name"] == ALUMNI_ROLE and user["status"] in LOGIN_STATUSES


def public_user(user):
    return {
        **{
            key: str(user[key]) if key in ("id", "alumni_id") and user[key] is not None else user[key]
            for key in (
                "id",
                "email",
                "status",
                "first_name",
                "last_name",
                "staff_version",
                "alumni_id",
                "alumni_version",
            )
        },
        "role": user["role_name"] or "",
    }


def alumni_names(fio):
    first, _, rest = fio.strip().partition(" ")
    return first[:USER_NAME_MAX], rest.strip()[:USER_NAME_MAX] or "-"


def alumni_profile(*, fio, cohort, edu_level, edu_program, interests=(), referred_by=None, mailing=False):
    return {
        **mailing_consent(mailing),
        "fio": fio.strip(),
        "cohort": cohort,
        "edu_level": edu_level,
        "edu_program": edu_program.strip(),
        "interests_json": list(interests),
        "referral_code": REFERRAL_PREFIX + secrets.token_hex(4),
        "referred_by": referred_by,
        "consent_at": datetime.now(UTC),
        "consent_version": PDN_POLICY_VERSION,
    }


async def insert_alumni(connection, *, email, hashed, status, verification, profile):
    await acquire_lock(connection, "auth-email:" + email)
    if await find_user(connection, email=email, lock=True):
        raise ApiError(409, DUPLICATE_ACCOUNT)
    cursor = await connection.execute("SELECT id FROM directus_roles WHERE name='alumni' LIMIT 2")
    roles = await cursor.fetchall()
    if len(roles) != 1:
        raise RuntimeError("Роль выпускника не настроена")
    user_id, profile_id = (str(uuid4()), str(uuid4()))
    first_name, last_name = alumni_names(profile["fio"])
    await connection.execute(
        "INSERT INTO directus_users(id,email,password,role,status,provider,first_name,last_name) VALUES(%s,%s,%s,%s,%s,'default',%s,%s)",
        (user_id, email, hashed, roles[0]["id"], status, first_name, last_name),
    )
    await connection.execute(
        "INSERT INTO alumni(id,user_id,fio,cohort,edu_level,edu_program,interests_json,referral_code,referred_by,consent_at,consent_version,mailing_consent_at,mailing_consent_version,status,verification_status,points_cached,level_cached,personal_discount,token_version) VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,'active',%s,0,'graduate',0,0)",
        (
            profile_id,
            user_id,
            profile["fio"],
            profile["cohort"],
            profile["edu_level"],
            profile["edu_program"],
            profile["interests_json"],
            profile["referral_code"],
            profile["referred_by"],
            profile["consent_at"],
            profile["consent_version"],
            profile["mailing_consent_at"],
            profile["mailing_consent_version"],
            verification,
        ),
    )
    return user_id


async def find_user(connection, *, id=None, email=None, lock=False):
    if id is not None:
        try:
            UUID(id)
        except ValueError, TypeError, AttributeError:
            return None
    target_id = id
    if lock:
        lock_sql = (
            "SELECT id FROM directus_users WHERE id=%s LIMIT 2 FOR UPDATE"
            if id is not None
            else "SELECT id FROM directus_users WHERE lower(email)=%s LIMIT 2 FOR UPDATE"
        )
        locked = await (
            await connection.execute(lock_sql, (id if id is not None else email.lower().strip(),))
        ).fetchall()
        if len(locked) != 1:
            return None
        target_id = str(locked[0]["id"])
    query = (
        "SELECT u.id,u.email,u.password,u.role,u.status,u.provider,u.tfa_secret,u.first_name,u.last_name,"
        "r.name AS role_name,COALESCE(s.token_version,0) AS staff_version,"
        "a.id AS alumni_id,COALESCE(a.token_version,0) AS alumni_version "
        "FROM directus_users u LEFT JOIN directus_roles r ON r.id=u.role "
        "LEFT JOIN club_staff_sessions s ON s.user_id=u.id LEFT JOIN alumni a ON a.user_id=u.id "
        "WHERE "
    )
    query += "u.id=%s LIMIT 2" if target_id is not None else "lower(u.email)=%s LIMIT 2"
    cursor = await connection.execute(query, (target_id if target_id is not None else email.lower().strip(),))
    rows = await cursor.fetchall()
    return rows[0] if len(rows) == 1 else None


def is_uuid(value):
    try:
        UUID(value)
    except ValueError, TypeError, AttributeError:
        return False
    return isinstance(value, str)


class AuthService:
    def __init__(self, settings, database, store: Store):
        self.settings = settings
        self.database = database
        self.store = store
        self.attempts = LoginAttempts()

    def token(self, payload, ttl, *, admin=False):
        now = datetime.now(UTC)
        secret = (self.settings.secret("ADMIN_AUTH_SECRET") if admin else "") or self.settings.secret("AUTH_SECRET")
        return jwt.encode({**payload, "iat": now, "exp": now + timedelta(seconds=ttl)}, secret, algorithm="HS256")

    def decode(self, token, *, admin=False):
        secret = (self.settings.secret("ADMIN_AUTH_SECRET") if admin else "") or self.settings.secret("AUTH_SECRET")
        try:
            return jwt.decode(token, secret, algorithms=["HS256"], options={"require": ["exp", "sub"]})
        except jwt.PyJWTError:
            return None

    def session(self, alumni_id, user_id, version=0):
        return self.token({"alumni_id": alumni_id, "sub": user_id, "ver": version}, 7 * 86400)

    def staff_session(self, user_id, role, version=0):
        return self.token(
            {"sub": user_id, "role": role, "scope": "admin", "jti": str(uuid4()), "ver": version}, 12 * 3600, admin=True
        )

    @staticmethod
    def bearer(request):
        match = re.fullmatch("Bearer\\s+(.+)", request.headers.get("authorization", ""), re.I)
        return match[1] if match else None

    @staticmethod
    def filter_user(user, *, alumni=False, active=False, staff=False):
        if not user or (alumni and (not recoverable_alumni(user))):
            return None
        if staff and (not local_account(user) or user["role_name"] not in STAFF_ROLES):
            return None
        if active and user["status"] != "active":
            return None
        return public_user(user)

    async def user(self, *, id=None, email=None, alumni=False, active=False, staff=False, connection=None):
        if connection is None:
            async with self.database.connection() as conn:
                user = await find_user(conn, id=id, email=email)
        else:
            user = await find_user(connection, id=id, email=email)
        return self.filter_user(user, alumni=alumni, active=active, staff=staff)

    async def authenticate(self, email, password, *, scope):
        async with self.database.connection() as connection:
            user = await find_user(connection, email=email)
        candidate = user["password"] if local_account(user) and user["status"] in LOGIN_STATUSES else None
        if not await verify_password(candidate, password):
            return ("invalid", None)
        allowed = user["role_name"] == ALUMNI_ROLE if scope == "alumni" else user["role_name"] in STAFF_ROLES
        if not allowed:
            return ("forbidden", None)
        if user["status"] == "unverified":
            return ("unverified" if scope == "alumni" else "invalid", None)
        return ("ok", public_user(user))

    async def profile(self, user_id):
        rows = await self.store.read("alumni", filters={"user_id": {"_eq": user_id}}, fields=ALUMNI_FIELDS, limit=1)
        return rows[0] if rows else None

    async def checked(self, check, payload, failure):
        for _ in range(SESSION_CHECK_ATTEMPTS):
            try:
                return await check(payload)
            except Exception as error:
                logger.warning("%s: %s", failure, type(error).__name__)
        raise ApiError(503, SESSION_CHECK_FAILED)

    def admin_payload(self, request):
        token = self.bearer(request)
        payload = self.decode(token, admin=True) if token else None
        return (
            payload
            if payload and payload.get("scope") == "admin" and isinstance(payload.get("jti"), str) and payload["jti"]
            else None
        )

    async def admin_session(self, payload):
        async with self.database.connection() as connection:
            if payload.get("jti"):
                rows = await (
                    await connection.execute(
                        "SELECT token_key FROM club_auth_revocations WHERE token_key=%s AND expires_at > now()",
                        ("admin:" + payload["jti"],),
                    )
                ).fetchall()
                if rows:
                    return None
            user = await self.user(id=payload["sub"], staff=True, active=True, connection=connection)
        if not user or payload.get("ver", 0) != user["staff_version"]:
            return None
        return {"userId": user["id"], "role": user["role"], "jti": payload.get("jti")}

    async def resolve_admin(self, request):
        token = self.bearer(request)
        cacheable = hasattr(request, "background_tasks")
        cached = getattr(request, "_club_admin_cache", None) if cacheable else None
        if cached is not None and cached[0] is self and cached[1] == token:
            return cached[2]
        payload = self.admin_payload(request)
        resolved = await self.checked(self.admin_session, payload, ADMIN_CHECK_FAILED) if payload else None
        if cacheable:
            request._club_admin_cache = (self, token, resolved)
        return resolved

    def alumni_payload(self, request):
        token = self.bearer(request)
        payload = self.decode(token) if token else None
        return payload if payload and is_uuid(payload.get("alumni_id")) else None

    async def alumni_session(self, payload):
        async with self.database.connection() as connection:
            rows = await self.store.read(
                "alumni",
                filters={"id": {"_eq": payload["alumni_id"]}},
                fields=ALUMNI_FIELDS,
                limit=1,
                connection=connection,
            )
            alumni = rows[0] if rows else None
            if not alumni or payload.get("ver", 0) != (alumni["token_version"] or 0):
                return None
            if alumni["user_id"]:
                linked = payload["sub"] == alumni["user_id"]
                return (
                    alumni
                    if linked and await self.user(id=alumni["user_id"], alumni=True, active=True, connection=connection)
                    else None
                )
        return alumni if alumni["telegram_id"] and payload["sub"] == alumni["telegram_id"] else None

    async def resolve_alumni(self, request):
        token = self.bearer(request)
        cacheable = hasattr(request, "background_tasks")
        cached = getattr(request, "_club_alumni_cache", None) if cacheable else None
        if cached is not None and cached[0] is self and cached[1] == token:
            return cached[2]
        payload = self.alumni_payload(request)
        resolved = await self.checked(self.alumni_session, payload, ALUMNI_CHECK_FAILED) if payload else None
        if cacheable:
            request._club_alumni_cache = (self, token, resolved)
        return resolved

    async def revoke_admin(self, jti):
        await self.database.execute(
            "INSERT INTO club_auth_revocations(token_key,expires_at) VALUES(%s,now() + INTERVAL 12 HOUR) ON DUPLICATE KEY UPDATE expires_at=VALUES(expires_at)",
            ("admin:" + jti,),
        )

    async def revoke_alumni(self, alumni_id):
        await self.database.execute(
            "UPDATE alumni SET token_version=COALESCE(token_version,0)+1 WHERE id=%s",
            (alumni_id,),
        )

    async def register(self, *, email, password, status, profile, verification=PENDING):
        hashed = await hash_password(password)
        async with self.database.transaction() as connection:
            return await insert_alumni(
                connection, email=email, hashed=hashed, status=status, verification=verification, profile=profile
            )

    async def send_code(self, user_id, purpose):
        async with self.database.transaction() as connection:
            return await issue_code(
                connection, self.settings.secret("AUTH_SECRET"), user_id, purpose, datetime.now(UTC)
            )

    async def accept(self, connection, user_id, purpose, code):
        return await accept_code(
            connection, self.settings.secret("AUTH_SECRET"), user_id, purpose, code, datetime.now(UTC)
        )

    async def staff_code(self, user_id, code):
        async with self.database.transaction() as connection:
            return await self.accept(connection, user_id, ADMIN_PURPOSE, code)

    async def member_code(self, user_id, code):
        async with self.database.transaction() as connection:
            return await self.accept(connection, user_id, MEMBER_PURPOSE, code)

    async def confirm(self, user_id, code):
        async with self.database.transaction() as connection:
            user = await find_user(connection, id=user_id, lock=True)
            if not recoverable_alumni(user):
                return "invalid"
            if user["status"] == "active":
                return "already"
            if not await self.accept(connection, user_id, CONFIRM_PURPOSE, code):
                return "invalid"
            await connection.execute("UPDATE directus_users SET status='active' WHERE id=%s", (user_id,))
            return "confirmed"

    async def reset(self, user_id, password, code):
        async with self.database.transaction() as connection:
            user = await find_user(connection, id=user_id, lock=True)
            if not recoverable_alumni(user):
                return "invalid"
            if not await verify_code(
                connection, self.settings.secret("AUTH_SECRET"), user_id, RESET_PURPOSE, code, datetime.now(UTC)
            ):
                return "invalid"
        hashed = await hash_password(password)
        async with self.database.transaction() as connection:
            user = await find_user(connection, id=user_id, lock=True)
            if not recoverable_alumni(user):
                return "invalid"
            cursor = await connection.execute(
                "SELECT id,token_version FROM alumni WHERE user_id=%s ORDER BY id LIMIT 2 FOR UPDATE", (user_id,)
            )
            profiles = await cursor.fetchall()
            if len(profiles) != 1 or not await self.accept(connection, user_id, RESET_PURPOSE, code):
                return "invalid"
            profile = profiles[0]
            await connection.execute("UPDATE directus_users SET password=%s WHERE id=%s", (hashed, user_id))
            await connection.execute(
                "UPDATE alumni SET token_version=COALESCE(token_version,0)+1 WHERE id=%s", (profile["id"],)
            )
            return "reset"


def auth_service(request: HttpRequest) -> AuthService:
    return request.services.auth


async def require_admin(request: HttpRequest):
    admin = await auth_service(request).resolve_admin(request)
    if not admin:
        raise ApiError(401, "Требуется вход администратора.")
    return admin


async def require_full_admin(request: HttpRequest):
    admin = await require_admin(request)
    if admin["role"] not in FULL_ROLES:
        raise ApiError(403, "Операция доступна только администратору клуба.")
    return admin


async def require_alumni(request: HttpRequest):
    alumni = await auth_service(request).resolve_alumni(request)
    if not alumni:
        raise ApiError(401, "Войдите в кабинет.")
    return alumni
