"""P2.1: routine production deploys must not change privileges, config, or records."""

import os
from datetime import date, time
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.management import CommandError, call_command
from django.test import TestCase, override_settings
from django.urls import reverse

from portal.admin_config import ensure_admin_config_minimal
from portal.deploy_safety import (
    apply_routine_production_build_initialization,
    leftover_deploy_init_env_present,
    live_production_site,
)
from portal.models import (
    AttendanceRecord,
    PortalBillingDefaultRule,
    PortalChild,
    PortalEmailTemplate,
    PortalFamily,
    PortalFeeRule,
    PortalLedgerEntry,
    PortalOrgSetting,
    PortalPaymentPlan,
    PortalProcessingFee,
    PortalProgram,
    PortalStaffAccount,
    PortalStaffRole,
    PortalUnit,
)
from portal.staff_auth import PORTAL_AUTH_SESSION_KEY


AI_PASSWORD = "YEA-Queue-Review-9kP2!"
PRODUCTION = dict(
    DEBUG=False,
    STAGING_SITE=False,
    SITE_URL="https://yeanj.org",
    ALLOWED_HOSTS=["yeanj.org", "www.yeanj.org"],
    PORTAL_PREVIEW_MODE=False,
)


def _create_ai_assistant(approver="yeaadmin", password=AI_PASSWORD):
    with patch(
        "portal.management.commands.create_ai_assistant.getpass",
        side_effect=[password, password],
    ):
        call_command("create_ai_assistant", "--approver", approver)


def _user_snapshot(user):
    user.refresh_from_db()
    return {
        "pk": user.pk,
        "username": user.username,
        "password": user.password,
        "email": user.email,
        "first_name": user.first_name,
        "is_active": user.is_active,
        "is_staff": user.is_staff,
        "is_superuser": user.is_superuser,
    }


def _staff_snapshot(account):
    account.refresh_from_db()
    return {
        "pk": account.pk,
        "user_id": account.user_id,
        "unit_id": account.unit_id,
        "display_name": account.display_name,
        "role": account.role,
        "all_units_access": account.all_units_access,
        "can_add_charge": account.can_add_charge,
        "can_delete_charge": account.can_delete_charge,
        "can_add_credit": account.can_add_credit,
        "can_edit_family_plans": account.can_edit_family_plans,
        "can_approve_applications": account.can_approve_applications,
        "can_approve_waitlist": account.can_approve_waitlist,
        "can_edit_applications": account.can_edit_applications,
        "can_delete_attendance": account.can_delete_attendance,
        "can_see_billing": account.can_see_billing,
        "is_active": account.is_active,
        "is_ai_account": account.is_ai_account,
        "ai_suspended": account.ai_suspended,
        "unit_ids": list(account.accessible_units.order_by("id").values_list("id", flat=True)),
    }


