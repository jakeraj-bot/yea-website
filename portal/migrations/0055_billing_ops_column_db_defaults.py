from django.db import migrations, models


class Migration(migrations.Migration):
    """Keep PostgreSQL defaults so f1783d8 can INSERT children/plans after 0054.

    0054 AddField fills existing rows, then Django DROP DEFAULT. The previous
    application omits billing_cleared, withdrawal_reason, and program_key.
    withdrawn_on stays nullable and needs no default.
    """

    dependencies = [
        ("portal", "0054_billing_ops_scheduler_withdrawal"),
    ]

    operations = [
        migrations.AlterField(
            model_name="portalchild",
            name="billing_cleared",
            field=models.BooleanField(
                db_default=False,
                default=False,
                help_text="True after withdrawal removes recurring plans so sync cannot recreate them.",
            ),
        ),
        migrations.AlterField(
            model_name="portalchild",
            name="withdrawal_reason",
            field=models.CharField(blank=True, db_default="", default="", max_length=64),
        ),
        migrations.AlterField(
            model_name="portalchildbillingplan",
            name="program_key",
            field=models.CharField(
                blank=True,
                db_default="",
                db_index=True,
                default="",
                help_text="Enrollment program this plan bills: after_school, before_care, summer_camp, drop_off.",
                max_length=32,
            ),
        ),
    ]
