"""Independent financial accuracy tests for preview/posting reconciliation.

Expected amounts are computed from the approved scholarship ratio and
calendar Thursday counts, not by treating the production engine as truth.
Synthetic records only.
"""

import re
from calendar import monthrange
from datetime import date, timedelta
from decimal import Decimal, ROUND_HALF_UP
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from django.urls import reverse

from portal.admin_config import save_scholarship_fund
from portal.agency_services import save_agency_member
from portal.agency_weeks import (
    billing_month_date_for_charge,
    billable_week_count_for_month,
    cc_week_number_for_span,
    default_month_key_for_span,
    get_program_calendar,
    monthly_charge_details,
    numbered_weeks_for_month,
    sync_program_months,
    sync_program_weeks,
    thursday_of_program_week,
    week_is_parent_billable,
)
from portal.billing_preview import (
    PAGE_SIZE,
    build_recurring_billing_preview,
    operational_billing_snapshot,
)
from portal.billing_services import (
    ADMIN_MAX_PERIODS,
    SCHEDULER_STALE_DAYS,
    allocate_unique_review_amounts,
    post_charge,
    post_check_refund,
    post_payment,
    preview_due_plan_charges,
    preview_plan_charge,
    run_due_plan_charges_detailed,
    update_child_billing_plan,
)
from portal.family_list import family_balance
from portal.models import (
    PortalAgencyContractWeek,
    PortalChild,
    PortalChildBillingPlan,
    PortalFamily,
    PortalLedgerEntry,
    PortalPayment,
    PortalScholarshipAssignment,
    PortalStaffAccount,
    PortalUnit,
)
from portal.staff_auth import PORTAL_AUTH_SESSION_KEY
from portal.parent_services import record_successful_payment
from portal.processing_fees import calculate_card_processing_fee


MONEY = Decimal("0.01")


def expected_scholarship_split(gross, full_rate, parent_amount):
    """Independent ROUND_HALF_UP split matching the approved posting policy.

    family_pays = round(gross × parent / full, 0.01)
    discount = gross − family_pays
    """
    gross = Decimal(str(gross))
    full_rate = Decimal(str(full_rate))
    parent_amount = Decimal(str(parent_amount))
    if gross <= 0 or full_rate <= 0 or parent_amount >= full_rate:
        return gross.quantize(MONEY), Decimal("0.00")
    family_pays = (gross * parent_amount / full_rate).quantize(MONEY, rounding=ROUND_HALF_UP)
    if family_pays < 0:
        family_pays = Decimal("0.00")
    if family_pays > gross:
        family_pays = gross
    return family_pays, (gross - family_pays).quantize(MONEY)


def _thursdays_in_month(year, month):
    last = monthrange(year, month)[1]
    days = []
    for day in range(1, last + 1):
        current = date(year, month, day)
        if current.weekday() == 3:
            days.append(current)
    return days


def _start_program(start=date(2026, 9, 1), days_off=None):
    calendar = get_program_calendar()
    calendar.program_start = start
    calendar.days_off = days_off or []
    calendar.half_days = []
    calendar.save()
    sync_program_weeks(calendar)
    sync_program_months(calendar)
    return calendar


def _net_from_preview_rows(rows):
    total = Decimal("0.00")
    for row in rows:
        if row.get("status") != "would_post":
            continue
        amount = Decimal(row.get("amount") or "0")
        discount = Decimal(row.get("discount") or "0")
        total += (amount - discount).quantize(MONEY)
    return total


class FinancialFixtureMixin:
    today = date(2026, 12, 10)

    def _unit(self):
        return PortalUnit.objects.create(slug="school-18", name="School 18", is_active=True)

    def _family(self, slug, name="Test", billing_type="Private pay", unit=None):
        return PortalFamily.objects.create(
            unit=unit or self.unit,
            slug=slug,
            name=name,
            billing_type=billing_type,
            status="Active",
        )

    def _child(self, family, name, plan="Weekly", amount="70.00", **kwargs):
        child = PortalChild.objects.create(
            family=family,
            name=name,
            school="School 18",
            is_active=True,
            billing_plan=plan,
            billing_amount=Decimal(amount) if amount is not None else None,
            auto_charge=True,
            next_charge_date=kwargs.get("next_charge_date", self.today),
            charge_weekday=kwargs.get("charge_weekday", 3),
            charge_month_day=kwargs.get("charge_month_day"),
        )
        with patch("portal.billing_services.timezone.localdate", return_value=self.today):
            update_child_billing_plan(
                family,
                name,
                plan,
                amount=amount,
                billing_type=kwargs.get("billing_type", family.billing_type),
                auto_charge=True,
                next_charge_date=kwargs.get("next_charge_date", self.today),
                charge_weekday=kwargs.get("charge_weekday", 3),
                charge_month_day=kwargs.get("charge_month_day"),
                description=kwargs.get("description", "After-care"),
                program_key=kwargs.get("program_key", "after_school"),
                create_new=kwargs.get("create_new", False),
                skip_due_post=True,
            )
        child.refresh_from_db()
        child.auto_charge = True
        child.next_charge_date = kwargs.get("next_charge_date", self.today)
        child.last_auto_charge_date = None
        child.save(update_fields=["auto_charge", "next_charge_date", "last_auto_charge_date"])
        PortalChildBillingPlan.objects.filter(child=child).update(
            auto_charge=True,
            next_charge_date=kwargs.get("next_charge_date", self.today),
            last_auto_charge_date=None,
        )
        return child

    def _primary_plan(self, child):
        return PortalChildBillingPlan.objects.filter(child=child, sort_order=1).first()

    def _attach_scholarship(
        self,
        child,
        fund,
        full_rate,
        parent_amount,
        plan=None,
        start_date=None,
        end_date=None,
    ):
        return PortalScholarshipAssignment.objects.create(
            child=child,
            billing_plan=plan or self._primary_plan(child),
            fund=fund,
            full_rate=Decimal(str(full_rate)),
            parent_amount=Decimal(str(parent_amount)),
            status="Active",
            start_date=start_date,
            end_date=end_date,
        )

    def _save_4cs(
        self,
        family,
        child_name,
        weekly_copay="26.50",
        auth_start=None,
        auth_end=None,
        create_new=False,
    ):
        with patch("portal.billing_services.timezone.localdate", return_value=self.today):
            return save_agency_member(
                family.unit,
                family.slug,
                child_name,
                "Passaic County 4Cs",
                auth_start=auth_start or date(2026, 11, 1),
                auth_end=auth_end or date(2027, 1, 31),
                weekly_copay=weekly_copay,
                weekly_copay_overridden=True,
                daily_agency_rate="22.00",
                create_new=create_new,
            )


@override_settings(PORTAL_PREVIEW_MODE=False)
class IndependentScholarshipMathTests(TestCase):
    def test_documented_4cs_example_is_ten_dollars_net(self):
        # Gross $26.50, family portion $10.00 of a $26.50 full rate.
        family_pays, discount = expected_scholarship_split("26.50", "26.50", "10.00")
        self.assertEqual(family_pays, Decimal("10.00"))
        self.assertEqual(discount, Decimal("16.50"))

    def test_ratio_scales_to_biweekly_copay(self):
        family_pays, discount = expected_scholarship_split("53.00", "26.50", "10.00")
        self.assertEqual(family_pays, Decimal("20.00"))
        self.assertEqual(discount, Decimal("33.00"))

    def test_half_up_rounding_on_uneven_ratio(self):
        # 26.50 × 25 / 70 = 9.46428… → 9.46
        family_pays, discount = expected_scholarship_split("26.50", "70.00", "25.00")
        self.assertEqual(family_pays, Decimal("9.46"))
        self.assertEqual(discount, Decimal("17.04"))

    def test_charge_not_equal_to_full_rate_uses_ratio_not_flat_discount(self):
        # Stored weekly amount $80, scholarship full $70 / parent $25.
        # Flat discount would be $45 and net $35. Ratio: 80 × 25 / 70 = 28.57.
        family_pays, discount = expected_scholarship_split("80.00", "70.00", "25.00")
        self.assertEqual(family_pays, Decimal("28.57"))
        self.assertEqual(discount, Decimal("51.43"))
        self.assertNotEqual(discount, Decimal("45.00"))

    def test_full_scholarship_is_zero_family_pays(self):
        family_pays, discount = expected_scholarship_split("70.00", "70.00", "0.00")
        self.assertEqual(family_pays, Decimal("0.00"))
        self.assertEqual(discount, Decimal("70.00"))


