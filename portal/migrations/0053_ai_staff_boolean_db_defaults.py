from django.db import migrations


def keep_ai_boolean_defaults(apps, schema_editor):
    """Previous app versions INSERT staff rows without is_ai_account / ai_suspended.

    Django's AddField then drops the temporary DEFAULT, which breaks that insert on
    PostgreSQL. Restore (or keep) false as the database default. Harmless when 0051
    already left the default in place via db_default.
    """
    if schema_editor.connection.vendor != "postgresql":
        return
    schema_editor.execute(
        "ALTER TABLE portal_portalstaffaccount ALTER COLUMN is_ai_account SET DEFAULT false"
    )
    schema_editor.execute(
        "ALTER TABLE portal_portalstaffaccount ALTER COLUMN ai_suspended SET DEFAULT false"
    )


def drop_ai_boolean_defaults(apps, schema_editor):
    if schema_editor.connection.vendor != "postgresql":
        return
    schema_editor.execute(
        "ALTER TABLE portal_portalstaffaccount ALTER COLUMN is_ai_account DROP DEFAULT"
    )
    schema_editor.execute(
        "ALTER TABLE portal_portalstaffaccount ALTER COLUMN ai_suspended DROP DEFAULT"
    )


class Migration(migrations.Migration):
    dependencies = [
        ("portal", "0052_ai_assistant_hardening"),
    ]

    operations = [
        migrations.RunPython(keep_ai_boolean_defaults, drop_ai_boolean_defaults),
    ]
