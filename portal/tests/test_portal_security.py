from io import StringIO
from pathlib import Path

from django.contrib.auth import authenticate, get_user_model
from django.core.cache import cache
from django.core.management import CommandError, call_command
from django.test import TestCase, override_settings
from django.urls import reverse

from portal.deploy_safety import member_wipe_allowed

from enrollment.models import EnrollmentApplication
from portal.member_admin import resolve_family
from portal.models import PortalFamily, PortalParentAccount, PortalStaffAccount, PortalUnit
from portal.staff_auth import staff_accessible_units
from portal.tests.test_family_units import _make_application
from portal.views import _staff_family_profile


class PortalSignupSecurityTests(TestCase):
    def setUp(self):
        cache.clear()
        self.unit = PortalUnit.objects.create(slug="school-18", name="School 18", is_active=True)

    def _payload(self, **overrides):
        data = {
            "family_name": "Spam",
            "your_name": "Bot User",
            "email": "bot@example.com",
            "username": "spamuser",
            "password1": "SecurePass123",
            "password2": "SecurePass123",
            "website": "",
        }
        data.update(overrides)
        return data

    def test_signup_without_application_is_rejected(self):
        response = self.client.post(reverse("portal_parent_signup"), self._payload())
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "enrollment application")
        self.assertFalse(PortalFamily.objects.filter(name="Spam").exists())
        self.assertFalse(get_user_model().objects.filter(username__contains="spamuser").exists())

    def test_signup_honeypot_creates_nothing(self):
        family = PortalFamily.objects.create(unit=self.unit, slug="real", name="Real")
        _make_application(family, status="under_review")
        EnrollmentApplication.objects.filter(portal_family=family).update(primary_email="bot@example.com")
        response = self.client.post(
            reverse("portal_parent_signup"),
            self._payload(website="http://spam.test"),
        )
        self.assertEqual(response.status_code, 302)
        self.assertFalse(get_user_model().objects.filter(username__contains="spamuser").exists())

    def test_signup_with_application_email_succeeds(self):
        family = PortalFamily.objects.create(unit=self.unit, slug="lopez", name="Lopez")
        app = _make_application(family, status="under_review")
        app.primary_email = "parent@example.com"
        app.save(update_fields=["primary_email"])
        response = self.client.post(
            reverse("portal_parent_signup"),
            self._payload(email="parent@example.com", username="lopezparent", family_name="Lopez"),
        )
        self.assertEqual(response.status_code, 302)
        self.assertEqual(PortalFamily.objects.filter(name="Lopez").count(), 1)
        self.assertTrue(PortalParentAccount.objects.filter(family=family).exists())


