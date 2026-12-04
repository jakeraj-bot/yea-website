from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from django.urls import reverse

from portal.models import PortalChild, PortalFamily, PortalStaffAccount, PortalUnit
from portal.staff_auth import PORTAL_AUTH_SESSION_KEY, staff_accessible_units


class StaffSkipsPlaceholderUnitTests(TestCase):
    def setUp(self):
        User = get_user_model()
        self.main = PortalUnit.objects.create(
            slug="main-location",
            name="Main location",
            is_active=True,
        )
        self.school_18 = PortalUnit.objects.create(
            slug="school-18",
            name="School 18",
            is_active=True,
        )
        self.school_26 = PortalUnit.objects.create(
            slug="school-26",
            name="School 26",
            is_active=True,
        )
        self.admin_user = User.objects.create_user(username="staff:portaladmin", password="AdminPass123")
        self.admin_account = PortalStaffAccount.objects.create(
            user=self.admin_user,
            unit=self.main,
            display_name="Portal Admin",
            role="Portal admin",
            all_units_access=True,
            is_active=True,
        )
        family = PortalFamily.objects.create(
            unit=self.school_18,
            slug="jacobs",
            name="Jacobs",
            primary_contact="Jordan Jacobs",
            status="Active",
        )
        PortalChild.objects.create(family=family, name="Jordan Jacobs", is_active=True)

    def _login_staff(self, unit_slug=None):
        self.client.force_login(self.admin_user)
        session = self.client.session
        session[PORTAL_AUTH_SESSION_KEY] = "staff"
        if unit_slug is not None:
            session["staff_unit_slug"] = unit_slug
        session.save()

    def test_accessible_units_omit_main_location(self):
        slugs = [unit.slug for unit in staff_accessible_units(self.admin_user)]
        self.assertEqual(slugs, ["school-18", "school-26"])
        self.assertNotIn("main-location", slugs)

    @override_settings(PORTAL_PREVIEW_MODE=False)
    def test_staff_dashboard_does_not_stay_on_empty_main_location(self):
        self._login_staff(unit_slug="main-location")
        response = self.client.get(reverse("portal_staff_page", kwargs={"page": "dashboard"}))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Today — School 18")
        self.assertNotContains(response, "Today — Main location")
        self.assertNotContains(response, "No enrolled members")
        html = response.content.decode()
        self.assertNotIn('value="main-location"', html)
        self.assertIn(">Open<", html)
        self.assertEqual(self.client.session.get("staff_unit_slug"), "school-18")

    @override_settings(PORTAL_PREVIEW_MODE=False)
    def test_school_menu_open_applies_school_18(self):
        self._login_staff(unit_slug="main-location")
        response = self.client.get(
            reverse("portal_staff_unit_switch"),
            {"unit_slug": "school-18", "next": "/portal/staff/dashboard/"},
        )
        self.assertRedirects(response, "/portal/staff/dashboard/")
        self.assertEqual(self.client.session.get("staff_unit_slug"), "school-18")
        dashboard = self.client.get(reverse("portal_staff_page", kwargs={"page": "dashboard"}))
        self.assertContains(dashboard, "Today — School 18")
        self.assertNotContains(dashboard, "Today — Main location")

    @override_settings(PORTAL_PREVIEW_MODE=False)
    def test_staff_families_list_uses_real_school(self):
        self._login_staff(unit_slug="main-location")
        response = self.client.get(reverse("portal_staff_page", kwargs={"page": "families"}))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Jacobs")
        self.assertContains(response, "Jordan Jacobs")

    @override_settings(PORTAL_PREVIEW_MODE=False)
    def test_unit_staff_stays_on_assigned_school(self):
        User = get_user_model()
        staff_user = User.objects.create_user(username="staff:school18", password="StaffPass123")
        PortalStaffAccount.objects.create(
            user=staff_user,
            unit=self.school_18,
            display_name="School 18 Staff",
            role="Unit director",
            is_active=True,
        )
        self.client.force_login(staff_user)
        session = self.client.session
        session[PORTAL_AUTH_SESSION_KEY] = "staff"
        session.save()
        response = self.client.get(reverse("portal_staff_page", kwargs={"page": "dashboard"}))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Today — School 18")
        self.assertEqual(
            [unit.slug for unit in staff_accessible_units(staff_user)],
            ["school-18"],
        )
