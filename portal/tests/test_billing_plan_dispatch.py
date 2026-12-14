from datetime import date
from decimal import Decimal
from unittest.mock import patch

from django.test import TestCase

from portal.agency_services import save_agency_member
from portal.agency_weeks import (
    get_program_calendar,
    parent_period_for_monthly_from_date_child,
    parent_period_for_weekly_thursday_post_child,
    sync_program_weeks,
)
from portal.billing_services import (
    preview_due_plan_charges,
    primary_billing_plan,
    run_due_plan_charges,
    run_due_plan_charges_detailed,
    update_child_billing_plan,
)
from portal.ledger_description_corrections import (
    apply_description_corrections,
    classify_description_correction,
    fingerprint_for,
    preview_description_corrections,
    proposed_auto_charge_description,
)
from portal.models import (
    PortalAgencyContractWeek,
    PortalChild,
    PortalChildBillingPlan,
    PortalFamily,
    PortalLedgerEntry,
    PortalUnit,
)


def _start_program(start=date(2026, 9, 1)):
    calendar = get_program_calendar()
    calendar.program_start = start
    calendar.days_off = []
    calendar.half_days = []
    calendar.save()
    sync_program_weeks(calendar)
    return calendar


class MixedBillingTypeDispatchTests(TestCase):
    def setUp(self):
        _start_program()
        self.unit = PortalUnit.objects.create(slug="school-18", name="School 18", is_active=True)
        self.family = PortalFamily.objects.create(
            unit=self.unit, slug="rivera", name="Rivera", billing_type="4Cs", status="Active"
        )

    def _make_child(self, name, plan="Weekly", amount="30.00", billing_type="Private pay"):
        child = PortalChild.objects.create(
            family=self.family,
            name=name,
            is_active=True,
            billing_plan=plan,
            billing_amount=Decimal(amount),
            auto_charge=True,
            next_charge_date=date(2026, 9, 10),
            charge_weekday=3,
        )
        with patch("portal.billing_services.timezone.localdate", return_value=date(2026, 9, 10)):
            update_child_billing_plan(
                self.family,
                name,
                plan,
                amount=amount,
                billing_type=billing_type,
                auto_charge=True,
                next_charge_date=date(2026, 9, 10),
                charge_weekday=3,
                description="Before care",
                skip_due_post=True,
            )
        return child

    def test_private_primary_and_4cs_extra_are_billed_separately(self):
        child = self._make_child("Ada Rivera")
        with patch("portal.billing_services.timezone.localdate", return_value=date(2026, 9, 10)):
            save_agency_member(
                self.unit,
                "rivera",
                "Ada Rivera",
                "Passaic County 4Cs",
                auth_start=date(2026, 9, 1),
                auth_end=date(2026, 12, 31),
                weekly_copay="26.50",
                weekly_copay_overridden=True,
                daily_agency_rate="22.00",
            )
            update_child_billing_plan(
                self.family,
                "Ada Rivera",
                "Weekly",
                billing_type="4Cs",
                auto_charge=True,
                next_charge_date=date(2026, 9, 10),
                charge_weekday=3,
                description="After care",
                create_new=True,
                skip_due_post=True,
            )
        child.refresh_from_db()
        primary = primary_billing_plan(child)
        extra = child.billing_plans.exclude(pk=primary.pk).get()
        self.assertEqual(primary.billing_kind, "private")
        self.assertEqual(extra.billing_kind, "4cs")
        PortalLedgerEntry.objects.filter(family=self.family).delete()
        child.next_charge_date = date(2026, 9, 10)
        child.last_auto_charge_date = None
        child.auto_charge = True
        child.save()
        extra.next_charge_date = date(2026, 9, 10)
        extra.last_auto_charge_date = None
        extra.auto_charge = True
        extra.save()
        preview = preview_due_plan_charges(today=date(2026, 9, 10), child=child, source="command")
        actionable = [row for row in preview if row["status"] in {"would_post", "zero_copay"}]
        self.assertGreaterEqual(len(actionable), 2)
        programs = {row["program"] for row in actionable}
        self.assertTrue(any("Before" in (row["program"] or "") or "before" in (row["program"] or "").lower() for row in actionable))
        posted = run_due_plan_charges_detailed(
            today=date(2026, 9, 10), child=child, source="command"
        )
        charges = list(
            PortalLedgerEntry.objects.filter(family=self.family, entry_type="charge").order_by("pk")
        )
        kinds = {entry.entry_type for entry in charges}
        self.assertTrue(charges)
        descriptions = " ".join(entry.description for entry in charges)
        self.assertTrue(
            any(entry.amount == Decimal("30.00") for entry in charges),
            descriptions,
        )
        self.assertTrue(
            any("Copay" in (entry.description or "") or "4Cs" in (entry.description or "") for entry in charges)
            or any(entry.amount == Decimal("26.50") for entry in charges),
            descriptions,
        )
        self.assertEqual(
            len([row for row in preview if row["status"] == "would_post"]),
            len([row for row in posted["items"] if row["status"] == "posted"]),
        )
        self.assertTrue(kinds)

    def test_siblings_with_different_funding_are_not_forced_onto_family_4cs(self):
        private = self._make_child("Ada Rivera", billing_type="Private pay")
        sibling = PortalChild.objects.create(
            family=self.family,
            name="Ben Rivera",
            is_active=True,
            billing_plan="Weekly",
            billing_amount=Decimal("26.50"),
            auto_charge=True,
            next_charge_date=date(2026, 9, 10),
            charge_weekday=3,
        )
        with patch("portal.billing_services.timezone.localdate", return_value=date(2026, 9, 10)):
            update_child_billing_plan(
                self.family,
                "Ben Rivera",
                "Weekly",
                billing_type="4Cs",
                auto_charge=True,
                next_charge_date=date(2026, 9, 10),
                charge_weekday=3,
                description="After care",
                skip_due_post=True,
            )
            save_agency_member(
                self.unit,
                "rivera",
                "Ben Rivera",
                "Passaic County 4Cs",
                auth_start=date(2026, 9, 1),
                auth_end=date(2026, 12, 31),
                weekly_copay="5.00",
                weekly_copay_overridden=True,
                daily_agency_rate="22.00",
            )
        self.family.billing_type = "4Cs"
        self.family.save(update_fields=["billing_type"])
        private.refresh_from_db()
        sibling.refresh_from_db()
        private.next_charge_date = date(2026, 9, 10)
        private.last_auto_charge_date = None
        private.save()
        sibling.next_charge_date = date(2026, 9, 10)
        sibling.last_auto_charge_date = None
        sibling.save()
        PortalLedgerEntry.objects.filter(family=self.family).delete()
        run_due_plan_charges(today=date(2026, 9, 10), child=private, source="command")
        run_due_plan_charges(today=date(2026, 9, 10), child=sibling, source="command")
        ada = list(
            PortalLedgerEntry.objects.filter(
                family=self.family, child_name="Ada Rivera", entry_type="charge"
            )
        )
        ben = list(
            PortalLedgerEntry.objects.filter(
                family=self.family, child_name="Ben Rivera", entry_type="charge"
            )
        )
        self.assertTrue(ada)
        self.assertTrue(ben)
        self.assertTrue(any(entry.amount == Decimal("30.00") for entry in ada))
        self.assertFalse(any("Copay" in (entry.description or "") for entry in ada))
        self.assertTrue(
            any("Copay" in (entry.description or "") or entry.amount == Decimal("5.00") for entry in ben)
        )