@override_settings(PORTAL_PREVIEW_MODE=False)
class RoutineDeployPreservesPrivilegesTests(TestCase):
    def setUp(self):
        User = get_user_model()
        self.unit = PortalUnit.objects.create(slug="school-18", name="School 18", is_active=True)
        self.other_unit = PortalUnit.objects.create(slug="school-26", name="School 26", is_active=True)
        self.admin_user = User.objects.create_user(
            username="admin:yeaadmin",
            password="AdminKeepPass123",
            email="admin@example.com",
            first_name="Keep",
            is_staff=True,
            is_superuser=True,
        )
        self.admin_account = PortalStaffAccount.objects.create(
            user=self.admin_user,
            unit=self.unit,
            display_name="Keep Admin",
            role="Portal admin",
            all_units_access=True,
            can_add_charge=True,
            can_delete_charge=True,
            can_add_credit=True,
            can_edit_family_plans=True,
            can_approve_applications=True,
            can_approve_waitlist=True,
            can_edit_applications=True,
            can_delete_attendance=True,
            is_active=True,
        )
        self.disabled_user = User.objects.create_user(
            username="admin:disabled",
            password="DisabledPass123",
            is_active=False,
            is_staff=False,
            is_superuser=False,
        )
        self.disabled_account = PortalStaffAccount.objects.create(
            user=self.disabled_user,
            unit=self.unit,
            display_name="Disabled Admin",
            role="Portal admin",
            all_units_access=True,
            is_active=False,
        )
        self.staff_user = User.objects.create_user(
            username="staff:director",
            password="StaffKeepPass123",
            is_staff=False,
            is_superuser=False,
        )
        self.staff_account = PortalStaffAccount.objects.create(
            user=self.staff_user,
            unit=self.unit,
            display_name="Site Director",
            role="Unit director",
            all_units_access=False,
            can_add_charge=True,
            can_delete_charge=True,
            can_see_billing=True,
            is_active=True,
        )
        self.staff_account.accessible_units.set([self.unit, self.other_unit])
        _create_ai_assistant()
        self.ai_user = User.objects.get(username="admin:yea-ai")
        self.ai_account = self.ai_user.portal_staff_account
        self.family = PortalFamily.objects.create(
            unit=self.unit, slug="rivera", name="Rivera", billing_type="Private pay", status="Active"
        )
        self.child = PortalChild.objects.create(
            family=self.family,
            name="Ada Rivera",
            is_active=True,
            billing_plan="Weekly",
            billing_amount=Decimal("70.00"),
            auto_charge=True,
            next_charge_date=date(2026, 12, 10),
        )
        self.program = PortalProgram.objects.create(
            unit=self.unit,
            name="After school",
            start_time=time(15, 0),
            end_time=time(18, 0),
            is_active=True,
        )
        self.attendance = AttendanceRecord.objects.create(
            child=self.child,
            program=self.program,
            date=date(2026, 12, 10),
            status=AttendanceRecord.STATUS_PRESENT,
        )
        self.ledger = PortalLedgerEntry.objects.create(
            family=self.family,
            child_name=self.child.name,
            entry_type="charge",
            amount=Decimal("70.00"),
            description="Weekly tuition keep",
            date=date(2026, 12, 3),
        )
        PortalFeeRule.objects.create(key="membership", name="Membership fee", amount="20.00")
        PortalFeeRule.objects.create(key="late_payment", name="Late payment fee", amount="25.00")
        PortalFeeRule.objects.filter(key="membership").delete()
        late = PortalFeeRule.objects.get(key="late_payment")
        late.amount = "99.00"
        late.display = "$99.00 custom"
        late.save()
        PortalStaffRole.objects.update_or_create(name="Portal admin", defaults={"is_system": True})
        PortalBillingDefaultRule.objects.get_or_create(
            role_name="Unit director",
            defaults={"can_add_charge": False, "can_delete_charge": False, "is_custom": True},
        )
        director_rule = PortalBillingDefaultRule.objects.get(role_name="Unit director")
        director_rule.can_add_charge = False
        director_rule.can_delete_charge = False
        director_rule.is_custom = True
        director_rule.save()
        PortalPaymentPlan.objects.create(name="Custom weekly", interval="weekly", is_active=True)
        PortalProcessingFee.objects.create(
            name="Custom card", percent=Decimal("1.50"), flat_amount=Decimal("0.10")
        )
        PortalEmailTemplate.objects.create(
            key=PortalEmailTemplate.KEY_CHARGE_NOTICE,
            name="Charge posted",
            subject="Custom subject keep",
            body="Custom body keep {amount}",
        )
        org = PortalOrgSetting.load()
        org.program_director_can_see_billing = True
        org.portal_sending_email = "keep@example.com"
        org.send_charge_posted_emails = False
        org.save()

    def _operational_snapshot(self):
        return {
            "admin": _user_snapshot(self.admin_user),
            "admin_staff": _staff_snapshot(self.admin_account),
            "disabled": _user_snapshot(self.disabled_user),
            "disabled_staff": _staff_snapshot(self.disabled_account),
            "staff": _user_snapshot(self.staff_user),
            "staff_account": _staff_snapshot(self.staff_account),
            "ai": _user_snapshot(self.ai_user),
            "ai_staff": _staff_snapshot(self.ai_account),
            "units": list(PortalUnit.objects.order_by("id").values_list("slug", "name", "is_active")),
            "fee_keys": list(PortalFeeRule.objects.order_by("key").values_list("key", "amount", "display")),
            "roles": list(PortalStaffRole.objects.order_by("name").values_list("name", "is_system")),
            "billing_defaults": list(
                PortalBillingDefaultRule.objects.order_by("role_name").values_list(
                    "role_name", "can_add_charge", "can_delete_charge", "is_custom"
                )
            ),
            "plans": list(
                PortalPaymentPlan.objects.order_by("id").values_list("name", "interval", "is_active")
            ),
            "processing": list(
                PortalProcessingFee.objects.order_by("id").values_list("name", "percent", "flat_amount")
            ),
            "emails": list(
                PortalEmailTemplate.objects.order_by("key").values_list("key", "subject", "body")
            ),
            "ledger": list(
                PortalLedgerEntry.objects.order_by("id").values_list("amount", "description", "entry_type")
            ),
            "attendance": list(
                AttendanceRecord.objects.order_by("id").values_list("status", "date", "child_id")
            ),
            "child_plan": (
                self.child.pk,
                PortalChild.objects.get(pk=self.child.pk).billing_amount,
                PortalChild.objects.get(pk=self.child.pk).next_charge_date,
                PortalChild.objects.get(pk=self.child.pk).billing_plan,
            ),
            "org": (
                PortalOrgSetting.load().program_director_can_see_billing,
                PortalOrgSetting.load().portal_sending_email,
                PortalOrgSetting.load().send_charge_posted_emails,
            ),
            "user_count": get_user_model().objects.count(),
            "staff_count": PortalStaffAccount.objects.count(),
        }

    def _simulate_routine_deploys(self, times=3):
        previous = os.environ.get("PORTAL_BOOTSTRAP_ON_DEPLOY")
        previous_user = os.environ.get("PORTAL_ADMIN_USERNAME")
        previous_pass = os.environ.get("PORTAL_ADMIN_PASSWORD")
        previous_web_user = os.environ.get("WEBSITE_ADMIN_USERNAME")
        previous_web_pass = os.environ.get("WEBSITE_ADMIN_PASSWORD")
        os.environ["PORTAL_BOOTSTRAP_ON_DEPLOY"] = "True"
        os.environ["PORTAL_ADMIN_USERNAME"] = "yeaadmin"
        os.environ["PORTAL_ADMIN_PASSWORD"] = "ShouldNeverApply999"
        os.environ["WEBSITE_ADMIN_USERNAME"] = "siteadmin"
        os.environ["WEBSITE_ADMIN_PASSWORD"] = "ShouldNeverApply999"
        try:
            self.assertTrue(leftover_deploy_init_env_present())
            before = self._operational_snapshot()
            for _ in range(times):
                result = apply_routine_production_build_initialization()
                self.assertEqual(
                    result,
                    {
                        "bootstrap_ran": False,
                        "portal_admin_created": False,
                        "website_admin_created": False,
                        "django_superuser_granted": False,
                        "placeholder_unit_created": False,
                        "config_seeded": False,
                    },
                )
                ensure_admin_config_minimal()
                try:
                    call_command("bootstrap_portal")
                except CommandError:
                    pass
                else:
                    self.fail("bootstrap_portal must refuse production without --confirm-initial-setup")
                try:
                    call_command(
                        "create_portal_admin",
                        "--username",
                        "new-from-deploy",
                        "--password",
                        "ShouldNeverApply999",
                        "--if-missing",
                    )
                except CommandError:
                    pass
            after = self._operational_snapshot()
            self.assertEqual(before, after)
            self.assertFalse(PortalFeeRule.objects.filter(key="membership").exists())
            self.assertEqual(PortalFeeRule.objects.get(key="late_payment").amount, "99.00")
            self.assertFalse(get_user_model().objects.filter(username="admin:new-from-deploy").exists())
            self.assertFalse(PortalUnit.objects.filter(slug="main-location").exists())
            self.assertTrue(self.admin_user.check_password("AdminKeepPass123"))
            self.assertTrue(self.staff_user.check_password("StaffKeepPass123"))
            self.assertFalse(self.disabled_user.is_active)
            self.assertFalse(self.disabled_account.is_active)
            self.assertTrue(self.ai_account.is_ai_account)
            self.assertFalse(self.ai_user.is_superuser)
            self.assertTrue(self.admin_user.is_superuser)
        finally:
            for key, value in (
                ("PORTAL_BOOTSTRAP_ON_DEPLOY", previous),
                ("PORTAL_ADMIN_USERNAME", previous_user),
                ("PORTAL_ADMIN_PASSWORD", previous_pass),
                ("WEBSITE_ADMIN_USERNAME", previous_web_user),
                ("WEBSITE_ADMIN_PASSWORD", previous_web_pass),
            ):
                if value is None:
                    os.environ.pop(key, None)
                else:
                    os.environ[key] = value

    @override_settings(**PRODUCTION)
    def test_repeated_routine_deploys_preserve_existing_state(self):
        self.assertTrue(live_production_site())
        self._simulate_routine_deploys(times=3)

    @override_settings(**PRODUCTION)
    def test_bootstrap_refuses_production_even_when_legacy_env_is_true(self):
        os.environ["PORTAL_BOOTSTRAP_ON_DEPLOY"] = "True"
        try:
            with self.assertRaises(CommandError) as raised:
                call_command("bootstrap_portal")
            self.assertIn("PORTAL_BOOTSTRAP_ON_DEPLOY", str(raised.exception))
            self.assertFalse(PortalFeeRule.objects.filter(key="membership").exists())
        finally:
            os.environ.pop("PORTAL_BOOTSTRAP_ON_DEPLOY", None)

    @override_settings(**PRODUCTION)
    def test_create_portal_admin_refuses_placeholder_school_on_production(self):
        PortalUnit.objects.all().delete()
        with self.assertRaises(CommandError) as raised:
            call_command(
                "create_portal_admin",
                "--username",
                "fresh-admin",
                "--password",
                "FreshPass123456",
            )
        self.assertIn("placeholder school", str(raised.exception).lower())
        self.assertFalse(PortalUnit.objects.filter(slug="main-location").exists())
        self.assertFalse(get_user_model().objects.filter(username="admin:fresh-admin").exists())


