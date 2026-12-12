from datetime import date
from decimal import Decimal
from threading import Thread
from unittest.mock import MagicMock, patch

from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.db import close_old_connections

from portal.tests.thread_db import close_thread_db
from django.test import TestCase, TransactionTestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from enrollment.models import EnrollmentApplication
from portal.agency_weeks import get_program_calendar, sync_program_months, sync_program_weeks
from portal.billing_scheduler import (
    acquire_billing_run_lock,
    execute_scheduled_billing,
    release_billing_run_lock,
)
from portal.billing_services import (
    due_plan_charge_children,
    ensure_primary_billing_plan,
    preview_due_plan_charges,
    run_due_plan_charges,
    sync_plan_from_child,
    update_child_billing_plan,
)
from portal.member_admin import suspend_family, unsuspend_family
from portal.models import (
    AttendanceRecord,
    PortalBillingPlanArchive,
    PortalBillingRun,
    PortalBillingSchedulerLock,
    PortalChild,
    PortalChildBillingPlan,
    PortalFamily,
    PortalLedgerEntry,
    PortalParentAccount,
    PortalPayment,
    PortalProgram,
    PortalStaffAccount,
    PortalUnit,
)
from portal.parent_services import get_billing_live
from portal.staff_auth import PORTAL_AUTH_SESSION_KEY
from portal.tests.test_care_program_filters import _make_app
from portal.withdrawal_services import reactivate_child, withdraw_child, withdraw_program


def _start_program(start=date(2026, 9, 8)):
    calendar = get_program_calendar()
    calendar.program_start = start
    calendar.days_off = []
    calendar.half_days = []
    calendar.save()
    sync_program_weeks(calendar)
    sync_program_months(calendar)
    return calendar


class ReadOnlyFeeDisplayTests(TestCase):
    def setUp(self):
        self.unit = PortalUnit.objects.create(slug="school-18", name="School 18", is_active=True)
        self.family = PortalFamily.objects.create(unit=self.unit, slug="rivera", name="Rivera", status="Active")
        User = get_user_model()
        self.admin = User.objects.create_user(username="staff:feeadmin", password="AdminPass123")
        PortalStaffAccount.objects.create(
            user=self.admin,
            unit=self.unit,
            display_name="Admin",
            role="Portal admin",
            all_units_access=True,
            is_active=True,
        )

    def _login(self):
        self.client.force_login(self.admin)
        session = self.client.session
        session[PORTAL_AUTH_SESSION_KEY] = "admin"
        session.save()

    @override_settings(PORTAL_PREVIEW_MODE=False)
    def test_get_billing_displays_missing_fee_without_writing(self):
        today = timezone.localdate()
        payment = PortalPayment.objects.create(
            family=self.family,
            amount=Decimal("80.00"),
            fee_amount=Decimal("0.00"),
            total_charged=Decimal("82.62"),
            method_label="Visa ending 4242",
            status=PortalPayment.STATUS_PAID,
            stripe_session_id="cs_dirty_fee",
            stripe_payment_intent_id="pi_dirty_fee",
            paid_at=timezone.now(),
            receipt_no="RCPT-DIRTY-001",
        )
        entry = PortalLedgerEntry.objects.create(
            family=self.family,
            date=today,
            entry_type="payment",
            description="Online payment — Visa ending 4242",
            amount=Decimal("-80.00"),
            reference_number="RCPT-DIRTY-001",
        )
        billing = get_billing_live(self.family)
        row = next(item for item in billing["ledger"] if item["type"] == "payment")
        self.assertEqual(row["fee"], "2.62")
        self.assertEqual(row["amount"], "82.62")
        payment.refresh_from_db()
        entry.refresh_from_db()
        self.assertEqual(payment.fee_amount, Decimal("0.00"))
        self.assertEqual(entry.fee_amount, Decimal("0.00"))

        self._login()
        page = self.client.get(reverse("portal_admin_family_billing", kwargs={"family_slug": "rivera"}))
        self.assertEqual(page.status_code, 200)
        payment.refresh_from_db()
        entry.refresh_from_db()
        self.assertEqual(payment.fee_amount, Decimal("0.00"))
        self.assertEqual(entry.fee_amount, Decimal("0.00"))

    @override_settings(PORTAL_PREVIEW_MODE=False)
    def test_settlement_report_get_does_not_persist_pending_status(self):
        from portal.admin_reports import build_admin_report

        pending = PortalPayment.objects.create(
            family=self.family,
            amount=Decimal("30.00"),
            method_label="Card",
            status=PortalPayment.STATUS_PENDING,
            stripe_session_id="cs_pending_nowrite",
            paid_at=timezone.now(),
        )
        report = build_admin_report("stripe-settlement", {"unfinished": "yes"})
        pending.refresh_from_db()
        self.assertEqual(pending.stripe_bank_status, "")
        self.assertIsNone(pending.stripe_settlement_checked_at)
        self.assertEqual(report["waiting_for_card_total"], "30.00")
        self._login()
        page = self.client.get(reverse("portal_admin_data_report", kwargs={"report_slug": "stripe-settlement"}))
        self.assertEqual(page.status_code, 200)
        pending.refresh_from_db()
        self.assertEqual(pending.stripe_bank_status, "")