class Monthly4CsScheduledBillingTests(TestCase):
    def setUp(self):
        _start_program()
        self.unit = PortalUnit.objects.create(slug="school-18", name="School 18", is_active=True)
        self.family = PortalFamily.objects.create(
            unit=self.unit, slug="diaz", name="Diaz", billing_type="4Cs", status="Active"
        )
        self.child = PortalChild.objects.create(
            family=self.family,
            name="Cam Diaz",
            is_active=True,
            billing_plan="Monthly",
            billing_amount=Decimal("26.50"),
            weekly_rate=Decimal("26.50"),
            auto_charge=True,
            next_charge_date=date(2026, 11, 30),
            charge_month_day=0,
        )
        with patch("portal.billing_services.timezone.localdate", return_value=date(2026, 9, 1)):
            save_agency_member(
                self.unit,
                "diaz",
                "Cam Diaz",
                "Passaic County 4Cs",
                auth_start=date(2026, 9, 1),
                auth_end=date(2026, 10, 31),
                weekly_copay="26.50",
                weekly_copay_overridden=True,
                daily_agency_rate="22.00",
            )
            save_agency_member(
                self.unit,
                "diaz",
                "Cam Diaz",
                "Passaic County 4Cs",
                auth_start=date(2026, 12, 1),
                auth_end=date(2026, 12, 31),
                weekly_copay="10.00",
                weekly_copay_overridden=True,
                daily_agency_rate="22.00",
                create_new=True,
            )
        with patch("portal.billing_services.timezone.localdate", return_value=date(2026, 9, 1)):
            update_child_billing_plan(
                self.family,
                "Cam Diaz",
                "Monthly",
                billing_type="4Cs",
                auto_charge=True,
                next_charge_date=date(2026, 11, 30),
                charge_month_day=0,
                skip_due_post=True,
            )
        self.child.refresh_from_db()
        self.child.next_charge_date = date(2026, 11, 30)
        self.child.last_auto_charge_date = None
        self.child.charge_month_day = 0
        self.child.auto_charge = True
        self.child.save()

    def test_november_30_bills_december_not_older_unposted_month(self):
        intended, older = parent_period_for_monthly_from_date_child(
            self.child, "Monthly", date(2026, 11, 30)
        )
        self.assertIsNotNone(intended)
        self.assertEqual(intended["month_date"], date(2026, 12, 1))
        self.assertTrue(older)
        self.assertTrue(all(period["month_date"] < date(2026, 12, 1) for period in older))
        preview = preview_due_plan_charges(
            today=date(2026, 11, 30), child=self.child, source="command"
        )
        reviews = [row for row in preview if row["status"] == "review"]
        would = [row for row in preview if row["status"] in {"would_post", "zero_copay"}]
        self.assertTrue(reviews)
        self.assertTrue(would)
        self.assertTrue(any("December" in (row["service_period"] or row["description"] or "") for row in would))
        self.assertFalse(
            any("October" in (row["service_period"] or row["description"] or "") and row["status"] == "would_post" for row in preview)
        )
        PortalLedgerEntry.objects.filter(family=self.family).delete()
        result = run_due_plan_charges_detailed(
            today=date(2026, 11, 30), child=self.child, source="command"
        )
        charges = list(
            PortalLedgerEntry.objects.filter(family=self.family, entry_type="charge")
        )
        self.assertTrue(charges)
        self.assertTrue(any("December" in (entry.description or "") for entry in charges))
        self.assertFalse(any("October" in (entry.description or "") for entry in charges))
        self.child.refresh_from_db()
        self.assertEqual(self.child.next_charge_date, date(2026, 12, 31))
        self.assertTrue(any(row["status"] == "review" for row in result["items"]))