class AuthorizedInitialSetupPreservedTests(TestCase):
    def test_bootstrap_still_seeds_org_defaults_off_production(self):
        call_command("bootstrap_portal")
        self.assertTrue(PortalFeeRule.objects.filter(key="membership").exists())
        self.assertTrue(PortalStaffRole.objects.filter(name="Portal admin").exists())
        self.assertTrue(PortalPaymentPlan.objects.exists())
        self.assertTrue(PortalProcessingFee.objects.exists())

    @override_settings(**PRODUCTION)
    def test_bootstrap_with_confirm_initial_setup_is_preserved(self):
        call_command("bootstrap_portal", "--confirm-initial-setup")
        self.assertTrue(PortalFeeRule.objects.filter(key="membership").exists())

    def test_create_portal_admin_still_creates_first_admin_off_production(self):
        call_command(
            "create_portal_admin",
            "--username",
            "setupadmin",
            "--password",
            "SetupPass123456",
            "--name",
            "Setup Admin",
        )
        user = get_user_model().objects.get(username="admin:setupadmin")
        account = PortalStaffAccount.objects.get(user=user)
        self.assertEqual(account.role, "Portal admin")
        self.assertTrue(user.check_password("SetupPass123456"))


class BuildScriptRoutineDeployTests(TestCase):
    def test_build_sh_is_dependencies_static_and_migrations_only(self):
        text = Path("build.sh").read_text()
        self.assertIn("pip install -r requirements.txt", text)
        self.assertIn("collectstatic --no-input", text)
        self.assertIn("migrate --no-input", text)
        executable = "\n".join(line.split("#", 1)[0] for line in text.splitlines())
        for forbidden in (
            "bootstrap_portal",
            "create_portal_admin",
            "create_website_admin",
            "ensure_django_superuser",
            "seed_portal",
            "clear_portal_members",
            "migrate_portal_usernames",
        ):
            self.assertNotIn(forbidden, executable)
        self.assertIn("Leftover initialization environment variables are ignored", text)