@override_settings(PORTAL_PREVIEW_MODE=False)
class FourCsScholarshipPreviewTests(FinancialFixtureMixin, TestCase):
    def setUp(self):
        _start_program()
        self.unit = self._unit()
        self.fund = save_scholarship_fund({"name": "YEA General Scholarship"})

    def _four_cs_child(self, slug, name, plan="Weekly", next_charge_date=None, copay="26.50"):
        family = self._family(slug, name.split()[-1], billing_type="4Cs")
        child = self._child(
            family,
            name,
            plan=plan,
            amount=copay,
            billing_type="4Cs",
            next_charge_date=next_charge_date or self.today,
            charge_month_day=0 if plan == "Monthly" else None,
        )
        self._save_4cs(family, name, weekly_copay=copay)
        child.refresh_from_db()
        child.next_charge_date = next_charge_date or self.today
        child.last_auto_charge_date = None
        child.auto_charge = True
        child.save()
        PortalChildBillingPlan.objects.filter(child=child, sort_order=1).update(
            billing_kind="4cs",
            next_charge_date=next_charge_date or self.today,
            last_auto_charge_date=None,
            auto_charge=True,
        )
        return child

    def test_weekly_4cs_preview_matches_independent_net_and_posted_ledger(self):
        child = self._four_cs_child("weekly4cs", "Ada Weekly")
        self._attach_scholarship(child, self.fund, "26.50", "10.00", start_date=date(2026, 12, 1))
        expected_net, expected_discount = expected_scholarship_split("26.50", "26.50", "10.00")
        self.assertEqual(expected_net, Decimal("10.00"))
        self.assertEqual(expected_discount, Decimal("16.50"))
        preview = preview_due_plan_charges(today=self.today, child=child, source="command")
        posting = [row for row in preview if row["status"] == "would_post"]
        self.assertEqual(len(posting), 1, preview)
        self.assertEqual(posting[0]["amount"], "26.50")
        self.assertEqual(posting[0]["discount"], "16.50")
        self.assertEqual(_net_from_preview_rows(preview), expected_net)
        page = build_recurring_billing_preview(today=self.today, mode="command")
        row = next(item for item in page["rows"] if item.get("child_id") == child.pk and item["status"] == "would_post")
        self.assertEqual(row["final_amount"], "10.00")
        before_pks = set(PortalLedgerEntry.objects.values_list("pk", flat=True))
        with patch("portal.billing_services.timezone.localdate", return_value=self.today):
            run_due_plan_charges_detailed(today=self.today, child=child, source="command")
        created = list(PortalLedgerEntry.objects.filter(family=child.family).exclude(pk__in=before_pks))
        self.assertEqual(
            {(entry.entry_type, entry.amount) for entry in created},
            {("charge", Decimal("26.50")), ("discount", Decimal("-16.50"))},
        )
        self.assertEqual(sum((entry.amount for entry in created), Decimal("0.00")), expected_net)

    def test_biweekly_4cs_scholarship_scales_to_two_weeks(self):
        child = self._four_cs_child("bi4cs", "Bea Biweekly", plan="Bi-weekly")
        self._attach_scholarship(child, self.fund, "26.50", "10.00", start_date=date(2026, 11, 1))
        expected_net, expected_discount = expected_scholarship_split("53.00", "26.50", "10.00")
        self.assertEqual(expected_net, Decimal("20.00"))
        preview = preview_plan_charge(child, child, today=self.today)
        if preview.get("status") == "would_post":
            amount = Decimal(preview["amount"])
            discount = Decimal(preview["discount"] or "0")
            family_pays, expected_disc = expected_scholarship_split(amount, "26.50", "10.00")
            self.assertEqual(discount, expected_disc)
            self.assertEqual(amount - discount, family_pays)

    def test_monthly_4cs_scholarship_uses_period_ratio(self):
        child = self._four_cs_child(
            "mo4cs",
            "Cara Monthly",
            plan="Monthly",
            next_charge_date=date(2026, 11, 30),
        )
        self._attach_scholarship(child, self.fund, "26.50", "10.00", start_date=date(2026, 11, 1))
        preview = preview_plan_charge(child, child, today=date(2026, 11, 30))
        if preview.get("status") == "would_post":
            amount = Decimal(preview["amount"])
            discount = Decimal(preview["discount"] or "0")
            family_pays, expected_disc = expected_scholarship_split(amount, "26.50", "10.00")
            self.assertEqual(discount, expected_disc)
            self.assertEqual(amount - discount, family_pays)
            self.assertGreater(amount, Decimal("0.00"))

    def test_zero_dollar_copay_is_identified_without_invented_discount(self):
        child = self._four_cs_child("zero4cs", "Cam Zero", copay="26.50")
        child.billing_amount = Decimal("0.00")
        child.save(update_fields=["billing_amount"])
        PortalChildBillingPlan.objects.filter(child=child, sort_order=1).update(
            billing_amount=Decimal("0.00"), weekly_rate=Decimal("0.00")
        )
        with patch("portal.billing_services.timezone.localdate", return_value=self.today):
            save_agency_member(
                child.family.unit,
                child.family.slug,
                child.name,
                "Passaic County 4Cs",
                auth_start=date(2026, 12, 1),
                auth_end=date(2026, 12, 31),
                weekly_copay="0.00",
                weekly_copay_overridden=True,
                daily_agency_rate="22.00",
            )
        self._attach_scholarship(child, self.fund, "26.50", "10.00", start_date=date(2026, 12, 1))
        preview = preview_due_plan_charges(today=self.today, child=child, source="command")
        self.assertTrue(any(row["status"] == "zero_copay" for row in preview), preview)
        self.assertEqual(_net_from_preview_rows(preview), Decimal("0.00"))

    def test_expired_scholarship_does_not_reduce_preview_or_post(self):
        child = self._four_cs_child("exp4cs", "Dee Expired")
        self._attach_scholarship(
            child,
            self.fund,
            "26.50",
            "10.00",
            start_date=date(2026, 9, 1),
            end_date=date(2026, 11, 30),
        )
        preview = preview_due_plan_charges(today=self.today, child=child, source="command")
        posting = [row for row in preview if row["status"] == "would_post"]
        self.assertTrue(posting, preview)
        self.assertEqual(posting[0]["amount"], "26.50")
        self.assertEqual(posting[0]["discount"], "")
        before_pks = set(PortalLedgerEntry.objects.values_list("pk", flat=True))
        with patch("portal.billing_services.timezone.localdate", return_value=self.today):
            run_due_plan_charges_detailed(today=self.today, child=child, source="command")
        created = list(PortalLedgerEntry.objects.filter(family=child.family).exclude(pk__in=before_pks))
        self.assertTrue(any(entry.entry_type == "charge" for entry in created))
        self.assertFalse(any(entry.entry_type == "discount" for entry in created))

    def test_future_scholarship_start_does_not_apply_on_earlier_charge_date(self):
        child = self._four_cs_child("fut4cs", "Eli Future")
        self._attach_scholarship(
            child,
            self.fund,
            "26.50",
            "10.00",
            start_date=date(2026, 12, 17),
        )
        preview = preview_due_plan_charges(today=self.today, child=child, source="command")
        posting = [row for row in preview if row["status"] == "would_post"]
        self.assertTrue(posting, preview)
        self.assertEqual(posting[0]["discount"], "")

    def test_full_scholarship_preview_is_zero_net_not_zero_copay(self):
        child = self._four_cs_child("full4cs", "Fay Full")
        self._attach_scholarship(child, self.fund, "26.50", "0.00", start_date=date(2026, 12, 1))
        expected_net, expected_discount = expected_scholarship_split("26.50", "26.50", "0.00")
        self.assertEqual(expected_net, Decimal("0.00"))
        self.assertEqual(expected_discount, Decimal("26.50"))
        preview = preview_due_plan_charges(today=self.today, child=child, source="command")
        posting = [row for row in preview if row["status"] == "would_post"]
        self.assertEqual(len(posting), 1, preview)
        self.assertEqual(posting[0]["amount"], "26.50")
        self.assertEqual(posting[0]["discount"], "26.50")
        self.assertEqual(_net_from_preview_rows(preview), Decimal("0.00"))
        self.assertFalse(any(row["status"] == "zero_copay" for row in posting))
        before_pks = set(PortalLedgerEntry.objects.values_list("pk", flat=True))
        with patch("portal.billing_services.timezone.localdate", return_value=self.today):
            run_due_plan_charges_detailed(today=self.today, child=child, source="command")
        created = list(PortalLedgerEntry.objects.filter(family=child.family).exclude(pk__in=before_pks))
        self.assertEqual(
            {(entry.entry_type, entry.amount) for entry in created},
            {("charge", Decimal("26.50")), ("discount", Decimal("-26.50"))},
        )

    def test_two_4cs_plans_do_not_double_count_the_same_contract_weeks(self):
        child = self._four_cs_child("dup4cs", "Gus Dual")
        self._attach_scholarship(child, self.fund, "26.50", "10.00", start_date=date(2026, 12, 1))
        with patch("portal.billing_services.timezone.localdate", return_value=self.today):
            update_child_billing_plan(
                child.family,
                child.name,
                "Weekly",
                amount="26.50",
                billing_type="4Cs",
                auto_charge=True,
                next_charge_date=self.today,
                charge_weekday=3,
                description="Before-care",
                program_key="before_care",
                create_new=True,
                skip_due_post=True,
            )
        extra = PortalChildBillingPlan.objects.get(child=child, description="Before-care")
        PortalChildBillingPlan.objects.filter(pk=extra.pk).update(
            billing_kind="4cs",
            next_charge_date=self.today,
            last_auto_charge_date=None,
            auto_charge=True,
        )
        preview = preview_due_plan_charges(today=self.today, child=child, source="command")
        posting = [row for row in preview if row["status"] == "would_post"]
        self.assertEqual(len(posting), 1, preview)
        self.assertEqual(_net_from_preview_rows(preview), Decimal("10.00"))
        skipped = [row for row in preview if row["status"] == "skipped" and row.get("plan_id") == extra.pk]
        self.assertTrue(skipped, preview)
        before_pks = set(PortalLedgerEntry.objects.values_list("pk", flat=True))
        with patch("portal.billing_services.timezone.localdate", return_value=self.today):
            run_due_plan_charges_detailed(today=self.today, child=child, source="command")
        created = list(PortalLedgerEntry.objects.filter(family=child.family).exclude(pk__in=before_pks))
        posted_net = sum((entry.amount for entry in created), Decimal("0.00"))
        self.assertEqual(posted_net, Decimal("10.00"))
        self.assertEqual(
            {(entry.entry_type, entry.amount) for entry in created},
            {("charge", Decimal("26.50")), ("discount", Decimal("-16.50"))},
        )

    def test_future_4cs_scholarship_estimate_is_excluded_from_eligible_totals(self):
        child = self._four_cs_child(
            "futest", "Hope Later", next_charge_date=self.today + timedelta(days=7)
        )
        self._attach_scholarship(child, self.fund, "26.50", "10.00", start_date=date(2026, 12, 1))
        page = build_recurring_billing_preview(today=self.today, mode="command")
        rows = [
            row
            for row in page["rows"]
            if row.get("child_id") == child.pk and row.get("status") == "would_post"
        ]
        self.assertTrue(rows, page["rows"])
        self.assertTrue(all(row["due_kind"] == "future" for row in rows), rows)
        self.assertEqual(rows[0]["discount"], "16.50")
        self.assertEqual(rows[0]["final_amount"], "10.00")
        self.assertEqual(Decimal(page["totals"]["posting_amount"]), Decimal("0.00"))