class AuthorizationGapAndOverlapTests(TestCase):
    def setUp(self):
        _start_program()
        self.unit = PortalUnit.objects.create(slug="school-18", name="School 18", is_active=True)
        self.family = PortalFamily.objects.create(
            unit=self.unit, slug="nguyen", name="Nguyen", billing_type="4Cs", status="Active"
        )
        self.child = PortalChild.objects.create(
            family=self.family,
            name="Lee Nguyen",
            is_active=True,
            billing_plan="Weekly",
            billing_amount=Decimal("26.50"),
            auto_charge=True,
            next_charge_date=date(2026, 10, 8),
            charge_weekday=3,
        )
        with patch("portal.billing_services.timezone.localdate", return_value=date(2026, 9, 1)):
            self.first = save_agency_member(
                self.unit,
                "nguyen",
                "Lee Nguyen",
                "Passaic County 4Cs",
                auth_start=date(2026, 9, 1),
                auth_end=date(2026, 9, 30),
                weekly_copay="26.50",
                weekly_copay_overridden=True,
                daily_agency_rate="22.00",
            )
            self.renewal = save_agency_member(
                self.unit,
                "nguyen",
                "Lee Nguyen",
                "Passaic County 4Cs",
                auth_start=date(2026, 11, 1),
                auth_end=date(2026, 12, 31),
                weekly_copay="12.00",
                weekly_copay_overridden=True,
                daily_agency_rate="22.00",
                create_new=True,
            )
        with patch("portal.billing_services.timezone.localdate", return_value=date(2026, 9, 1)):
            update_child_billing_plan(
                self.family,
                "Lee Nguyen",
                "Weekly",
                billing_type="4Cs",
                auto_charge=True,
                next_charge_date=date(2026, 10, 8),
                charge_weekday=3,
                skip_due_post=True,
            )
        week = self.first.contract_weeks.order_by("week_start").first()
        week.parent_posted = True
        week.parent_posted_on = date(2026, 9, 3)
        week.save(update_fields=["parent_posted", "parent_posted_on"])
        self.posted_week_id = week.pk
        PortalLedgerEntry.objects.create(
            family=self.family,
            child_name="Lee Nguyen",
            date=date(2026, 9, 3),
            entry_type="charge",
            description="CC WK 1 - 4Cs Copay",
            amount=Decimal("26.50"),
        )

    def test_authorization_gap_does_not_clear_next_charge_date(self):
        self.child.refresh_from_db()
        self.child.next_charge_date = date(2026, 10, 8)
        self.child.last_auto_charge_date = None
        self.child.auto_charge = True
        self.child.save()
        posted = run_due_plan_charges(today=date(2026, 10, 8), child=self.child, source="command")
        self.assertEqual(posted, [])
        self.child.refresh_from_db()
        self.assertIsNotNone(self.child.next_charge_date)
        self.assertEqual(self.child.next_charge_date, date(2026, 10, 15))
        historical = PortalAgencyContractWeek.objects.get(pk=self.posted_week_id)
        self.assertTrue(historical.parent_posted)
        self.assertEqual(historical.parent_posted_on, date(2026, 9, 3))
        self.child.next_charge_date = date(2026, 11, 5)
        self.child.last_auto_charge_date = None
        self.child.save(update_fields=["next_charge_date", "last_auto_charge_date"])
        run_due_plan_charges(today=date(2026, 11, 5), child=self.child, source="command")
        renewal_charges = PortalLedgerEntry.objects.filter(
            family=self.family, entry_type="charge", date=date(2026, 11, 5)
        )
        self.assertTrue(renewal_charges.exists())
        self.assertEqual(
            PortalLedgerEntry.objects.filter(
                family=self.family, description="CC WK 1 - 4Cs Copay"
            ).count(),
            1,
        )

    def test_overlapping_contracts_do_not_duplicate_copay_for_same_days(self):
        with patch("portal.billing_services.timezone.localdate", return_value=date(2026, 9, 8)):
            overlap = save_agency_member(
                self.unit,
                "nguyen",
                "Lee Nguyen",
                "Passaic County 4Cs",
                auth_start=date(2026, 9, 8),
                auth_end=date(2026, 9, 30),
                weekly_copay="10.00",
                weekly_copay_overridden=True,
                daily_agency_rate="22.00",
                create_new=True,
            )
        week_count = PortalAgencyContractWeek.objects.filter(profile__child=self.child).count()
        self.assertGreaterEqual(overlap.contract_weeks.count(), 1)
        period = parent_period_for_weekly_thursday_post_child(
            self.child, "Weekly", date(2026, 9, 10)
        )
        self.assertIsNotNone(period)
        self.assertNotEqual(period["amount"], Decimal("36.50"))
        self.assertIn(period["amount"], {Decimal("26.50"), Decimal("10.00")})
        self.assertEqual(
            PortalAgencyContractWeek.objects.filter(profile__child=self.child).count(),
            week_count,
        )
        posted_week = PortalAgencyContractWeek.objects.get(pk=self.posted_week_id)
        self.assertTrue(posted_week.parent_posted)