@override_settings(PORTAL_PREVIEW_MODE=False)
class RestrictedAiPostDueHiddenTests(TestCase):
    def setUp(self):
        User = get_user_model()
        self.unit = PortalUnit.objects.create(slug="school-18", name="School 18", is_active=True)
        self.admin_user = User.objects.create_user(
            username="admin:yeaadmin",
            password="AdminPass123456",
            first_name="Jakera",
            last_name="Jacobs",
        )
        PortalStaffAccount.objects.create(
            user=self.admin_user,
            unit=self.unit,
            display_name="Jakera Jacobs",
            role="Portal admin",
            all_units_access=True,
            is_active=True,
        )
        _create_ai_assistant()
        self.ai_user = User.objects.get(username="admin:yea-ai")
        self.family = PortalFamily.objects.create(
            unit=self.unit, slug="jacobs", name="Jacobs", billing_type="Private pay", status="Active"
        )
        self.child = PortalChild.objects.create(
            family=self.family,
            name="Jordan Jacobs",
            is_active=True,
            billing_plan="Weekly",
            billing_amount=Decimal("70.00"),
            auto_charge=True,
            next_charge_date=date(2026, 12, 10),
        )

    def _login(self, user, area="admin"):
        self.client.force_login(user)
        session = self.client.session
        session[PORTAL_AUTH_SESSION_KEY] = area
        session.save()

    def test_ai_preview_available_post_due_hidden_and_direct_post_denied(self):
        self._login(self.ai_user)
        with patch("portal.billing_services.timezone.localdate", return_value=date(2026, 12, 10)):
            page = self.client.get(
                reverse("portal_admin_page", kwargs={"page": "member-billing"}),
                {"recurring": "1"},
            )
        self.assertEqual(page.status_code, 200)
        self.assertContains(page, "Recurring billing preview")
        self.assertNotContains(page, "portal-post-due-form")
        self.assertNotContains(page, ">Post due charges</button>")
        self.assertNotContains(page, reverse("portal_admin_post_due_plan_charges"))
        posted = self.client.post(reverse("portal_admin_post_due_plan_charges"))
        self.assertEqual(posted.status_code, 403)
        self.assertFalse(PortalLedgerEntry.objects.filter(family=self.family).exists())
        self.child.refresh_from_db()
        self.assertEqual(self.child.next_charge_date, date(2026, 12, 10))

    def test_human_admin_still_sees_post_due_action(self):
        self._login(self.admin_user)
        page = self.client.get(reverse("portal_admin_page", kwargs={"page": "member-billing"}))
        self.assertEqual(page.status_code, 200)
        self.assertContains(page, "Post due charges")
        self.assertContains(page, "portal-post-due-form")
