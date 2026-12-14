from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from django.urls import reverse

from portal.models import PortalFamily, PortalStaffAccount, PortalUnit
from portal.page_guides import GUIDES, guide_for, guide_from_report, page_guide_from_context
from portal.staff_auth import PORTAL_AUTH_SESSION_KEY, application_permissions_for_staff, billing_permissions_for_staff


class PageGuideCatalogTests(TestCase):
    def test_staff_menu_pages_have_guides(self):
        for key in (
            "dashboard",
            "programs",
            "attendance",
            "drop-off-pickup",
            "applications",
            "waitlist",
            "create-application",
            "families",
            "member-policies",
            "agency",
            "agencies",
            "messages",
            "incidents",
            "support",
            "reports",
            "owed-weeks",
            "four-cs-payout",
            "inactive-children",
            "member-information",
            "emergency-contacts",
            "weekly-attendance",
            "weekly-attendance-blank",
            "daily-attendance",
            "daily-attendance-blank",
            "application-blank",
            "signout-blank",
            "before-care",
            "admin-attendance",
            "emails-sent",
            "parent-emails",
            "activity",
            "activity-calendar",
            "groups",
            "staff",
            "collections",
            "outside-programs",
            "member-billing",
            "admin-member-billing",
        ):
            self.assertIsNotNone(guide_for(key), key)
            self.assertGreaterEqual(GUIDES[key]["steps"].__len__(), 2)

    def test_family_tabs_have_guides(self):
        for tab in (
            "profile",
            "pickup",
            "attendance",
            "incidents",
            "billing",
            "plans",
            "agency",
            "applications",
            "policies",
            "email",
            "notes",
        ):
            self.assertIsNotNone(guide_for(f"family-{tab}"), tab)

    def test_family_attendance_guide_explains_switching_children(self):
        guide = guide_for("family-attendance")
        titles = [step["title"] for step in guide["steps"]]
        self.assertIn("Switch children", titles)
        bodies = " ".join(step["body"] for step in guide["steps"])
        self.assertIn("two children", bodies)
        self.assertIn("names", bodies)
        self.assertIn("Inactive", bodies)

    def test_waitlist_guide_explains_adding_after_care(self):
        guide = guide_for("waitlist")
        titles = [step["title"] for step in guide["steps"]]
        self.assertEqual(titles[0], "Find the waitlisted child")
        self.assertEqual(titles[1], "Add After-care")
        self.assertEqual(titles[2], "Save")
        self.assertIn("new enrollment form", guide["steps"][1]["body"])
        self.assertIn("Confirm to save", guide["steps"][2]["body"])
        approve_body = guide["steps"][3]["body"]
        self.assertIn("All families Active", approve_body)
        self.assertIn("no duplicate", approve_body)
        self.assertIn("Pay now", approve_body)
        self.assertIn("member start date", approve_body)
        self.assertIn("billing plan", approve_body.lower())
        self.assertIn("jakeraj@yeanj.org", approve_body)

    def test_application_detail_guide_explains_editable_membership_amount(self):
        guide = guide_for("application-detail")
        titles = [step["title"] for step in guide["steps"]]
        self.assertIn("Change the membership amount before you approve", titles)
        self.assertIn("Attach a billing plan before you approve", titles)
        self.assertIn("Edit the application if details are wrong", titles)
        bodies = " ".join(step["body"] for step in guide["steps"])
        self.assertIn("Type 0 to waive", bodies)
        self.assertIn("family ledger", bodies.lower())
        self.assertIn("All families Active", bodies)
        self.assertIn("no second family", bodies)
        self.assertIn("Pay now", bodies)
        self.assertIn("member start date", bodies)
        self.assertIn("jakeraj@yeanj.org", bodies)
        self.assertIn("parent copay", bodies.lower())
        self.assertIn("Edit application", bodies)
        self.assertIn("Program director", bodies)
        self.assertIn("Django /admin/", bodies)

    def test_family_billing_guide_explains_editing_membership_amount(self):
        guide = guide_for("family-billing")
        titles = [step["title"] for step in guide["steps"]]
        self.assertIn("Edit a membership charge", titles)
        self.assertIn("Edit or delete a scholarship", titles)
        bodies = " ".join(step["body"] for step in guide["steps"])
        self.assertIn("amount", bodies.lower())
        self.assertIn("account credit", bodies.lower())
        self.assertIn("discount", bodies.lower())
        self.assertIn("posted scholarship", bodies.lower())
        self.assertIn("delete", bodies.lower())
        self.assertIn("quickbooks", bodies.lower())
        self.assertIn("check number", bodies.lower())

    def test_family_refund_guide_explains_quickbooks_check(self):
        guide = guide_for("family-refund")
        titles = [step["title"] for step in guide["steps"]]
        self.assertIn("Post a QuickBooks check refund", titles)
        self.assertIn("Refund a card payment", titles)
        bodies = " ".join(step["body"] for step in guide["steps"])
        self.assertIn("check number", bodies.lower())
        self.assertIn("does not go through stripe", bodies.lower())

    def test_family_plans_guide_explains_4cs_and_regular_scholarships(self):
        guide = guide_for("family-plans")
        titles = [step["title"] for step in guide["steps"]]
        self.assertIn("Enter a weekly rate on monthly plans", titles)
        self.assertIn("Add a scholarship on a regular plan", titles)
        self.assertIn("Add a scholarship on a 4Cs plan", titles)
        bodies = " ".join(step["body"] for step in guide["steps"])
        self.assertIn("parent copay", bodies.lower())
        self.assertIn("agency week amounts stay the same", bodies.lower())
        self.assertIn("private-pay", bodies.lower())
        self.assertIn("family-pays", bodies.lower())
        self.assertIn("plan amount", bodies.lower())
        self.assertIn("compact column", bodies.lower())
        self.assertIn("thursday", bodies.lower())
        self.assertIn("9/28/2026", bodies)
        self.assertIn("october", bodies.lower())

    def test_family_profile_guide_explains_password_reset(self):
        guide = guide_for("family-profile")
        titles = [step["title"] for step in guide["steps"]]
        self.assertIn("Reset parent password", titles)
        bodies = " ".join(step["body"] for step in guide["steps"])
        self.assertIn("cannot look up the current password", bodies)
        self.assertIn("one-time link to create a new password", bodies)
        self.assertIn("Email create-password link", bodies)
        self.assertIn("temporary password", bodies)
        self.assertIn("Forgot password", bodies)
        self.assertIn("username or email", bodies.lower())
        self.assertIn("under Program status", bodies)
        self.assertIn("admin or staff", bodies)

    def test_reports_exports_keep_owed_weeks_and_program_director_note(self):
        reports = guide_for("reports")
        exports = next(step for step in reports["steps"] if step["title"] == "Exports")
        self.assertIn("Program director", exports["body"])
        self.assertIn("Who still owes", exports["body"])
        owed = guide_for("owed-weeks")
        self.assertIsNotNone(owed)
        titles = [step["title"] for step in owed["steps"]]
        self.assertIn("Read the weeks", titles)
        self.assertIn("Charge a late fee only if you pick them", titles)

    def test_outstanding_balances_guide_explains_child_names_and_status_filter(self):
        guide = guide_for("outstanding-balances")
        self.assertIsNotNone(guide)
        bodies = " ".join(step["body"] for step in guide["steps"])
        self.assertIn("child", bodies.lower())
        self.assertIn("members", bodies.lower())
        self.assertIn("filter", bodies.lower())
        self.assertIn("payment", bodies.lower())
        self.assertIn("fee", bodies.lower())
        self.assertIn("inactive", bodies.lower())
        self.assertIn("unit", bodies.lower())
        self.assertIn("with balance", bodies.lower())
        self.assertIn("Balances by unit", " ".join(step["title"] for step in guide["steps"]))
        self.assertIn("listed under Credits", bodies)
        self.assertIn("does not reduce what another family owes", bodies)
        self.assertIn("brother or sister", bodies)

    def test_staff_guide_says_not_to_create_second_account(self):
        guide = guide_for("staff")
        titles = [step["title"] for step in guide["steps"]]
        self.assertIn("Do not create a second staff account for an admin", titles)
        self.assertIn("Let someone delete attendance", titles)
        self.assertIn("How creating an account works", guide["intro"])
        self.assertIn("Do not create a second staff account", " ".join(step["body"] for step in guide["steps"]))

    def test_billing_permissions_guide_holds_page_lead(self):
        guide = guide_for("billing-permissions")
        self.assertIsNotNone(guide)
        self.assertIn("Yes/No per staff member", guide["intro"])
        titles = [step["title"] for step in guide["steps"]]
        self.assertIn("What each permission does", titles)
        self.assertIn("Turn on approval or application edits when needed", titles)
        self.assertIn("Let someone delete attendance", titles)
        self.assertIn("Turn Program Director billing on", titles)
        self.assertIn("Show Practice parent", titles)
        bodies = " ".join(step["body"] for step in guide["steps"])
        self.assertIn("admin-only", bodies)
        self.assertIn("Delete attendance", bodies)
        self.assertIn("Edit applications", bodies)
        self.assertIn("Add charge", bodies)
        self.assertIn("Member billing", bodies)
        self.assertIn("Open practice parent", bodies)
        self.assertIn("yeanj.org", bodies)
        self.assertIn("Stripe test mode", bodies)

    def test_staff_guide_explains_program_director_billing_toggle(self):
        guide = guide_for("staff")
        titles = [step["title"] for step in guide["steps"]]
        self.assertIn("Turn Program director billing on", titles)
        bodies = " ".join(step["body"] for step in guide["steps"])
        self.assertIn("Off by default", bodies)
        self.assertIn("Member billing", bodies)

    def test_data_report_guide_uses_report_lead(self):
        guide = guide_from_report(
            {
                "slug": "payments",
                "title": "Payments received",
                "lead": "Payments that were received — who paid, which child, how much, and on what day.",
            }
        )
        self.assertEqual(guide["key"], "payments")
        self.assertIn("who paid", guide["intro"])
        self.assertGreaterEqual(guide["step_count"], 2)

    def test_admin_dashboard_guide_holds_moved_howto_cards(self):
        guide = guide_for("admin-dashboard")
        self.assertIsNotNone(guide)
        titles = [step["title"] for step in guide["steps"]]
        self.assertIn("Need attendance or a unit roster?", titles)
        self.assertIn("YEA Parent Portal Home Screen app", titles)
        self.assertIn("Practice parent portal", titles)
        bodies = " ".join(step["body"] for step in guide["steps"])
        self.assertIn("no extra staff account", bodies)
        self.assertIn("App Store wrap later", bodies)
        self.assertIn("$99/year", bodies)
        self.assertIn("sandbox family", bodies)
        self.assertIn("positive child balances", bodies)
        self.assertIn("listed under Credits", bodies)
        self.assertIn("does not reduce what another family owes", bodies)
        self.assertIn("brother or sister", bodies)

    def test_families_guide_explains_inactive_tab_and_phone_search(self):
        guide = guide_for("families")
        titles = [step["title"] for step in guide["steps"]]
        self.assertIn("Inactive tab", titles)
        self.assertIn("Make them active again", titles)
        self.assertIn("Parents can still pay and get tax forms", titles)
        bodies = " ".join(step["body"] for step in guide["steps"])
        self.assertIn("phone", bodies.lower())
        self.assertIn("Pay now", bodies)
        self.assertIn("tax statements", bodies.lower())
        self.assertIn("not a copy", bodies)
        self.assertIn("will not see that child on both tabs", bodies)
        self.assertIn("Every program application", bodies)
        profile = guide_for("family-profile")
        titles = [step["title"] for step in profile["steps"]]
        self.assertIn("Make a child inactive or active", titles)
        self.assertIn("Make one application inactive", titles)
        self.assertIn("Move a child to another school", titles)
        self.assertIn("Fold profile sections", titles)
        profile_bodies = " ".join(step["body"] for step in profile["steps"])
        self.assertIn("Program status", profile_bodies)
        self.assertIn("Make inactive", profile_bodies)
        self.assertIn("does not copy", profile_bodies)
        self.assertIn("before-care", profile_bodies.lower())
        self.assertIn("Program site", profile_bodies)
        self.assertIn("not a second child", profile_bodies)
        self.assertIn("stops attending altogether", profile_bodies)
        self.assertIn("also marked inactive", profile_bodies)
        self.assertIn("restores those applications", profile_bodies)
        inactive = guide_for("inactive-children")
        self.assertIsNotNone(inactive)
        self.assertIn("remaining balance", inactive["intro"].lower())
        self.assertIn("not a second copy", " ".join(step["body"] for step in inactive["steps"]))

    def test_attendance_and_before_care_guides_explain_after_before_all(self):
        weekly = guide_for("weekly-attendance")
        self.assertIn("Choose After-care, Before-care, or All", [step["title"] for step in weekly["steps"]])
        self.assertIn("Optionally add parent contact", [step["title"] for step in weekly["steps"]])
        signout = guide_for("signout-blank")
        self.assertIsNotNone(signout)
        self.assertIn("After-care", " ".join(step["body"] for step in signout["steps"]))
        before = guide_for("before-care")
        self.assertIsNotNone(before)
        self.assertIn("approved", before["intro"].lower())
        self.assertIn("waitlist", before["intro"].lower())

    def test_program_calendar_guide_explains_two_calendars(self):
        guide = guide_for("program-calendar")
        self.assertIsNotNone(guide)
        bodies = " ".join(step["body"] for step in guide["steps"])
        self.assertIn("9/8/2026", bodies)
        self.assertIn("4Cs", bodies)
        self.assertIn("half days", bodies.lower())
        self.assertIn("Thursday", bodies)
        self.assertIn("Months tab", bodies)

    def test_member_accounts_guide_explains_password_reset(self):
        guide = guide_for("billing-settings")
        self.assertIsNotNone(guide)
        bodies = " ".join(step["body"] for step in guide["steps"])
        self.assertIn("cannot look up the old password", bodies)
        self.assertIn("one-time link to create a new password", bodies)
        self.assertIn("Email create-password link", bodies)
        self.assertIn("temporary password", bodies)
        self.assertIn("username or email", bodies.lower())

    def test_email_guides_explain_collapsing_sections(self):
        family = guide_for("family-email")
        bulk = guide_for("parent-emails")
        self.assertIn("Collapse sections", [step["title"] for step in family["steps"]])
        self.assertIn("Collapse sections", [step["title"] for step in bulk["steps"]])
        family_text = family["intro"] + " " + " ".join(step["body"] for step in family["steps"])
        bulk_text = bulk["intro"] + " " + " ".join(step["body"] for step in bulk["steps"])
        self.assertIn("fold it up", family_text)
        self.assertIn("Compose starts open", family_text)
        self.assertIn("Recipients start open", bulk_text)
        self.assertIn("Expand all", bulk_text)
        self.assertIn("replies to you", family_text)
        self.assertIn("CC extra staff", [step["title"] for step in family["steps"]])
        self.assertIn("CC extra staff", [step["title"] for step in bulk["steps"]])
        self.assertIn("Always BCC", bulk_text)

    def test_email_settings_guide_explains_portal_mailbox(self):
        guide = guide_for("email-settings")
        self.assertIsNotNone(guide)
        titles = [step["title"] for step in guide["steps"]]
        self.assertIn("Portal sending email", titles)
        self.assertIn("Always BCC", titles)
        self.assertIn("Automatic charge emails", titles)
        bodies = " ".join(step["body"] for step in guide["steps"])
        self.assertIn("password reset", bodies.lower())
        self.assertIn("assistant", bodies.lower())
        self.assertIn("off until you check it", bodies.lower())

    def test_family_agency_guide_explains_multiple_contracts(self):
        guide = guide_for("family-agency")
        titles = [step["title"] for step in guide["steps"]]
        self.assertIn("Edit contract dates", titles)
        self.assertIn("Delete a contract", titles)
        self.assertIn("Keep the old contract and add a new one", titles)
        bodies = " ".join(step["body"] for step in guide["steps"])
        self.assertIn("Save dates", bodies)
        self.assertIn("more than one 4Cs contract", bodies)
        self.assertIn("same child", bodies)
        self.assertIn("member name", bodies.lower())
        self.assertIn("Delete contract", bodies)

    def test_family_applications_guide_covers_after_care_add(self):
        guide = guide_for("family-applications")
        titles = [step["title"] for step in guide["steps"]]
        self.assertIn("Edit the application if details are wrong", titles)
        bodies = " ".join(step["body"] for step in guide["steps"])
        self.assertIn("+ After-care", bodies)
        self.assertIn("No new enrollment application", bodies)
        self.assertIn("Approved", bodies)
        self.assertIn("second family", bodies)
        self.assertIn("Edit applications", bodies)

    def test_parent_applications_guide_explains_after_care(self):
        guide = guide_for("parent-applications")
        titles = [step["title"] for step in guide["steps"]]
        self.assertEqual(titles[0], "Find your child")
        self.assertEqual(titles[1], "Click + After-care")
        self.assertEqual(titles[2], "Confirm")
        bodies = " ".join(step["body"] for step in guide["steps"])
        self.assertIn("before-care waitlist", bodies)
        self.assertIn("does not change", bodies)

    def test_parent_context_does_not_use_staff_dashboard_guide(self):
        guide = page_guide_from_context({"portal_area": "parent", "parent_page_slug": "dashboard"})
        self.assertIsNone(guide)
        apps = page_guide_from_context({"portal_area": "parent", "parent_page_slug": "applications"})
        self.assertEqual(apps["key"], "parent-applications")
        contacts = page_guide_from_context(
            {"portal_area": "parent", "parent_page_slug": "emergency-contacts"}
        )
        self.assertEqual(contacts["key"], "parent-emergency-contacts")
        bodies = " ".join(step["body"] for step in contacts["steps"])
        self.assertIn("Staff gets an email", contacts["steps"][2]["title"])
        self.assertIn("add or delete", bodies.lower())

    def test_context_picks_family_tab_over_families_slug(self):
        guide = page_guide_from_context(
            {"staff_page_slug": "families", "family_tab": "billing", "portal_area": "staff"}
        )
        self.assertEqual(guide["key"], "family-billing")
        self.assertIn("+ Add charge", guide["steps"][1]["body"])


