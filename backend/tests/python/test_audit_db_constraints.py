import os
import subprocess
import sys
from io import StringIO
from pathlib import Path
from urllib.parse import urlsplit
from uuid import uuid4

import pytest
from django.core.management import call_command
from django.db import IntegrityError

from club_api.db.models import (
    Achievements,
    AlumniAchievements,
    Alumnus,
    AuditLog,
    Campaigns,
    Carts,
    Donations,
    Events,
    FiscalReceipts,
    MailOutbox,
    MediaFile,
    News,
    Orders,
    PointsLedger,
    Products,
    Programs,
)

EXPECTED_INDEXES = {
    Alumnus: {"idx_alumni_avatar", "idx_alumni_edu_doc", "idx_alumni_podcast_sub"},
    AuditLog: {"idx_audit_event_created"},
    Campaigns: {"idx_campaigns_status_created"},
    Donations: {"idx_donations_created"},
    Events: {"idx_events_status_starts"},
    MailOutbox: {"idx_mail_outbox_status_at", "idx_mail_outbox_owner_user"},
    MediaFile: {"idx_directus_files_disk"},
    News: {"idx_news_status_published"},
    Orders: {"idx_orders_status_created", "idx_orders_alumni_created"},
    PointsLedger: {"idx_points_ledger_alumni_at"},
    Programs: {"idx_programs_catalog_status"},
}

EXPECTED_CONSTRAINTS = {
    AlumniAchievements: {"uq_alumni_achievements_pair"},
    Carts: {"uq_carts_session_token"},
    Donations: {"club_donations_amount_positive"},
    FiscalReceipts: {"uq_fiscal_receipts_order_kind"},
    Products: {"products_stock_non_negative", "products_price_non_negative"},
    Programs: {"programs_price_non_negative"},
}


def test_models_have_expected_indexes_and_constraints_without_pending_migrations():
    for model, names in EXPECTED_INDEXES.items():
        present = {index.name for index in model._meta.indexes}
        assert names <= present
    for model, names in EXPECTED_CONSTRAINTS.items():
        present = {constraint.name for constraint in model._meta.constraints}
        assert names <= present
    output = StringIO()
    call_command("makemigrations", "club_data", check=True, dry_run=True, stdout=output)


async def test_mariadb_constraints_enforce_uniqueness_and_ranges(database_app):
    token = str(uuid4())
    await database_app.state.database.orm(lambda: Carts.objects.create(session_token=token, items_json=[]))
    with pytest.raises(IntegrityError):
        await database_app.state.database.orm(lambda: Carts.objects.create(session_token=token, items_json=[]))
    await database_app.state.database.orm(lambda: Carts.objects.create(session_token=None, items_json=[]))
    await database_app.state.database.orm(lambda: Carts.objects.create(session_token=None, items_json=[]))

    order = await database_app.state.database.orm(lambda: Orders.objects.create(number="ORD-CONSTR-1"))
    await database_app.state.database.orm(
        lambda: FiscalReceipts.objects.create(order=order, kind="sale", idempotency_key=str(uuid4()), request={})
    )
    with pytest.raises(IntegrityError):
        await database_app.state.database.orm(
            lambda: FiscalReceipts.objects.create(order=order, kind="sale", idempotency_key=str(uuid4()), request={})
        )
    await database_app.state.database.orm(
        lambda: FiscalReceipts.objects.create(order=None, kind="sale", idempotency_key=str(uuid4()), request={})
    )
    await database_app.state.database.orm(
        lambda: FiscalReceipts.objects.create(order=None, kind="sale", idempotency_key=str(uuid4()), request={})
    )

    alumnus = await database_app.state.database.orm(lambda: Alumnus.objects.create(fio="Проверка Ограничений"))
    achievement = await database_app.state.database.orm(lambda: Achievements.objects.create(key="test_unique_ach"))
    await database_app.state.database.orm(
        lambda: AlumniAchievements.objects.create(alumni=alumnus, achievement=achievement)
    )
    with pytest.raises(IntegrityError):
        await database_app.state.database.orm(
            lambda: AlumniAchievements.objects.create(alumni=alumnus, achievement=achievement)
        )

    await database_app.state.database.orm(lambda: Products.objects.create(slug="p-zero", price=0, stock=0))
    await database_app.state.database.orm(lambda: Products.objects.create(slug="p-null", price=None, stock=None))
    with pytest.raises(IntegrityError):
        await database_app.state.database.orm(lambda: Products.objects.create(slug="p-neg-stock", price=100, stock=-1))
    with pytest.raises(IntegrityError):
        await database_app.state.database.orm(lambda: Products.objects.create(slug="p-neg-price", price=-1, stock=1))

    await database_app.state.database.orm(lambda: Programs.objects.create(slug="pr-zero", price=0))
    with pytest.raises(IntegrityError):
        await database_app.state.database.orm(lambda: Programs.objects.create(slug="pr-neg", price=-10))

    with pytest.raises(IntegrityError):
        await database_app.state.database.orm(
            lambda: Donations.objects.create(number="D-ZERO", amount=0, email="donor@example.test")
        )
    with pytest.raises(IntegrityError):
        await database_app.state.database.orm(
            lambda: Donations.objects.create(number="D-NEG", amount=-50, email="donor@example.test")
        )
    await database_app.state.database.orm(
        lambda: Donations.objects.create(number="D-OK", amount=100, email="donor@example.test")
    )


def test_migration_0041_roundtrip_on_mariadb():
    url = os.environ.get("CLUB_TEST_DATABASE_URL")
    if not url:
        pytest.skip("Нужна одноразовая база из сценария интеграционных тестов")
    if urlsplit(url).path != "/django_migration_test" or urlsplit(url).hostname not in ("127.0.0.1", "localhost"):
        raise RuntimeError("Интеграционные тесты разрешены только в локальной временной БД")
    backend_dir = Path(__file__).resolve().parents[2]
    env = {**os.environ, "CHECKOUT_DATABASE_URL": url}
    try:
        subprocess.run(
            [
                sys.executable,
                "manage.py",
                "migrate",
                "club_data",
                "0040_archive_intensive_and_update_about",
                "--noinput",
            ],
            cwd=backend_dir,
            env=env,
            check=True,
        )
    finally:
        subprocess.run(
            [sys.executable, "manage.py", "migrate", "club_data", "0041_audit_indexes_and_constraints", "--noinput"],
            cwd=backend_dir,
            env=env,
            check=True,
        )
