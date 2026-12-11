from django.contrib.auth import get_user_model
from django.db import connection
from django.test import TestCase

from portal.models import PortalStaffAccount, PortalUnit
from portal.staff_auth import get_staff_account


class AIStaffBooleanDefaultTests(TestCase):
    def test_postgres_keeps_false_defaults_for_pre_ai_staff_inserts(self):
        if connection.vendor != "postgresql":
            self.skipTest("This checks PostgreSQL database defaults left for the previous app version.")
        User = get_user_model()
        unit = PortalUnit.objects.create(slug="rollback-unit", name="Rollback Unit", is_active=True)
        user = User.objects.create_user(username="staff:rollback-insert", password="StaffPass123456")
        with connection.cursor() as cursor:
            cursor.execute(
                """
                SELECT column_default
                FROM information_schema.columns
                WHERE table_name = 'portal_portalstaffaccount'
                  AND column_name IN ('is_ai_account', 'ai_suspended')
                ORDER BY column_name
                """
            )
            defaults = [row[0] for row in cursor.fetchall()]
        self.assertTrue(defaults)
        self.assertTrue(all(value and "false" in value.lower() for value in defaults), defaults)
        with connection.cursor() as cursor:
            cursor.execute(
                """
                INSERT INTO portal_portalstaffaccount (
                    display_name, role, can_add_charge, can_delete_charge, can_add_credit,
                    is_active, created_at, unit_id, user_id, all_units_access,
                    can_edit_family_plans, charge_type_permissions, can_approve_applications,
                    can_approve_waitlist, can_see_billing, can_delete_attendance, can_edit_applications
                ) VALUES (
                    %s, %s, TRUE, FALSE, FALSE,
                    TRUE, NOW(), %s, %s, FALSE,
                    FALSE, '{}'::jsonb, FALSE,
                    FALSE, FALSE, FALSE, FALSE
                )
                """,
                ["Rollback Insert", "Unit staff", unit.pk, user.pk],
            )
        account = PortalStaffAccount.objects.get(user=user)
        self.assertFalse(account.is_ai_account)
        self.assertFalse(account.ai_suspended)


class AIDisableForRollbackTests(TestCase):
    def test_disable_hides_ai_from_pre_ai_staff_lookup(self):
        from portal.ai_assistant import set_ai_assistant_suspended
        from unittest.mock import patch
        from django.core.management import call_command

        User = get_user_model()
        unit = PortalUnit.objects.create(slug="school-18", name="School 18", is_active=True)
        admin = User.objects.create_user(
            username="admin:yeaadmin",
            password="AdminPass123456",
            first_name="Jakera",
            last_name="Jacobs",
        )
        PortalStaffAccount.objects.create(
            user=admin,
            unit=unit,
            display_name="Jakera Jacobs",
            role="Portal admin",
            all_units_access=True,
            is_active=True,
        )
        with patch(
            "portal.management.commands.create_ai_assistant.getpass",
            side_effect=["YEA-Queue-Review-9kP2!", "YEA-Queue-Review-9kP2!"],
        ):
            call_command("create_ai_assistant", "--approver", "yeaadmin")
        ai_user = User.objects.get(username="admin:yea-ai")
        self.assertTrue(get_staff_account(ai_user))
        set_ai_assistant_suspended(True)
        staff = PortalStaffAccount.objects.get(user_id=ai_user.pk)
        self.assertFalse(staff.is_active)
        self.assertTrue(staff.ai_suspended)
        # Load a new User instance. refresh_from_db() does not drop the
        # per-instance get_staff_account cache from the lookup above.
        ai_user = User.objects.get(pk=ai_user.pk)
        self.assertFalse(ai_user.is_active)
        self.assertIsNone(get_staff_account(ai_user))
