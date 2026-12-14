from datetime import date, timedelta
from decimal import Decimal
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from django.urls import reverse

from portal.agency_services import save_agency_member
from portal.agency_weeks import get_program_calendar, sync_program_months, sync_program_weeks
from portal.billing_preview import (
    build_billing_exceptions,
    build_recurring_billing_preview,
    operational_billing_snapshot,
    paginate_rows,
)
from portal.billing_scheduler import preview_scheduled_billing
from portal.billing_services import (
    get_scheduled_plan_charges,
    preview_due_plan_charges,
    update_child_billing_plan,
)
from portal.models import (
    PortalAgencyProfile,
    PortalChild,
    PortalChildBillingPlan,
    PortalFamily,
    PortalLedgerEntry,
    PortalParentAccount,
    PortalStaffAccount,
    PortalUnit,
)
from portal.staff_auth import PORTAL_AUTH_SESSION_KEY


def _start_program(start=date(2026, 9, 1)):
    calendar = get_program_calendar()
    calendar.program_start = start
    calendar.days_off = []
    calendar.half_days = []
    calendar.save()
    sync_program_weeks(calendar)
    sync_program_months(calendar)
    return calendar


@override_settings(PORTAL_PREVIEW_MODE=False)
class RecurringBillingPreviewTests(TestCase):
    def setUp(self):
        _start_program()
        User = get_user_model()
        self.today = date(2026, 12, 10)
        self.unit = PortalUnit.objects.create(slug="school-18", name="School 18", is_active=True)
        self.family = PortalFamily.objects.create(
            unit=self.unit,
            slug="jacobs",
            name="Jacobs",
            billing_type="Private pay",
            status="Active",
        )
        self.weekly = self._make_child(
            "Jordan Jacobs",
            "Weekly",
            "70.00",
            next_charge_date=self.today,
            description="After-care",
            program_key="after_school",
        )
        with patch("portal.billing_services.timezone.localdate", return_value=self.today):
            update_child_billing_plan(
                self.family,
                "Jordan Jacobs",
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
        self.biweekly_family = PortalFamily.objects.create(
            unit=self.unit, slug="rivera", name="Rivera", billing_type="Private pay", status="Active"
        )
        self.biweekly = self._make_child(
            "Ada Rivera",
            "Biweekly",
            "80.00",
            family=self.biweekly_family,
            next_charge_date=self.today,
            description="After-care",
            program_key="after_school",
        )
        self.monthly_family = PortalFamily.objects.create(
            unit=self.unit, slug="chen", name="Chen", billing_type="Private pay", status="Active"
        )
        self.monthly = self._make_child(
            "Mei Chen",
            "Monthly",
            "50.00",
            family=self.monthly_family,
            next_charge_date=self.today,
            description="After-care",
            program_key="after_school",
            month_day=0,
        )
        self.future_family = PortalFamily.objects.create(
            unit=self.unit, slug="nguyen", name="Nguyen", billing_type="Private pay", status="Active"
        )
        self.future = self._make_child(
            "Lee Nguyen",
            "Weekly",
            "40.00",
            family=self.future_family,
            next_charge_date=self.today + timedelta(days=7),
            description="After-care",
            program_key="after_school",
        )
        self.fourcs_family = PortalFamily.objects.create(
            unit=self.unit, slug="diaz", name="Diaz", billing_type="4Cs", status="Active"
        )
        self.zero = self._make_child(
            "Cam Diaz",
            "Weekly",
            "26.50",
            family=self.fourcs_family,
            billing_type="4Cs",
            next_charge_date=self.today,
            description="After-care",
            program_key="after_school",
        )
        with patch("portal.billing_services.timezone.localdate", return_value=self.today):
            save_agency_member(
                self.unit,
                "diaz",
                "Cam Diaz",
                "Passaic County 4Cs",
                auth_start=date(2026, 12, 1),
                auth_end=date(2026, 12, 31),
                weekly_copay="0.00",
                weekly_copay_overridden=True,
                daily_agency_rate="22.00",
            )
        self.zero.refresh_from_db()
        self.zero.billing_amount = Decimal("0.00")
        self.zero.auto_charge = True
        self.zero.next_charge_date = self.today
        self.zero.last_auto_charge_date = None
        self.zero.save()
        PortalChildBillingPlan.objects.filter(child=self.zero).update(
            billing_amount=Decimal("0.00"),
            weekly_rate=Decimal("0.00"),
            billing_kind="4cs",
            auto_charge=True,
            next_charge_date=self.today,
            last_auto_charge_date=None,
        )
        self.admin = User.objects.create_user(username="staff:yeaadmin", password="AdminPass123")
        PortalStaffAccount.objects.create(
            user=self.admin,
            unit=self.unit,
            display_name="Portal Admin",
            role="Portal admin",
            all_units_access=True,
            is_active=True,
        )
        self.staff = User.objects.create_user(username="staff:unitstaff", password="StaffPass123")
        PortalStaffAccount.objects.create(
            user=self.staff,
            unit=self.unit,
            display_name="Unit Staff",
            role="Unit staff",
            all_units_access=False,
            is_active=True,
        )
        self.parent_user = User.objects.create_user(username="parent:jacobs", password="ParentPass123")
        PortalParentAccount.objects.create(user=self.parent_user, family=self.family)

    def _make_child(
        self,
        name,
        plan,
        amount,
        *,
        family=None,
        billing_type="Private pay",
        next_charge_date=None,
        description="After-care",
        program_key="after_school",
        month_day=None,
    ):
        family = family or self.family
        child = PortalChild.objects.create(
            family=family,
            name=name,
            school="School 18",
            is_active=True,
            billing_plan=plan,
            billing_amount=Decimal(amount),
            auto_charge=True,
            next_charge_date=next_charge_date,
            charge_weekday=None if month_day is not None else 3,
            charge_month_day=month_day,
        )
        with patch("portal.billing_services.timezone.localdate", return_value=self.today):
            update_child_billing_plan(
                family,
                name,
                plan,
                amount=amount,
                billing_type=billing_type,
                auto_charge=True,
                next_charge_date=next_charge_date,
                charge_weekday=None if month_day is not None else 3,
                charge_month_day=month_day,
                description=description,
                program_key=program_key,
                skip_due_post=True,
            )
        child.refresh_from_db()
        child.auto_charge = True
        child.next_charge_date = next_charge_date
        child.last_auto_charge_date = None
        child.save(update_fields=["auto_charge", "next_charge_date", "last_auto_charge_date"])
        PortalChildBillingPlan.objects.filter(child=child).update(
            auto_charge=True,
            next_charge_date=next_charge_date,
            last_auto_charge_date=None,
        )
        return child

    def _login(self, user, area="admin"):
        self.client.force_login(user)
        session = self.client.session
        session[PORTAL_AUTH_SESSION_KEY] = area
        session.save()

    def test_weekly_biweekly_monthly_and_additional_plans_are_included(self):
        result = build_recurring_billing_preview(today=self.today, mode="command")
        names = {(row["family"], row["child"], row["cadence_key"], row["plan_role"]) for row in result["rows"]}
        self.assertTrue(any(row[1] == "Jordan Jacobs" and row[2] == "weekly" and row[3] == "primary" for row in names), names)
        self.assertTrue(any(row[1] == "Jordan Jacobs" and row[3] == "additional" for row in names), names)
        self.assertTrue(any(row[1] == "Ada Rivera" and row[2] == "biweekly" for row in names), names)
        self.assertTrue(any(row[1] == "Mei Chen" and row[2] == "monthly" for row in names), names)
        self.assertGreaterEqual(result["totals"]["weekly_count"], 2)
        self.assertGreaterEqual(result["totals"]["biweekly_count"], 1)
        self.assertGreaterEqual(result["totals"]["monthly_count"], 1)

    def test_distinguishes_due_from_future_scheduled(self):
        result = build_recurring_billing_preview(today=self.today, mode="command")
        due_names = {row["child"] for row in result["rows"] if row["due_kind"] == "due"}
        future_names = {row["child"] for row in result["rows"] if row["due_kind"] == "future"}
        self.assertIn("Jordan Jacobs", due_names)
        self.assertIn("Lee Nguyen", future_names)
        self.assertNotIn("Lee Nguyen", due_names)

    def test_zero_dollar_4cs_copay_is_legitimate_not_a_missing_plan(self):
        result = build_recurring_billing_preview(today=self.today, mode="command")
        zero_rows = [row for row in result["rows"] if row["child"] == "Cam Diaz"]
        self.assertTrue(zero_rows)
        self.assertTrue(any(row["status"] == "zero_copay" for row in zero_rows), zero_rows)
        exceptions = build_billing_exceptions(today=self.today)
        zero_exceptions = [row for row in exceptions["rows"] if row["child"] == "Cam Diaz"]
        self.assertTrue(any(row["kind"] == "zero_copay" for row in zero_exceptions), zero_exceptions)
        self.assertFalse(any(row["kind"] == "no_plan" for row in zero_exceptions), zero_exceptions)

    def test_preview_matches_execution_mode_limits(self):
        stale = self.today - timedelta(days=20)
        self.weekly.next_charge_date = stale
        self.weekly.last_auto_charge_date = None
        self.weekly.save(update_fields=["next_charge_date", "last_auto_charge_date"])
        PortalChildBillingPlan.objects.filter(child=self.weekly, sort_order=1).update(
            next_charge_date=stale, last_auto_charge_date=None
        )
        command = build_recurring_billing_preview(today=self.today, mode="command")
        scheduler = build_recurring_billing_preview(today=self.today, mode="scheduler")
        command_due = preview_due_plan_charges(today=self.today, source="command")
        scheduler_due = preview_due_plan_charges(today=self.today, source="scheduler")
        command_jordan = [row for row in command["preview_items"] if row.get("child") == "Jordan Jacobs"]
        scheduler_jordan = [row for row in scheduler["preview_items"] if row.get("child") == "Jordan Jacobs"]
        self.assertEqual(len(command_jordan), len([row for row in command_due if row.get("child") == "Jordan Jacobs"]))
        self.assertEqual(len(scheduler_jordan), len([row for row in scheduler_due if row.get("child") == "Jordan Jacobs"]))
        self.assertTrue(
            any("overdue" in (row.get("reason") or "").lower() for row in scheduler_jordan),
            scheduler_jordan,
        )
        self.assertGreaterEqual(len(command_jordan), 1)
        self.assertNotEqual(
            [row.get("status") for row in command_jordan],
            [row.get("status") for row in scheduler_jordan],
        )

    def test_preview_does_not_change_operational_records(self):
        before = operational_billing_snapshot()
        build_recurring_billing_preview(today=self.today, mode="command")
        build_recurring_billing_preview(today=self.today, mode="scheduler")
        build_billing_exceptions(today=self.today)
        self.assertEqual(operational_billing_snapshot(), before)

    def test_pagination_does_not_silently_omit_plans(self):
        extra_family = PortalFamily.objects.create(
            unit=self.unit, slug="page-family", name="Pager", billing_type="Private pay", status="Active"
        )
        for index in range(50):
            self._make_child(
                f"Child {index:02d}",
                "Weekly",
                "15.00",
                family=extra_family,
                next_charge_date=self.today + timedelta(days=14),
                description="After-care",
            )
        page_one = build_recurring_billing_preview(today=self.today, mode="command", page=1, page_size=10)
        page_two = build_recurring_billing_preview(today=self.today, mode="command", page=2, page_size=10)
        self.assertGreater(page_one["page"]["total"], 50)
        self.assertEqual(page_one["page"]["truncated"], False)
        self.assertEqual(len(page_one["rows"]), 10)
        self.assertEqual(len(page_two["rows"]), 10)
        self.assertNotEqual(
            [(row["child"], row["program_label"], row["next_charge_date"]) for row in page_one["rows"]],
            [(row["child"], row["program_label"], row["next_charge_date"]) for row in page_two["rows"]],
        )
        scheduled = get_scheduled_plan_charges()
        self.assertGreater(len(scheduled), 50)
        paged = paginate_rows(scheduled, 1, page_size=25)
        self.assertEqual(paged["truncated"], False)
        self.assertEqual(paged["total"], len(scheduled))
        self.assertEqual(len(paged["rows"]) + (paged["total"] - 25 if paged["total"] > 25 else 0), paged["total"])

    def test_admin_page_shows_recurring_preview_not_bulk_preview(self):
        self._login(self.admin)
        with patch("portal.billing_services.timezone.localdate", return_value=self.today):
            page = self.client.get(
                reverse("portal_admin_page", kwargs={"page": "member-billing"}),
                {"recurring": "1", "rb_mode": "command"},
            )
        self.assertEqual(page.status_code, 200)
        self.assertContains(page, "Recurring billing preview")
        self.assertContains(page, "not</strong> the manual bulk charge preview")
        self.assertContains(page, "Manual due-charge execution")
        self.assertContains(page, "Jordan Jacobs")
        self.assertContains(page, "Ada Rivera")
        self.assertContains(page, "Mei Chen")
        self.assertContains(page, "Currently due")
        self.assertContains(page, "Future scheduled")
        self.assertContains(page, "Post bulk charges")
        self.assertNotContains(page, "charge(s) ready to post")
        self.assertContains(page, "Post all due recurring charges now")
        html = page.content.decode()
        self.assertIn("/portal/admin/member-billing/post-due/", html)
        self.assertIn("confirm(", html)
        self.assertContains(page, "Preview scheduled recurring billing")
        self.assertNotContains(page, "portal-table-hscroll")
        self.assertNotContains(page, "portal-table--freeze-first")

    def test_exceptions_view_covers_missing_auto_overdue_auth_and_exclusions(self):
        missing = PortalChild.objects.create(
            family=self.family,
            name="No Plan Kid",
            school="School 18",
            is_active=True,
            billing_plan="",
            billing_amount=None,
            auto_charge=False,
        )
        auto_off = self._make_child(
            "Auto Off",
            "Weekly",
            "30.00",
            family=PortalFamily.objects.create(
                unit=self.unit, slug="auto-off", name="AutoOff", billing_type="Private pay", status="Active"
            ),
            next_charge_date=self.today,
        )
        auto_off.auto_charge = False
        auto_off.save(update_fields=["auto_charge"])
        PortalChildBillingPlan.objects.filter(child=auto_off).update(auto_charge=False)
        missing_date = self._make_child(
            "No Date",
            "Weekly",
            "30.00",
            family=PortalFamily.objects.create(
                unit=self.unit, slug="no-date", name="NoDate", billing_type="Private pay", status="Active"
            ),
            next_charge_date=self.today,
        )
        missing_date.next_charge_date = None
        missing_date.save(update_fields=["next_charge_date"])
        PortalChildBillingPlan.objects.filter(child=missing_date).update(next_charge_date=None)
        withdrawn = self._make_child(
            "Gone Kid",
            "Weekly",
            "30.00",
            family=PortalFamily.objects.create(
                unit=self.unit, slug="gone", name="Gone", billing_type="Private pay", status="Active"
            ),
            next_charge_date=self.today,
        )
        withdrawn.is_active = False
        withdrawn.billing_cleared = True
        withdrawn.save(update_fields=["is_active", "billing_cleared"])
        suspended_family = PortalFamily.objects.create(
            unit=self.unit, slug="paused", name="Paused", billing_type="Private pay", status="Active", is_suspended=True
        )
        self._make_child(
            "Paused Kid",
            "Weekly",
            "30.00",
            family=suspended_family,
            next_charge_date=self.today,
        )
        overdue = self._make_child(
            "Late Kid",
            "Weekly",
            "30.00",
            family=PortalFamily.objects.create(
                unit=self.unit, slug="late", name="Late", billing_type="Private pay", status="Active"
            ),
            next_charge_date=self.today - timedelta(days=14),
        )
        mismatch_family = PortalFamily.objects.create(
            unit=self.unit, slug="mismatch", name="Mismatch", billing_type="4Cs", status="Active"
        )
        mismatch = self._make_child(
            "Mismatch Kid",
            "Weekly",
            "26.50",
            family=mismatch_family,
            billing_type="4Cs",
            next_charge_date=self.today,
        )
        with patch("portal.billing_services.timezone.localdate", return_value=self.today):
            save_agency_member(
                self.unit,
                "mismatch",
                "Mismatch Kid",
                "Passaic County 4Cs",
                auth_start=date(2026, 12, 1),
                auth_end=date(2026, 12, 31),
                weekly_copay="0.00",
                weekly_copay_overridden=True,
                daily_agency_rate="22.00",
            )
        mismatch.refresh_from_db()
        mismatch.billing_amount = Decimal("26.50")
        mismatch.save(update_fields=["billing_amount"])
        PortalChildBillingPlan.objects.filter(child=mismatch).update(
            billing_amount=Decimal("26.50"), billing_kind="4cs"
        )
        exceptions = build_billing_exceptions(today=self.today)
        kinds = {(row["child"], row["kind"]) for row in exceptions["rows"]}
        self.assertIn(("No Plan Kid", "no_plan"), kinds)
        self.assertIn(("Auto Off", "auto_off"), kinds)
        self.assertIn(("No Date", "missing_next_date"), kinds)
        self.assertIn(("Gone Kid", "excluded_withdrawn"), kinds)
        self.assertIn(("Paused Kid", "excluded_suspended"), kinds)
        self.assertIn(("Mismatch Kid", "auth_plan_mismatch"), kinds)
        self.assertIn(("Late Kid", "overdue"), kinds)

        missing_auth_family = PortalFamily.objects.create(
            unit=self.unit, slug="no-auth", name="NoAuth", billing_type="4Cs", status="Active"
        )
        missing_auth = self._make_child(
            "No Auth Kid",
            "Weekly",
            "26.50",
            family=missing_auth_family,
            billing_type="4Cs",
            next_charge_date=self.today,
        )
        PortalChildBillingPlan.objects.filter(child=missing_auth).update(billing_kind="4cs")
        expired_family = PortalFamily.objects.create(
            unit=self.unit, slug="expired-auth", name="ExpiredAuth", billing_type="4Cs", status="Active"
        )
        expired = self._make_child(
            "Expired Auth Kid",
            "Weekly",
            "26.50",
            family=expired_family,
            billing_type="4Cs",
            next_charge_date=self.today,
        )
        PortalChildBillingPlan.objects.filter(child=expired).update(billing_kind="4cs")
        PortalAgencyProfile.objects.create(
            unit=self.unit,
            family=expired_family,
            child=expired,
            auth_number="EXP-1",
            auth_start=self.today - timedelta(days=40),
            auth_end=self.today - timedelta(days=1),
            weekly_copay=Decimal("10.00"),
        )
        exceptions = build_billing_exceptions(today=self.today)
        kinds = {(row["child"], row["kind"]) for row in exceptions["rows"]}
        self.assertIn(("No Auth Kid", "missing_4cs_auth"), kinds)
        self.assertIn(("Expired Auth Kid", "expired_4cs_auth"), kinds)
        self._login(self.admin)
        with patch("portal.billing_services.timezone.localdate", return_value=self.today):
            page = self.client.get(
                reverse("portal_admin_page", kwargs={"page": "member-billing"}),
                {"exceptions": "1"},
            )
        self.assertEqual(page.status_code, 200)
        self.assertContains(page, "Billing exceptions")
        self.assertContains(page, "No Plan Kid")
        self.assertContains(page, "Legitimate zero-dollar copay")
        self.assertContains(page, "zero-dollar copay")
        self.assertContains(page, missing.name)

    def test_mixed_funding_primary_and_additional_plans_are_included(self):
        mixed_family = PortalFamily.objects.create(
            unit=self.unit, slug="mixed", name="Mixed", billing_type="Mixed", status="Active"
        )
        mixed = self._make_child(
            "Sam Mixed",
            "Weekly",
            "70.00",
            family=mixed_family,
            next_charge_date=self.today,
            description="After-care",
            program_key="after_school",
        )
        with patch("portal.billing_services.timezone.localdate", return_value=self.today):
            update_child_billing_plan(
                mixed_family,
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
            save_agency_member(
                self.unit,
                "mixed",
                "Sam Mixed",
                "Passaic County 4Cs",
                auth_start=date(2026, 12, 1),
                auth_end=date(2026, 12, 31),
                weekly_copay="12.00",
                weekly_copay_overridden=True,
                daily_agency_rate="22.00",
            )
        result = build_recurring_billing_preview(today=self.today, mode="command")
        mixed_rows = [row for row in result["rows"] if row["child"] == "Sam Mixed"]
        types = {row["billing_type"] for row in mixed_rows}
        roles = {row["plan_role"] for row in mixed_rows}
        programs = {row["program_key"] for row in mixed_rows}
        self.assertGreaterEqual(len(mixed_rows), 2)
        self.assertIn("primary", roles)
        self.assertIn("additional", roles)
        self.assertTrue("Private pay" in types or "4Cs copay" in types, types)
        self.assertIn("4Cs copay", types)
        self.assertTrue("after_school" in programs or "before_care" in programs, programs)

    def test_ai_assistant_can_preview_but_cannot_post(self):
        ai_user = get_user_model().objects.create_user(
            username="admin:yea-ai-preview", password="AiPass123456"
        )
        PortalStaffAccount.objects.create(
            user=ai_user,
            unit=self.unit,
            display_name="YEA AI",
            role="AI administrative assistant",
            all_units_access=True,
            is_active=True,
            is_ai_account=True,
        )
        self._login(ai_user)
        before = operational_billing_snapshot()
        with patch("portal.billing_services.timezone.localdate", return_value=self.today):
            page = self.client.get(
                reverse("portal_admin_page", kwargs={"page": "member-billing"}),
                {"recurring": "1", "exceptions": "1"},
            )
            posted = self.client.post(reverse("portal_admin_post_due_plan_charges"))
        self.assertEqual(page.status_code, 200)
        self.assertContains(page, "Recurring billing preview")
        self.assertEqual(posted.status_code, 403)
        self.assertEqual(operational_billing_snapshot(), before)

    def test_unauthorized_accounts_cannot_open_admin_preview(self):
        url = reverse("portal_admin_page", kwargs={"page": "member-billing"})
        anonymous = self.client.get(url, {"recurring": "1"})
        self.assertEqual(anonymous.status_code, 302)
        self._login(self.parent_user, "parent")
        parent = self.client.get(url, {"recurring": "1"})
        self.assertEqual(parent.status_code, 302)
        self.assertNotIn("Jordan Jacobs", parent.content.decode())
        self._login(self.staff, "staff")
        staff = self.client.get(url, {"recurring": "1"})
        self.assertEqual(staff.status_code, 302)

    def test_opening_preview_never_posts_and_bulk_preview_still_works(self):
        self._login(self.admin)
        before = operational_billing_snapshot()
        with patch("portal.billing_services.timezone.localdate", return_value=self.today):
            recurring = self.client.get(
                reverse("portal_admin_page", kwargs={"page": "member-billing"}),
                {"recurring": "1", "exceptions": "1"},
            )
            bulk = self.client.get(
                reverse("portal_admin_page", kwargs={"page": "member-billing"}),
                {"preview": "1", "mode": "weekly_tuition"},
            )
        self.assertEqual(recurring.status_code, 200)
        self.assertEqual(bulk.status_code, 200)
        self.assertContains(bulk, "charge(s) ready to post")
        self.assertEqual(operational_billing_snapshot(), before)
        self.assertFalse(PortalLedgerEntry.objects.filter(family=self.family, is_manual=False).exists())

    def test_preview_helper_uses_preview_scheduled_billing(self):
        service = preview_scheduled_billing(today=self.today, trigger="command")
        page = build_recurring_billing_preview(today=self.today, mode="command")
        self.assertEqual(len(page["preview_items"]), len(service.items))
        self.assertEqual(page["trigger"], "command")
        self.assertTrue(page["is_preview"])
