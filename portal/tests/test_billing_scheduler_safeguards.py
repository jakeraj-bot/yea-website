import os
import sys
from datetime import date
from decimal import Decimal
from io import StringIO
from unittest.mock import MagicMock, patch

from django.contrib.auth import get_user_model
from django.contrib.messages import get_messages
from django.core.management import CommandError, call_command
from django.db import connection
from django.db.utils import OperationalError
from django.test import SimpleTestCase, TestCase, override_settings
from django.urls import reverse

from portal.agency_weeks import get_program_calendar, sync_program_months, sync_program_weeks
from portal.billing_scheduler import (
    ADVISORY_LOCK_KEY,
    acquire_billing_run_lock,
    describe_billing_run,
    execute_scheduled_billing,
    preview_scheduled_billing,
    public_billing_failure_text,
    public_plan_exception_reason,
    release_billing_run_lock,
    should_start_in_process,
)
from portal.billing_services import (
    preview_due_plan_charges,
    run_due_plan_charges_detailed,
    update_child_billing_plan,
)
from portal.models import (
    PortalAgencyContractWeek,
    PortalBillingRun,
    PortalBillingSchedulerLock,
    PortalChild,
    PortalChildBillingPlan,
    PortalFamily,
    PortalLedgerEntry,
    PortalStaffAccount,
    PortalUnit,
)
from portal.staff_auth import PORTAL_AUTH_SESSION_KEY


def _start_program(start=date(2026, 9, 8)):
    calendar = get_program_calendar()
    calendar.program_start = start
    calendar.days_off = []
    calendar.half_days = []
    calendar.save()
    sync_program_weeks(calendar)
    sync_program_months(calendar)
    return calendar


class SchedulerStartupTests(SimpleTestCase):
    def _check(self, argv, enabled=True, run_main=None, extra_env=None, modules=None):
        env = {"PORTAL_BILLING_SCHEDULER": "1" if enabled else ""}
        if extra_env:
            env.update(extra_env)
        module_ctx = patch.dict(sys.modules, modules or {}, clear=False)
        with patch.object(sys, "argv", argv), patch.dict(os.environ, env, clear=False), module_ctx:
            if run_main is None:
                os.environ.pop("RUN_MAIN", None)
            else:
                os.environ["RUN_MAIN"] = run_main
            return should_start_in_process()

    def test_defaults_off_even_for_gunicorn(self):
        self.assertFalse(
            self._check(["gunicorn", "config.wsgi:application"], enabled=False)
        )

    def test_gunicorn_starts_when_enabled(self):
        self.assertTrue(self._check(["gunicorn", "config.wsgi:application"], enabled=True))
        self.assertTrue(self._check(["python", "-m", "gunicorn", "config.wsgi:application"], enabled=True))

    def test_runserver_child_starts_when_enabled(self):
        self.assertTrue(
            self._check(["manage.py", "runserver"], enabled=True, run_main="true")
        )

    def test_runserver_parent_does_not_start(self):
        self.assertFalse(self._check(["manage.py", "runserver"], enabled=True, run_main=None))

    def test_unlisted_management_commands_do_not_start(self):
        for argv in (
            ["manage.py", "dumpdata", "portal"],
            ["manage.py", "flush"],
            ["manage.py", "run_scheduled_plan_charges"],
            ["manage.py", "run_scheduled_plan_charges", "--dry-run"],
            ["django-admin", "migrate"],
        ):
            self.assertFalse(self._check(argv, enabled=True), argv)

    def test_dry_run_flag_blocks_start_even_if_web_modules_are_imported(self):
        self.assertFalse(
            self._check(
                ["manage.py", "run_scheduled_plan_charges", "--dry-run"],
                enabled=True,
                modules={"gunicorn": MagicMock()},
            )
        )

    def test_manage_py_does_not_start_when_gunicorn_is_imported(self):
        self.assertFalse(
            self._check(
                ["manage.py", "dumpdata"],
                enabled=True,
                modules={"gunicorn": MagicMock()},
            )
        )

    def test_non_debug_fallback_no_longer_starts_arbitrary_processes(self):
        self.assertFalse(
            self._check(["python", "some_script.py"], enabled=True, extra_env={"DJANGO_DEBUG": "False"})
        )