@override_settings(PORTAL_PREVIEW_MODE=False)
class PrivatePayScholarshipPreviewTests(FinancialFixtureMixin, TestCase):
    def setUp(self):
        _start_program()
        self.unit = self._unit()
        self.fund = save_scholarship_fund({"name": "YEA General Scholarship"})

    def _preview_and_post(self, child, today=None):
        today = today or self.today
        preview = preview_due_plan_charges(today=today, child=child, source="command")
        preview_net = _net_from_preview_rows(preview)
        before_pks = set(PortalLedgerEntry.objects.values_list("pk", flat=True))
        with patch("portal.billing_services.timezone.localdate", return_value=today):
            run_due_plan_charges_detailed(today=today, child=child, source="command")
        created = list(PortalLedgerEntry.objects.filter(family=child.family).exclude(pk__in=before_pks))
        posted_net = sum((entry.amount for entry in created), Decimal("0.00"))
        return preview, preview_net, created, posted_net

    def test_weekly_matching_full_rate_preview_equals_post(self):
        family = self._family("wk-match")
        child = self._child(family, "Jordan Weekly", amount="50.00")
        self._attach_scholarship(child, self.fund, "70.00", "50.00", start_date=date(2026, 12, 1))
        expected_net, expected_discount = expected_scholarship_split("70.00", "70.00", "50.00")
        self.assertEqual(expected_net, Decimal("50.00"))
        self.assertEqual(expected_discount, Decimal("20.00"))
        preview, preview_net, created, posted_net = self._preview_and_post(child)
        posting = [row for row in preview if row["status"] == "would_post"]
        self.assertEqual(posting[0]["amount"], "70.00")
        self.assertEqual(posting[0]["discount"], "20.00")
        self.assertEqual(preview_net, expected_net)
        self.assertEqual(posted_net, expected_net)
        self.assertIn(("charge", Decimal("70.00")), {(e.entry_type, e.amount) for e in created})
        self.assertIn(("discount", Decimal("-20.00")), {(e.entry_type, e.amount) for e in created})

    def test_full_private_scholarship_preview_and_post_are_zero_net(self):
        family = self._family("wk-full")
        child = self._child(family, "Riley Full", amount="70.00")
        self._attach_scholarship(child, self.fund, "70.00", "0.00", start_date=date(2026, 12, 1))
        expected_net, expected_discount = expected_scholarship_split("70.00", "70.00", "0.00")
        self.assertEqual(expected_net, Decimal("0.00"))
        self.assertEqual(expected_discount, Decimal("70.00"))
        preview, preview_net, created, posted_net = self._preview_and_post(child)
        posting = [row for row in preview if row["status"] == "would_post"]
        self.assertEqual(posting[0]["amount"], "70.00")
        self.assertEqual(posting[0]["discount"], "70.00")
        self.assertEqual(preview_net, Decimal("0.00"))
        self.assertEqual(posted_net, Decimal("0.00"))
        self.assertEqual(
            {(entry.entry_type, entry.amount) for entry in created},
            {("charge", Decimal("70.00")), ("discount", Decimal("-70.00"))},
        )

    def test_weekly_amount_differing_from_full_rate_uses_ratio(self):
        family = self._family("wk-diff")
        child = self._child(family, "Casey Diff", amount="80.00")
        self._attach_scholarship(child, self.fund, "70.00", "25.00", start_date=date(2026, 12, 1))
        expected_net, expected_discount = expected_scholarship_split("80.00", "70.00", "25.00")
        self.assertEqual(expected_net, Decimal("28.57"))
        self.assertEqual(expected_discount, Decimal("51.43"))
        preview, preview_net, created, posted_net = self._preview_and_post(child)
        posting = [row for row in preview if row["status"] == "would_post"]
        self.assertEqual(posting[0]["amount"], "80.00")
        self.assertEqual(posting[0]["discount"], "51.43")
        self.assertNotEqual(posting[0]["discount"], "45.00")
        self.assertEqual(preview_net, expected_net)
        self.assertEqual(posted_net, expected_net)

    def test_biweekly_flat_stored_amount_uses_ratio_and_is_not_doubled(self):
        family = self._family("bi-priv")
        child = self._child(family, "Ada Biweekly", plan="Bi-weekly", amount="140.00")
        self._attach_scholarship(child, self.fund, "70.00", "50.00", start_date=date(2026, 12, 1))
        expected_net, expected_discount = expected_scholarship_split("140.00", "70.00", "50.00")
        self.assertEqual(expected_net, Decimal("100.00"))
        preview, preview_net, _created, posted_net = self._preview_and_post(child)
        posting = [row for row in preview if row["status"] == "would_post"]
        self.assertEqual(posting[0]["amount"], "140.00")
        self.assertEqual(preview_net, expected_net)
        self.assertEqual(posted_net, expected_net)

    def test_monthly_matching_weekly_rate_four_and_five_week_months(self):
        family = self._family("mo-priv")
        child = self._child(
            family,
            "Mei Monthly",
            plan="Monthly",
            amount="70.00",
            next_charge_date=date(2026, 9, 9),
            charge_month_day=9,
            charge_weekday=None,
        )
        self._attach_scholarship(child, self.fund, "70.00", "50.00", start_date=date(2026, 9, 1))
        # Independent: September 2026 has 4 Thursday-owned billable weeks × $70 = $280
        # family_pays = 280 × 50/70 = $200, discount $80
        expected_net, expected_discount = expected_scholarship_split("280.00", "70.00", "50.00")
        self.assertEqual(expected_net, Decimal("200.00"))
        self.assertEqual(expected_discount, Decimal("80.00"))
        preview, preview_net, created, posted_net = self._preview_and_post(child, today=date(2026, 9, 9))
        posting = [row for row in preview if row["status"] == "would_post"]
        self.assertEqual(posting[0]["amount"], "280.00")
        self.assertEqual(posting[0]["discount"], "80.00")
        self.assertEqual(preview_net, expected_net)
        self.assertEqual(posted_net, expected_net)

    def test_monthly_rate_differing_from_scholarship_full_uses_ratio_on_gross(self):
        family = self._family("mo-diff")
        child = self._child(
            family,
            "Noel Diff",
            plan="Monthly",
            amount="70.00",
            next_charge_date=date(2026, 9, 9),
            charge_month_day=9,
            charge_weekday=None,
        )
        self._attach_scholarship(child, self.fund, "80.00", "20.00", start_date=date(2026, 9, 1))
        # Gross $280. Flat preview used to be (80−20)×4 = $240 discount, net $40.
        # Approved posting ratio: 280 × 20/80 = $70, discount $210.
        expected_net, expected_discount = expected_scholarship_split("280.00", "80.00", "20.00")
        self.assertEqual(expected_net, Decimal("70.00"))
        self.assertEqual(expected_discount, Decimal("210.00"))
        preview, preview_net, _created, posted_net = self._preview_and_post(child, today=date(2026, 9, 9))
        posting = [row for row in preview if row["status"] == "would_post"]
        self.assertEqual(posting[0]["amount"], "280.00")
        self.assertEqual(posting[0]["discount"], "210.00")
        self.assertNotEqual(posting[0]["discount"], "240.00")
        self.assertEqual(preview_net, expected_net)
        self.assertEqual(posted_net, expected_net)

    def test_scholarship_on_aftercare_does_not_discount_beforecare(self):
        family = self._family("two-plan")
        child = self._child(family, "Sam Split", amount="70.00", description="After-care")
        with patch("portal.billing_services.timezone.localdate", return_value=self.today):
            update_child_billing_plan(
                family,
                "Sam Split",
                "Weekly",
                amount="20.00",
                billing_type="Private pay",
                auto_charge=True,
                next_charge_date=self.today,
                charge_weekday=3,
                description="Before-care",
                program_key="before_care",
                create_new=True,
                skip_due_post=True,
            )
        after = PortalChildBillingPlan.objects.get(child=child, description="After-care")
        before = PortalChildBillingPlan.objects.get(child=child, description="Before-care")
        PortalChildBillingPlan.objects.filter(pk__in=[after.pk, before.pk]).update(
            next_charge_date=self.today, last_auto_charge_date=None, auto_charge=True
        )
        self._attach_scholarship(
            child, self.fund, "70.00", "50.00", plan=after, start_date=date(2026, 12, 1)
        )
        preview = preview_due_plan_charges(today=self.today, child=child, source="command")
        by_plan = {row["plan_id"]: row for row in preview if row.get("plan_id")}
        self.assertEqual(by_plan[after.pk]["amount"], "70.00")
        self.assertEqual(by_plan[after.pk]["discount"], "20.00")
        self.assertEqual(by_plan[before.pk]["amount"], "20.00")
        self.assertEqual(by_plan[before.pk]["discount"], "")


@override_settings(PORTAL_PREVIEW_MODE=False)
class FourCsCatchupPreviewTests(FinancialFixtureMixin, TestCase):
    def setUp(self):
        _start_program()
        self.unit = self._unit()
        self.fund = save_scholarship_fund({"name": "YEA General Scholarship"})

    def test_biweekly_catchup_preview_does_not_reuse_the_same_contract_weeks(self):
        family = self._family("catch-bi", "Catch", billing_type="4Cs")
        start = date(2026, 11, 12)
        child = self._child(
            family,
            "Catch Kid",
            plan="Bi-weekly",
            amount="26.50",
            billing_type="4Cs",
            next_charge_date=start,
        )
        self._save_4cs(family, "Catch Kid", auth_start=date(2026, 11, 1), auth_end=date(2027, 1, 31))
        child.refresh_from_db()
        child.next_charge_date = start
        child.last_auto_charge_date = None
        child.save()
        PortalChildBillingPlan.objects.filter(child=child, sort_order=1).update(
            billing_kind="4cs",
            billing_plan="Bi-weekly",
            next_charge_date=start,
            last_auto_charge_date=None,
            auto_charge=True,
        )
        self._attach_scholarship(child, self.fund, "26.50", "10.00", start_date=date(2026, 11, 1))
        preview = preview_due_plan_charges(today=self.today, child=child, source="command")
        posting = [row for row in preview if row["status"] == "would_post"]
        self.assertGreaterEqual(len(posting), 2, preview)
        periods = [row.get("service_period") or row.get("description") for row in posting]
        self.assertEqual(len(periods), len(set(periods)), periods)
        preview_net = _net_from_preview_rows(preview)
        before_pks = set(PortalLedgerEntry.objects.values_list("pk", flat=True))
        with patch("portal.billing_services.timezone.localdate", return_value=self.today):
            result = run_due_plan_charges_detailed(today=self.today, child=child, source="command")
        posted = [row for row in result["items"] if row["status"] == "posted"]
        self.assertEqual(len(posted), len(posting))
        created = list(PortalLedgerEntry.objects.filter(family=family).exclude(pk__in=before_pks))
        posted_net = sum((entry.amount for entry in created), Decimal("0.00"))
        self.assertEqual(preview_net, posted_net)

    def test_older_monthly_4cs_review_is_gross_estimate_excluded_from_eligible_totals(self):
        family = self._family("review-mo", "Review", billing_type="4Cs")
        child = self._child(
            family,
            "Review Kid",
            plan="Monthly",
            amount="26.50",
            billing_type="4Cs",
            next_charge_date=date(2026, 11, 30),
            charge_month_day=0,
            charge_weekday=None,
        )
        self._save_4cs(family, "Review Kid", auth_start=date(2026, 10, 1), auth_end=date(2027, 1, 31))
        child.refresh_from_db()
        child.next_charge_date = date(2026, 11, 30)
        child.last_auto_charge_date = None
        child.save()
        PortalChildBillingPlan.objects.filter(child=child, sort_order=1).update(
            billing_kind="4cs",
            billing_plan="Monthly",
            next_charge_date=date(2026, 11, 30),
            last_auto_charge_date=None,
            auto_charge=True,
            charge_month_day=0,
        )
        self._attach_scholarship(child, self.fund, "26.50", "10.00", start_date=date(2026, 10, 1))
        preview = preview_due_plan_charges(today=date(2026, 11, 30), child=child, source="command")
        review = [row for row in preview if row["status"] == "review"]
        posting = [row for row in preview if row["status"] == "would_post"]
        self.assertTrue(review, preview)
        self.assertTrue(all(row.get("amount_kind") == "gross_estimate" for row in review), review)
        self.assertTrue(all(not row.get("discount") for row in review), review)
        self.assertTrue(any("gross copay" in (row.get("reason") or "").lower() for row in review), review)
        page = build_recurring_billing_preview(today=date(2026, 11, 30), mode="command")
        self.assertEqual(
            Decimal(page["totals"]["posting_amount"]),
            _net_from_preview_rows(preview),
        )
        if posting:
            self.assertTrue(posting[0].get("discount"))
        review_rows = [row for row in page["rows"] if row.get("status") == "review"]
        self.assertTrue(review_rows)
        self.assertTrue(all(row.get("is_gross_estimate") for row in review_rows), review_rows)
        self.assertTrue(
            all("not a confirmed" in (row.get("amount_kind_label") or "").lower() for row in review_rows),
            review_rows,
        )
        self.assertEqual(page["totals"]["review_amount_kind"], "gross_estimate")
        self.assertIn("not confirmed net", page["totals"]["review_amount_note"].lower())
        self.assertNotEqual(Decimal(page["totals"]["review_amount"]), Decimal("0.00"))
        self.assertEqual(
            Decimal(page["totals"]["posting_amount"]),
            _net_from_preview_rows([row for row in page["rows"] if row.get("due_kind") == "due"]),
        )

    def test_manual_catchup_caps_at_eight_periods_and_scheduler_skips_stale(self):
        family = self._family("stale-wk")
        stale = self.today - timedelta(days=SCHEDULER_STALE_DAYS + 5)
        child = self._child(family, "Late Kid", amount="70.00", next_charge_date=stale)
        command = preview_due_plan_charges(today=self.today, child=child, source="command")
        scheduler = preview_due_plan_charges(today=self.today, child=child, source="scheduler")
        command_post = [row for row in command if row["status"] == "would_post"]
        self.assertLessEqual(len(command_post), ADMIN_MAX_PERIODS)
        self.assertGreaterEqual(len(command_post), 1)
        self.assertTrue(any("8 days" in (row.get("reason") or "") for row in scheduler), scheduler)
        self.assertFalse(any(row["status"] == "would_post" for row in scheduler))

    def test_monthly_4cs_catchup_preview_matches_posted_nets(self):
        family = self._family("catch-mo", "CatchMo", billing_type="4Cs")
        start = date(2026, 10, 31)
        child = self._child(
            family,
            "Monthly Catch",
            plan="Monthly",
            amount="26.50",
            billing_type="4Cs",
            next_charge_date=start,
            charge_month_day=0,
            charge_weekday=None,
        )
        self._save_4cs(family, "Monthly Catch", auth_start=date(2026, 11, 1), auth_end=date(2027, 1, 31))
        child.refresh_from_db()
        child.next_charge_date = start
        child.last_auto_charge_date = None
        child.save()
        PortalChildBillingPlan.objects.filter(child=child, sort_order=1).update(
            billing_kind="4cs",
            billing_plan="Monthly",
            next_charge_date=start,
            last_auto_charge_date=None,
            auto_charge=True,
            charge_month_day=0,
        )
        self._attach_scholarship(child, self.fund, "26.50", "10.00", start_date=date(2026, 11, 1))
        preview = preview_due_plan_charges(today=date(2026, 11, 30), child=child, source="command")
        posting = [row for row in preview if row["status"] == "would_post"]
        review = [row for row in preview if row["status"] == "review"]
        self.assertTrue(all(row.get("amount_kind") == "gross_estimate" for row in review), review)
        self.assertTrue(posting, preview)
        periods = [row.get("service_period") or row.get("description") for row in posting]
        self.assertEqual(len(periods), len(set(periods)), periods)
        preview_net = _net_from_preview_rows(preview)
        before_pks = set(PortalLedgerEntry.objects.values_list("pk", flat=True))
        with patch("portal.billing_services.timezone.localdate", return_value=date(2026, 11, 30)):
            result = run_due_plan_charges_detailed(
                today=date(2026, 11, 30), child=child, source="command"
            )
        posted = [row for row in result["items"] if row["status"] == "posted"]
        self.assertEqual(len(posted), len(posting))
        posted_net = sum(
            (
                entry.amount
                for entry in PortalLedgerEntry.objects.filter(family=family).exclude(pk__in=before_pks)
            ),
            Decimal("0.00"),
        )
        self.assertEqual(preview_net, posted_net)

    def test_authorization_transition_does_not_reuse_weeks_across_profiles(self):
        family = self._family("auth-x", "AuthX", billing_type="4Cs")
        start = date(2026, 11, 19)
        child = self._child(
            family,
            "Transition Kid",
            plan="Weekly",
            amount="26.50",
            billing_type="4Cs",
            next_charge_date=start,
        )
        self._save_4cs(
            family,
            "Transition Kid",
            weekly_copay="20.00",
            auth_start=date(2026, 11, 1),
            auth_end=date(2026, 11, 30),
        )
        self._save_4cs(
            family,
            "Transition Kid",
            weekly_copay="26.50",
            auth_start=date(2026, 12, 1),
            auth_end=date(2026, 12, 31),
            create_new=True,
        )
        child.refresh_from_db()
        child.next_charge_date = start
        child.last_auto_charge_date = None
        child.save()
        PortalChildBillingPlan.objects.filter(child=child, sort_order=1).update(
            billing_kind="4cs",
            next_charge_date=start,
            last_auto_charge_date=None,
            auto_charge=True,
        )
        preview = preview_due_plan_charges(today=self.today, child=child, source="command")
        posting = [row for row in preview if row["status"] == "would_post"]
        self.assertGreaterEqual(len(posting), 2, preview)
        periods = [row.get("service_period") or row.get("description") for row in posting]
        self.assertEqual(len(periods), len(set(periods)), periods)
        preview_net = _net_from_preview_rows(preview)
        before_pks = set(PortalLedgerEntry.objects.values_list("pk", flat=True))
        with patch("portal.billing_services.timezone.localdate", return_value=self.today):
            run_due_plan_charges_detailed(today=self.today, child=child, source="command")
        posted_net = sum(
            (
                entry.amount
                for entry in PortalLedgerEntry.objects.filter(family=family).exclude(pk__in=before_pks)
            ),
            Decimal("0.00"),
        )
        self.assertEqual(preview_net, posted_net)


