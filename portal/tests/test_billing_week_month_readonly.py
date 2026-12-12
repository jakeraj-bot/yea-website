from datetime import date
from decimal import Decimal
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.test import TestCase, override_settings
from django.urls import reverse

from portal.admin_config import save_scholarship_fund
from portal.agency_services import save_agency_member
from portal.agency_weeks import (
    billing_month_date_for_charge,
    following_service_weeks_for_charge,
    get_program_calendar,
    monthly_charge_details,
    monthly_charge_name,
    numbered_weeks_for_month,
    parent_charge_periods,
    program_weeks_covering_charge,
    sync_program_months,
    sync_program_weeks,
)
from portal.billing_services import (
    due_plan_charge_children,
    run_due_plan_charges,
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


AI_PASSWORD = "YEA-Queue-Review-9kP2!"


def _start_program(start=date(2026, 9, 8)):
    calendar = get_program_calendar()
    calendar.program_start = start
    calendar.days_off = []
    calendar.half_days = []
    calendar.save()
    sync_program_weeks(calendar)
    sync_program_months(calendar)
    return calendar


def _create_ai_assistant(approver="yeaadmin", password=AI_PASSWORD):
    with patch(
        "portal.management.commands.create_ai_assistant.getpass",
        side_effect=[password, password],
    ):
        call_command("create_ai_assistant", "--approver", approver)


class WeeklyThursdayFollowingWeekTests(TestCase):
    def setUp(self):
        _start_program()

    def test_thursday_posts_use_configured_following_service_week(self):
        expected = [
            (date(2026, 11, 12), 11, date(2026, 11, 16), date(2026, 11, 20)),
            (date(2026, 11, 19), 12, date(2026, 11, 23), date(2026, 11, 27)),
            (date(2026, 11, 26), 13, date(2026, 11, 30), date(2026, 12, 4)),
            (date(2026, 12, 3), 14, date(2026, 12, 7), date(2026, 12, 11)),
            (date(2026, 12, 10), 15, date(2026, 12, 14), date(2026, 12, 18)),
            (date(2026, 12, 17), 16, date(2026, 12, 21), date(2026, 12, 25)),
        ]
        for post_date, number, start, end in expected:
            weeks = following_service_weeks_for_charge(post_date, count=1)
            self.assertEqual(len(weeks), 1, post_date)
            self.assertEqual(weeks[0].week_number, number, post_date)
            self.assertEqual(weeks[0].week_start, start, post_date)
            self.assertEqual(weeks[0].week_end, end, post_date)
            self.assertEqual(
                [week.week_number for week in program_weeks_covering_charge(post_date, "Weekly")],
                [number],
            )

    def test_week_numbers_come_from_calendar_not_plus_one(self):
        weeks = following_service_weeks_for_charge(date(2026, 12, 10), count=1)
        self.assertEqual(weeks[0].week_number, 15)
        self.assertEqual(weeks[0].week_start, date(2026, 12, 14))
        self.assertEqual(weeks[0].week_end, date(2026, 12, 18))


class PrivatePayAndFourCsWeeklyDescriptionTests(TestCase):
    def setUp(self):
        _start_program()
        self.unit = PortalUnit.objects.create(slug="school-18", name="School 18", is_active=True)

    def test_private_weekly_thursday_posts_following_week_description(self):
        family = PortalFamily.objects.create(
            unit=self.unit, slug="jacobs", name="Jacobs", billing_type="Private pay", status="Active"
        )
        PortalChild.objects.create(
            family=family, name="Jordan Jacobs", is_active=True, billing_plan="Weekly"
        )
        today = date(2026, 12, 10)
        with patch("portal.billing_services.timezone.localdate", return_value=today):
            update_child_billing_plan(
                family,
                "Jordan Jacobs",
                "Weekly",
                amount="70.00",
                billing_type="Private pay",
                auto_charge=True,
                next_charge_date=today,
                charge_weekday=3,
            )
        charge = PortalLedgerEntry.objects.get(family=family, entry_type="charge")
        self.assertEqual(charge.amount, Decimal("70.00"))
        self.assertEqual(
            charge.description,
            "CC WK 15 - Weekly Charge - for (12/14/2026 - 12/18/2026)",
        )

    def test_4cs_weekly_thursday_keeps_following_week_behavior(self):
        family = PortalFamily.objects.create(
            unit=self.unit, slug="rivera", name="Rivera", billing_type="4Cs", status="Active"
        )
        PortalChild.objects.create(
            family=family, name="Ada Rivera", is_active=True, billing_plan="Weekly"
        )
        save_agency_member(
            self.unit,
            "rivera",
            "Ada Rivera",
            "Passaic County 4Cs",
            auth_start=date(2026, 12, 1),
            auth_end=date(2026, 12, 18),
            daily_copay="5.30",
            daily_agency_rate="22.00",
        )
        today = date(2026, 12, 10)
        with patch("portal.billing_services.timezone.localdate", return_value=today):
            _child, posted = update_child_billing_plan(
                family,
                "Ada Rivera",
                "Weekly",
                billing_type="4Cs",
                auto_charge=True,
                next_charge_date=today,
            )
        self.assertEqual(len(posted), 1)
        charge = PortalLedgerEntry.objects.get(family=family, entry_type="charge")
        self.assertEqual(charge.date, today)
        self.assertIn("12/14/2026", charge.description)
        self.assertIn("CC WK 15", charge.description)
        self.assertIn("4Cs Copay Weekly Charge", charge.description)


class MonthlyUpcomingMonthTests(TestCase):
    def setUp(self):
        _start_program()
        self.unit = PortalUnit.objects.create(slug="school-18", name="School 18", is_active=True)
        self.family = PortalFamily.objects.create(
            unit=self.unit, slug="jacobs", name="Jacobs", billing_type="Private pay", status="Active"
        )
        self.child = PortalChild.objects.create(
            family=self.family, name="Jordan Jacobs", is_active=True, billing_plan="Monthly"
        )

    def test_november_30_bills_december_not_november(self):
        self.assertEqual(billing_month_date_for_charge(date(2026, 11, 30)), date(2026, 12, 1))
        details = monthly_charge_details(Decimal("70.00"), date(2026, 11, 30))
        self.assertEqual(details["week_count"], 4)
        self.assertEqual(details["week_numbers"], [13, 14, 15, 16])
        self.assertEqual(details["amount"], Decimal("280.00"))
        self.assertEqual(
            details["charge_name"],
            "December - Monthly Charge - CC WK 13, 14, 15, 16",
        )
        today = date(2026, 11, 30)
        with patch("portal.billing_services.timezone.localdate", return_value=today):
            update_child_billing_plan(
                self.family,
                "Jordan Jacobs",
                "Monthly",
                amount="70.00",
                billing_type="Private pay",
                auto_charge=True,
                next_charge_date=today,
                charge_month_day=0,
            )
        charge = PortalLedgerEntry.objects.get(family=self.family, entry_type="charge")
        self.assertEqual(charge.date, today)
        self.assertEqual(charge.amount, Decimal("280.00"))
        self.assertEqual(
            charge.description,
            "December - Monthly Charge - CC WK 13, 14, 15, 16",
        )

    def test_december_is_four_weeks_not_five(self):
        december = numbered_weeks_for_month(2026, 12)
        self.assertEqual([week.week_number for week in december], [13, 14, 15, 16])
        self.assertEqual(len(december), 4)
        january = numbered_weeks_for_month(2027, 1)
        self.assertEqual(january[0].week_start, date(2026, 12, 28))
        details = monthly_charge_details(Decimal("70.00"), date(2026, 12, 9))
        self.assertEqual(details["week_count"], 4)
        self.assertEqual(details["amount"], Decimal("280.00"))

    def test_october_still_has_five_week_billing(self):
        details = monthly_charge_details(Decimal("70.00"), date(2026, 10, 9))
        self.assertEqual(details["week_count"], 5)
        self.assertEqual(details["week_numbers"], [4, 5, 6, 7, 8])
        self.assertEqual(details["amount"], Decimal("350.00"))
        self.assertEqual(
            details["charge_name"],
            "October - Monthly Charge - CC WK 4, 5, 6, 7, 8",
        )

    def test_year_end_last_day_posts_january(self):
        self.assertEqual(billing_month_date_for_charge(date(2026, 12, 31)), date(2027, 1, 1))
        details = monthly_charge_details(Decimal("70.00"), date(2026, 12, 31))
        self.assertEqual(details["month_date"], date(2027, 1, 1))
        self.assertIn("January", details["charge_name"])
        self.assertGreaterEqual(details["week_count"], 1)
        self.assertIn(17, details["week_numbers"])

    def test_preview_matches_posted_december_amount(self):
        details = monthly_charge_details(Decimal("70.00"), date(2026, 11, 30))
        today = date(2026, 11, 30)
        with patch("portal.billing_services.timezone.localdate", return_value=today):
            update_child_billing_plan(
                self.family,
                "Jordan Jacobs",
                "Monthly",
                amount="70.00",
                billing_type="Private pay",
                auto_charge=True,
                next_charge_date=today,
                charge_month_day=0,
            )
        charge = PortalLedgerEntry.objects.get(family=self.family, entry_type="charge")
        self.assertEqual(charge.amount, details["amount"])
        self.assertEqual(charge.description, details["charge_name"])


class FourCsDecemberMonthlyCopayTests(TestCase):
    def setUp(self):
        _start_program()
        self.unit = PortalUnit.objects.create(slug="school-18", name="School 18", is_active=True)
        self.family = PortalFamily.objects.create(
            unit=self.unit, slug="rivera", name="Rivera", billing_type="4Cs", status="Active"
        )
        self.child = PortalChild.objects.create(
            family=self.family, name="Ada Rivera", is_active=True, billing_plan="Monthly"
        )
        self.profile = save_agency_member(
            self.unit,
            "rivera",
            "Ada Rivera",
            "Passaic County 4Cs",
            auth_start=date(2026, 11, 30),
            auth_end=date(2027, 1, 8),
            daily_copay="5.30",
            daily_agency_rate="22.00",
        )

    def test_december_4cs_monthly_is_four_weeks(self):
        periods = parent_charge_periods(self.profile, "Monthly")
        december = next(period for period in periods if period.get("month_label", "").startswith("December"))
        self.assertEqual(december["week_count"], 4)
        self.assertEqual(december["week_numbers"], [13, 14, 15, 16])
        self.assertEqual(december["amount"], Decimal("106.00"))
        self.assertEqual(
            december["label"],
            "December - 4Cs Copay Monthly Charge - CC WK 13, 14, 15, 16",
        )
        today = date(2026, 11, 30)
        with patch("portal.billing_services.timezone.localdate", return_value=today):
            _child, posted = update_child_billing_plan(
                self.family,
                "Ada Rivera",
                "Monthly",
                billing_type="4Cs",
                auto_charge=True,
                next_charge_date=today,
            )
        self.assertEqual(len(posted), 1)
        charge = PortalLedgerEntry.objects.get(family=self.family, entry_type="charge")
        self.assertEqual(charge.amount, Decimal("106.00"))
        self.assertEqual(
            charge.description,
            "December - 4Cs Copay Monthly Charge - CC WK 13, 14, 15, 16",
        )

    def test_zero_copay_week_is_preserved(self):
        week = self.profile.contract_weeks.get(week_start=date(2026, 12, 14))
        week.parent_amount = Decimal("0.00")
        week.parent_overridden = True
        week.save()
        periods = parent_charge_periods(self.profile, "Monthly")
        december = next(period for period in periods if period.get("month_label", "").startswith("December"))
        self.assertEqual(december["week_count"], 4)
        self.assertEqual(december["amount"], Decimal("79.50"))


class BiweeklyBeforecareScholarshipTests(TestCase):
    def setUp(self):
        _start_program()
        self.unit = PortalUnit.objects.create(slug="school-18", name="School 18", is_active=True)
        self.family = PortalFamily.objects.create(
            unit=self.unit, slug="jacobs", name="Jacobs", billing_type="Private pay", status="Active"
        )
        self.child = PortalChild.objects.create(
            family=self.family, name="Jordan Jacobs", is_active=True, billing_plan="Weekly"
        )
        self.fund = save_scholarship_fund({"name": "YEA General Scholarship"})

    def test_biweekly_thursday_covers_next_two_service_weeks(self):
        today = date(2026, 12, 10)
        with patch("portal.billing_services.timezone.localdate", return_value=today):
            update_child_billing_plan(
                self.family,
                "Jordan Jacobs",
                "Bi-weekly",
                amount="140.00",
                billing_type="Private pay",
                auto_charge=True,
                next_charge_date=today,
                charge_weekday=3,
            )
        charge = PortalLedgerEntry.objects.get(family=self.family, entry_type="charge")
        self.assertEqual(charge.amount, Decimal("140.00"))
        self.assertEqual(
            charge.description,
            "CC WK 15 & 16 - Bi-Weekly Charge - for (12/14/2026 - 12/18/2026) "
            "and (12/21/2026 - 12/25/2026)",
        )

    def test_beforecare_and_aftercare_post_separately(self):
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
        charges = list(
            PortalLedgerEntry.objects.filter(family=self.family, entry_type="charge").order_by("pk")
        )
        self.assertEqual(len(charges), 2)
        amounts = sorted(charge.amount for charge in charges)
        self.assertEqual(amounts, [Decimal("20.00"), Decimal("70.00")])
        for charge in charges:
            self.assertIn("CC WK 15", charge.description)
            self.assertIn("12/14/2026", charge.description)
        self.assertEqual(PortalChildBillingPlan.objects.filter(child=self.child).count(), 2)

    def test_scholarship_reduces_family_pays_on_monthly_charge(self):
        today = date(2026, 11, 30)
        with patch("portal.billing_services.timezone.localdate", return_value=today):
            update_child_billing_plan(
                self.family,
                "Jordan Jacobs",
                "Monthly",
                amount="70.00",
                billing_type="Private pay",
                auto_charge=True,
                next_charge_date=today,
                charge_month_day=0,
                scholarship_fund_id=self.fund.pk,
                scholarship_full_rate="70.00",
                scholarship_parent_amount="50.00",
            )
        types = list(
            PortalLedgerEntry.objects.filter(family=self.family).values_list("entry_type", "amount")
        )
        self.assertIn(("charge", Decimal("280.00")), types)
        self.assertIn(("discount", Decimal("-80.00")), types)
        charge = PortalLedgerEntry.objects.get(family=self.family, entry_type="charge")
        self.assertEqual(
            charge.description,
            monthly_charge_name(date(2026, 12, 1), [13, 14, 15, 16]),
        )


class DuplicatePreventionAndSchedulerTests(TestCase):
    def setUp(self):
        _start_program()
        self.unit = PortalUnit.objects.create(slug="school-18", name="School 18", is_active=True)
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
            charge_weekday=3,
        )

    def test_repeated_scheduler_does_not_duplicate(self):
        first = run_due_plan_charges(today=date(2026, 12, 10), child=self.child)
        self.assertEqual(len(first), 1)
        second = run_due_plan_charges(today=date(2026, 12, 10), child=self.child)
        self.assertEqual(second, [])
        self.assertEqual(
            PortalLedgerEntry.objects.filter(family=self.family, entry_type="charge").count(),
            1,
        )
        call_command("run_scheduled_plan_charges", "--dry-run")
        self.assertEqual(
            PortalLedgerEntry.objects.filter(family=self.family, entry_type="charge").count(),
            1,
        )

    def test_existing_manual_payment_is_left_alone(self):
        PortalLedgerEntry.objects.create(
            family=self.family,
            child_name=self.child.name,
            entry_type="payment",
            amount=Decimal("70.00"),
            description="Check 1044",
            date=date(2026, 12, 1),
            is_manual=True,
        )
        run_due_plan_charges(today=date(2026, 12, 10), child=self.child)
        payment = PortalLedgerEntry.objects.get(family=self.family, entry_type="payment")
        self.assertEqual(payment.description, "Check 1044")
        self.assertEqual(payment.amount, Decimal("70.00"))
        self.assertTrue(payment.is_manual)