class AIReadOnlyNavigationTests(TestCase):
    def setUp(self):
        User = get_user_model()
        self.unit = PortalUnit.objects.create(slug="school-18", name="School 18", is_active=True)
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
        self.admin = User.objects.create_user(username="admin:ai-readonly", password="AdminPass123")
        PortalStaffAccount.objects.create(
            user=self.admin,
            unit=self.unit,
            display_name="Admin",
            role="Portal admin",
            all_units_access=True,
            is_active=True,
        )
        self.ai_user = User.objects.create_user(username="admin:yea-ai-readonly", password="AiPass123456")
        PortalStaffAccount.objects.create(
            user=self.ai_user,
            unit=self.unit,
            display_name="YEA AI",
            role="AI administrative assistant",
            all_units_access=True,
            is_active=True,
            is_ai_account=True,
        )
        PortalPayment.objects.create(
            family=self.family,
            amount=Decimal("40.00"),
            fee_amount=Decimal("0.00"),
            total_charged=Decimal("41.46"),
            method_label="Card",
            status=PortalPayment.STATUS_PENDING,
            stripe_session_id="cs_ai_readonly",
            paid_at=timezone.now(),
        )
        PortalLedgerEntry.objects.create(
            family=self.family,
            date=timezone.localdate(),
            entry_type="charge",
            description="Manual historical charge",
            amount=Decimal("40.00"),
        )

    def _login_ai(self):
        self.client.force_login(self.ai_user)
        session = self.client.session
        session[PORTAL_AUTH_SESSION_KEY] = "admin"
        session.save()

    @override_settings(PORTAL_PREVIEW_MODE=False)
    def test_ai_get_does_not_write_financial_or_plan_records(self):
        self._login_ai()
        payments_before = list(PortalPayment.objects.values_list("id", "stripe_bank_status", "fee_amount", "status"))
        ledger_before = list(PortalLedgerEntry.objects.values_list("id", "description", "amount"))
        plans_before = list(PortalChildBillingPlan.objects.values_list("id", "next_charge_date", "billing_amount"))
        child_before = list(
            PortalChild.objects.values_list("id", "auto_charge", "next_charge_date", "billing_amount", "is_active")
        )
        attendance_before = AttendanceRecord.objects.count()
        for path in (
            reverse("portal_admin_page", kwargs={"page": "member-billing"}),
            reverse("portal_admin_family_billing", kwargs={"family_slug": "rivera"}),
            reverse("portal_admin_family_plans", kwargs={"family_slug": "rivera"}),
            reverse("portal_admin_data_report", kwargs={"report_slug": "ledger"}),
            reverse("portal_admin_data_report", kwargs={"report_slug": "payments"}),
            reverse("portal_admin_page", kwargs={"page": "program-calendar"}),
        ):
            response = self.client.get(path)
            self.assertIn(response.status_code, {200, 302}, path)
        self.assertEqual(
            list(PortalPayment.objects.values_list("id", "stripe_bank_status", "fee_amount", "status")),
            payments_before,
        )
        self.assertEqual(
            list(PortalLedgerEntry.objects.values_list("id", "description", "amount")),
            ledger_before,
        )
        self.assertEqual(
            list(PortalChildBillingPlan.objects.values_list("id", "next_charge_date", "billing_amount")),
            plans_before,
        )
        self.assertEqual(
            list(PortalChild.objects.values_list("id", "auto_charge", "next_charge_date", "billing_amount", "is_active")),
            child_before,
        )
        self.assertEqual(AttendanceRecord.objects.count(), attendance_before)


