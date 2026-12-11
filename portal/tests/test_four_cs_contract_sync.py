from datetime import date
from decimal import Decimal
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from django.urls import reverse

from portal.agency_services import save_agency_member
from portal.agency_weeks import (
    get_program_calendar,
    parent_charge_periods_for_child,
    parent_period_for_weekly_thursday_post_child,
    sync_program_weeks,
    typical_parent_period_amount,
)
from portal.billing_services import (
    agency_profile_covering,
    agency_profile_for,
    effective_plan_amount,
    run_due_plan_charges,
    serialize_billing_plan,
    update_child_billing_plan,
)
from portal.models import (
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
    return calendar


class FourCsContractPlanSyncTests(TestCase):
    def setUp(self):
        _start_program(date(2026, 9, 1))
        self.unit = PortalUnit.objects.create(slug="school-18", name="School 18", is_active=True)
        self.family = PortalFamily.objects.create(
            unit=self.unit, slug="rivera", name="Rivera", billing_type="4Cs", status="Active"
        )
        self.child = PortalChild.objects.create(
            family=self.family,
            name="Ada Rivera",
            is_active=True,
            billing_plan="Weekly",
            billing_amount=Decimal("26.50"),
            weekly_rate=Decimal("26.50"),
            auto_charge=True,
            next_charge_date=date(2026, 9, 10),
        )
        self.profile = save_agency_member(
            self.unit,
            "rivera",
            "Ada Rivera",
            "Passaic County 4Cs",
            auth_start=date(2026, 9, 1),
            auth_end=date(2026, 9, 30),
            daily_copay="5.30",
            daily_agency_rate="22.00",
            weekly_copay="26.50",
            weekly_copay_overridden=True,
        )
        User = get_user_model()
        self.admin = User.objects.create_user(username="staff:yeaadmin", password="AdminPass123")
        PortalStaffAccount.objects.create(
            user=self.admin,
            unit=self.unit,
            display_name="Portal Admin",
            role="Portal admin",
            all_units_access=True,
            is_active=True,
        )

    def _login(self):
        self.client.force_login(self.admin)
        session = self.client.session
        session[PORTAL_AUTH_SESSION_KEY] = "admin"
        session.save()

    def test_zero_copay_renewal_displays_zero_not_previous_or_blank(self):
        with patch("portal.billing_services.timezone.localdate", return_value=date(2026, 10, 1)):
            save_agency_member(
                self.unit,
                "rivera",
                "Ada Rivera",
                "Passaic County 4Cs",
                auth_start=date(2026, 10, 1),
                auth_end=date(2026, 12, 31),
                daily_copay="0",
                daily_agency_rate="22.00",
                weekly_copay="0.00",
                weekly_copay_overridden=True,
                create_new=True,
            )
        self.child.refresh_from_db()
        self.assertEqual(self.child.billing_amount, Decimal("0.00"))
        plan, _created = PortalChildBillingPlan.objects.get_or_create(
            child=self.child,
            sort_order=1,
            defaults={
                "billing_plan": "Weekly",
                "billing_amount": Decimal("0.00"),
                "weekly_rate": Decimal("0.00"),
                "billing_kind": "4cs",
            },
        )
        with patch("portal.billing_services.timezone.localdate", return_value=date(2026, 10, 1)):
            shown = serialize_billing_plan(plan, self.child)
            amount = effective_plan_amount(self.child, plan)
        self.assertEqual(amount, Decimal("0.00"))
        self.assertEqual(shown["amount"], "0.00")
        self.assertEqual(shown["amount_display"], "0.00")
        self.assertEqual(shown["weekly_rate"], "0.00")

    def test_zero_to_positive_copay_displays_new_rate(self):
        with patch("portal.billing_services.timezone.localdate", return_value=date(2026, 10, 1)):
            save_agency_member(
                self.unit,
                "rivera",
                "Ada Rivera",
                "Passaic County 4Cs",
                auth_start=date(2026, 10, 1),
                auth_end=date(2026, 10, 31),
                weekly_copay="0.00",
                weekly_copay_overridden=True,
                daily_agency_rate="22.00",
                create_new=True,
            )
            save_agency_member(
                self.unit,
                "rivera",
                "Ada Rivera",
                "Passaic County 4Cs",
                auth_start=date(2026, 11, 1),
                auth_end=date(2026, 12, 31),
                weekly_copay="15.00",
                weekly_copay_overridden=True,
                daily_agency_rate="22.00",
                create_new=True,
            )
        with patch("portal.billing_services.timezone.localdate", return_value=date(2026, 11, 2)):
            self.assertEqual(effective_plan_amount(self.child), Decimal("15.00"))
        with patch("portal.billing_services.timezone.localdate", return_value=date(2026, 10, 15)):
            self.assertEqual(effective_plan_amount(self.child), Decimal("0.00"))

    def test_future_contract_does_not_replace_current_rate(self):
        with patch("portal.billing_services.timezone.localdate", return_value=date(2026, 9, 15)):
            save_agency_member(
                self.unit,
                "rivera",
                "Ada Rivera",
                "Passaic County 4Cs",
                auth_start=date(2026, 11, 1),
                auth_end=date(2026, 12, 31),
                weekly_copay="0.00",
                weekly_copay_overridden=True,
                daily_agency_rate="22.00",
                create_new=True,
            )
            self.child.refresh_from_db()
            self.assertEqual(effective_plan_amount(self.child), Decimal("26.50"))
            self.assertEqual(self.child.billing_amount, Decimal("26.50"))
            covering = agency_profile_covering(self.child, on_date=date(2026, 9, 15))
            self.assertEqual(covering.weekly_copay, Decimal("26.50"))
            future = agency_profile_covering(self.child, on_date=date(2026, 11, 15))
            self.assertEqual(future.weekly_copay, Decimal("0.00"))
            self.assertEqual(agency_profile_for(self.child, on_date=date(2026, 9, 15)).weekly_copay, Decimal("26.50"))

    def test_expired_contract_is_not_used_when_nothing_covers_the_week(self):
        self.assertIsNone(agency_profile_covering(self.child, on_date=date(2026, 11, 15)))
        thursday = date(2026, 11, 12)
        period = parent_period_for_weekly_thursday_post_child(self.child, "Weekly", thursday)
        self.assertIsNone(period)
        self.child.next_charge_date = thursday
        self.child.auto_charge = True
        self.child.save()
        posted = run_due_plan_charges(today=thursday, child=self.child)
        self.assertEqual(posted, [])
        self.assertFalse(PortalLedgerEntry.objects.filter(family=self.family, entry_type="charge").exists())

    def test_service_week_picks_new_contract_not_posting_date_contract(self):
        with patch("portal.billing_services.timezone.localdate", return_value=date(2026, 10, 1)):
            save_agency_member(
                self.unit,
                "rivera",
                "Ada Rivera",
                "Passaic County 4Cs",
                auth_start=date(2026, 10, 1),
                auth_end=date(2026, 12, 31),
                weekly_copay="10.00",
                weekly_copay_overridden=True,
                daily_agency_rate="22.00",
                create_new=True,
            )
        # Thursday 10/1 posts the week of Monday 10/5, which is on the new contract.
        period = parent_period_for_weekly_thursday_post_child(self.child, "Weekly", date(2026, 10, 1))
        self.assertIsNotNone(period)
        self.assertEqual(period["amount"], Decimal("10.00"))
        self.assertEqual(period["start"], date(2026, 10, 5))

    def test_changed_rate_displays_new_copay(self):
        with patch("portal.billing_services.timezone.localdate", return_value=date(2026, 10, 1)):
            save_agency_member(
                self.unit,
                "rivera",
                "Ada Rivera",
                "Passaic County 4Cs",
                auth_start=date(2026, 10, 1),
                auth_end=date(2026, 12, 31),
                weekly_copay="18.00",
                weekly_copay_overridden=True,
                daily_agency_rate="24.00",
                create_new=True,
            )
            self.child.refresh_from_db()
            self.assertEqual(effective_plan_amount(self.child), Decimal("18.00"))

    def test_siblings_keep_separate_authorizations(self):
        sibling = PortalChild.objects.create(
            family=self.family,
            name="Ben Rivera",
            is_active=True,
            billing_plan="Weekly",
            billing_amount=Decimal("26.50"),
        )
        with patch("portal.billing_services.timezone.localdate", return_value=date(2026, 9, 15)):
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
                create_new=True,
            )
            save_agency_member(
                self.unit,
                "rivera",
                "Ada Rivera",
                "Passaic County 4Cs",
                auth_start=date(2026, 10, 1),
                auth_end=date(2026, 12, 31),
                weekly_copay="0.00",
                weekly_copay_overridden=True,
                daily_agency_rate="22.00",
                create_new=True,
            )
        self.child.refresh_from_db()
        sibling.refresh_from_db()
        with patch("portal.billing_services.timezone.localdate", return_value=date(2026, 9, 15)):
            self.assertEqual(effective_plan_amount(self.child), Decimal("26.50"))
            self.assertEqual(effective_plan_amount(sibling), Decimal("5.00"))

    def test_private_beforecare_plan_unchanged_when_4cs_covers_aftercare(self):
        today = date(2026, 9, 9)
        with patch("portal.billing_services.timezone.localdate", return_value=today):
            update_child_billing_plan(
                self.family,
                "Ada Rivera",
                "Weekly",
                billing_type="4Cs",
                auto_charge=True,
                next_charge_date=today,
                description="After care",
                skip_due_post=True,
            )
            update_child_billing_plan(
                self.family,
                "Ada Rivera",
                "Weekly",
                "30.00",
                "Private pay",
                auto_charge=True,
                next_charge_date=today,
                charge_weekday=today.weekday(),
                description="Before care",
                create_new=True,
                skip_due_post=True,
            )
        before = self.child.billing_plans.get(description="Before care")
        self.assertEqual(before.billing_amount, Decimal("30.00"))
        with patch("portal.billing_services.timezone.localdate", return_value=date(2026, 10, 1)):
            save_agency_member(
                self.unit,
                "rivera",
                "Ada Rivera",
                "Passaic County 4Cs",
                auth_start=date(2026, 10, 1),
                auth_end=date(2026, 12, 31),
                weekly_copay="0.00",
                weekly_copay_overridden=True,
                daily_agency_rate="22.00",
                create_new=True,
            )
        before.refresh_from_db()
        self.assertEqual(before.billing_amount, Decimal("30.00"))
        after = self.child.billing_plans.get(description="After care")
        self.assertEqual(after.billing_amount, Decimal("0.00"))

    def test_monthly_and_biweekly_periods_span_authorizations(self):
        with patch("portal.billing_services.timezone.localdate", return_value=date(2026, 9, 28)):
            save_agency_member(
                self.unit,
                "rivera",
                "Ada Rivera",
                "Passaic County 4Cs",
                auth_start=date(2026, 10, 1),
                auth_end=date(2026, 10, 31),
                weekly_copay="10.00",
                weekly_copay_overridden=True,
                daily_agency_rate="22.00",
                create_new=True,
            )
        biweekly = parent_charge_periods_for_child(self.child, "Bi-weekly")
        self.assertGreaterEqual(len(biweekly), 2)
        monthly = parent_charge_periods_for_child(self.child, "Monthly")
        october = [period for period in monthly if period.get("month_date") == date(2026, 10, 1)]
        self.assertTrue(october)
        self.assertGreater(october[0]["amount"], Decimal("0.00"))

    def test_historical_charges_and_week_flags_are_preserved(self):
        week = self.profile.contract_weeks.order_by("week_start").first()
        week.parent_posted = True
        week.parent_posted_on = date(2026, 9, 3)
        week.save(update_fields=["parent_posted", "parent_posted_on"])
        charge = PortalLedgerEntry.objects.create(
            family=self.family,
            child_name="Ada Rivera",
            date=date(2026, 9, 3),
            entry_type="charge",
            description="CC WK 1 - 4Cs Copay",
            amount=Decimal("26.50"),
            is_manual=False,
        )
        payment = PortalLedgerEntry.objects.create(
            family=self.family,
            child_name="Ada Rivera",
            date=date(2026, 9, 4),
            entry_type="payment",
            description="Card payment",
            amount=Decimal("-26.50"),
        )
        discount = PortalLedgerEntry.objects.create(
            family=self.family,
            child_name="Ada Rivera",
            date=date(2026, 9, 3),
            entry_type="discount",
            description="Scholarship",
            amount=Decimal("-5.00"),
        )
        with patch("portal.billing_services.timezone.localdate", return_value=date(2026, 10, 1)):
            save_agency_member(
                self.unit,
                "rivera",
                "Ada Rivera",
                "Passaic County 4Cs",
                auth_start=date(2026, 10, 1),
                auth_end=date(2026, 12, 31),
                weekly_copay="0.00",
                weekly_copay_overridden=True,
                daily_agency_rate="22.00",
                create_new=True,
            )
        week.refresh_from_db()
        charge.refresh_from_db()
        payment.refresh_from_db()
        discount.refresh_from_db()
        self.assertTrue(week.parent_posted)
        self.assertEqual(week.parent_posted_on, date(2026, 9, 3))
        self.assertEqual(charge.amount, Decimal("26.50"))
        self.assertEqual(charge.description, "CC WK 1 - 4Cs Copay")
        self.assertEqual(payment.amount, Decimal("-26.50"))
        self.assertEqual(discount.amount, Decimal("-5.00"))

    def test_typical_parent_period_amount_keeps_zero(self):
        with patch("portal.billing_services.timezone.localdate", return_value=date(2026, 10, 1)):
            profile = save_agency_member(
                self.unit,
                "rivera",
                "Ada Rivera",
                "Passaic County 4Cs",
                auth_start=date(2026, 10, 1),
                auth_end=date(2026, 10, 16),
                weekly_copay="0.00",
                weekly_copay_overridden=True,
                daily_agency_rate="22.00",
                create_new=True,
            )
        self.assertEqual(typical_parent_period_amount(profile, "Weekly"), Decimal("0.00"))

    @override_settings(PORTAL_PREVIEW_MODE=False)
    def test_plans_get_does_not_write_synced_amount(self):
        self._login()
        with patch("portal.billing_services.timezone.localdate", return_value=date(2026, 9, 15)):
            before = list(
                PortalChild.objects.filter(pk=self.child.pk).values_list("billing_amount", "weekly_rate")
            )
            response = self.client.get(reverse("portal_admin_family_plans", kwargs={"family_slug": "rivera"}))
        self.assertEqual(response.status_code, 200)
        after = list(
            PortalChild.objects.filter(pk=self.child.pk).values_list("billing_amount", "weekly_rate")
        )
        self.assertEqual(before, after)