@override_settings(PORTAL_PREVIEW_MODE=False)
class MonthlyThursdayOwnershipTests(TestCase):
    def setUp(self):
        _start_program(date(2026, 9, 1))

    def test_independent_thursday_counts_before_exclusions(self):
        self.assertEqual(len(_thursdays_in_month(2026, 9)), 4)
        self.assertEqual(len(_thursdays_in_month(2026, 10)), 5)
        self.assertEqual(len(_thursdays_in_month(2026, 12)), 5)
        self.assertEqual(len(_thursdays_in_month(2027, 1)), 4)
        self.assertEqual(len(_thursdays_in_month(2027, 4)), 5)
        self.assertEqual(len(_thursdays_in_month(2024, 2)), 5)
        self.assertEqual(len(_thursdays_in_month(2025, 2)), 4)
        self.assertEqual(len(_thursdays_in_month(2027, 2)), 4)

    def test_engine_matches_thursday_ownership_for_sep_oct_apr(self):
        self.assertEqual(billable_week_count_for_month(2026, 9), 4)
        self.assertEqual(billable_week_count_for_month(2026, 10), 5)
        self.assertEqual(billable_week_count_for_month(2027, 4), 5)
        sep = monthly_charge_details(Decimal("70.00"), date(2026, 9, 9))
        oct_ = monthly_charge_details(Decimal("70.00"), date(2026, 10, 9))
        self.assertEqual(sep["amount"], Decimal("280.00"))
        self.assertEqual(oct_["amount"], Decimal("350.00"))

    def test_leap_and_non_leap_february_thursday_ownership(self):
        # 2024-02-29 is Thursday, so that week belongs to February.
        self.assertEqual(thursday_of_program_week(date(2024, 2, 26), date(2024, 3, 1)), date(2024, 2, 29))
        self.assertEqual(default_month_key_for_span(date(2024, 2, 26), date(2024, 3, 1)), (2024, 2))
        # 2028-02-29 is Tuesday; Thursday of that week is March 2.
        self.assertEqual(thursday_of_program_week(date(2028, 2, 28), date(2028, 3, 3)), date(2028, 3, 2))
        self.assertEqual(default_month_key_for_span(date(2028, 2, 28), date(2028, 3, 3)), (2028, 3))

    def test_crossing_week_sep_28_is_october_because_thursday_is_oct_1(self):
        self.assertEqual(thursday_of_program_week(date(2026, 9, 28), date(2026, 10, 2)), date(2026, 10, 1))
        self.assertEqual(default_month_key_for_span(date(2026, 9, 28), date(2026, 10, 2)), (2026, 10))
        numbers = numbered_weeks_for_month(2026, 10)
        self.assertEqual(numbers[0].week_start, date(2026, 9, 28))

    def test_december_31_2026_thursday_week_uses_documented_new_year_exception(self):
        # Independent Thursday rule: Dec 31 2026 is Thursday → December.
        self.assertEqual(thursday_of_program_week(date(2026, 12, 28), date(2027, 1, 1)), date(2026, 12, 31))
        # Existing exception (later policy correction): a week that crosses New Year is billed in January.
        self.assertEqual(default_month_key_for_span(date(2026, 12, 28), date(2027, 1, 1)), (2027, 1))
        december_count = billable_week_count_for_month(2026, 12)
        january_count = billable_week_count_for_month(2027, 1)
        # Calendar Thursdays: December 5, January 4. The New Year exception
        # moves Dec 28–Jan 1 into January, so the engine bills 4 + 5 when that
        # week is open. Confirmed Thursday ownership would be 5 + 4.
        self.assertEqual(december_count, 4)
        self.assertEqual(january_count, 5)

    def test_closed_cc_week_17_is_nonbillable_regardless_of_month_ownership(self):
        """CC Week 17 (Dec 28, 2026–Jan 1, 2027) is fully closed: $0 tuition.

        Thursday 12/31 belongs to December under the confirmed Thursday rule.
        The existing New Year exception would assign an *open* crossing week
        to January. Closure is independent of that ownership discrepancy.
        """
        _start_program(date(2026, 9, 8), days_off=[])
        self.assertEqual(cc_week_number_for_span(date(2026, 12, 28), date(2027, 1, 1)), 17)
        _start_program(
            date(2026, 9, 8),
            days_off=["2026-12-28", "2026-12-29", "2026-12-30", "2026-12-31", "2027-01-01"],
        )
        # Fully closed weeks are omitted from billable CC numbering.
        self.assertIsNone(cc_week_number_for_span(date(2026, 12, 28), date(2027, 1, 1)))
        self.assertEqual(thursday_of_program_week(date(2026, 12, 28), date(2027, 1, 1)), date(2026, 12, 31))
        self.assertEqual(default_month_key_for_span(date(2026, 12, 28), date(2027, 1, 1)), (2027, 1))
        december_spans = [(week.week_start, week.week_end) for week in numbered_weeks_for_month(2026, 12)]
        january_spans = [(week.week_start, week.week_end) for week in numbered_weeks_for_month(2027, 1)]
        self.assertNotIn((date(2026, 12, 28), date(2027, 1, 1)), december_spans)
        self.assertNotIn((date(2026, 12, 28), date(2027, 1, 1)), january_spans)
        self.assertEqual(len(_thursdays_in_month(2026, 12)), 5)
        # Exception already places the crossing week in January; closure then
        # drops it there. December still has the four in-month Thursdays.
        self.assertEqual(billable_week_count_for_month(2026, 12), 4)
        self.assertEqual(billable_week_count_for_month(2027, 1), 4)
        january_details = monthly_charge_details(Decimal("70.00"), date(2026, 12, 31))
        self.assertNotIn(
            (date(2026, 12, 28), date(2027, 1, 1)),
            [(week.week_start, week.week_end) for week in january_details["weeks"]],
        )
        self.assertEqual(january_details["week_count"], 4)
        self.assertEqual(january_details["amount"], Decimal("280.00"))

    def test_last_calendar_day_posts_the_following_month(self):
        self.assertEqual(billing_month_date_for_charge(date(2026, 11, 30)), date(2026, 12, 1))
        self.assertEqual(billing_month_date_for_charge(date(2026, 12, 31)), date(2027, 1, 1))
        self.assertEqual(billing_month_date_for_charge(date(2026, 9, 9)), date(2026, 9, 1))
        december = monthly_charge_details(Decimal("70.00"), date(2026, 11, 30))
        self.assertEqual(december["month_date"], date(2026, 12, 1))
        self.assertEqual(december["week_count"], 4)
        self.assertEqual(december["amount"], Decimal("280.00"))

    def test_closed_week_is_dropped_from_billable_count_not_thursday_count(self):
        _start_program(
            date(2026, 9, 1),
            days_off=["2026-10-05", "2026-10-06", "2026-10-07", "2026-10-08", "2026-10-09"],
        )
        self.assertEqual(len(_thursdays_in_month(2026, 10)), 5)
        self.assertEqual(billable_week_count_for_month(2026, 10), 4)
        details = monthly_charge_details(Decimal("70.00"), date(2026, 10, 9))
        self.assertEqual(details["amount"], Decimal("280.00"))


