"""Weekend, week-boundary, and month/year coverage for weekly vs daily sheets.

Does not freeze the suite clock. Uses explicit service dates plus the real
clock date so Saturday CI still exercises weekend execution.
"""

from datetime import time

from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from enrollment.models import EnrollmentApplication
from portal.models import (
    AttendanceRecord,
    PortalChild,
    PortalFamily,
    PortalProgram,
    PortalStaffAccount,
    PortalUnit,
)
from portal.staff_auth import PORTAL_AUTH_SESSION_KEY
from portal.staff_services import daily_attendance_report_data, weekly_attendance_report_data
from portal.tests.attendance_date_fixtures import (
    FRIDAY,
    MONDAY,
    MONTH_END_THURSDAY,
    NEXT_MONDAY,
    SATURDAY,
    SUNDAY,
    YEAR_START_FRIDAY,
    YEAR_START_SATURDAY,
    weekday_column_index,
    weekday_service_date,
    weekdays_of,
)


def _make_app(family, child, *, program="after_school"):
    first, _, last = child.name.partition(" ")
    return EnrollmentApplication.objects.create(
        program=program,
        program_location="school_18",
        family_name=family.name,
        primary_email=f"{family.slug}@example.com",
        home_address="1 Main St",
        primary_first_name="Pat",
        primary_last_name=family.name,
        primary_gender="female",
        primary_language="english",
        primary_relationship="mother",
        primary_phone="555-0100",
        primary_phone_type="cell",
        primary_text_subscription="yes",
        primary_email_subscription="yes",
        primary_email_address=f"{family.slug}@example.com",
        primary_authorized_pickup="yes",
        student_first_name=first,
        student_last_name=last or family.name,
        student_gender="female",
        student_dob=MONDAY.replace(year=2016),
        student_language="english",
        student_ethnicity="unknown",
        student_race="unknown",
        student_grade="3",
        student_school=child.school or "Lincoln Elementary",
        health_statement="good_health",
        membership_fee_agreed="no",
        payment_method="private_pay",
        payment_plan="weekly",
        payment_plan_signature="Pat",
        payment_plan_signed_date=MONDAY.replace(month=8, day=1),
        status="approved",
        is_active=True,
        portal_family=family,
    )