class BillingPreviewAndFailureTests(TestCase):
    def setUp(self):
        _start_program()
        self.unit = PortalUnit.objects.create(slug="school-18", name="School 18", is_active=True)
        self.family = PortalFamily.objects.create(
            unit=self.unit, slug="jacobs", name="Jacobs", billing_type="Private pay", status="Active"
        )
        self.child = PortalChild.objects.create(
            family=self.family, name="Jordan Jacobs", is_active=True, billing_plan="Weekly"
        )
        today = date(2026, 12, 10)
        with patch("portal.billing_services.timezone.localdate", return_value=today):
            update_child_billing_plan(
                self.family,
                "Jordan Jacobs",
                "Weekly",
                amount="70.00",
                billing_type="Private pay",
                auto_charge=True,
                next_charge_date=today,
                charge_weekday=3,
                description="Aftercare",
            )
        self.child.refresh_from_db()
        self.child.auto_charge = True
        self.child.next_charge_date = today
        self.child.last_auto_charge_date = None
        self.child.billing_cleared = False
        self.child.save(
            update_fields=["auto_charge", "next_charge_date", "last_auto_charge_date", "billing_cleared"]
        )
        PortalChildBillingPlan.objects.filter(child=self.child).update(
            last_auto_charge_date=None,
            next_charge_date=today,
            auto_charge=True,
        )

    def _snapshot(self):
        return {
            "ledger": list(
                PortalLedgerEntry.objects.order_by("pk").values_list(
                    "pk", "entry_type", "amount", "description", "date"
                )
            ),
            "plans": list(
                PortalChildBillingPlan.objects.order_by("pk").values_list(
                    "pk", "next_charge_date", "last_auto_charge_date", "billing_amount", "auto_charge"
                )
            ),
            "child": list(
                PortalChild.objects.order_by("pk").values_list(
                    "pk", "next_charge_date", "last_auto_charge_date", "auto_charge"
                )
            ),
            "runs": PortalBillingRun.objects.count(),
            "locks": list(
                PortalBillingSchedulerLock.objects.values_list("pk", "holder", "acquired_at", "expires_at")
            ),
            "weeks": list(
                PortalAgencyContractWeek.objects.order_by("pk").values_list(
                    "pk", "parent_posted", "parent_posted_on", "received"
                )
            ),
        }

    def test_dry_run_command_is_read_only_and_labeled_preview(self):
        PortalBillingSchedulerLock.objects.all().delete()
        before = self._snapshot()
        out = StringIO()
        with patch("portal.billing_services.timezone.localdate", return_value=date(2026, 12, 10)):
            call_command("run_scheduled_plan_charges", "--dry-run", stdout=out)
        text = out.getvalue()
        self.assertIn("PREVIEW ONLY", text)
        self.assertIn("may change before execution", text.lower())
        self.assertIn("would_post", text)
        self.assertEqual(self._snapshot(), before)
        self.assertFalse(PortalBillingSchedulerLock.objects.exists())
        self.assertFalse(PortalBillingRun.objects.exists())

    def test_dry_run_does_not_need_or_take_the_scheduler_lock(self):
        self.assertTrue(acquire_billing_run_lock("held", ttl_seconds=60))
        try:
            out = StringIO()
            with patch("portal.billing_services.timezone.localdate", return_value=date(2026, 12, 10)):
                call_command("run_scheduled_plan_charges", "--dry-run", stdout=out)
            self.assertIn("PREVIEW ONLY", out.getvalue())
            self.assertIn("would_post", out.getvalue())
            lock = PortalBillingSchedulerLock.objects.get(pk=1)
            self.assertEqual(lock.holder, "held")
        finally:
            release_billing_run_lock("held")

    def test_preview_helper_matches_command_source_rules(self):
        preview = preview_scheduled_billing(today=date(2026, 12, 10), trigger="command")
        self.assertTrue(preview.is_preview)
        self.assertGreaterEqual(preview.posted_count, 1)
        self.assertEqual(preview.status, "preview")

    def test_command_raises_on_lock_contention(self):
        self.assertTrue(acquire_billing_run_lock("held", ttl_seconds=60))
        try:
            with self.assertRaises(CommandError) as raised:
                call_command("run_scheduled_plan_charges")
            self.assertIn("already in progress", str(raised.exception).lower())
            self.assertNotIn("No scheduled plan charges were due", str(raised.exception))
        finally:
            release_billing_run_lock("held")

    def test_failure_before_plan_processing_is_not_reported_as_success(self):
        secret = "password=hunter2 postgres://yea:secret@localhost/yea"
        with patch(
            "portal.billing_services.run_due_plan_charges_detailed",
            side_effect=RuntimeError(secret),
        ):
            run = execute_scheduled_billing(today=date(2026, 12, 10), trigger="command")
        self.assertIsNotNone(run)
        self.assertEqual(run.status, PortalBillingRun.STATUS_FAILED)
        self.assertGreaterEqual(run.error_count, 1)
        self.assertNotIn("hunter2", run.error_text)
        self.assertNotIn("postgres://", run.error_text)
        kind, text = describe_billing_run(run)
        self.assertEqual(kind, "error")
        self.assertIn("failed", text.lower())
        self.assertNotIn("No scheduled plan charges were due", text)
        with patch(
            "portal.billing_services.run_due_plan_charges_detailed",
            side_effect=RuntimeError(secret),
        ):
            with self.assertRaises(CommandError) as raised:
                call_command("run_scheduled_plan_charges")
        self.assertIn("failed", str(raised.exception).lower())
        self.assertNotIn("hunter2", str(raised.exception))
        self.assertNotIn("No scheduled plan charges were due", str(raised.exception))

    def test_public_failure_text_strips_secrets(self):
        text = public_billing_failure_text(RuntimeError("password=hunter2"))
        self.assertNotIn("hunter2", text)
        self.assertIn("RuntimeError", text)

    def test_plan_exception_reason_sanitizes_unexpected_errors(self):
        secret = "password=hunter2 postgres://yea:secret@localhost/yea"
        reason = public_plan_exception_reason(RuntimeError(secret))
        self.assertNotIn("hunter2", reason)
        self.assertNotIn("postgres://", reason)
        self.assertIn("RuntimeError", reason)
        operational = public_plan_exception_reason(
            ValueError("Set a plan amount on Jordan before charging.")
        )
        self.assertIn("Set a plan amount", operational)

    def test_preview_and_execute_rows_sanitize_plan_exceptions(self):
        secret = "password=hunter2 postgres://yea:secret@localhost/yea"

        def _boom(*args, **kwargs):
            raise RuntimeError(secret)

        before_ledger = PortalLedgerEntry.objects.filter(family=self.family).count()
        with patch("portal.billing_services._walk_due_periods", side_effect=_boom):
            preview = preview_due_plan_charges(today=date(2026, 12, 10), child=self.child)
            executed = run_due_plan_charges_detailed(
                today=date(2026, 12, 10), source="command"
            )
        for items in (preview, executed["items"]):
            errors = [item for item in items if item.get("status") == "error"]
            self.assertTrue(errors, items)
            blob = " ".join(item.get("reason") or "" for item in errors)
            self.assertNotIn("hunter2", blob)
            self.assertNotIn("postgres://", blob)
            self.assertNotIn("secret", blob.lower())
        self.assertEqual(
            PortalLedgerEntry.objects.filter(family=self.family).count(),
            before_ledger,
        )

    def test_dry_run_with_errors_exits_nonzero_and_stays_read_only(self):
        PortalBillingSchedulerLock.objects.all().delete()
        before = self._snapshot()
        out = StringIO()

        def _boom(*args, **kwargs):
            raise RuntimeError("password=hunter2 postgres://yea:secret@localhost/yea")

        with patch("portal.billing_services._walk_due_periods", side_effect=_boom), patch(
            "portal.billing_services.timezone.localdate", return_value=date(2026, 12, 10)
        ):
            with self.assertRaises(CommandError) as raised:
                call_command("run_scheduled_plan_charges", "--dry-run", stdout=out)
        combined = f"{out.getvalue()}\n{raised.exception}"
        self.assertIn("PREVIEW ONLY", str(raised.exception))
        self.assertNotIn("hunter2", combined)
        self.assertNotIn("postgres://", combined)
        self.assertEqual(self._snapshot(), before)

    def test_lock_is_released_when_saving_the_run_summary_fails(self):
        real_save = PortalBillingRun.save

        def boom(self, *args, **kwargs):
            if self.finished_at:
                raise OperationalError("simulated save failure")
            return real_save(self, *args, **kwargs)

        with patch(
            "portal.billing_services.run_due_plan_charges_detailed",
            return_value={"items": []},
        ), patch.object(PortalBillingRun, "save", boom):
            run = execute_scheduled_billing(today=date(2026, 12, 10), trigger="command")
        self.assertTrue(getattr(run, "summary_save_failed", False))
        kind, text = describe_billing_run(run)
        self.assertEqual(kind, "error")
        self.assertIn("could not be saved", text.lower())
        self.assertIn("lock was released", text.lower())
        self.assertNotIn("rolled back", text.lower())
        self.assertTrue(acquire_billing_run_lock("after-fail", ttl_seconds=60))
        release_billing_run_lock("after-fail")
        with patch(
            "portal.billing_services.run_due_plan_charges_detailed",
            return_value={"items": []},
        ), patch.object(PortalBillingRun, "save", boom):
            with self.assertRaises(CommandError) as raised:
                call_command("run_scheduled_plan_charges")
        self.assertIn("could not be saved", str(raised.exception).lower())
        self.assertNotIn("rolled back", str(raised.exception).lower())
        if connection.vendor == "postgresql":
            with connection.cursor() as cursor:
                cursor.execute("SELECT pg_try_advisory_lock(%s)", [ADVISORY_LOCK_KEY])
                self.assertTrue(cursor.fetchone()[0])
                cursor.execute("SELECT pg_advisory_unlock(%s)", [ADVISORY_LOCK_KEY])

    def test_save_failure_after_posting_does_not_imply_rollback(self):
        real_save = PortalBillingRun.save

        def boom(self, *args, **kwargs):
            if self.finished_at:
                raise OperationalError("simulated save failure")
            return real_save(self, *args, **kwargs)

        with patch.object(PortalBillingRun, "save", boom):
            run = execute_scheduled_billing(today=date(2026, 12, 10), trigger="command")
        self.assertTrue(getattr(run, "summary_save_failed", False))
        self.assertGreaterEqual(
            PortalLedgerEntry.objects.filter(family=self.family, entry_type="charge").count(),
            1,
        )
        kind, text = describe_billing_run(run)
        self.assertEqual(kind, "error")
        self.assertIn("not rolled back", text.lower())
        self.assertIn("lock was released", text.lower())
        self.assertTrue(acquire_billing_run_lock("after-fail-post", ttl_seconds=60))
        release_billing_run_lock("after-fail-post")