class StaffAccessSecurityTests(TestCase):
    def setUp(self):
        User = get_user_model()
        self.school_18 = PortalUnit.objects.create(slug="school-18", name="School 18", is_active=True)
        self.school_26 = PortalUnit.objects.create(slug="school-26", name="School 26", is_active=True)
        self.user = User.objects.create_user(username="staff:unitstaff", password="StaffPass123")
        self.account = PortalStaffAccount.objects.create(
            user=self.user,
            unit=self.school_18,
            display_name="Unit Staff",
            role="Unit director",
            is_active=True,
        )

    def test_unit_director_sees_only_assigned_unit(self):
        units = list(staff_accessible_units(self.user))
        self.assertEqual([unit.slug for unit in units], ["school-18"])

    def test_family_lookup_does_not_cross_units(self):
        other = PortalFamily.objects.create(unit=self.school_26, slug="other", name="Other")
        self.assertIsNone(resolve_family(family_id=other.pk, unit=self.school_18))
        self.assertIsNone(resolve_family(family_slug="other", unit=self.school_18))

    def test_live_family_profile_does_not_fall_back_to_demo(self):
        profile = _staff_family_profile("jacobs", unit=self.school_18)
        self.assertIsNone(profile)

    @override_settings(PORTAL_PREVIEW_MODE=False)
    def test_unauthenticated_parent_post_redirects_to_login(self):
        response = self.client.post(reverse("portal_parent_profile_save"))
        self.assertEqual(response.status_code, 302)
        self.assertIn("/portal/login/", response.url)

    @override_settings(PORTAL_PREVIEW_MODE=False)
    def test_unauthenticated_staff_pages_redirect_to_login(self):
        urls = [
            reverse("portal_staff_page", kwargs={"page": "dashboard"}),
            reverse("portal_staff_page", kwargs={"page": "families"}),
            reverse("portal_staff_family_detail", kwargs={"family_slug": "jacobs"}),
            reverse("portal_staff_medical_report"),
            reverse("portal_staff_incidents_print"),
            reverse("portal_staff_school_bus_report"),
            reverse("portal_staff_family_email", kwargs={"family_slug": "jacobs"}),
        ]
        for url in urls:
            with self.subTest(url=url):
                response = self.client.get(url)
                self.assertEqual(response.status_code, 302)
                self.assertIn("/portal/staff/login/", response.url)

    @override_settings(PORTAL_PREVIEW_MODE=False)
    def test_unauthenticated_school_edit_redirects_to_login(self):
        response = self.client.post(reverse("portal_staff_update_child_school"), {"school": "Lincoln"})
        self.assertEqual(response.status_code, 302)
        self.assertIn("/portal/staff/login/", response.url)

    @override_settings(PORTAL_PREVIEW_MODE=False)
    def test_unauthenticated_family_email_redirects_to_login(self):
        response = self.client.post(
            reverse("portal_staff_family_email_send", kwargs={"family_slug": "jacobs"}),
            {"subject": "Hi", "body": "Hello"},
        )
        self.assertEqual(response.status_code, 302)
        self.assertIn("/portal/staff/login/", response.url)


class LoginLockoutTests(TestCase):
    def setUp(self):
        cache.clear()

    @override_settings(PORTAL_LOGIN_RATE_LIMIT=2, PORTAL_LOGIN_RATE_WINDOW_SECONDS=900)
    def test_staff_login_locks_after_repeated_failures(self):
        url = reverse("portal_staff_login")
        self.client.post(url, {"username": "nope", "password": "wrong"})
        self.client.post(url, {"username": "nope", "password": "wrong"})
        response = self.client.post(url, {"username": "nope", "password": "wrong"})
        self.assertContains(response, "Too many sign-in attempts")


class DemoSeedGuardTests(TestCase):
    @override_settings(ALLOW_PORTAL_DEMO_SEED=False)
    def test_seed_portal_refuses_without_flag(self):
        with self.assertRaises(CommandError):
            call_command("seed_portal")


