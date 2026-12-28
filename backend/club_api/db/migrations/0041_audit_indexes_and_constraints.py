from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("club_data", "0040_archive_intensive_and_update_about"),
    ]

    operations = [
        migrations.AddIndex(
            model_name="alumnus",
            index=models.Index(fields=["avatar"], name="idx_alumni_avatar"),
        ),
        migrations.AddIndex(
            model_name="alumnus",
            index=models.Index(fields=["education_document"], name="idx_alumni_edu_doc"),
        ),
        migrations.AddIndex(
            model_name="alumnus",
            index=models.Index(fields=["podcast_sub_until"], name="idx_alumni_podcast_sub"),
        ),
        migrations.AddIndex(
            model_name="auditlog",
            index=models.Index(fields=["event", "created_at"], name="idx_audit_event_created"),
        ),
        migrations.AddIndex(
            model_name="campaigns",
            index=models.Index(fields=["status", "created_at"], name="idx_campaigns_status_created"),
        ),
        migrations.AddIndex(
            model_name="donations",
            index=models.Index(fields=["created_at"], name="idx_donations_created"),
        ),
        migrations.AddIndex(
            model_name="events",
            index=models.Index(fields=["status", "starts_at"], name="idx_events_status_starts"),
        ),
        migrations.AddIndex(
            model_name="mailoutbox",
            index=models.Index(fields=["status", "created_at"], name="idx_mail_outbox_status_at"),
        ),
        migrations.AddIndex(
            model_name="mailoutbox",
            index=models.Index(fields=["owner_user_id"], name="idx_mail_outbox_owner_user"),
        ),
        migrations.AddIndex(
            model_name="mediafile",
            index=models.Index(fields=["storage", "filename_disk"], name="idx_directus_files_disk"),
        ),
        migrations.AddIndex(
            model_name="news",
            index=models.Index(fields=["status", "published_at"], name="idx_news_status_published"),
        ),
        migrations.AddIndex(
            model_name="orders",
            index=models.Index(fields=["status", "created_at"], name="idx_orders_status_created"),
        ),
        migrations.AddIndex(
            model_name="orders",
            index=models.Index(fields=["alumni", "created_at"], name="idx_orders_alumni_created"),
        ),
        migrations.AddIndex(
            model_name="pointsledger",
            index=models.Index(fields=["alumni", "created_at"], name="idx_points_ledger_alumni_at"),
        ),
        migrations.AddIndex(
            model_name="programs",
            index=models.Index(fields=["catalog", "status"], name="idx_programs_catalog_status"),
        ),
        migrations.AddConstraint(
            model_name="alumniachievements",
            constraint=models.UniqueConstraint(fields=("alumni", "achievement"), name="uq_alumni_achievements_pair"),
        ),
        migrations.AddConstraint(
            model_name="carts",
            constraint=models.UniqueConstraint(fields=("session_token",), name="uq_carts_session_token"),
        ),
        migrations.AddConstraint(
            model_name="donations",
            constraint=models.CheckConstraint(
                condition=models.Q(("amount__gt", 0)), name="club_donations_amount_positive"
            ),
        ),
        migrations.AddConstraint(
            model_name="fiscalreceipts",
            constraint=models.UniqueConstraint(fields=("order", "kind"), name="uq_fiscal_receipts_order_kind"),
        ),
        migrations.AddConstraint(
            model_name="products",
            constraint=models.CheckConstraint(
                condition=models.Q(("stock__gte", 0)), name="products_stock_non_negative"
            ),
        ),
        migrations.AddConstraint(
            model_name="products",
            constraint=models.CheckConstraint(
                condition=models.Q(("price__gte", 0)), name="products_price_non_negative"
            ),
        ),
        migrations.AddConstraint(
            model_name="programs",
            constraint=models.CheckConstraint(
                condition=models.Q(("price__gte", 0)), name="programs_price_non_negative"
            ),
        ),
    ]