@override_settings(PORTAL_PREVIEW_MODE=False)
class AdminBillingFailureMessageTests(TestCase):
    def setUp(self):
        _start_program()
        User = get_user_model()
        self.unit = PortalUnit.objects.create(slug="school-18", name="School 18", is_active=True)
        self.admin = User.objects.create_user(username="staff:feeadmin", password="AdminPass123")
        PortalStaffAccount.objects.create(
            user=self.admin,
            unit=self.unit,
            display_name="Admin",
            role="Portal admin",
            all_units_access=True,
            is_active=True,
        )
        self.family = PortalFamily.objects.create(
            unit=self.unit, slug="jacobs", name="Jacobs", billing_type="Private pay", status="Active"
        )
        PortalChild.objects.create(
            family=self.family,
            name="Jordan Jacobs",
            is_active=True,
            billing_plan="Weekly",
            billing_amount=Decimal("70.00"),
            auto_charge=True,
            next_charge_date=date(2026, 12, 10),
            charge_weekday=3,
        )

    def _login(self):
        self.client.force_login(self.admin)
        session = self.client.session
        session[PORTAL_AUTH_SESSION_KEY] = "admin"
        session.save()

    def test_admin_post_shows_failure_not_no_due_charges(self):
        self._login()
        with patch(
            "portal.billing_services.run_due_plan_charges_detailed",
            side_effect=RuntimeError("password=hunter2"),
        ):
            response = self.client.post(reverse("portal_admin_post_due_plan_charges"))
        self.assertEqual(response.status_code, 302)
        texts = [str(message) for message in get_messages(response.wsgi_request)]
        joined = " ".join(texts)
        self.assertTrue(any("failed" in item.lower() for item in texts), texts)
        self.assertNotIn("No scheduled plan charges were due", joined)
        self.assertNotIn("hunter2", joined)