@override_settings(PORTAL_PREVIEW_MODE=False)
class RestrictedAiGetDoesNotPostChargesTests(TestCase):
    def setUp(self):
        _start_program()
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
        self.ai_user = get_user_model().objects.get(username="admin:yea-ai")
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
            charge_weekday=3,
        )

    def _login(self, user, area="admin"):
        self.client.force_login(user)
        session = self.client.session
        session[PORTAL_AUTH_SESSION_KEY] = area
        session.save()

    def test_ai_get_family_billing_and_member_billing_do_not_post(self):
        self._login(self.ai_user)
        with patch("portal.billing_services.timezone.localdate", return_value=date(2026, 12, 10)):
            billing = self.client.get(
                reverse("portal_admin_family_billing", kwargs={"family_slug": self.family.slug})
            )
            member_billing = self.client.get(
                reverse("portal_admin_page", kwargs={"page": "member-billing"})
            )
            calendar_page = self.client.get(
                reverse("portal_admin_page", kwargs={"page": "program-calendar"})
            )
        self.assertEqual(billing.status_code, 200)
        self.assertEqual(member_billing.status_code, 200)
        self.assertEqual(calendar_page.status_code, 200)
        self.assertFalse(PortalLedgerEntry.objects.filter(family=self.family).exists())
        self.child.refresh_from_db()
        self.assertIsNone(self.child.last_auto_charge_date)
        self.assertEqual(self.child.next_charge_date, date(2026, 12, 10))

    def test_ai_cannot_post_due_charges(self):
        self._login(self.ai_user)
        response = self.client.post(reverse("portal_admin_post_due_plan_charges"))
        self.assertEqual(response.status_code, 403)
        self.assertFalse(PortalLedgerEntry.objects.filter(family=self.family).exists())

    def test_admin_get_does_not_post_but_authorized_post_does(self):
        self._login(self.admin_user)
        with patch("portal.billing_services.timezone.localdate", return_value=date(2026, 12, 10)):
            page = self.client.get(reverse("portal_admin_page", kwargs={"page": "member-billing"}))
        self.assertEqual(page.status_code, 200)
        self.assertFalse(PortalLedgerEntry.objects.filter(family=self.family).exists())
        self.assertContains(page, "Post due charges")
        with patch("portal.billing_services.timezone.localdate", return_value=date(2026, 12, 10)):
            posted = self.client.post(reverse("portal_admin_post_due_plan_charges"))
        self.assertEqual(posted.status_code, 302)
        self.assertEqual(
            PortalLedgerEntry.objects.filter(family=self.family, entry_type="charge").count(),
            1,
        )

    def test_management_command_still_posts(self):
        with patch("portal.billing_services.timezone.localdate", return_value=date(2026, 12, 10)):
            call_command("run_scheduled_plan_charges")
        self.assertEqual(
            PortalLedgerEntry.objects.filter(family=self.family, entry_type="charge").count(),
            1,
        )
        self.assertEqual(due_plan_charge_children(today=date(2026, 12, 10)), [])