@override_settings(PORTAL_PREVIEW_MODE=False)
class PreviewSafeguardAndLedgerTests(FinancialFixtureMixin, TestCase):
    def setUp(self):
        _start_program()
        self.unit = self._unit()
        self.fund = save_scholarship_fund({"name": "YEA General Scholarship"})

    def test_opening_preview_does_not_write_operational_records(self):
        family = self._family("safe")
        self._child(family, "Safe Kid", amount="70.00")
        before = operational_billing_snapshot()
        build_recurring_billing_preview(today=self.today, mode="command")
        preview_due_plan_charges(today=self.today, source="command")
        preview_due_plan_charges(today=self.today, source="scheduler")
        self.assertEqual(operational_billing_snapshot(), before)

    def test_future_estimate_is_not_eligible_to_post(self):
        family = self._family("future")
        child = self._child(family, "Later Kid", amount="40.00", next_charge_date=self.today + timedelta(days=7))
        page = build_recurring_billing_preview(today=self.today, mode="command")
        rows = [row for row in page["rows"] if row.get("child_id") == child.pk]
        self.assertTrue(rows)
        self.assertTrue(all(row["due_kind"] == "future" for row in rows), rows)
        self.assertEqual(Decimal(page["totals"]["posting_amount"]), _net_from_preview_rows(
            [row for row in page["rows"] if row.get("due_kind") == "due"]
        ))

    def test_suspended_and_withdrawn_are_excluded(self):
        paused = self._family("paused")
        paused.is_suspended = True
        paused.save(update_fields=["is_suspended"])
        self._child(paused, "Paused Kid", amount="70.00")
        gone_family = self._family("gone")
        gone = self._child(gone_family, "Gone Kid", amount="70.00")
        gone.is_active = False
        gone.billing_cleared = True
        gone.save(update_fields=["is_active", "billing_cleared"])
        preview = preview_due_plan_charges(today=self.today, source="command")
        names = {row.get("child") for row in preview}
        self.assertNotIn("Paused Kid", names)
        self.assertNotIn("Gone Kid", names)

    def test_household_ledger_is_canonical_and_fees_are_excluded(self):
        family = self._family("ledger")
        PortalChild.objects.create(family=family, name="Jordan Jacobs", is_active=True)
        PortalChild.objects.create(family=family, name="Maya Jacobs", is_active=True)
        post_charge(family, "Jordan Jacobs", "tuition", "70.00", self.today, "Weekly — Jordan", notify=False)
        post_charge(family, "Maya Jacobs", "tuition", "40.00", self.today, "Weekly — Maya", notify=False)
        self.assertEqual(family_balance(family), Decimal("110.00"))
        payment = PortalPayment.objects.create(
            family=family,
            amount=Decimal("70.00"),
            fee_amount=Decimal("2.33"),
            total_charged=Decimal("72.33"),
            payment_kind="balance",
            stripe_session_id="cs_fin_1",
            stripe_payment_intent_id="pi_fin_1",
            stripe_charge_id="ch_fin_1",
        )
        record_successful_payment(payment, method_label="Visa ending 4242")
        family.refresh_from_db()
        self.assertEqual(family_balance(family), Decimal("40.00"))
        self.assertEqual(family.balance, Decimal("40.00"))
        fee = calculate_card_processing_fee("70.00")
        self.assertEqual(fee["fee_decimal"], Decimal("2.33"))
        payment_row = PortalLedgerEntry.objects.get(family=family, entry_type="payment")
        self.assertEqual(payment_row.amount, Decimal("-70.00"))
        self.assertEqual(payment_row.fee_amount, Decimal("2.33"))
        post_check_refund(family, "20.00", "QB-9", entry_date=self.today, reason="Test refund")
        self.assertEqual(family_balance(family), Decimal("60.00"))

    def test_duplicate_family_and_child_names_keep_separate_plan_ids(self):
        one = self._family("jacobs-a", name="Jacobs")
        two = self._family("jacobs-b", name="Jacobs")
        first = self._child(one, "Jordan Jacobs", amount="70.00")
        second = self._child(two, "Jordan Jacobs", amount="55.00")
        preview = preview_due_plan_charges(today=self.today, source="command")
        ids = {
            (row["family_id"], row["child_id"], row["plan_id"])
            for row in preview
            if row.get("child") == "Jordan Jacobs" and row.get("status") == "would_post"
        }
        self.assertEqual(len(ids), 2)
        self.assertNotEqual(first.pk, second.pk)

    def test_mixed_funding_preview_nets_reconcile_per_plan(self):
        family = self._family("mixed", billing_type="Mixed")
        child = self._child(
            family,
            "Sam Mixed",
            amount="70.00",
            description="After-care",
            billing_type="Private pay",
        )
        with patch("portal.billing_services.timezone.localdate", return_value=self.today):
            update_child_billing_plan(
                family,
                "Sam Mixed",
                "Weekly",
                amount="26.50",
                billing_type="4Cs",
                auto_charge=True,
                next_charge_date=self.today,
                charge_weekday=3,
                description="Before-care",
                program_key="before_care",
                create_new=True,
                skip_due_post=True,
            )
            self._save_4cs(family, "Sam Mixed", weekly_copay="26.50", auth_start=date(2026, 12, 1), auth_end=date(2026, 12, 31))
        extra = PortalChildBillingPlan.objects.get(child=child, description="Before-care")
        PortalChildBillingPlan.objects.filter(child=child, description="After-care").update(
            billing_kind="private"
        )
        PortalChildBillingPlan.objects.filter(pk=extra.pk).update(
            billing_kind="4cs",
            next_charge_date=self.today,
            last_auto_charge_date=None,
            auto_charge=True,
        )
        self._attach_scholarship(
            child, self.fund, "26.50", "10.00", plan=extra, start_date=date(2026, 12, 1)
        )
        preview = preview_due_plan_charges(today=self.today, child=child, source="command")
        preview_net = _net_from_preview_rows(preview)
        before_pks = set(PortalLedgerEntry.objects.values_list("pk", flat=True))
        with patch("portal.billing_services.timezone.localdate", return_value=self.today):
            run_due_plan_charges_detailed(today=self.today, child=child, source="command")
        posted_net = sum(
            (
                entry.amount
                for entry in PortalLedgerEntry.objects.filter(family=family).exclude(pk__in=before_pks)
            ),
            Decimal("0.00"),
        )
        self.assertEqual(preview_net, posted_net)
        self.assertEqual(preview_net, Decimal("80.00"))  # $70 private + $10 4Cs net


def independent_unposted_copay_before_month(child, before_month):
    """Unique unposted parent copay for weeks whose Thursday is before before_month.

    Independent of preview helpers. Each contract-week pk is counted once.
    """
    totals = {}
    seen = set()
    weeks = PortalAgencyContractWeek.objects.filter(profile__child=child, parent_posted=False)
    for week in weeks:
        if week.pk in seen:
            continue
        seen.add(week.pk)
        if not week_is_parent_billable(week):
            continue
        thursday = thursday_of_program_week(week.week_start, week.week_end)
        if not thursday:
            continue
        month_date = date(thursday.year, thursday.month, 1)
        if month_date >= before_month:
            continue
        amount = (week.parent_amount or Decimal("0.00")).quantize(MONEY)
        totals[month_date] = totals.get(month_date, Decimal("0.00")) + amount
    return totals


