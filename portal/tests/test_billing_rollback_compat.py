from datetime import date, time as time_of_day
from decimal import Decimal
from unittest.mock import patch

from django.db import connection
from django.test import TestCase, TransactionTestCase

from portal.billing_scheduler import scheduler_enabled, should_start_in_process
from portal.billing_services import (
    run_due_plan_charges,
    sync_plan_from_child,
    update_child_billing_plan,
)
from portal.models import (
    AttendanceRecord,
    PortalChild,
    PortalChildBillingPlan,
    PortalFamily,
    PortalLedgerEntry,
    PortalPayment,
    PortalProgram,
    PortalUnit,
)
from portal.tests.test_care_program_filters import _make_app
from portal.withdrawal_services import reactivate_child, withdraw_child


def _history_fingerprint(family):
    return {
        "ledger": list(
            PortalLedgerEntry.objects.filter(family=family)
            .order_by("pk")
            .values_list(
                "pk",
                "date",
                "entry_type",
                "description",
                "amount",
                "fee_amount",
                "is_manual",
                "reference_number",
            )
        ),
        "payments": list(
            PortalPayment.objects.filter(family=family)
            .order_by("pk")
            .values_list("pk", "amount", "status", "receipt_no", "fee_amount")
        ),
        "attendance": list(
            AttendanceRecord.objects.filter(child__family=family)
            .order_by("pk")
            .values_list("pk", "date", "status", "care")
        ),
    }


class BillingOpsPostgresDefaultTests(TestCase):
    def test_postgres_keeps_defaults_for_pre_0054_child_and_plan_inserts(self):
        if connection.vendor != "postgresql":
            self.skipTest("This checks PostgreSQL database defaults left for the previous app version.")
        with connection.cursor() as cursor:
            cursor.execute(
                """
                SELECT column_name, column_default, is_nullable
                FROM information_schema.columns
                WHERE table_name = 'portal_portalchild'
                  AND column_name IN ('billing_cleared', 'withdrawal_reason', 'withdrawn_on')
                ORDER BY column_name
                """
            )
            child_cols = {row[0]: (row[1], row[2]) for row in cursor.fetchall()}
            cursor.execute(
                """
                SELECT column_default, is_nullable
                FROM information_schema.columns
                WHERE table_name = 'portal_portalchildbillingplan'
                  AND column_name = 'program_key'
                """
            )
            plan_default, plan_nullable = cursor.fetchone()

        cleared_default, cleared_nullable = child_cols["billing_cleared"]
        reason_default, reason_nullable = child_cols["withdrawal_reason"]
        withdrawn_default, withdrawn_nullable = child_cols["withdrawn_on"]
        self.assertEqual(cleared_nullable, "NO")
        self.assertTrue(cleared_default and "false" in cleared_default.lower(), cleared_default)
        self.assertEqual(reason_nullable, "NO")
        self.assertTrue(reason_default and "''" in reason_default.replace("::", ""), reason_default)
        self.assertEqual(withdrawn_nullable, "YES")
        self.assertTrue(withdrawn_default in (None, ""))
        self.assertEqual(plan_nullable, "NO")
        self.assertTrue(plan_default and "''" in plan_default.replace("::", ""), plan_default)

        unit = PortalUnit.objects.create(slug="rollback-unit", name="Rollback Unit", is_active=True)
        family = PortalFamily.objects.create(
            unit=unit, slug="rollback-family", name="Rollback Family", status="Active"
        )
        with connection.cursor() as cursor:
            cursor.execute(
                """
                INSERT INTO portal_portalchild (
                    name, grade, school, is_active, note, billing_plan,
                    auto_charge, is_drop_off, family_id, unit_id
                ) VALUES (
                    %s, %s, %s, TRUE, %s, %s,
                    FALSE, FALSE, %s, %s
                ) RETURNING id
                """,
                ["Rollback Child", "3rd", "Lincoln", "", "Weekly", family.pk, unit.pk],
            )
            child_id = cursor.fetchone()[0]
            cursor.execute(
                """
                INSERT INTO portal_portalchildbillingplan (
                    description, billing_plan, auto_charge, billing_kind,
                    sort_order, created_at, child_id
                ) VALUES (
                    %s, %s, FALSE, %s,
                    1, NOW(), %s
                ) RETURNING id
                """,
                ["After-school", "Weekly", "", child_id],
            )
            plan_id = cursor.fetchone()[0]

        child = PortalChild.objects.get(pk=child_id)
        plan = PortalChildBillingPlan.objects.get(pk=plan_id)
        self.assertFalse(child.billing_cleared)
        self.assertEqual(child.withdrawal_reason, "")
        self.assertIsNone(child.withdrawn_on)
        self.assertEqual(plan.program_key, "")