class WithdrawalAndSuspensionTests(TestCase):
    def setUp(self):
        from datetime import time as time_of_day

        _start_program()
        self.unit = PortalUnit.objects.create(slug="school-18", name="School 18", is_active=True)
        self.program = PortalProgram.objects.create(
            unit=self.unit,
            name="After-School",
            start_time=time_of_day(15, 0),
            end_time=time_of_day(18, 0),
            is_active=True,
        )
        self.family = PortalFamily.objects.create(
            unit=self.unit, slug="jacobs", name="Jacobs", billing_type="Private pay", status="Active"
        )
        self.child = PortalChild.objects.create(
            family=self.family, name="Jordan Jacobs", is_active=True, billing_plan="Weekly"
        )
        self.after = _make_app(self.family, self.child, program="after_school", status="approved")
        self.before = _make_app(self.family, self.child, program="before_care", status="approved")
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
                program_key="after_school",
            )
            update_child_billing_plan(
                self.family,
                "Jordan Jacobs",
                "Weekly",
                amount="20.00",
                billing_type="Private pay",
                auto_charge=True,
                next_charge_date=today,
                charge_weekday=3,
                description="Beforecare",
                create_new=True,
                program_key="before_care",
            )
        AttendanceRecord.objects.create(
            child=self.child,
            program=self.program,
            date=date(2026, 12, 1),
            status=AttendanceRecord.STATUS_PRESENT,
            care=AttendanceRecord.CARE_AFTER,
        )

    def test_program_keys_are_stored_not_inferred_only_from_text(self):
        keys = set(self.child.billing_plans.values_list("program_key", flat=True))
        self.assertEqual(keys, {"after_school", "before_care"})

    def test_withdraw_beforecare_keeps_aftercare_plan_and_history(self):
        charges_before = PortalLedgerEntry.objects.filter(family=self.family, entry_type="charge").count()
        withdraw_program(self.before, date(2026, 12, 11), "parent_request")
        self.before.refresh_from_db()
        self.child.refresh_from_db()
        self.after.refresh_from_db()
        self.assertFalse(self.before.is_active)
        self.assertTrue(self.after.is_active)
        self.assertTrue(self.child.is_active)
        remaining = list(self.child.billing_plans.all())
        self.assertEqual(len(remaining), 1)
        self.assertEqual(remaining[0].program_key, "after_school")
        self.assertTrue(
            PortalBillingPlanArchive.objects.filter(child=self.child, program_key="before_care").exists()
        )
        self.assertEqual(
            PortalLedgerEntry.objects.filter(family=self.family, entry_type="charge").count(),
            charges_before,
        )
        self.assertEqual(AttendanceRecord.objects.filter(child=self.child).count(), 1)
        posted = run_due_plan_charges(today=date(2026, 12, 17), child=self.child)
        extra = PortalChildBillingPlan.objects.filter(child=self.child, program_key="before_care")
        self.assertFalse(extra.exists())
        self.assertTrue(self.child.auto_charge)

    def test_full_withdrawal_stops_billing_and_preserves_history(self):
        charges_before = list(
            PortalLedgerEntry.objects.filter(family=self.family).values_list("description", "amount")
        )
        withdraw_child(self.child, date(2026, 12, 11), "moved")
        self.child.refresh_from_db()
        self.assertFalse(self.child.is_active)
        self.assertTrue(self.child.billing_cleared)
        self.assertFalse(self.child.auto_charge)
        self.assertIsNone(self.child.next_charge_date)
        self.assertEqual(self.child.billing_plans.count(), 0)
        self.assertEqual(PortalBillingPlanArchive.objects.filter(child=self.child).count(), 2)
        self.assertEqual(
            list(PortalLedgerEntry.objects.filter(family=self.family).values_list("description", "amount")),
            charges_before,
        )
        self.assertEqual(AttendanceRecord.objects.filter(child=self.child).count(), 1)
        self.assertEqual(run_due_plan_charges(today=date(2026, 12, 17), child=self.child), [])
        self.assertIsNone(ensure_primary_billing_plan(self.child))
        self.assertIsNone(sync_plan_from_child(self.child))

    def test_suspension_keeps_plans_and_skips_auto_charge(self):
        self.child.refresh_from_db()
        next_date = self.child.next_charge_date
        suspend_family(self.family, "late_payment")
        self.family.refresh_from_db()
        self.assertTrue(self.family.is_suspended)
        self.assertTrue(self.child.billing_plans.exists())
        self.assertEqual(due_plan_charge_children(today=next_date, child=self.child), [])
        self.assertEqual(run_due_plan_charges(today=next_date, child=self.child), [])
        unsuspend_family(self.family)
        self.family.refresh_from_db()
        self.child.refresh_from_db()
        self.assertFalse(self.family.is_suspended)
        self.assertTrue(self.child.auto_charge)
        if self.child.next_charge_date:
            self.assertGreaterEqual(self.child.next_charge_date, timezone.localdate())

    def test_reactivation_requires_new_start_and_does_not_backfill(self):
        withdraw_child(self.child, date(2026, 12, 11), "parent_request")
        charge_count = PortalLedgerEntry.objects.filter(family=self.family, entry_type="charge").count()
        reactivate_child(
            self.child,
            program_key="after_school",
            billing_plan="Weekly",
            amount="70.00",
            next_charge_date=date(2026, 12, 17),
            charge_weekday=3,
        )
        self.child.refresh_from_db()
        self.assertTrue(self.child.is_active)
        self.assertFalse(self.child.billing_cleared)
        self.assertEqual(self.child.next_charge_date, date(2026, 12, 17))
        self.assertEqual(
            PortalLedgerEntry.objects.filter(family=self.family, entry_type="charge").count(),
            charge_count,
        )
        self.assertEqual(run_due_plan_charges(today=date(2026, 12, 11), child=self.child), [])

    def test_sibling_plans_are_independent(self):
        sibling = PortalChild.objects.create(
            family=self.family, name="Maya Jacobs", is_active=True, billing_plan="Weekly"
        )
        _make_app(self.family, sibling, program="after_school", status="approved")
        today = date(2026, 12, 10)
        with patch("portal.billing_services.timezone.localdate", return_value=today):
            update_child_billing_plan(
                self.family,
                "Maya Jacobs",
                "Weekly",
                amount="70.00",
                billing_type="Private pay",
                auto_charge=True,
                next_charge_date=today,
                charge_weekday=3,
            )
        withdraw_child(self.child, date(2026, 12, 11), "parent_request")
        sibling.refresh_from_db()
        self.assertTrue(sibling.is_active)
        self.assertTrue(sibling.auto_charge)
        self.assertEqual(run_due_plan_charges(today=date(2026, 12, 17), child=self.child), [])
        posted = run_due_plan_charges(today=date(2026, 12, 17), child=sibling)
        self.assertEqual(len(posted), 1)