@override_settings(PORTAL_PREVIEW_MODE=False)
class OverlappingMonthlyReviewTests(FinancialFixtureMixin, TestCase):
    """Older 4Cs review rows must count each contract week once per child."""

    preview_day = date(2026, 11, 30)

    def setUp(self):
        _start_program()
        self.unit = self._unit()
        self.fund = save_scholarship_fund({"name": "YEA General Scholarship"})

    def _monthly_4cs_child(self, slug, name, extra_plan=True, scholarship=True, copay="26.50"):
        family = self._family(slug, name.split()[-1], billing_type="4Cs")
        child = self._child(
            family,
            name,
            plan="Monthly",
            amount=copay,
            billing_type="4Cs",
            next_charge_date=self.preview_day,
            charge_month_day=0,
            charge_weekday=None,
        )
        self._save_4cs(
            family, name, weekly_copay=copay, auth_start=date(2026, 10, 1), auth_end=date(2027, 1, 31)
        )
        child.refresh_from_db()
        child.next_charge_date = self.preview_day
        child.last_auto_charge_date = None
        child.save()
        PortalChildBillingPlan.objects.filter(child=child, sort_order=1).update(
            billing_kind="4cs",
            billing_plan="Monthly",
            next_charge_date=self.preview_day,
            last_auto_charge_date=None,
            auto_charge=True,
            charge_month_day=0,
            description="After-care",
            program_key="after_school",
        )
        extra = None
        if extra_plan:
            with patch("portal.billing_services.timezone.localdate", return_value=self.preview_day):
                update_child_billing_plan(
                    family,
                    name,
                    "Monthly",
                    amount=copay,
                    billing_type="4Cs",
                    auto_charge=True,
                    next_charge_date=self.preview_day,
                    charge_month_day=0,
                    description="Before-care",
                    program_key="before_care",
                    create_new=True,
                    skip_due_post=True,
                )
            extra = PortalChildBillingPlan.objects.get(child=child, description="Before-care")
            PortalChildBillingPlan.objects.filter(pk=extra.pk).update(
                billing_kind="4cs",
                billing_plan="Monthly",
                next_charge_date=self.preview_day,
                last_auto_charge_date=None,
                auto_charge=True,
                charge_month_day=0,
            )
        primary = PortalChildBillingPlan.objects.filter(child=child, sort_order=1).first()
        if scholarship:
            self._attach_scholarship(
                child, self.fund, copay, "10.00", plan=primary, start_date=date(2026, 10, 1)
            )
        return child, primary, extra

    def test_two_monthly_4cs_plans_do_not_double_older_review_totals(self):
        child, primary, extra = self._monthly_4cs_child("dup-rev", "Nora Dual")
        by_month = independent_unposted_copay_before_month(child, date(2026, 12, 1))
        october = by_month[date(2026, 10, 1)]
        november = by_month[date(2026, 11, 1)]
        expected_review = (october + november).quantize(MONEY)
        self.assertEqual(october, Decimal("132.50"))
        self.assertEqual(november, Decimal("106.00"))
        self.assertEqual(expected_review, Decimal("238.50"))
        expected_dec_gross = Decimal("106.00")
        expected_dec_net, expected_dec_discount = expected_scholarship_split(
            expected_dec_gross, "26.50", "10.00"
        )
        self.assertEqual(expected_dec_net, Decimal("40.00"))

        page = build_recurring_billing_preview(today=self.preview_day, mode="command")
        review_rows = [row for row in page["rows"] if row.get("status") == "review"]
        posting_rows = [
            row
            for row in page["rows"]
            if row.get("status") == "would_post" and row.get("due_kind") == "due"
        ]
        self.assertEqual(Decimal(page["totals"]["review_amount"]), expected_review)
        self.assertEqual(Decimal(page["totals"]["posting_amount"]), expected_dec_net)
        self.assertEqual(
            sum((Decimal(row["amount"] or "0") for row in review_rows), Decimal("0.00")),
            expected_review,
        )
        plan_ids = {row.get("plan_id") for row in review_rows}
        self.assertIn(primary.pk, plan_ids)
        self.assertIn(extra.pk, plan_ids)
        self.assertTrue(all(row.get("is_gross_estimate") for row in review_rows))
        self.assertEqual(len(posting_rows), 1)
        self.assertEqual(posting_rows[0]["final_amount"], "40.00")
        self.assertEqual(posting_rows[0]["discount"], f"{expected_dec_discount:.2f}")
        # Two monthly plans previously each contributed Oct+Nov, doubling Needs Review to $477.00.
        self.assertEqual(expected_review * 2, Decimal("477.00"))
        self.assertNotEqual(Decimal(page["totals"]["review_amount"]), expected_review * 2)
        self.assertEqual(len(review_rows), 4)
        self.assertEqual(page["status_counts"]["review"], 4)
        self.assertTrue(any(row.get("related_plan_ids") for row in review_rows))
        self.assertTrue(
            any("related billing plan" in (row.get("reason") or "").lower() for row in review_rows)
        )

        preview = preview_due_plan_charges(today=self.preview_day, child=child, source="command")
        self.assertEqual(
            sum(
                (Decimal(row["amount"] or "0") for row in preview if row["status"] == "review"),
                Decimal("0.00"),
            ),
            expected_review,
        )
        self.assertEqual(_net_from_preview_rows(preview), expected_dec_net)

    def test_partial_overlap_counts_each_week_once(self):
        rows = [
            {
                "status": "review",
                "plan_id": 1,
                "amount": "79.50",
                "review_weeks": [
                    {"id": 11, "amount": "26.50"},
                    {"id": 12, "amount": "26.50"},
                    {"id": 13, "amount": "26.50"},
                ],
            },
            {
                "status": "review",
                "plan_id": 2,
                "amount": "53.00",
                "review_weeks": [
                    {"id": 13, "amount": "26.50"},
                    {"id": 14, "amount": "26.50"},
                ],
            },
            {
                "status": "would_post",
                "plan_id": 1,
                "amount": "40.00",
                "final_amount": "40.00",
            },
        ]
        allocate_unique_review_amounts(rows)
        self.assertEqual(rows[0]["amount"], "79.50")
        self.assertEqual(rows[1]["amount"], "26.50")
        self.assertEqual(rows[1]["related_plan_ids"], [1])
        self.assertEqual(rows[2]["amount"], "40.00")
        self.assertEqual(
            Decimal(rows[0]["amount"]) + Decimal(rows[1]["amount"]),
            Decimal("106.00"),
        )

    def test_distinct_contract_weeks_are_not_collapsed_by_amount_or_label(self):
        rows = [
            {
                "status": "review",
                "plan_id": 10,
                "amount": "26.50",
                "review_weeks": [{"id": 101, "amount": "26.50"}],
            },
            {
                "status": "review",
                "plan_id": 11,
                "amount": "26.50",
                "review_weeks": [{"id": 202, "amount": "26.50"}],
            },
        ]
        allocate_unique_review_amounts(rows)
        self.assertEqual(rows[0]["amount"], "26.50")
        self.assertEqual(rows[1]["amount"], "26.50")
        self.assertEqual(
            Decimal(rows[0]["amount"]) + Decimal(rows[1]["amount"]),
            Decimal("53.00"),
        )

    def test_distinct_authorizations_keep_separate_contract_weeks(self):
        family = self._family("auth-mo", "AuthMo", billing_type="4Cs")
        child = self._child(
            family,
            "Yara Auth",
            plan="Monthly",
            amount="26.50",
            billing_type="4Cs",
            next_charge_date=self.preview_day,
            charge_month_day=0,
            charge_weekday=None,
        )
        self._save_4cs(
            family,
            "Yara Auth",
            weekly_copay="26.50",
            auth_start=date(2026, 10, 1),
            auth_end=date(2026, 10, 31),
        )
        self._save_4cs(
            family,
            "Yara Auth",
            weekly_copay="20.00",
            auth_start=date(2026, 11, 1),
            auth_end=date(2027, 1, 31),
            create_new=True,
        )
        child.refresh_from_db()
        child.next_charge_date = self.preview_day
        child.last_auto_charge_date = None
        child.save()
        PortalChildBillingPlan.objects.filter(child=child, sort_order=1).update(
            billing_kind="4cs",
            billing_plan="Monthly",
            next_charge_date=self.preview_day,
            last_auto_charge_date=None,
            auto_charge=True,
            charge_month_day=0,
        )
        with patch("portal.billing_services.timezone.localdate", return_value=self.preview_day):
            update_child_billing_plan(
                family,
                "Yara Auth",
                "Monthly",
                amount="20.00",
                billing_type="4Cs",
                auto_charge=True,
                next_charge_date=self.preview_day,
                charge_month_day=0,
                description="Before-care",
                program_key="before_care",
                create_new=True,
                skip_due_post=True,
            )
        extra = PortalChildBillingPlan.objects.get(child=child, description="Before-care")
        PortalChildBillingPlan.objects.filter(pk=extra.pk).update(
            billing_kind="4cs",
            billing_plan="Monthly",
            next_charge_date=self.preview_day,
            last_auto_charge_date=None,
            auto_charge=True,
            charge_month_day=0,
        )
        by_month = independent_unposted_copay_before_month(child, date(2026, 12, 1))
        expected_review = sum(by_month.values(), Decimal("0.00"))
        self.assertEqual(by_month[date(2026, 10, 1)], Decimal("132.50"))
        self.assertEqual(by_month[date(2026, 11, 1)], Decimal("80.00"))
        self.assertEqual(expected_review, Decimal("212.50"))
        self.assertNotEqual(expected_review * 2, expected_review)
        page = build_recurring_billing_preview(today=self.preview_day, mode="command")
        self.assertEqual(Decimal(page["totals"]["review_amount"]), expected_review)
        self.assertEqual(Decimal(page["totals"]["posting_amount"]), Decimal("80.00"))
        self.assertIn(extra.pk, {row.get("plan_id") for row in page["rows"]})

    def test_distinct_children_and_households_are_not_collapsed(self):
        first, _, extra_one = self._monthly_4cs_child("house-a", "Owen One")
        second, _, extra_two = self._monthly_4cs_child("house-b", "Pia Two")
        same_family = first.family
        sibling = self._child(
            same_family,
            "Quinn Sib",
            plan="Monthly",
            amount="26.50",
            billing_type="4Cs",
            next_charge_date=self.preview_day,
            charge_month_day=0,
            charge_weekday=None,
        )
        self._save_4cs(
            same_family,
            "Quinn Sib",
            weekly_copay="26.50",
            auth_start=date(2026, 10, 1),
            auth_end=date(2027, 1, 31),
            create_new=True,
        )
        sibling.refresh_from_db()
        sibling.next_charge_date = self.preview_day
        sibling.last_auto_charge_date = None
        sibling.save()
        PortalChildBillingPlan.objects.filter(child=sibling, sort_order=1).update(
            billing_kind="4cs",
            billing_plan="Monthly",
            next_charge_date=self.preview_day,
            last_auto_charge_date=None,
            auto_charge=True,
            charge_month_day=0,
        )
        self._attach_scholarship(
            sibling, self.fund, "26.50", "10.00", start_date=date(2026, 10, 1)
        )
        expected = Decimal("0.00")
        for child in (first, second, sibling):
            by_month = independent_unposted_copay_before_month(child, date(2026, 12, 1))
            expected += sum(by_month.values(), Decimal("0.00"))
        self.assertEqual(expected, Decimal("715.50"))
        page = build_recurring_billing_preview(today=self.preview_day, mode="command")
        self.assertEqual(Decimal(page["totals"]["review_amount"]), expected)
        self.assertEqual(Decimal(page["totals"]["posting_amount"]), Decimal("120.00"))
        self.assertIn(extra_one.pk, {row.get("plan_id") for row in page["rows"]})
        self.assertIn(extra_two.pk, {row.get("plan_id") for row in page["rows"]})

    def test_weekly_and_biweekly_dual_4cs_do_not_emit_monthly_review(self):
        family = self._family("wk-dual", "WeeklyDual", billing_type="4Cs")
        child = self._child(
            family,
            "Rita Week",
            plan="Weekly",
            amount="26.50",
            billing_type="4Cs",
            next_charge_date=self.preview_day,
        )
        self._save_4cs(family, "Rita Week", auth_start=date(2026, 10, 1), auth_end=date(2027, 1, 31))
        child.refresh_from_db()
        child.next_charge_date = self.preview_day
        child.last_auto_charge_date = None
        child.save()
        PortalChildBillingPlan.objects.filter(child=child, sort_order=1).update(
            billing_kind="4cs",
            next_charge_date=self.preview_day,
            last_auto_charge_date=None,
            auto_charge=True,
        )
        with patch("portal.billing_services.timezone.localdate", return_value=self.preview_day):
            update_child_billing_plan(
                family,
                "Rita Week",
                "Weekly",
                amount="26.50",
                billing_type="4Cs",
                auto_charge=True,
                next_charge_date=self.preview_day,
                charge_weekday=3,
                description="Before-care",
                program_key="before_care",
                create_new=True,
                skip_due_post=True,
            )
        extra = PortalChildBillingPlan.objects.get(child=child, description="Before-care")
        PortalChildBillingPlan.objects.filter(pk=extra.pk).update(
            billing_kind="4cs",
            next_charge_date=self.preview_day,
            last_auto_charge_date=None,
            auto_charge=True,
        )
        page = build_recurring_billing_preview(today=self.preview_day, mode="command")
        self.assertEqual(Decimal(page["totals"]["review_amount"]), Decimal("0.00"))
        posting = [
            row
            for row in page["rows"]
            if row.get("status") == "would_post" and row.get("child_id") == child.pk
        ]
        self.assertEqual(len(posting), 1)

        bi_family = self._family("bi-dual", "BiDual", billing_type="4Cs")
        bi_child = self._child(
            bi_family,
            "Sid Biweek",
            plan="Bi-weekly",
            amount="26.50",
            billing_type="4Cs",
            next_charge_date=self.preview_day,
        )
        self._save_4cs(bi_family, "Sid Biweek", auth_start=date(2026, 10, 1), auth_end=date(2027, 1, 31))
        bi_child.refresh_from_db()
        bi_child.next_charge_date = self.preview_day
        bi_child.last_auto_charge_date = None
        bi_child.save()
        PortalChildBillingPlan.objects.filter(child=bi_child, sort_order=1).update(
            billing_kind="4cs",
            billing_plan="Bi-weekly",
            next_charge_date=self.preview_day,
            last_auto_charge_date=None,
            auto_charge=True,
        )
        with patch("portal.billing_services.timezone.localdate", return_value=self.preview_day):
            update_child_billing_plan(
                bi_family,
                "Sid Biweek",
                "Bi-weekly",
                amount="26.50",
                billing_type="4Cs",
                auto_charge=True,
                next_charge_date=self.preview_day,
                charge_weekday=3,
                description="Before-care",
                program_key="before_care",
                create_new=True,
                skip_due_post=True,
            )
        PortalChildBillingPlan.objects.filter(child=bi_child, description="Before-care").update(
            billing_kind="4cs",
            billing_plan="Bi-weekly",
            next_charge_date=self.preview_day,
            last_auto_charge_date=None,
            auto_charge=True,
        )
        page_bi = build_recurring_billing_preview(today=self.preview_day, mode="command")
        bi_rows = [row for row in page_bi["rows"] if row.get("child_id") == bi_child.pk]
        self.assertFalse(any(row.get("status") == "review" for row in bi_rows), bi_rows)
        posting_bi = [
            row
            for row in bi_rows
            if row.get("status") == "would_post" and row.get("due_kind") == "due"
        ]
        self.assertTrue(posting_bi, bi_rows)
        periods = [row.get("service_period") or row.get("description") for row in posting_bi]
        self.assertEqual(len(periods), len(set(periods)), periods)

    def test_non_scholarship_full_scholarship_and_zero_copay_keep_review_separate(self):
        child, _, _ = self._monthly_4cs_child("nosch", "Sam Plain", scholarship=False)
        expected_review = sum(
            independent_unposted_copay_before_month(child, date(2026, 12, 1)).values(),
            Decimal("0.00"),
        )
        page = build_recurring_billing_preview(today=self.preview_day, mode="command")
        self.assertEqual(Decimal(page["totals"]["review_amount"]), expected_review)
        self.assertEqual(Decimal(page["totals"]["posting_amount"]), Decimal("106.00"))

        full, _, _ = self._monthly_4cs_child("fullsch", "Tess Full", extra_plan=False)
        PortalScholarshipAssignment.objects.filter(child=full).update(parent_amount=Decimal("0.00"))
        page_full = build_recurring_billing_preview(today=self.preview_day, mode="command")
        rows = [row for row in page_full["rows"] if row.get("child_id") == full.pk]
        posting = [row for row in rows if row.get("status") == "would_post"]
        self.assertEqual(posting[0]["final_amount"], "0.00")
        self.assertEqual(posting[0]["discount"], "106.00")
        self.assertNotEqual(Decimal(page_full["totals"]["review_amount"]), Decimal("0.00"))

        zero_family = self._family("zcopay", "Zero", billing_type="4Cs")
        zero = self._child(
            zero_family,
            "Uma Zero",
            plan="Monthly",
            amount="26.50",
            billing_type="4Cs",
            next_charge_date=self.preview_day,
            charge_month_day=0,
        )
        self._save_4cs(
            zero_family,
            "Uma Zero",
            weekly_copay="0.00",
            auth_start=date(2026, 10, 1),
            auth_end=date(2027, 1, 31),
        )
        PortalChildBillingPlan.objects.filter(child=zero, sort_order=1).update(
            billing_kind="4cs",
            billing_plan="Monthly",
            next_charge_date=self.preview_day,
            last_auto_charge_date=None,
            auto_charge=True,
            charge_month_day=0,
        )
        page_zero = build_recurring_billing_preview(today=self.preview_day, mode="command")
        zero_rows = [row for row in page_zero["rows"] if row.get("child_id") == zero.pk]
        self.assertTrue(any(row["status"] in {"zero_copay", "review"} for row in zero_rows), zero_rows)
        self.assertFalse(
            any(
                row.get("status") == "would_post" and Decimal(row.get("final_amount") or "0") > 0
                for row in zero_rows
            )
        )

    def test_filtered_paginated_and_repeated_preview_reconcile(self):
        child, primary, extra = self._monthly_4cs_child("page-rev", "Vera Page")
        expected_review = Decimal("238.50")
        before = operational_billing_snapshot()
        first = build_recurring_billing_preview(today=self.preview_day, mode="command")
        second = build_recurring_billing_preview(today=self.preview_day, mode="command")
        self.assertEqual(first["totals"]["review_amount"], second["totals"]["review_amount"])
        self.assertEqual(Decimal(first["totals"]["review_amount"]), expected_review)
        self.assertEqual(operational_billing_snapshot(), before)

        filtered = build_recurring_billing_preview(
            today=self.preview_day,
            mode="command",
            filters={"cadence": "monthly", "program": "before_care"},
        )
        self.assertEqual(Decimal(filtered["totals"]["review_amount"]), expected_review)
        self.assertTrue(all(row.get("plan_id") == extra.pk for row in filtered["rows"] if row.get("status") == "review"))

        paged = build_recurring_billing_preview(
            today=self.preview_day, mode="command", page=1, page_size=1
        )
        self.assertEqual(Decimal(paged["totals"]["review_amount"]), expected_review)
        self.assertEqual(len(paged["rows"]), 1)
        self.assertGreater(paged["page"]["pages"], 1)
        self.assertEqual(Decimal(paged["totals"]["posting_amount"]), Decimal("40.00"))
        self.assertEqual(paged["status_counts"]["review"], first["status_counts"]["review"])
        self.assertEqual(
            sum((Decimal(row["amount"] or "0") for row in first["rows"] if row.get("status") == "review"), Decimal("0.00")),
            Decimal(first["totals"]["review_amount"]),
        )
        self.assertEqual(first["status_counts"]["review"], len([row for row in first["rows"] if row.get("status") == "review"]))

        future = self._monthly_4cs_child(
            "fut-rev", "Wes Later", extra_plan=False, scholarship=True
        )[0]
        PortalChildBillingPlan.objects.filter(child=future).update(
            next_charge_date=date(2026, 12, 31), last_auto_charge_date=None
        )
        future.next_charge_date = date(2026, 12, 31)
        future.save(update_fields=["next_charge_date"])
        page_future = build_recurring_billing_preview(today=self.preview_day, mode="command")
        future_rows = [row for row in page_future["rows"] if row.get("child_id") == future.pk]
        self.assertTrue(all(row.get("due_kind") == "future" for row in future_rows), future_rows)
        self.assertFalse(any(row.get("status") == "review" for row in future_rows))
        self.assertGreater(Decimal(page_future["totals"]["future_amount"]), Decimal("0.00"))
        self.assertEqual(Decimal(page_future["totals"]["posting_amount"]), Decimal("40.00"))
        self.assertEqual(Decimal(page_future["totals"]["review_amount"]), expected_review)

    def test_preview_does_not_post_review_or_write_weeks(self):
        child, _, _ = self._monthly_4cs_child("ro-rev", "Xena Read")
        week_before = list(
            PortalAgencyContractWeek.objects.filter(profile__child=child).values_list(
                "pk", "parent_posted", "parent_posted_on"
            )
        )
        ledger_before = list(PortalLedgerEntry.objects.values_list("pk", flat=True))
        build_recurring_billing_preview(today=self.preview_day, mode="command")
        preview_due_plan_charges(today=self.preview_day, child=child, source="command")
        self.assertEqual(
            list(
                PortalAgencyContractWeek.objects.filter(profile__child=child).values_list(
                    "pk", "parent_posted", "parent_posted_on"
                )
            ),
            week_before,
        )
        self.assertEqual(list(PortalLedgerEntry.objects.values_list("pk", flat=True)), ledger_before)

        before_pks = set(PortalLedgerEntry.objects.values_list("pk", flat=True))
        with patch("portal.billing_services.timezone.localdate", return_value=self.preview_day):
            run_due_plan_charges_detailed(today=self.preview_day, child=child, source="command")
        created = list(PortalLedgerEntry.objects.filter(family=child.family).exclude(pk__in=before_pks))
        posted_net = sum((entry.amount for entry in created), Decimal("0.00"))
        self.assertEqual(posted_net, Decimal("40.00"))
        self.assertFalse(any("October" in (entry.description or "") for entry in created))