class AttendanceWeekendAndBoundaryTests(TestCase):
    def setUp(self):
        self.unit = PortalUnit.objects.create(slug="school-18", name="School 18", is_active=True)
        self.program = PortalProgram.objects.create(
            unit=self.unit,
            name="After-School 2026–27",
            start_time=time(15, 0),
            end_time=time(18, 0),
            is_active=True,
        )
        self.family = PortalFamily.objects.create(unit=self.unit, slug="jacobs", name="Jacobs")
        self.child = PortalChild.objects.create(
            family=self.family,
            name="Sam Jacobs",
            grade="3rd",
            school="Lincoln Elementary",
            is_active=True,
        )
        _make_app(self.family, self.child, program="after_school")
        _make_app(self.family, self.child, program="before_care")
        User = get_user_model()
        self.staff_user = User.objects.create_user(username="staff:bounds", password="StaffPass123!")
        PortalStaffAccount.objects.create(
            user=self.staff_user,
            unit=self.unit,
            display_name="Boundary Staff",
            role="Unit director",
            is_active=True,
        )

    def _login(self):
        self.client.force_login(self.staff_user)
        session = self.client.session
        session[PORTAL_AUTH_SESSION_KEY] = "staff"
        session.save()

    def _present(self, day, care=AttendanceRecord.CARE_AFTER):
        return AttendanceRecord.objects.create(
            child=self.child,
            program=self.program,
            date=day,
            status=AttendanceRecord.STATUS_PRESENT,
            care=care,
        )

    def test_each_weekday_lands_in_its_weekly_column(self):
        for day in weekdays_of(MONDAY):
            AttendanceRecord.objects.filter(child=self.child).delete()
            self._present(day)
            sheet = weekly_attendance_report_data(self.unit, self.program, day)
            idx = weekday_column_index(day)
            row = next(item for item in sheet["weekly_rows"] if item["child"] == "Sam Jacobs")
            self.assertTrue(row["days"][idx], day.isoformat())
            self.assertEqual(sum(1 for mark in row["days"] if mark), 1)
            self.assertEqual(sheet["day_present_counts"][idx], 1)

    def test_saturday_record_is_on_daily_sheet_not_weekly_grid(self):
        self._present(SATURDAY)
        weekly = weekly_attendance_report_data(self.unit, self.program, SATURDAY)
        row = next(item for item in weekly["weekly_rows"] if item["child"] == "Sam Jacobs")
        self.assertEqual(weekdays_of(SATURDAY)[0], MONDAY)
        self.assertEqual(weekdays_of(SATURDAY)[4], FRIDAY)
        self.assertEqual(
            [column["iso"] for column in weekly["week_days"]],
            [day.isoformat() for day in weekdays_of(SATURDAY)],
        )
        self.assertEqual(row["days"], [False, False, False, False, False])
        self.assertEqual(weekly["day_present_counts"], [0, 0, 0, 0, 0])

        daily = daily_attendance_report_data(self.unit, self.program, SATURDAY)
        daily_row = next(item for item in daily["daily_rows"] if item["child"] == "Sam Jacobs")
        self.assertTrue(daily_row["present"])
        self.assertEqual(daily["present_count"], 1)

    def test_sunday_record_is_on_daily_sheet_not_weekly_grid(self):
        self._present(SUNDAY)
        weekly = weekly_attendance_report_data(self.unit, self.program, SUNDAY)
        row = next(item for item in weekly["weekly_rows"] if item["child"] == "Sam Jacobs")
        self.assertEqual(row["days"], [False, False, False, False, False])
        daily = daily_attendance_report_data(self.unit, self.program, SUNDAY)
        daily_row = next(item for item in daily["daily_rows"] if item["child"] == "Sam Jacobs")
        self.assertTrue(daily_row["present"])

    def test_weekend_clock_still_prints_current_week_friday_mark(self):
        """CI on Saturday/Sunday must still see weekday marks for that week."""
        clock = timezone.localdate()
        service = weekday_service_date(clock)
        self._present(service)
        weekly = weekly_attendance_report_data(self.unit, self.program, clock)
        row = next(item for item in weekly["weekly_rows"] if item["child"] == "Sam Jacobs")
        idx = weekday_column_index(service)
        self.assertTrue(row["days"][idx])
        self.assertEqual(weekly["week_days"][idx]["iso"], service.isoformat())

    def test_next_monday_is_a_new_week(self):
        self._present(FRIDAY)
        this_week = weekly_attendance_report_data(self.unit, self.program, FRIDAY)
        next_week = weekly_attendance_report_data(self.unit, self.program, NEXT_MONDAY)
        this_row = next(item for item in this_week["weekly_rows"] if item["child"] == "Sam Jacobs")
        next_row = next(item for item in next_week["weekly_rows"] if item["child"] == "Sam Jacobs")
        self.assertTrue(this_row["days"][4])
        self.assertEqual(next_row["days"], [False, False, False, False, False])
        self.assertEqual(this_week["week_days"][0]["iso"], MONDAY.isoformat())
        self.assertEqual(next_week["week_days"][0]["iso"], NEXT_MONDAY.isoformat())

    def test_month_and_year_boundary_week_includes_jan_1(self):
        self._present(MONTH_END_THURSDAY)
        self._present(YEAR_START_FRIDAY)
        sheet = weekly_attendance_report_data(self.unit, self.program, MONTH_END_THURSDAY)
        row = next(item for item in sheet["weekly_rows"] if item["child"] == "Sam Jacobs")
        self.assertEqual(sheet["week_days"][3]["iso"], MONTH_END_THURSDAY.isoformat())
        self.assertEqual(sheet["week_days"][4]["iso"], YEAR_START_FRIDAY.isoformat())
        self.assertTrue(row["days"][3])
        self.assertTrue(row["days"][4])
        self.assertEqual(sheet["day_present_counts"][3], 1)
        self.assertEqual(sheet["day_present_counts"][4], 1)

        saturday_year = weekly_attendance_report_data(self.unit, self.program, YEAR_START_SATURDAY)
        sat_row = next(item for item in saturday_year["weekly_rows"] if item["child"] == "Sam Jacobs")
        self.assertTrue(sat_row["days"][3])
        self.assertTrue(sat_row["days"][4])

    def test_before_and_after_care_stay_independent_on_friday(self):
        self._present(FRIDAY, care=AttendanceRecord.CARE_BEFORE)
        before_sheet = weekly_attendance_report_data(
            self.unit, self.program, FRIDAY, filters={"care": "before"}
        )
        after_sheet = weekly_attendance_report_data(
            self.unit, self.program, FRIDAY, filters={"care": "after"}
        )
        idx = weekday_column_index(FRIDAY)
        before_row = next(item for item in before_sheet["weekly_rows"] if item["child"] == "Sam Jacobs")
        after_row = next(item for item in after_sheet["weekly_rows"] if item["child"] == "Sam Jacobs")
        self.assertTrue(before_row["days"][idx])
        self.assertFalse(after_row["days"][idx])

    @override_settings(PORTAL_PREVIEW_MODE=False)
    def test_weekend_query_csv_and_print_keep_friday_totals(self):
        self._present(FRIDAY)
        self._login()
        page = self.client.get(
            reverse("portal_staff_weekly_attendance_report"),
            {"date": SATURDAY.isoformat()},
        )
        self.assertEqual(page.status_code, 200)
        self.assertContains(page, "Sam Jacobs")
        self.assertContains(page, "portal-attendance-check")
        self.assertContains(page, "Dec 18")
        csv_page = self.client.get(
            reverse("portal_staff_weekly_attendance_report"),
            {"date": SATURDAY.isoformat(), "format": "csv"},
        )
        body = csv_page.content.decode()
        self.assertIn("Kids present", body)
        self.assertIn("Sam Jacobs", body)
        self.assertIn("Fri Dec 18 (1 present)", body)
        self.assertNotIn("Sat Dec 19", body)