class BillingOpsHistoryUnchangedTests(TransactionTestCase):
    def test_restoring_column_defaults_does_not_rewrite_history(self):
        unit = PortalUnit.objects.create(slug="school-18", name="School 18", is_active=True)
        program = PortalProgram.objects.create(
            unit=unit,
            name="After-School",
            start_time=time_of_day(15, 0),
            end_time=time_of_day(18, 0),
            is_active=True,
        )
        family = PortalFamily.objects.create(
            unit=unit, slug="history", name="History", billing_type="Private pay", status="Active"
        )
        child = PortalChild.objects.create(
            family=family, name="Jordan History", is_active=True, billing_plan="Weekly"
        )
        ledger = PortalLedgerEntry.objects.create(
            family=family,
            child_name=child.name,
            date=date(2026, 11, 6),
            entry_type="charge",
            description="After-school program CC WK 10 $70.00",
            amount=Decimal("70.00"),
        )
        payment = PortalPayment.objects.create(
            family=family,
            receipt_no="R-1001",
            amount=Decimal("70.00"),
            status=PortalPayment.STATUS_PAID,
        )
        attendance = AttendanceRecord.objects.create(
            child=child,
            program=program,
            date=date(2026, 11, 6),
            status=AttendanceRecord.STATUS_PRESENT,
            care=AttendanceRecord.CARE_AFTER,
        )
        before = _history_fingerprint(family)
        self.assertEqual(before["ledger"][0][4], Decimal("70.00"))

        if connection.vendor == "postgresql":
            with connection.cursor() as cursor:
                cursor.execute(
                    "ALTER TABLE portal_portalchild ALTER COLUMN billing_cleared SET DEFAULT false"
                )
                cursor.execute(
                    "ALTER TABLE portal_portalchild ALTER COLUMN withdrawal_reason SET DEFAULT ''"
                )
                cursor.execute(
                    "ALTER TABLE portal_portalchildbillingplan ALTER COLUMN program_key SET DEFAULT ''"
                )

        after = _history_fingerprint(family)
        self.assertEqual(after, before)
        ledger.refresh_from_db()
        payment.refresh_from_db()
        attendance.refresh_from_db()
        child.refresh_from_db()
        self.assertEqual(ledger.amount, Decimal("70.00"))
        self.assertEqual(payment.amount, Decimal("70.00"))
        self.assertEqual(attendance.status, AttendanceRecord.STATUS_PRESENT)
        self.assertTrue(child.is_active)


class BillingOpsNewAppWorkflowTests(TestCase):
    def setUp(self):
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
        _make_app(self.family, self.child, program="after_school", status="approved")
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
                skip_due_post=True,
            )
        PortalLedgerEntry.objects.create(
            family=self.family,
            child_name=self.child.name,
            date=date(2026, 11, 6),
            entry_type="charge",
            description="After-school program CC WK 10 $70.00",
            amount=Decimal("70.00"),
        )
        PortalPayment.objects.create(
            family=self.family,
            receipt_no="R-2002",
            amount=Decimal("40.00"),
            status=PortalPayment.STATUS_PAID,
        )
        AttendanceRecord.objects.create(
            child=self.child,
            program=self.program,
            date=date(2026, 12, 1),
            status=AttendanceRecord.STATUS_PRESENT,
            care=AttendanceRecord.CARE_AFTER,
        )

    def test_withdraw_reactivate_sync_and_bill_preserve_history(self):
        before = _history_fingerprint(self.family)
        withdraw_child(self.child, date(2026, 12, 11), "parent_request")
        self.child.refresh_from_db()
        self.assertFalse(self.child.is_active)
        self.assertTrue(self.child.billing_cleared)
        self.assertEqual(self.child.withdrawal_reason, "parent_request")
        self.assertEqual(self.child.withdrawn_on, date(2026, 12, 11))
        self.assertIsNone(sync_plan_from_child(self.child))
        self.assertEqual(_history_fingerprint(self.family), before)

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
        synced = sync_plan_from_child(self.child)
        self.assertIsNotNone(synced)
        self.assertEqual(synced.program_key, "after_school")
        self.assertEqual(_history_fingerprint(self.family), before)
        posted = run_due_plan_charges(today=date(2026, 12, 11), child=self.child)
        self.assertEqual(posted, [])
        self.assertEqual(_history_fingerprint(self.family), before)

    def test_scheduler_stays_disabled_by_default(self):
        self.assertFalse(scheduler_enabled())
        self.assertFalse(should_start_in_process())
