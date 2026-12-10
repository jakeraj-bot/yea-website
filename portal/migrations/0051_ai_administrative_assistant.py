from django.conf import settings
from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):
    dependencies = [
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
        ("portal", "0050_fix_batista_diaz_duplicate_children"),
    ]

    operations = [
        migrations.AddField(
            model_name="portalstaffaccount",
            name="is_ai_account",
            field=models.BooleanField(
                db_default=False,
                default=False,
                help_text="Dedicated YEA AI Administrative Assistant. View-only; changes need Jakera's approval.",
            ),
        ),
        migrations.AddField(
            model_name="portalstaffaccount",
            name="ai_suspended",
            field=models.BooleanField(
                db_default=False,
                default=False,
                help_text="Immediately blocks the AI assistant from signing in or proposing actions.",
            ),
        ),
        migrations.AddField(
            model_name="portalorgsetting",
            name="ai_approver",
            field=models.ForeignKey(
                blank=True,
                help_text="Only this person (Jakera Jacobs) may approve AI assistant requests.",
                null=True,
                on_delete=django.db.models.deletion.SET_NULL,
                related_name="ai_assistant_approver_org",
                to=settings.AUTH_USER_MODEL,
            ),
        ),
        migrations.AddField(
            model_name="portalorgsetting",
            name="ai_assistant_user",
            field=models.ForeignKey(
                blank=True,
                help_text="The dedicated YEA AI Administrative Assistant login.",
                null=True,
                on_delete=django.db.models.deletion.SET_NULL,
                related_name="ai_assistant_org",
                to=settings.AUTH_USER_MODEL,
            ),
        ),
        migrations.CreateModel(
            name="PortalAIRequest",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("public_id", models.CharField(db_index=True, max_length=32, unique=True)),
                ("category", models.CharField(max_length=32)),
                ("status", models.CharField(db_index=True, default="pending_approval", max_length=32)),
                ("submitted_at", models.DateTimeField(auto_now_add=True)),
                ("proposed_action", models.CharField(max_length=255)),
                ("object_type", models.CharField(blank=True, max_length=64)),
                ("object_id", models.CharField(blank=True, max_length=64)),
                ("object_label", models.CharField(blank=True, max_length=255)),
                ("original_payload", models.JSONField(blank=True, default=dict)),
                ("proposed_payload", models.JSONField(blank=True, default=dict)),
                ("reason", models.TextField(blank=True)),
                ("impact_note", models.TextField(blank=True)),
                ("snapshot_hash", models.CharField(blank=True, max_length=64)),
                ("idempotency_key", models.CharField(blank=True, db_index=True, max_length=64)),
                ("reviewed_at", models.DateTimeField(blank=True, null=True)),
                ("review_note", models.TextField(blank=True)),
                ("executed_at", models.DateTimeField(blank=True, null=True)),
                ("execution_error", models.TextField(blank=True)),
                ("cancelled_at", models.DateTimeField(blank=True, null=True)),
                ("reversed_at", models.DateTimeField(blank=True, null=True)),
                ("stale", models.BooleanField(default=False)),
                (
                    "reviewed_by",
                    models.ForeignKey(
                        blank=True,
                        null=True,
                        on_delete=django.db.models.deletion.SET_NULL,
                        related_name="ai_requests_reviewed",
                        to=settings.AUTH_USER_MODEL,
                    ),
                ),
                (
                    "submitted_by",
                    models.ForeignKey(
                        blank=True,
                        null=True,
                        on_delete=django.db.models.deletion.SET_NULL,
                        related_name="ai_requests_submitted",
                        to=settings.AUTH_USER_MODEL,
                    ),
                ),
            ],
            options={"ordering": ["-submitted_at"]},
        ),
        migrations.CreateModel(
            name="PortalAIAuditEvent",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("created_at", models.DateTimeField(auto_now_add=True, db_index=True)),
                ("actor_username", models.CharField(blank=True, max_length=150)),
                ("actor_name", models.CharField(blank=True, max_length=200)),
                ("actor_role", models.CharField(blank=True, max_length=64)),
                ("event_type", models.CharField(max_length=64)),
                ("details", models.TextField(blank=True)),
                ("page_path", models.CharField(blank=True, max_length=255)),
                ("ip_address", models.GenericIPAddressField(blank=True, null=True)),
                (
                    "actor",
                    models.ForeignKey(
                        blank=True,
                        null=True,
                        on_delete=django.db.models.deletion.SET_NULL,
                        related_name="ai_audit_events",
                        to=settings.AUTH_USER_MODEL,
                    ),
                ),
                (
                    "request",
                    models.ForeignKey(
                        blank=True,
                        null=True,
                        on_delete=django.db.models.deletion.SET_NULL,
                        related_name="audit_events",
                        to="portal.portalairequest",
                    ),
                ),
            ],
            options={"ordering": ["-created_at"]},
        ),
    ]