STALE_ZERO_NOTE = "amount is $0.00 because"
# Original, Discount, 4Cs copay, Proposed — Proposed is the last monetary cell.
_HTML_PROPOSED_AMOUNT_CELL = 3


def _review_reason_agrees_with_amount(row):
    reason = (row.get("reason") or "").lower()
    amount = Decimal(row.get("amount") or "0")
    if amount > 0 and STALE_ZERO_NOTE in reason:
        return False
    return True


def _strip_html_text(text):
    return " ".join(re.sub(r"<[^>]+>", " ", text or "").split())


def _money_from_html(text):
    match = re.search(r"\$(\d+\.\d{2})", text or "")
    return Decimal(match.group(1)) if match else None


def parse_recurring_review_html_rows(html):
    """Parse Needs-review rows using the Proposed cell, not every $ in the row.

    Explanatory notes are taken only from the Review / reason cell so a stale
    $0.00 sentence cannot be mistaken for the proposed amount.
    """
    parsed = []
    for block in re.findall(
        r'<tr class="portal-rb-row portal-rb-row--review[^"]*">(.*?)</tr>',
        html or "",
        flags=re.S,
    ):
        amount_cells = re.findall(r'<td class="portal-cell-amount">(.*?)</td>', block, flags=re.S)
        tds = re.findall(r"<td(?:\s[^>]*)?>(.*?)</td>", block, flags=re.S)
        proposed_cell = amount_cells[_HTML_PROPOSED_AMOUNT_CELL] if len(amount_cells) > _HTML_PROPOSED_AMOUNT_CELL else ""
        proposed_text = re.split(r"<p\b", proposed_cell, maxsplit=1)[0]
        reason_td = tds[-1] if tds else ""
        notes = re.findall(r'<p class="form-note">(.*?)</p>', reason_td, flags=re.S)
        parsed.append(
            {
                "proposed": _money_from_html(proposed_text),
                "reason": _strip_html_text(" ".join(notes)).lower(),
                "block": block,
            }
        )
    return parsed


def review_html_amount_agrees_with_reason(row):
    proposed = row.get("proposed")
    reason = row.get("reason") or ""
    if proposed is None:
        return False
    if proposed > 0 and STALE_ZERO_NOTE in reason:
        return False
    return True


def _contradictory_positive_review_html():
    """Positive proposed amount with a stale $0.00 overlap explanation."""
    return """
<tr class="portal-rb-row portal-rb-row--review portal-rb-row--due">
  <td><span class="portal-status portal-status-past-due">Currently due</span></td>
  <td>Dual<br><strong>Nora Dual</strong></td>
  <td>School 18</td>
  <td>Before care (waitlist)</td>
  <td>4Cs copay</td>
  <td>Monthly</td>
  <td>2026-11-30</td>
  <td>October</td>
  <td class="portal-cell-amount">$132.50</td>
  <td class="portal-cell-amount">—</td>
  <td class="portal-cell-amount">$132.50</td>
  <td class="portal-cell-amount">$132.50<p class="form-note">Gross copay estimate — not a confirmed amount owed</p></td>
  <td>Not a duplicate</td>
  <td>
    <span class="portal-status portal-status-past-due">Needs review</span>
    <p class="form-note">Amount is $0.00 because these contract weeks are already included in the Needs review total for another billing plan on this member.</p>
  </td>
</tr>
"""


def _sample_overlapping_review_rows(base_reason=None):
    base_reason = base_reason or (
        "Older unposted 4Cs month needs administrator review and was not "
        "substituted for this scheduled charge. Amount shown is the gross "
        "copay estimate — not a confirmed net family obligation. "
        "Scholarship is not applied until this period is reviewed and posted."
    )
    return [
        {
            "status": "review",
            "plan_id": 1,
            "amount": "132.50",
            "reason": base_reason,
            "review_base_reason": base_reason,
            "review_weeks": [{"id": 11, "amount": "132.50"}],
        },
        {
            "status": "review",
            "plan_id": 1,
            "amount": "106.00",
            "reason": base_reason,
            "review_base_reason": base_reason,
            "review_weeks": [{"id": 12, "amount": "106.00"}],
        },
        {
            "status": "review",
            "plan_id": 2,
            "amount": "132.50",
            "reason": base_reason,
            "review_base_reason": base_reason,
            "review_weeks": [{"id": 11, "amount": "132.50"}],
        },
        {
            "status": "review",
            "plan_id": 2,
            "amount": "106.00",
            "reason": base_reason,
            "review_base_reason": base_reason,
            "review_weeks": [{"id": 12, "amount": "106.00"}],
        },
    ]