class StaffPageGuideViewTests(TestCase):
    def setUp(self):
        User = get_user_model()
        self.unit = PortalUnit.objects.create(slug="school-18", name="School 18", is_active=True)
        self.family = PortalFamily.objects.create(unit=self.unit, slug="jacobs", name="Jacobs")
        self.admin_user = User.objects.create_user(username="admin:yeaadmin", password="AdminPass123")
        self.admin_account = PortalStaffAccount.objects.create(
            user=self.admin_user,
            unit=self.unit,
            display_name="YEA Admin",
            role="Portal admin",
            all_units_access=True,
            is_active=True,
        )
        self.staff_user = User.objects.create_user(username="staff:unitstaff", password="StaffPass123")
        PortalStaffAccount.objects.create(
            user=self.staff_user,
            unit=self.unit,
            display_name="Unit Staff",
            role="Unit staff",
            all_units_access=False,
            is_active=True,
        )

    def _login(self, user, area):
        self.client.force_login(user)
        session = self.client.session
        session[PORTAL_AUTH_SESSION_KEY] = area
        session.save()

    @override_settings(PORTAL_PREVIEW_MODE=False)
    def test_attendance_page_has_clickable_how_to(self):
        self._login(self.staff_user, "staff")
        page = self.client.get(reverse("portal_staff_page", kwargs={"page": "attendance"}))
        self.assertEqual(page.status_code, 200)
        self.assertContains(page, "How to use this page")
        self.assertContains(page, "How to take attendance")
        self.assertContains(page, "Check one child in")
        self.assertContains(page, "Check a group in")
        self.assertContains(page, "Check out or mark absent")
        self.assertContains(page, "Read medical icons")
        self.assertContains(page, 'data-open-page-guide')
        self.assertContains(page, "portal-page-guide.js")

    @override_settings(PORTAL_PREVIEW_MODE=False)
    def test_waitlist_page_has_after_care_walkthrough(self):
        self._login(self.staff_user, "staff")
        page = self.client.get(reverse("portal_staff_page", kwargs={"page": "waitlist"}))
        self.assertEqual(page.status_code, 200)
        self.assertContains(page, "How to use this page")
        self.assertContains(page, "Find the waitlisted child")
        self.assertContains(page, "Add After-care")
        self.assertContains(page, "Confirm to save")
        self.assertContains(page, "All families Active")
        self.assertContains(page, "no duplicate")
        self.assertContains(page, "Pay now")
        self.assertContains(page, 'data-open-page-guide')
        self.assertContains(page, "portal-page-guide.js")
        self.assertNotContains(page, "Type the member start date first")
        self.assertNotContains(page, "families waiting for a before care spot, in request order")

    @override_settings(PORTAL_PREVIEW_MODE=False)
    def test_admin_waitlist_page_keeps_howto_without_banner(self):
        self._login(self.admin_user, "admin")
        page = self.client.get(reverse("portal_admin_page", kwargs={"page": "waitlist"}))
        self.assertEqual(page.status_code, 200)
        self.assertContains(page, "How to use this page")
        self.assertContains(page, "no duplicate")
        self.assertContains(page, "Pay now")
        self.assertContains(page, "member start date")
        self.assertNotContains(page, "Type the member start date first")
        self.assertNotContains(page, "Before care waitlist in request order")

    @override_settings(PORTAL_PREVIEW_MODE=False)
    def test_admin_can_open_staff_attendance_with_same_login(self):
        self._login(self.admin_user, "admin")
        switch = self.client.get(reverse("portal_area_switch", kwargs={"area": "staff"}))
        self.assertEqual(switch.status_code, 302)
        attendance = self.client.get(reverse("portal_staff_page", kwargs={"page": "attendance"}))
        self.assertEqual(attendance.status_code, 200)
        self.assertContains(attendance, "How to take attendance")
        self.assertContains(attendance, "Staff menu")

    @override_settings(PORTAL_PREVIEW_MODE=False)
    def test_admin_dashboard_explains_staff_switch(self):
        self._login(self.admin_user, "admin")
        page = self.client.get(reverse("portal_admin_page", kwargs={"page": "dashboard"}))
        self.assertContains(page, "no extra staff account")
        self.assertContains(page, reverse("portal_area_switch", kwargs={"area": "staff"}))
        self.assertContains(page, "How to use this page")
        self.assertContains(page, "Open staff without a second account")
        html = page.content.decode()
        self.assertNotIn("portal-callout", html)
        self.assertNotContains(page, "Policies signed")
        self.assertContains(page, "Need attendance or a unit roster?")
        self.assertContains(page, "phone Home Screen app")
        self.assertContains(page, "App Store wrap later")
        self.assertContains(page, "$99/year")
        self.assertContains(page, "Practice parent portal")
        self.assertContains(page, "Open a sandbox family")
        self.assertContains(page, "id=\"portal-page-guide\"")

    @override_settings(PORTAL_PREVIEW_MODE=False)
    def test_staff_access_page_says_not_to_create_second_account(self):
        self._login(self.admin_user, "admin")
        page = self.client.get(reverse("portal_admin_page", kwargs={"page": "staff"}))
        self.assertContains(page, "Do not create a second staff account")
        self.assertNotContains(page, "they are separate accounts even if the same person uses both")

    @override_settings(PORTAL_PREVIEW_MODE=False)
    def test_family_billing_has_its_own_guide(self):
        self._login(self.staff_user, "staff")
        page = self.client.get(
            reverse("portal_staff_family_billing", kwargs={"family_slug": "jacobs"})
        )
        self.assertEqual(page.status_code, 200)
        self.assertContains(page, "How to use family billing")
        self.assertNotContains(page, "How to use the families list")

    @override_settings(PORTAL_PREVIEW_MODE=False)
    def test_parent_portal_does_not_show_staff_how_to(self):
        User = get_user_model()
        from portal.models import PortalParentAccount

        parent_user = User.objects.create_user(username="parent:jacobs", password="ParentPass123")
        PortalParentAccount.objects.create(user=parent_user, family=self.family)
        self._login(parent_user, "parent")
        page = self.client.get(reverse("portal_parent_page", kwargs={"page": "dashboard"}))
        self.assertEqual(page.status_code, 200)
        self.assertNotContains(page, "How to use this page")
        self.assertNotContains(page, "portal-page-guide.js")
        self.assertNotContains(page, "How to start the day")

    @override_settings(PORTAL_PREVIEW_MODE=False)
    def test_parent_applications_page_has_after_care_walkthrough(self):
        User = get_user_model()
        from portal.models import PortalParentAccount

        parent_user = User.objects.create_user(username="parent:jacobs", password="ParentPass123")
        PortalParentAccount.objects.create(user=parent_user, family=self.family)
        self._login(parent_user, "parent")
        page = self.client.get(reverse("portal_parent_page", kwargs={"page": "help"}))
        self.assertEqual(page.status_code, 200)
        self.assertContains(page, "Click + After-care")
        self.assertContains(page, "does not change")
        self.assertNotContains(page, "How to use this page")
        self.assertNotContains(page, "portal-page-guide.js")
        apps = self.client.get(reverse("portal_parent_page", kwargs={"page": "applications"}))
        self.assertEqual(apps.status_code, 200)
        self.assertNotContains(apps, "How to use this page")
        self.assertNotContains(apps, "data-open-page-guide")

    def test_portal_admin_keeps_full_permissions_in_staff_area(self):
        billing = billing_permissions_for_staff(self.admin_account, portal_area="staff")
        self.assertTrue(billing["can_add_charge"])
        self.assertTrue(billing["can_add_credit"])
        apps = application_permissions_for_staff(self.admin_account, portal_area="staff")
        self.assertTrue(apps["can_approve_applications"])
        self.assertTrue(apps["can_approve_waitlist"])
        self.assertTrue(apps["can_edit_applications"])