class DryRunAndSchedulerTests(TestCase):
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
            update_child_billing_plan(
                self.family,
                "Jordan Jacobs",
                "Weekly",
                amount="20.00",
                billing_type="Private pay",
                auto_charge=True,
                next_charge_date=today,
                charge_weekday=3,
                description="Beforecare",
                create_new=True,
            )

    def test_dry_run_includes_extra_plans_and_does_not_write(self):
        PortalLedgerEntry.objects.filter(family=self.family).delete()
        self.child.refresh_from_db()
        self.child.auto_charge = True
        self.child.next_charge_date = date(2026, 12, 10)
        self.child.last_auto_charge_date = None
        self.child.billing_cleared = False
        self.child.save(
            update_fields=["auto_charge", "next_charge_date", "last_auto_charge_date", "billing_cleared"]
        )
        PortalChildBillingPlan.objects.filter(child=self.child).update(
            last_auto_charge_date=None,
            next_charge_date=date(2026, 12, 10),
            auto_charge=True,
        )
        self.assertEqual(PortalChildBillingPlan.objects.filter(child=self.child).count(), 2)
        items = preview_due_plan_charges(today=date(2026, 12, 10), child=self.child)
        would_post = [item for item in items if item.get("status") == "would_post"]
        self.assertGreaterEqual(len(would_post), 2)
        for item in would_post:
            self.assertTrue(item.get("program"))
            self.assertTrue(item.get("description") or item.get("service_period"))
            self.assertTrue(item.get("amount"))
            self.assertIn("duplicate", item)
        self.assertFalse(PortalLedgerEntry.objects.filter(family=self.family).exists())
        lock_before = list(PortalBillingSchedulerLock.objects.values_list("pk", "holder", "expires_at"))
        runs_before = PortalBillingRun.objects.count()
        plans_before = list(
            PortalChildBillingPlan.objects.filter(child=self.child)
            .order_by("pk")
            .values_list("pk", "next_charge_date", "last_auto_charge_date", "billing_amount")
        )
        call_command("run_scheduled_plan_charges", "--dry-run")
        self.assertFalse(PortalLedgerEntry.objects.filter(family=self.family).exists())
        self.assertEqual(PortalBillingRun.objects.count(), runs_before)
        self.assertFalse(PortalBillingRun.objects.filter(dry_run=True).exists())
        self.assertEqual(
            list(PortalBillingSchedulerLock.objects.values_list("pk", "holder", "expires_at")),
            lock_before,
        )
        self.assertEqual(
            list(
                PortalChildBillingPlan.objects.filter(child=self.child)
                .order_by("pk")
                .values_list("pk", "next_charge_date", "last_auto_charge_date", "billing_amount")
            ),
            plans_before,
        )
        self.assertIn("CC WK", " ".join(item.get("description") or "" for item in items))

    def test_lock_prevents_overlapping_claims(self):
        self.assertTrue(acquire_billing_run_lock("one", ttl_seconds=60))
        self.assertFalse(acquire_billing_run_lock("two", ttl_seconds=60))
        release_billing_run_lock("one")
        self.assertTrue(acquire_billing_run_lock("two", ttl_seconds=60))
        release_billing_run_lock("two")

    def test_scheduler_defaults_off(self):
        import os

        from portal.billing_scheduler import scheduler_enabled

        with patch.dict(os.environ, {"PORTAL_BILLING_SCHEDULER": ""}, clear=False):
            self.assertFalse(scheduler_enabled())
        with patch.dict(os.environ, {"PORTAL_BILLING_SCHEDULER": "1"}, clear=False):
            self.assertTrue(scheduler_enabled())

    def test_scheduler_skips_stale_overdue_plans_without_posting(self):
        from portal.billing_scheduler import execute_scheduled_billing

        PortalLedgerEntry.objects.filter(family=self.family).delete()
        self.child.refresh_from_db()
        self.child.next_charge_date = date(2026, 9, 10)
        self.child.last_auto_charge_date = None
        self.child.auto_charge = True
        self.child.save(update_fields=["next_charge_date", "last_auto_charge_date", "auto_charge"])
        PortalChildBillingPlan.objects.filter(child=self.child).update(
            next_charge_date=date(2026, 9, 10),
            last_auto_charge_date=None,
            auto_charge=True,
        )
        run = execute_scheduled_billing(today=date(2026, 12, 10), trigger="scheduler")
        self.assertEqual(run.posted_count, 0)
        self.assertFalse(PortalLedgerEntry.objects.filter(family=self.family, entry_type="charge").exists())
        self.assertTrue(any("overdue" in (item.get("reason") or "").lower() for item in run.summary))

    def test_admin_command_still_posts_overdue_after_review(self):
        from portal.billing_scheduler import execute_scheduled_billing

        PortalLedgerEntry.objects.filter(family=self.family).delete()
        self.child.refresh_from_db()
        self.child.next_charge_date = date(2026, 12, 10)
        self.child.last_auto_charge_date = None
        self.child.auto_charge = True
        self.child.save(update_fields=["next_charge_date", "last_auto_charge_date", "auto_charge"])
        PortalChildBillingPlan.objects.filter(child=self.child).update(
            next_charge_date=date(2026, 12, 10),
            last_auto_charge_date=None,
            auto_charge=True,
        )
        run = execute_scheduled_billing(today=date(2026, 12, 10), trigger="command")
        self.assertGreaterEqual(run.posted_count, 1)
        self.assertTrue(PortalLedgerEntry.objects.filter(family=self.family, entry_type="charge").exists())


