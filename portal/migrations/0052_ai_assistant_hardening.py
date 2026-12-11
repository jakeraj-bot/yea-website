from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("portal", "0051_ai_administrative_assistant"),
    ]

    operations = [
        migrations.AddField(
            model_name="portalairequest",
            name="applied_fields",
            field=models.JSONField(blank=True, default=list),
        ),
        migrations.AddConstraint(
            model_name="portalairequest",
            constraint=models.UniqueConstraint(
                condition=models.Q(("idempotency_key__gt", ""))
                & models.Q(("status__in", ["draft", "pending_approval", "approved", "approved_manual"])),
                fields=("submitted_by", "idempotency_key"),
                name="portal_ai_request_open_idempotency",
            ),
        ),
    ]