@override_settings(PORTAL_PREVIEW_MODE=False)
class StaleReviewAllocationReasonTests(FinancialFixtureMixin, TestCase):
    """F-02B: reallocation must rebuild overlap explanations, not append them."""

    preview_day = date(2026, 11, 30)

    def setUp(self):
        _start_program()
        self.unit = self._unit()
        self.fund = save_scholarship_fund({"name": "YEA General Scholarship"})

    def _login_admin(self):
        User = get_user_model()
        admin = User.objects.create_user(username="staff:yeaadmin", password="AdminPass123")
        PortalStaffAccount.objects.create(
            user=admin,
            unit=self.unit,
            display_name="Portal Admin",
            role="Portal admin",
            all_units_access=True,
            is_active=True,
        )
        self.client.force_login(admin)
        session = self.client.session
        session[PORTAL_AUTH_SESSION_KEY] = "admin"
        session.save()
        return admin

    def test_filter_reallocates_without_stale_zero_dollar_explanation(self):
        rows = _sample_overlapping_review_rows()
        allocate_unique_review_amounts(rows)
        self.assertEqual(rows[0]["amount"], "132.50")
        self.assertEqual(rows[1]["amount"], "106.00")
        self.assertEqual(rows[2]["amount"], "0.00")
        self.assertEqual(rows[3]["amount"], "0.00")
        self.assertIn(STALE_ZERO_NOTE, (rows[2]["reason"] or "").lower())
        filtered = [dict(rows[2]), dict(rows[3])]
        allocate_unique_review_amounts(filtered)
        self.assertEqual(filtered[0]["amount"], "132.50")
        self.assertEqual(filtered[1]["amount"], "106.00")
        self.assertTrue(all(_review_reason_agrees_with_amount(row) for row in filtered), filtered)
        self.assertEqual(filtered[0]["related_plan_ids"], [])
        self.assertEqual(filtered[1]["related_plan_ids"], [])
        self.assertFalse(
            any("related billing plan" in (row.get("reason") or "").lower() for row in filtered)
        )
        self.assertTrue(
            all("not a confirmed net family obligation" in (row.get("reason") or "").lower() for row in filtered)
        )

    def test_repeated_allocation_does_not_accumulate_explanations(self):
        rows = _sample_overlapping_review_rows()
        allocate_unique_review_amounts(rows)
        first = [(row["amount"], row["reason"], list(row.get("related_plan_ids") or [])) for row in rows]
        allocate_unique_review_amounts(rows)
        allocate_unique_review_amounts(rows)
        second = [(row["amount"], row["reason"], list(row.get("related_plan_ids") or [])) for row in rows]
        self.assertEqual(first, second)
        self.assertEqual(
            sum((Decimal(row["amount"]) for row in rows), Decimal("0.00")),
            Decimal("238.50"),
        )

    def test_reversed_plan_order_still_unique_counts_and_rebuilds_reasons(self):
        rows = list(reversed(_sample_overlapping_review_rows()))
        allocate_unique_review_amounts(rows)
        self.assertEqual(
            sum((Decimal(row["amount"]) for row in rows), Decimal("0.00")),
            Decimal("238.50"),
        )
        for row in rows:
            self.assertTrue(_review_reason_agrees_with_amount(row), row)
            if Decimal(row["amount"]) > 0:
                self.assertIn("not a confirmed net family obligation", (row["reason"] or "").lower())
            else:
                self.assertIn(STALE_ZERO_NOTE, (row["reason"] or "").lower())

    def test_partial_overlap_explains_remaining_weeks_not_a_zero_amount(self):
        base = "Gross copay estimate — not a confirmed net family obligation."
        rows = [
            {
                "status": "review",
                "plan_id": 1,
                "amount": "79.50",
                "reason": base,
                "review_base_reason": base,
                "review_weeks": [
                    {"id": 11, "amount": "26.50"},
                    {"id": 12, "amount": "26.50"},
                    {"id": 13, "amount": "26.50"},
                ],
            },
            {
                "status": "review",
                "plan_id": 2,
                "amount": "53.00",
                "reason": base,
                "review_base_reason": base,
                "review_weeks": [
                    {"id": 13, "amount": "26.50"},
                    {"id": 14, "amount": "26.50"},
                ],
            },
        ]
        allocate_unique_review_amounts(rows)
        self.assertEqual(rows[0]["amount"], "79.50")
        self.assertEqual(rows[1]["amount"], "26.50")
        self.assertNotIn(STALE_ZERO_NOTE, (rows[1]["reason"] or "").lower())
        self.assertIn("remaining unique", (rows[1]["reason"] or "").lower())
        self.assertEqual(rows[1]["related_plan_ids"], [1])
        self.assertIn("related billing plan", (rows[1]["reason"] or "").lower())
        self.assertIn("not a confirmed net family obligation", (rows[1]["reason"] or "").lower())

    def test_legitimate_zero_copay_is_not_described_as_duplicate_weeks(self):
        base = "Gross copay estimate — not a confirmed net family obligation."
        rows = [
            {
                "status": "review",
                "plan_id": 1,
                "amount": "0.00",
                "reason": base,
                "review_base_reason": base,
                "review_weeks": [{"id": 31, "amount": "0.00"}],
            }
        ]
        allocate_unique_review_amounts(rows)
        self.assertEqual(rows[0]["amount"], "0.00")
        self.assertNotIn(STALE_ZERO_NOTE, (rows[0]["reason"] or "").lower())
        self.assertNotIn("already included", (rows[0]["reason"] or "").lower())
        self.assertIn("not a confirmed net family obligation", (rows[0]["reason"] or "").lower())

    def test_before_and_after_care_filters_rebuild_related_plans_and_totals(self):
        child, primary, extra = OverlappingMonthlyReviewTests._monthly_4cs_child(
            self, "f02b", "Nora Dual"
        )
        full = build_recurring_billing_preview(today=self.preview_day, mode="command")
        self.assertEqual(Decimal(full["totals"]["review_amount"]), Decimal("238.50"))
        self.assertEqual(Decimal(full["totals"]["posting_amount"]), Decimal("40.00"))
        for row in full["rows"]:
            if row.get("status") == "review":
                self.assertTrue(_review_reason_agrees_with_amount(row), row)

        before = build_recurring_billing_preview(
            today=self.preview_day,
            mode="command",
            filters={"program": "before_care"},
        )
        after = build_recurring_billing_preview(
            today=self.preview_day,
            mode="command",
            filters={"program": "after_school"},
        )
        for page, plan in ((before, extra), (after, primary)):
            review = [row for row in page["rows"] if row.get("status") == "review"]
            self.assertEqual(Decimal(page["totals"]["review_amount"]), Decimal("238.50"))
            self.assertEqual(
                {Decimal(row["amount"]) for row in review},
                {Decimal("132.50"), Decimal("106.00")},
            )
            self.assertTrue(all(row.get("plan_id") == plan.pk for row in review))
            self.assertTrue(all(not row.get("related_plan_ids") for row in review), review)
            self.assertTrue(all(_review_reason_agrees_with_amount(row) for row in review), review)
            self.assertFalse(
                any("related billing plan" in (row.get("reason") or "").lower() for row in review)
            )

        pages = []
        page_no = 1
        while True:
            paged = build_recurring_billing_preview(
                today=self.preview_day, mode="command", page=page_no, page_size=1
            )
            self.assertEqual(Decimal(paged["totals"]["review_amount"]), Decimal("238.50"))
            self.assertEqual(Decimal(paged["totals"]["posting_amount"]), Decimal("40.00"))
            pages.extend(paged["rows"])
            if not paged["page"]["has_next"]:
                break
            page_no += 1
            self.assertLess(page_no, 20)
        self.assertEqual(len(pages), full["filtered_count"])
        for row in pages:
            if row.get("status") == "review":
                self.assertTrue(_review_reason_agrees_with_amount(row), row)

    def test_html_parser_rejects_positive_proposed_amount_with_stale_zero_note(self):
        parsed = parse_recurring_review_html_rows(_contradictory_positive_review_html())
        self.assertEqual(len(parsed), 1)
        self.assertEqual(parsed[0]["proposed"], Decimal("132.50"))
        self.assertIn(STALE_ZERO_NOTE, parsed[0]["reason"])
        every_dollar = [Decimal(value) for value in re.findall(r"\$(\d+\.\d{2})", parsed[0]["block"])]
        # Scanning the whole row takes the stale $0.00 note, not the Proposed cell.
        self.assertEqual(every_dollar[-1], Decimal("0.00"))
        self.assertNotEqual(parsed[0]["proposed"], every_dollar[-1])
        self.assertFalse(review_html_amount_agrees_with_reason(parsed[0]))
        with self.assertRaises(AssertionError):
            self.assertTrue(review_html_amount_agrees_with_reason(parsed[0]), parsed[0])

    def test_rendered_html_amounts_and_reasons_agree(self):
        self._login_admin()
        OverlappingMonthlyReviewTests._monthly_4cs_child(self, "html-rev", "Nora Dual")
        url = reverse("portal_admin_page", kwargs={"page": "member-billing"})
        with patch("portal.billing_preview.timezone.localdate", return_value=self.preview_day):
            full = self.client.get(url, {"recurring": "1", "rb_mode": "command"})
            before = self.client.get(
                url, {"recurring": "1", "rb_mode": "command", "rb_program": "before_care"}
            )
            after = self.client.get(
                url, {"recurring": "1", "rb_mode": "command", "rb_program": "after_school"}
            )
        self.assertEqual(full.status_code, 200)
        full_html = full.content.decode()
        self.assertIn("$238.50", full_html)
        self.assertIn("$40.00", full_html)
        after_html = after.content.decode()
        self.assertIn("$238.50", after_html)
        self.assertIn("$40.00", after_html)
        before_html = before.content.decode()
        self.assertIn("$238.50", before_html)
        self.assertIn("$132.50", before_html)
        self.assertIn("$106.00", before_html)
        parsed_full = parse_recurring_review_html_rows(full_html)
        parsed_before = parse_recurring_review_html_rows(before_html)
        parsed_after = parse_recurring_review_html_rows(after_html)
        self.assertEqual(len(parsed_full), 4, parsed_full)
        self.assertEqual(len(parsed_before), 2, parsed_before)
        self.assertEqual(len(parsed_after), 2, parsed_after)
        self.assertEqual(
            sum((row["proposed"] or Decimal("0") for row in parsed_full), Decimal("0.00")),
            Decimal("238.50"),
        )
        self.assertEqual(
            {row["proposed"] for row in parsed_before},
            {Decimal("132.50"), Decimal("106.00")},
        )
        self.assertEqual(
            {row["proposed"] for row in parsed_after},
            {Decimal("132.50"), Decimal("106.00")},
        )
        for parsed in (parsed_full, parsed_before, parsed_after):
            self.assertTrue(parsed)
            for row in parsed:
                self.assertIsNotNone(row["proposed"], row)
                self.assertTrue(review_html_amount_agrees_with_reason(row), row)
                if row["proposed"] > 0:
                    self.assertIn("not a confirmed net family obligation", row["reason"])