class ConcurrentSchedulerTests(TransactionTestCase):
    def tearDown(self):
        close_thread_db()
        super().tearDown()

    def test_second_run_does_not_repost_same_week(self):
        _start_program()
        unit = PortalUnit.objects.create(slug="school-18", name="School 18", is_active=True)
        family = PortalFamily.objects.create(
            unit=unit, slug="jacobs-seq", name="Jacobs Seq", billing_type="Private pay", status="Active"
        )
        PortalChild.objects.create(
            family=family,
            name="Jordan Jacobs",
            is_active=True,
            billing_plan="Weekly",
            billing_amount=Decimal("70.00"),
            auto_charge=True,
            next_charge_date=date(2026, 12, 10),
            charge_weekday=3,
        )
        execute_scheduled_billing(today=date(2026, 12, 10), trigger="command")
        execute_scheduled_billing(today=date(2026, 12, 10), trigger="command")
        self.assertEqual(
            PortalLedgerEntry.objects.filter(family=family, entry_type="charge").count(),
            1,
        )

    def test_concurrent_runs_post_once(self):
        _start_program()
        unit = PortalUnit.objects.create(slug="school-18", name="School 18", is_active=True)
        family = PortalFamily.objects.create(
            unit=unit, slug="jacobs", name="Jacobs", billing_type="Private pay", status="Active"
        )
        PortalChild.objects.create(
            family=family,
            name="Jordan Jacobs",
            is_active=True,
            billing_plan="Weekly",
            billing_amount=Decimal("70.00"),
            auto_charge=True,
            next_charge_date=date(2026, 12, 10),
            charge_weekday=3,
        )
        PortalBillingSchedulerLock.objects.get_or_create(pk=1, defaults={"holder": ""})

        def _run():
            close_old_connections()
            try:
                execute_scheduled_billing(today=date(2026, 12, 10), trigger="command")
            finally:
                close_thread_db()

        threads = [Thread(target=_run, name="billing-worker") for _ in range(2)]
        try:
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join(timeout=20)
                self.assertFalse(thread.is_alive(), "billing worker did not finish")
        finally:
            close_thread_db()
        self.assertEqual(
            PortalLedgerEntry.objects.filter(family=family, entry_type="charge").count(),
            1,
        )
        self.assertGreaterEqual(PortalBillingRun.objects.count(), 1)