class PreviewExecutionConsistencyTests(TestCase):
    def setUp(self):
        _start_program()
        self.unit = PortalUnit.objects.create(slug="school-18", name="School 18", is_active=True)
        self.family = PortalFamily.objects.create(
            unit=self.unit, slug="patel", name="Patel", billing_type="Private pay", status="Active"
        )
        self.child = PortalChild.objects.create(
            family=self.family,
            name="Ira Patel",
            is_active=True,
            billing_plan="Weekly",
            billing_amount=Decimal("70.00"),
            auto_charge=True,
            next_charge_date=date(2026, 10, 1),
            charge_weekday=3,
        )
        with patch("portal.billing_services.timezone.localdate", return_value=date(2026, 10, 1)):
            update_child_billing_plan(
                self.family,
                "Ira Patel",
                "Weekly",
                amount="70.00",
                billing_type="Private pay",
                auto_charge=True,
                next_charge_date=date(2026, 10, 1),
                charge_weekday=3,
                description="After care",
                skip_due_post=True,
            )

    def test_preview_lists_every_period_command_mode_will_post(self):
        self.child.refresh_from_db()
        self.child.next_charge_date = date(2026, 10, 1)
        self.child.last_auto_charge_date = None
        self.child.save()
        PortalChildBillingPlan.objects.filter(child=self.child).update(
            next_charge_date=date(2026, 10, 1),
            last_auto_charge_date=None,
            auto_charge=True,
        )
        PortalLedgerEntry.objects.filter(family=self.family).delete()
        preview = preview_due_plan_charges(
            today=date(2026, 11, 19), child=self.child, source="command"
        )
        would = [row for row in preview if row["status"] == "would_post"]
        self.assertEqual(len(would), 8)
        for row in would:
            self.assertTrue(row.get("amount"))
            self.assertTrue(row.get("service_period") or row.get("description"))
            self.assertTrue(row.get("program"))
            self.assertTrue(row.get("posting_date"))
        scheduler_preview = preview_due_plan_charges(
            today=date(2026, 10, 1), child=self.child, source="scheduler"
        )
        self.assertEqual(
            len([row for row in scheduler_preview if row["status"] == "would_post"]),
            1,
        )
        result = run_due_plan_charges_detailed(
            today=date(2026, 11, 19), child=self.child, source="command"
        )
        posted_rows = [row for row in result["items"] if row["status"] == "posted"]
        self.assertEqual(len(posted_rows), 8)
        self.assertEqual(
            PortalLedgerEntry.objects.filter(family=self.family, entry_type="charge").count(),
            8,
        )
        self.assertEqual(
            [row["posting_date"] for row in would],
            [row["posting_date"] for row in posted_rows],
        )

    def test_zero_copay_is_distinct_from_skipped_and_posted(self):
        child = PortalChild.objects.create(
            family=self.family,
            name="Zero Patel",
            is_active=True,
            billing_plan="Weekly",
            billing_amount=Decimal("0.00"),
            auto_charge=False,
        )
        with patch("portal.billing_services.timezone.localdate", return_value=date(2026, 9, 10)):
            save_agency_member(
                self.unit,
                "patel",
                "Zero Patel",
                "Passaic County 4Cs",
                auth_start=date(2026, 9, 1),
                auth_end=date(2026, 12, 31),
                weekly_copay="0.00",
                weekly_copay_overridden=True,
                daily_agency_rate="22.00",
            )
            update_child_billing_plan(
                self.family,
                "Zero Patel",
                "Weekly",
                billing_type="4Cs",
                auto_charge=True,
                next_charge_date=date(2026, 9, 10),
                charge_weekday=3,
                skip_due_post=True,
            )
        child.refresh_from_db()
        child.next_charge_date = date(2026, 9, 10)
        child.last_auto_charge_date = None
        child.save()
        preview = preview_due_plan_charges(today=date(2026, 9, 10), child=child, source="command")
        self.assertTrue(any(row["status"] == "zero_copay" for row in preview))
        self.assertFalse(any(row["status"] == "would_post" for row in preview))
        result = run_due_plan_charges_detailed(today=date(2026, 9, 10), child=child, source="command")
        self.assertTrue(any(row["status"] == "zero_copay" for row in result["items"]))
        self.assertFalse(any(row["status"] == "posted" for row in result["items"]))
        self.assertFalse(
            PortalLedgerEntry.objects.filter(
                family=self.family, child_name="Zero Patel", entry_type="charge"
            ).exists()
        )