class AdminLoginLayoutTests(TestCase):
    @override_settings(PORTAL_PREVIEW_MODE=False)
    def test_admin_login_uses_centered_auth_shell(self):
        response = self.client.get(reverse("portal_admin_login"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "portal-shell--auth")
        self.assertContains(response, "portal-auth-card")
        self.assertContains(response, "portal-auth-heading")
        self.assertContains(response, "Portal admin login")
        self.assertNotContains(response, 'id="portal-sidebar"')

    @override_settings(PORTAL_PREVIEW_MODE=False)
    def test_admin_password_reset_uses_centered_auth_shell(self):
        response = self.client.get(reverse("portal_admin_password_reset"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "portal-shell--auth")
        self.assertContains(response, "portal-auth-card")

    @override_settings(PORTAL_PREVIEW_MODE=False)
    def test_staff_dashboard_keeps_sidebar_shell(self):
        User = get_user_model()
        unit = PortalUnit.objects.create(slug="school-18", name="School 18", is_active=True)
        user = User.objects.create_user(username="staff:layout", password="StaffPass123")
        PortalStaffAccount.objects.create(
            user=user,
            unit=unit,
            display_name="Layout Staff",
            role="Unit director",
            is_active=True,
        )
        self.client.force_login(user)
        session = self.client.session
        session["portal_auth_area"] = "staff"
        session.save()
        response = self.client.get(reverse("portal_staff_page", kwargs={"page": "dashboard"}))
        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, "portal-shell--auth")
        self.assertContains(response, "portal-sidebar")


class PortalAreaSwitchTests(TestCase):
    def setUp(self):
        User = get_user_model()
        self.unit = PortalUnit.objects.create(slug="school-18", name="School 18", is_active=True)
        self.admin_user = User.objects.create_user(username="staff:portaladmin", password="AdminPass123")
        PortalStaffAccount.objects.create(
            user=self.admin_user,
            unit=self.unit,
            display_name="Portal Admin",
            role="Portal admin",
            all_units_access=True,
            is_active=True,
        )
        self.staff_user = User.objects.create_user(username="staff:unitstaff", password="StaffPass123")
        PortalStaffAccount.objects.create(
            user=self.staff_user,
            unit=self.unit,
            display_name="Unit Staff",
            role="Unit director",
            all_units_access=False,
            is_active=True,
        )

    def _login_as(self, user, area):
        self.client.force_login(user)
        session = self.client.session
        session["portal_auth_area"] = area
        session.save()

    @override_settings(PORTAL_PREVIEW_MODE=False)
    def test_portal_admin_opens_staff_without_relogin(self):
        self._login_as(self.admin_user, "admin")
        response = self.client.get(reverse("portal_staff_page", kwargs={"page": "dashboard"}))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Staff menu")
        self.assertContains(response, "Admin portal")
        self.assertContains(response, "Switch to admin")
        self.assertContains(response, reverse("portal_area_switch", kwargs={"area": "admin"}))

    @override_settings(PORTAL_PREVIEW_MODE=False)
    def test_portal_admin_opens_admin_from_staff_session(self):
        self._login_as(self.admin_user, "staff")
        response = self.client.get(reverse("portal_admin_page", kwargs={"page": "dashboard"}))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Organization admin")
        self.assertContains(response, "Switch to staff")
        self.assertContains(response, reverse("portal_area_switch", kwargs={"area": "staff"}))

    @override_settings(PORTAL_PREVIEW_MODE=False)
    def test_portal_admin_switch_links_flip_areas(self):
        self._login_as(self.admin_user, "admin")
        to_staff = self.client.get(reverse("portal_area_switch", kwargs={"area": "staff"}))
        self.assertEqual(to_staff.status_code, 302)
        self.assertEqual(to_staff.url, reverse("portal_staff_page", kwargs={"page": "dashboard"}))
        self.assertEqual(self.client.session["portal_auth_area"], "staff")

        staff_page = self.client.get(to_staff.url)
        self.assertEqual(staff_page.status_code, 200)
        self.assertContains(staff_page, "Staff menu")

        to_admin = self.client.get(reverse("portal_area_switch", kwargs={"area": "admin"}))
        self.assertEqual(to_admin.status_code, 302)
        self.assertEqual(to_admin.url, reverse("portal_admin_page", kwargs={"page": "dashboard"}))
        self.assertEqual(self.client.session["portal_auth_area"], "admin")

        admin_page = self.client.get(to_admin.url)
        self.assertEqual(admin_page.status_code, 200)
        self.assertContains(admin_page, "Admin menu")

    @override_settings(PORTAL_PREVIEW_MODE=False)
    def test_unit_staff_cannot_open_admin(self):
        self._login_as(self.staff_user, "staff")
        response = self.client.get(reverse("portal_admin_page", kwargs={"page": "dashboard"}))
        self.assertEqual(response.status_code, 302)
        self.assertIn("/portal/admin/login/", response.url)
        switch = self.client.get(reverse("portal_area_switch", kwargs={"area": "admin"}))
        self.assertEqual(switch.status_code, 302)
        self.assertIn("/portal/admin/login/", switch.url)
        staff_page = self.client.get(reverse("portal_staff_page", kwargs={"page": "dashboard"}))
        self.assertEqual(staff_page.status_code, 200)
        self.assertNotContains(staff_page, "Switch to admin")
        self.assertNotContains(staff_page, reverse("portal_area_switch", kwargs={"area": "admin"}))

    @override_settings(PORTAL_PREVIEW_MODE=False)
    def test_unauthenticated_switch_goes_to_login(self):
        response = self.client.get(reverse("portal_area_switch", kwargs={"area": "staff"}))
        self.assertEqual(response.status_code, 302)
        self.assertIn("/portal/staff/login/", response.url)

    @override_settings(PORTAL_PREVIEW_MODE=False)
    def test_admin_login_page_switches_signed_in_portal_admin(self):
        self._login_as(self.admin_user, "staff")
        response = self.client.get(reverse("portal_admin_login"))
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.url, reverse("portal_admin_page", kwargs={"page": "dashboard"}))
        self.assertEqual(self.client.session["portal_auth_area"], "admin")

    def test_staff_login_resolves_admin_prefixed_portal_admin(self):
        from portal.usernames import resolve_auth_username

        User = get_user_model()
        user = User.objects.create_user(username="admin:yeaadmin", password="AdminPass123")
        PortalStaffAccount.objects.create(
            user=user,
            unit=self.unit,
            display_name="YEA Admin",
            role="Portal admin",
            all_units_access=True,
            is_active=True,
        )
        self.assertEqual(resolve_auth_username("staff", "yeaadmin"), "admin:yeaadmin")
        self.assertEqual(resolve_auth_username("admin", "yeaadmin"), "admin:yeaadmin")