class ParentPaymentOwnershipTests(TestCase):
    def setUp(self):
        User = get_user_model()
        self.unit = PortalUnit.objects.create(slug="school-18", name="School 18", is_active=True)
        self.family_a = PortalFamily.objects.create(unit=self.unit, slug="rivera", name="Rivera")
        self.family_b = PortalFamily.objects.create(unit=self.unit, slug="jacobs", name="Jacobs")
        self.parent_a = User.objects.create_user(username="parent:rivera", password="ParentPass123")
        self.parent_b = User.objects.create_user(username="parent:jacobs", password="ParentPass123")
        PortalParentAccount.objects.create(user=self.parent_a, family=self.family_a)
        PortalParentAccount.objects.create(user=self.parent_b, family=self.family_b)
        self.payment = PortalPayment.objects.create(
            family=self.family_a,
            amount=Decimal("40.00"),
            fee_amount=Decimal("1.46"),
            total_charged=Decimal("41.46"),
            method_label="Visa ending 4242",
            status=PortalPayment.STATUS_PAID,
            stripe_session_id="cs_owned_by_a",
            paid_at=timezone.now(),
            receipt_no="RCPT-OWN-001",
        )

    def _login(self, user):
        self.client.force_login(user)
        session = self.client.session
        session[PORTAL_AUTH_SESSION_KEY] = "parent"
        session.save()

    @override_settings(
        PORTAL_PREVIEW_MODE=False,
        MEMBER_STRIPE_SECRET_KEY="sk_test_123",
        MEMBER_STRIPE_PUBLIC_KEY="pk_test_123",
    )
    @patch("portal.stripe_services.member_stripe")
    def test_parent_cannot_open_another_familys_receipt(self, member_stripe):
        stripe = MagicMock()
        stripe.checkout.Session.retrieve.return_value = MagicMock(
            id="cs_owned_by_a",
            payment_status="paid",
            amount_total=4146,
            payment_intent="pi_owned_by_a",
            metadata={"portal_payment_id": str(self.payment.pk)},
        )
        member_stripe.return_value = stripe
        self._login(self.parent_b)
        response = self.client.get(
            reverse("portal_parent_payment_success"),
            {"session_id": "cs_owned_by_a"},
        )
        self.assertEqual(response.status_code, 302)
        self.assertNotContains(
            self.client.get(reverse("portal_parent_page", kwargs={"page": "billing"}), follow=True),
            "RCPT-OWN-001",
        )
        print_page = self.client.get(reverse("portal_parent_receipts_print"), {"ref": "RCPT-OWN-001"})
        self.assertEqual(print_page.status_code, 302)
        follow = self.client.get(reverse("portal_parent_page", kwargs={"page": "receipts"}))
        self.assertNotContains(follow, "RCPT-OWN-001")
        self.assertNotContains(follow, "Rivera")
        self.assertContains(follow, "We could not find that receipt.")

    @override_settings(
        PORTAL_PREVIEW_MODE=False,
        MEMBER_STRIPE_SECRET_KEY="sk_test_123",
        MEMBER_STRIPE_PUBLIC_KEY="pk_test_123",
    )
    @patch("portal.stripe_services.member_stripe")
    def test_owning_parent_can_confirm_receipt(self, member_stripe):
        stripe = MagicMock()
        stripe.checkout.Session.retrieve.return_value = MagicMock(
            id="cs_owned_by_a",
            payment_status="paid",
            amount_total=4146,
            payment_intent="pi_owned_by_a",
            metadata={"portal_payment_id": str(self.payment.pk)},
        )
        member_stripe.return_value = stripe
        self._login(self.parent_a)
        response = self.client.get(
            reverse("portal_parent_payment_success"),
            {"session_id": "cs_owned_by_a"},
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "RCPT-OWN-001")