class DescriptionCorrectionSafeguardTests(TestCase):
    def setUp(self):
        _start_program(date(2026, 9, 8))
        self.unit = PortalUnit.objects.create(slug="school-18", name="School 18", is_active=True)
        self.family = PortalFamily.objects.create(
            unit=self.unit, slug="jacobs", name="Jacobs", billing_type="4Cs", status="Active"
        )
        PortalChild.objects.create(
            family=self.family, name="Jordan Jacobs", is_active=True, billing_plan="Weekly"
        )

    def _charge(self, **kwargs):
        defaults = {
            "family": self.family,
            "child_name": "Jordan Jacobs",
            "date": date(2026, 10, 8),
            "entry_type": "charge",
            "description": "CC WK 99 - Weekly Charge",
            "amount": Decimal("70.00"),
            "is_manual": False,
        }
        defaults.update(kwargs)
        return PortalLedgerEntry.objects.create(**defaults)

    def test_partial_month_and_program_specific_are_review_only(self):
        monthly = self._charge(
            date=date(2026, 11, 30),
            description="CC WK 10, CC WK 11 - Monthly Charge",
        )
        proposed, error = proposed_auto_charge_description(monthly)
        classified = classify_description_correction(monthly, proposed, error)
        self.assertFalse(classified["eligible"])
        self.assertTrue(classified["review"])
        before = self._charge(description="CC WK 99 - Weekly Charge - Before care")
        proposed_b, error_b = proposed_auto_charge_description(before)
        classified_b = classify_description_correction(before, proposed_b, error_b)
        self.assertFalse(classified_b["eligible"])
        self.assertTrue(classified_b["review"])
        matching = self._charge(description="CC WK 99 - Weekly Charge")
        calendar_text, _ = proposed_auto_charge_description(matching)
        matching.description = calendar_text.replace("Weekly Charge", "Weekly Charge - After care")
        matching.save(update_fields=["description"])
        proposed_m, error_m = proposed_auto_charge_description(matching)
        classified_m = classify_description_correction(matching, proposed_m, error_m)
        self.assertFalse(classified_m["eligible"])
        self.assertFalse(classified_m["review"])
        biweekly = self._charge(
            date=date(2026, 10, 8),
            description="CC WK 2, CC WK 9 - Bi-weekly Charge",
        )
        proposed_bi, error_bi = proposed_auto_charge_description(biweekly)
        classified_bi = classify_description_correction(biweekly, proposed_bi, error_bi)
        self.assertFalse(classified_bi["eligible"])
        self.assertTrue(classified_bi["review"])
        preview = preview_description_corrections(
            date_from=date(2026, 10, 1), date_to=date(2026, 11, 30)
        )
        self.assertTrue(any(row["review"] for row in preview["rows"]))
        self.assertFalse(
            any(row["eligible"] and "Before care" in row["existing"] for row in preview["rows"])
        )

    def test_attendance_adjustment_is_review_not_eligible(self):
        self._charge(description="Attendance adjustment")
        preview = preview_description_corrections(
            date_from=date(2026, 10, 1), date_to=date(2026, 10, 31)
        )
        rows = [row for row in preview["rows"] if "Attendance" in row["existing"]]
        self.assertEqual(len(rows), 1)
        self.assertTrue(rows[0]["review"])
        self.assertFalse(rows[0]["eligible"])

    def test_proposed_token_must_match_or_apply_is_skipped(self):
        entry = self._charge(description="CC WK 99 - Weekly Charge")
        preview = preview_description_corrections(
            date_from=date(2026, 10, 1), date_to=date(2026, 10, 31)
        )
        eligible = [row for row in preview["rows"] if row["eligible"]]
        self.assertEqual(len(eligible), 1)
        wrong = fingerprint_for(entry, proposed="tampered description")
        result = apply_description_corrections([wrong], request=None)
        self.assertEqual(result["applied"], [])
        self.assertTrue(result["skipped"])
        entry.refresh_from_db()
        self.assertEqual(entry.description, "CC WK 99 - Weekly Charge")
        applied = apply_description_corrections([eligible[0]["token"]], request=None)
        self.assertEqual(len(applied["applied"]), 1)
        entry.refresh_from_db()
        self.assertNotEqual(entry.description, "CC WK 99 - Weekly Charge")
        self.assertEqual(entry.amount, Decimal("70.00"))