class PortalLoginPostTests(TestCase):
    def setUp(self):
        User = get_user_model()
        self.unit = PortalUnit.objects.create(slug="school-18", name="School 18", is_active=True)
        self.admin = User.objects.create_user(
            username="admin:yeaadmin",
            password="AdminPass123",
            is_staff=True,
        )
        PortalStaffAccount.objects.create(
            user=self.admin,
            unit=self.unit,
            display_name="YEA Admin",
            role="Portal admin",
            all_units_access=True,
            is_active=True,
        )
        self.family = PortalFamily.objects.create(unit=self.unit, slug="rivera", name="Rivera")
        self.parent_user = User.objects.create_user(
            username="parent:rivera",
            password="ParentPass123",
            email="rivera@example.com",
        )
        PortalParentAccount.objects.create(user=self.parent_user, family=self.family)

    @override_settings(PORTAL_PREVIEW_MODE=False)
    def test_admin_login_page_returns_200(self):
        response = self.client.get(reverse("portal_admin_login"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Portal admin login")

    @override_settings(PORTAL_PREVIEW_MODE=False)
    def test_parent_login_page_returns_200(self):
        response = self.client.get(reverse("portal_parent_login"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Parent login")

    @override_settings(PORTAL_PREVIEW_MODE=False)
    def test_staff_login_page_returns_200(self):
        response = self.client.get(reverse("portal_staff_login"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Staff login")

    @override_settings(PORTAL_PREVIEW_MODE=False)
    def test_admin_login_post_succeeds_with_unprefixed_username(self):
        response = self.client.post(
            reverse("portal_admin_login"),
            {"username": "yeaadmin", "password": "AdminPass123"},
        )
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.url, reverse("portal_admin_page", kwargs={"page": "dashboard"}))
        dashboard = self.client.get(response.url)
        self.assertEqual(dashboard.status_code, 200)
        self.assertContains(dashboard, "Dashboard")

    @override_settings(PORTAL_PREVIEW_MODE=False)
    def test_parent_login_post_succeeds_with_unprefixed_username(self):
        response = self.client.post(
            reverse("portal_parent_login"),
            {"username": "rivera", "password": "ParentPass123"},
        )
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.url, reverse("portal_parent_page", kwargs={"page": "dashboard"}))
        dashboard = self.client.get(response.url)
        self.assertEqual(dashboard.status_code, 200)

    def test_authenticate_accepts_unprefixed_portal_admin(self):
        user = authenticate(username="yeaadmin", password="AdminPass123")
        self.assertIsNotNone(user)
        self.assertEqual(user.pk, self.admin.pk)

    def test_django_admin_login_opens_backend_models(self):
        self.assertFalse(self.admin.is_superuser)
        call_command(
            "create_portal_admin",
            "--username",
            "yeaadmin",
            "--password",
            "AdminPass123",
            "--name",
            "YEA Admin",
        )
        self.admin.refresh_from_db()
        self.assertTrue(self.admin.is_staff)
        self.assertTrue(self.admin.is_superuser)

        response = self.client.post(
            "/admin/login/",
            {"username": "yeaadmin", "password": "AdminPass123", "next": "/admin/"},
        )
        self.assertEqual(response.status_code, 302)
        self.assertTrue(response.url.startswith("/admin/"))
        home = self.client.get("/admin/")
        self.assertEqual(home.status_code, 200)
        self.assertNotContains(home, "You don't have permission to view or edit anything")
        self.assertContains(home, "Site administration")
        self.assertContains(home, "/admin/portal/portalfamily/")
        self.assertContains(home, "Enrollment applications")

    def test_django_admin_login_promotes_portal_admin_without_staff_flag(self):
        """Live-like: stored admin:yeaadmin, is_staff off, same portal password."""
        self.admin.is_staff = False
        self.admin.is_superuser = False
        self.admin.save(update_fields=["is_staff", "is_superuser"])
        response = self.client.post(
            "/admin/login/",
            {"username": "yeaadmin", "password": "AdminPass123", "next": "/admin/"},
        )
        self.assertEqual(response.status_code, 302, response.content.decode()[:800])
        self.assertNotIn(
            b"Please enter the correct username and password for a staff account.",
            response.content,
        )
        self.assertTrue(response.url.startswith("/admin/"))
        self.admin.refresh_from_db()
        self.assertTrue(self.admin.is_staff)
        self.assertTrue(self.admin.is_superuser)
        home = self.client.get("/admin/")
        self.assertEqual(home.status_code, 200)
        self.assertContains(home, "/admin/portal/portalfamily/")
        self.assertContains(home, "Enrollment applications")

    def test_django_admin_login_keeps_bare_website_superuser(self):
        """A stored yeaadmin website superuser still works when no admin: prefix exists."""
        User = get_user_model()
        self.admin.delete()
        website = User.objects.create_user(
            username="yeaadmin",
            password="AdminPass123",
            is_staff=True,
            is_superuser=True,
        )
        response = self.client.post(
            "/admin/login/",
            {"username": "yeaadmin", "password": "AdminPass123", "next": "/admin/"},
        )
        self.assertEqual(response.status_code, 302, response.content.decode()[:800])
        self.assertTrue(response.url.startswith("/admin/"))
        home = self.client.get("/admin/")
        self.assertEqual(home.status_code, 200)
        self.assertContains(home, "Site administration")
        website.refresh_from_db()
        self.assertEqual(website.username, "yeaadmin")

    def test_parent_cannot_open_django_admin(self):
        response = self.client.post(
            "/admin/login/",
            {"username": "rivera", "password": "ParentPass123", "next": "/admin/"},
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Please enter the correct")
        home = self.client.get("/admin/")
        self.assertEqual(home.status_code, 302)
        self.assertIn("/admin/login/", home.url)

    @override_settings(AUTHENTICATION_BACKENDS=["django.contrib.auth.backends.ModelBackend"])
    def test_django_admin_login_maps_yeaadmin_without_custom_backend(self):
        """AdminSite form remaps yeaadmin even if only ModelBackend is configured."""
        self.admin.is_staff = True
        self.admin.is_superuser = True
        self.admin.save(update_fields=["is_staff", "is_superuser"])
        response = self.client.post(
            "/admin/login/",
            {"username": "yeaadmin", "password": "AdminPass123", "next": "/admin/"},
        )
        self.assertEqual(response.status_code, 302, response.content.decode()[:800])
        self.assertNotIn(b"Please enter the correct username and password for a staff account.", response.content)
        home = self.client.get("/admin/")
        self.assertEqual(home.status_code, 200)
        self.assertNotContains(home, "You don't have permission to view or edit anything")
        self.assertContains(home, "/admin/portal/portalfamily/")


class EnsureDjangoSuperuserTests(TestCase):
    def setUp(self):
        User = get_user_model()
        self.unit = PortalUnit.objects.create(slug="school-18", name="School 18", is_active=True)
        self.admin = User.objects.create_user(
            username="admin:yeaadmin",
            password="AdminPass123",
            is_staff=False,
            is_superuser=False,
        )
        PortalStaffAccount.objects.create(
            user=self.admin,
            unit=self.unit,
            display_name="YEA Admin",
            role="Portal admin",
            all_units_access=True,
            is_active=True,
        )

    def test_ensure_django_superuser_grants_flags_without_changing_password(self):
        old_hash = self.admin.password
        out = StringIO()
        call_command("ensure_django_superuser", "--username", "yeaadmin", stdout=out)
        self.admin.refresh_from_db()
        self.assertTrue(self.admin.is_staff)
        self.assertTrue(self.admin.is_superuser)
        self.assertEqual(self.admin.password, old_hash)
        text = out.getvalue()
        self.assertNotIn(old_hash, text)
        self.assertNotIn("pbkdf2", text)
        self.assertIn("/admin/", text)

    def test_ensure_django_superuser_refuses_parent_only(self):
        User = get_user_model()
        parent = User.objects.create_user(username="parent:rivera", password="ParentPass123")
        family = PortalFamily.objects.create(unit=self.unit, slug="rivera", name="Rivera")
        PortalParentAccount.objects.create(user=parent, family=family)
        with self.assertRaises(CommandError):
            call_command("ensure_django_superuser", "--username", "rivera")
        parent.refresh_from_db()
        self.assertFalse(parent.is_superuser)
        self.assertFalse(parent.is_staff)


class CreatePortalAdminUsernameTests(TestCase):
    def test_create_portal_admin_does_not_rename_website_superuser(self):
        User = get_user_model()
        website = User.objects.create_user(
            username="yeaadmin",
            password="WebsitePass123",
            is_staff=True,
            is_superuser=True,
        )
        call_command(
            "create_portal_admin",
            "--username",
            "yeaadmin",
            "--password",
            "AdminPass123",
            "--name",
            "YEA Admin",
        )
        website.refresh_from_db()
        self.assertEqual(website.username, "yeaadmin")
        portal = User.objects.get(username="admin:yeaadmin")
        self.assertNotEqual(portal.pk, website.pk)
        self.assertTrue(portal.is_staff)
        self.assertTrue(portal.is_superuser)
        matched = authenticate(username="yeaadmin", password="WebsitePass123")
        self.assertIsNotNone(matched)
        self.assertEqual(matched.pk, website.pk)

    def test_create_portal_admin_if_missing_does_not_reset_password(self):
        User = get_user_model()
        unit = PortalUnit.objects.create(slug="school-26", name="School 26", is_active=True)
        admin = User.objects.create_user(username="admin:keepadmin", password="KeepPass123456")
        PortalStaffAccount.objects.create(
            user=admin,
            unit=unit,
            display_name="Keep Admin",
            role="Portal admin",
            all_units_access=True,
            is_active=True,
        )
        old_hash = admin.password
        call_command(
            "create_portal_admin",
            "--username",
            "keepadmin",
            "--password",
            "NewPassShouldNotApply9",
            "--if-missing",
        )
        admin.refresh_from_db()
        self.assertEqual(admin.password, old_hash)
        self.assertIsNotNone(authenticate(username="keepadmin", password="KeepPass123456"))
        self.assertIsNone(authenticate(username="keepadmin", password="NewPassShouldNotApply9"))

    def test_create_portal_admin_if_missing_protects_legacy_username(self):
        User = get_user_model()
        unit = PortalUnit.objects.create(slug="school-26", name="School 26", is_active=True)
        admin = User.objects.create_user(username="yeaadmin", password="KeepPass123456")
        PortalStaffAccount.objects.create(
            user=admin,
            unit=unit,
            display_name="Legacy Admin",
            role="Portal admin",
            all_units_access=True,
            is_active=True,
        )
        old_hash = admin.password
        call_command(
            "create_portal_admin",
            "--username",
            "yeaadmin",
            "--password",
            "NewPassShouldNotApply9",
            "--if-missing",
        )
        admin.refresh_from_db()
        self.assertEqual(admin.username, "yeaadmin")
        self.assertEqual(admin.password, old_hash)
        self.assertFalse(User.objects.filter(username="admin:yeaadmin").exists())

    def test_create_portal_admin_if_missing_does_not_convert_user_without_staff(self):
        User = get_user_model()
        user = User.objects.create_user(username="admin:keepadmin", password="KeepPass123456")
        old_hash = user.password
        with self.assertRaises(CommandError) as raised:
            call_command(
                "create_portal_admin",
                "--username",
                "keepadmin",
                "--password",
                "NewPassShouldNotApply9",
                "--if-missing",
            )
        self.assertIn("already exists", str(raised.exception))
        user.refresh_from_db()
        self.assertEqual(user.password, old_hash)
        self.assertFalse(PortalStaffAccount.objects.filter(user=user).exists())

    def test_create_portal_admin_if_missing_does_not_reactivate_disabled_admin(self):
        User = get_user_model()
        unit = PortalUnit.objects.create(slug="school-26", name="School 26", is_active=True)
        admin = User.objects.create_user(
            username="admin:keepadmin",
            password="KeepPass123456",
            is_active=False,
        )
        account = PortalStaffAccount.objects.create(
            user=admin,
            unit=unit,
            display_name="Keep Admin",
            role="Portal admin",
            all_units_access=True,
            is_active=False,
        )
        call_command(
            "create_portal_admin",
            "--username",
            "keepadmin",
            "--password",
            "NewPassShouldNotApply9",
            "--if-missing",
        )
        admin.refresh_from_db()
        account.refresh_from_db()
        self.assertFalse(admin.is_active)
        self.assertFalse(account.is_active)
        self.assertIsNone(authenticate(username="keepadmin", password="NewPassShouldNotApply9"))

    def test_create_portal_admin_if_missing_refuses_parent_username_conflict(self):
        User = get_user_model()
        unit = PortalUnit.objects.create(slug="school-26", name="School 26", is_active=True)
        family = PortalFamily.objects.create(unit=unit, slug="rivera", name="Rivera")
        parent = User.objects.create_user(username="keepadmin", password="ParentPass123456")
        PortalParentAccount.objects.create(user=parent, family=family)
        with self.assertRaises(CommandError) as raised:
            call_command(
                "create_portal_admin",
                "--username",
                "keepadmin",
                "--password",
                "AdminPass123456",
                "--if-missing",
            )
        self.assertIn("parent", str(raised.exception).lower())
        parent.refresh_from_db()
        self.assertEqual(parent.username, "keepadmin")
        self.assertFalse(User.objects.filter(username="admin:keepadmin").exists())

    def test_create_portal_admin_if_missing_does_not_create_second_admin(self):
        User = get_user_model()
        unit = PortalUnit.objects.create(slug="school-26", name="School 26", is_active=True)
        admin = User.objects.create_user(username="admin:yeaadmin", password="KeepPass123456")
        PortalStaffAccount.objects.create(
            user=admin,
            unit=unit,
            display_name="YEA Admin",
            role="Portal admin",
            all_units_access=True,
            is_active=True,
        )
        call_command(
            "create_portal_admin",
            "--username",
            "otheradmin",
            "--password",
            "OtherPass123456",
            "--if-missing",
        )
        self.assertFalse(User.objects.filter(username="admin:otheradmin").exists())

    def test_create_website_admin_if_missing_does_not_reset_password(self):
        User = get_user_model()
        user = User.objects.create_user(
            username="siteadmin",
            password="SitePass123456",
            is_staff=True,
            is_superuser=True,
        )
        old_hash = user.password
        call_command(
            "create_website_admin",
            "--username",
            "siteadmin",
            "--password",
            "OtherPass123456",
            "--if-missing",
        )
        user.refresh_from_db()
        self.assertEqual(user.password, old_hash)


class DeploySafetyTests(TestCase):
    def test_clear_portal_members_refuses_production(self):
        unit = PortalUnit.objects.create(slug="school-18", name="School 18", is_active=True)
        family = PortalFamily.objects.create(unit=unit, slug="keep-me", name="Keep Me")
        with override_settings(
            DEBUG=False,
            STAGING_SITE=False,
            SITE_URL="https://yeanj.org",
            ALLOWED_HOSTS=["yeanj.org", "www.yeanj.org"],
        ):
            with self.assertRaises(CommandError) as raised:
                call_command("clear_portal_members", "--yes")
        self.assertIn("never wiped", str(raised.exception))
        self.assertTrue(PortalFamily.objects.filter(pk=family.pk).exists())

    def test_member_wipe_refused_when_production_and_staging_flags_conflict(self):
        unit = PortalUnit.objects.create(slug="school-18", name="School 18", is_active=True)
        family = PortalFamily.objects.create(unit=unit, slug="keep-me", name="Keep Me")
        with override_settings(
            DEBUG=True,
            STAGING_SITE=True,
            SITE_URL="https://www.yeanj.org",
            ALLOWED_HOSTS=["yeanj.org", "www.yeanj.org", "yea-website-staging.onrender.com"],
        ):
            self.assertFalse(member_wipe_allowed())
            with self.assertRaises(CommandError):
                call_command("clear_portal_members", "--yes")
        self.assertTrue(PortalFamily.objects.filter(pk=family.pk).exists())

    def test_member_wipe_refused_when_allowed_hosts_include_production(self):
        with override_settings(
            DEBUG=True,
            STAGING_SITE=True,
            SITE_URL="https://yea-website-staging.onrender.com",
            ALLOWED_HOSTS=["yea-website-staging.onrender.com", "yeanj.org"],
        ):
            self.assertFalse(member_wipe_allowed())

    def test_build_sh_does_not_run_destructive_member_or_username_commands(self):
        text = Path("build.sh").read_text()
        self.assertNotIn("clear_portal_members", text)
        self.assertNotIn("migrate_portal_usernames", text)
        self.assertNotIn("PORTAL_CLEAR_MEMBERS", text)
        self.assertNotIn("PORTAL_MIGRATE_USERNAMES", text)
        executable = "\n".join(line.split("#", 1)[0] for line in text.splitlines())
        self.assertNotIn("bootstrap_portal", executable)
        self.assertNotIn("create_portal_admin", executable)
        self.assertNotIn("create_website_admin", executable)
        self.assertNotIn("ensure_django_superuser", executable)
        self.assertIn("collectstatic", text)
        self.assertIn("migrate --no-input", text)

    def test_migrate_portal_usernames_refuses_production(self):
        with override_settings(
            DEBUG=False,
            STAGING_SITE=False,
            SITE_URL="https://yeanj.org",
            ALLOWED_HOSTS=["yeanj.org"],
        ):
            with self.assertRaises(CommandError) as raised:
                call_command("migrate_portal_usernames", "--yes")
        self.assertIn("yeanj.org", str(raised.exception))

    def test_ensure_django_superuser_require_portal_admin_refuses_unit_staff(self):
        User = get_user_model()
        unit = PortalUnit.objects.create(slug="school-18", name="School 18", is_active=True)
        staff = User.objects.create_user(username="staff:unitstaff", password="StaffPass123456")
        PortalStaffAccount.objects.create(
            user=staff,
            unit=unit,
            display_name="Unit Staff",
            role="Unit staff",
            is_active=True,
        )
        with self.assertRaises(CommandError):
            call_command(
                "ensure_django_superuser",
                "--username",
                "unitstaff",
                "--require-portal-admin",
            )
        staff.refresh_from_db()
        self.assertFalse(staff.is_superuser)

    def test_ensure_django_superuser_skip_if_missing(self):
        out = StringIO()
        call_command(
            "ensure_django_superuser",
            "--username",
            "nobody-here",
            "--skip-if-missing",
            stdout=out,
        )
        self.assertIn("No user found", out.getvalue())

    def test_ensure_django_superuser_does_not_reactivate_disabled_admin(self):
        User = get_user_model()
        unit = PortalUnit.objects.create(slug="school-18", name="School 18", is_active=True)
        admin = User.objects.create_user(
            username="admin:yeaadmin",
            password="AdminPass123456",
            is_active=False,
            is_staff=False,
            is_superuser=False,
        )
        PortalStaffAccount.objects.create(
            user=admin,
            unit=unit,
            display_name="YEA Admin",
            role="Portal admin",
            all_units_access=True,
            is_active=False,
        )
        out = StringIO()
        call_command(
            "ensure_django_superuser",
            "--username",
            "yeaadmin",
            "--require-portal-admin",
            "--skip-if-missing",
            stdout=out,
        )
        admin.refresh_from_db()
        self.assertFalse(admin.is_active)
        self.assertFalse(admin.is_staff)
        self.assertFalse(admin.is_superuser)
        self.assertIn("disabled", out.getvalue().lower())
