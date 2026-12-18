"""P2 defensive authorization and login-protection regression tests.

Synthetic fixtures only. Positive and negative cases for S1, S2, S4, S7, S8, S9, S16.
"""

from datetime import date
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.core.exceptions import ImproperlyConfigured
from django.test import TestCase, override_settings
from django.urls import reverse

from portal.billing_services import post_charge
from portal.deploy_safety import assert_preview_configuration_safe, preview_bypass_forbidden
from portal.live_services import (
    get_support_ticket_live,
    get_support_tickets_live,
    parent_may_access_support_ticket,
)
from portal.models import (
    PortalAccountBalancePaidMark,
    PortalAgencyContractWeek,
    PortalAgencyProfile,
    PortalChild,
    PortalChildBillingPlan,
    PortalFamily,
    PortalLedgerEntry,
    PortalParentAccount,
    PortalStaffAccount,
    PortalUnit,
    SupportMessage,
    SupportTicket,
    MessageThread,
    TeamMessage,
)
from portal.parent_auth import portal_preview_mode
from portal.staff_auth import PORTAL_AUTH_SESSION_KEY
from portal.tests.test_family_units import _make_application, _staff_login


def _login(client, user, area, unit_slug=None):
    _staff_login(client, user, area=area)
    if unit_slug:
        session = client.session
        session["staff_unit_slug"] = unit_slug
        session.save()


class P2FixtureMixin:
    def _p2_setup(self):
        User = get_user_model()
        cache.clear()
        self.school_18 = PortalUnit.objects.create(slug="school-18", name="School 18", is_active=True)
        self.school_26 = PortalUnit.objects.create(slug="school-26", name="School 26", is_active=True)

        self.family_18 = PortalFamily.objects.create(
            unit=self.school_18, slug="rivera", name="Rivera", status="Active", billing_type="Private pay"
        )
        self.child_18 = PortalChild.objects.create(
            family=self.family_18, name="Ada Rivera", unit=self.school_18, is_active=True, billing_plan="Weekly"
        )
        self.family_26 = PortalFamily.objects.create(
            unit=self.school_26, slug="lee", name="Lee", status="Active", billing_type="Private pay"
        )
        self.child_26 = PortalChild.objects.create(
            family=self.family_26, name="Nia Lee", unit=self.school_26, is_active=True, billing_plan="Weekly"
        )

        self.admin_user = User.objects.create_user(username="admin:yeaadmin", password="AdminPass123")
        self.admin_account = PortalStaffAccount.objects.create(
            user=self.admin_user,
            unit=self.school_18,
            display_name="YEA Admin",
            role="Portal admin",
            all_units_access=True,
            can_edit_family_plans=True,
            can_approve_applications=True,
            can_approve_waitlist=True,
            is_active=True,
        )

        self.staff_18 = User.objects.create_user(username="staff:unit18", password="StaffPass123")
        self.staff_18_account = PortalStaffAccount.objects.create(
            user=self.staff_18,
            unit=self.school_18,
            display_name="Unit 18 Staff",
            role="Unit director",
            all_units_access=False,
            can_edit_family_plans=True,
            can_approve_applications=True,
            can_approve_waitlist=True,
            can_add_charge=True,
            is_active=True,
        )

        self.staff_no_perm = User.objects.create_user(username="staff:noperm", password="StaffPass123")
        self.staff_no_perm_account = PortalStaffAccount.objects.create(
            user=self.staff_no_perm,
            unit=self.school_18,
            display_name="No Perm Staff",
            role="Unit staff",
            all_units_access=False,
            can_edit_family_plans=False,
            can_approve_applications=False,
            can_approve_waitlist=False,
            can_add_charge=True,
            is_active=True,
        )

        self.pd_no_billing = User.objects.create_user(username="staff:pdbill", password="StaffPass123")
        PortalStaffAccount.objects.create(
            user=self.pd_no_billing,
            unit=self.school_18,
            display_name="PD No Billing",
            role="Program director",
            can_see_billing=False,
            can_edit_family_plans=False,
            is_active=True,
        )

        self.multi_staff = User.objects.create_user(username="staff:multi", password="StaffPass123")
        self.multi_account = PortalStaffAccount.objects.create(
            user=self.multi_staff,
            unit=self.school_18,
            display_name="Multi Site Staff",
            role="Unit director",
            all_units_access=False,
            can_edit_family_plans=True,
            can_approve_waitlist=True,
            can_approve_applications=True,
            is_active=True,
        )
        self.multi_account.accessible_units.add(self.school_18, self.school_26)

        self.parent_18 = User.objects.create_user(
            username="parent:rivera", password="ParentPass123", email="rivera@example.com"
        )
        PortalParentAccount.objects.create(user=self.parent_18, family=self.family_18)
        self.parent_26 = User.objects.create_user(
            username="parent:lee", password="ParentPass123", email="lee@example.com"
        )
        PortalParentAccount.objects.create(user=self.parent_26, family=self.family_26)

        self.family_26_rivera = PortalFamily.objects.create(
            unit=self.school_26,
            slug="rivera",
            name="Rivera 26",
            status="Active",
            billing_type="Private pay",
        )
        self.parent_26_rivera = User.objects.create_user(
            username="parent:rivera26",
            password="ParentPass123",
            email="rivera26@example.com",
        )
        PortalParentAccount.objects.create(user=self.parent_26_rivera, family=self.family_26_rivera)

        self.inactive_staff = User.objects.create_user(username="staff:inactive", password="StaffPass123")
        PortalStaffAccount.objects.create(
            user=self.inactive_staff,
            unit=self.school_18,
            display_name="Inactive",
            role="Unit director",
            is_active=False,
        )

        self.ai_user = User.objects.create_user(username="admin:yea-ai", password="AiPass123456")
        PortalStaffAccount.objects.create(
            user=self.ai_user,
            unit=self.school_18,
            display_name="YEA AI",
            role="AI Administrative Assistant",
            is_ai_account=True,
            all_units_access=True,
            can_edit_family_plans=False,
            can_approve_waitlist=False,
            is_active=True,
        )

    def _parent_login(self, user):
        self.client.force_login(user)
        session = self.client.session
        session[PORTAL_AUTH_SESSION_KEY] = "parent"
        session.save()


@override_settings(PORTAL_PREVIEW_MODE=False)
class SupportCommunicationTests(P2FixtureMixin, TestCase):
    def setUp(self):
        self._p2_setup()

    def _ticket(self, *, family, unit, from_area="parent"):
        return SupportTicket.objects.create(
            ticket_id=f"tkt-{family.slug}-{unit.slug}",
            from_area=from_area,
            family=family,
            from_name=family.name,
            unit=unit,
            subject="Help",
            category="other",
            preview_family_slug=family.slug,
        )

    def test_unauthenticated_create_does_not_write(self):
        response = self.client.post(
            reverse("portal_support_ticket_create"),
            {"from_area": "admin", "subject": "Hack", "body": "Nope", "from_name": "YEA Support"},
        )
        self.assertEqual(response.status_code, 302)
        self.assertIn("/portal/login/", response.url)
        self.assertFalse(SupportTicket.objects.exists())

    def test_parent_can_create_own_household_ticket(self):
        self._parent_login(self.parent_18)
        response = self.client.post(
            reverse("portal_support_ticket_create"),
            {"from_area": "staff", "subject": "Billing question", "body": "Need help", "from_name": "Imposter"},
        )
        self.assertEqual(response.status_code, 302)
        ticket = SupportTicket.objects.get()
        self.assertEqual(ticket.from_area, "parent")
        self.assertEqual(ticket.family_id, self.family_18.pk)
        self.assertEqual(ticket.unit_id, self.school_18.pk)
        self.assertNotEqual(ticket.from_name, "Imposter")

    def test_parent_cannot_reply_to_other_household(self):
        other = self._ticket(family=self.family_26, unit=self.school_26)
        self._parent_login(self.parent_18)
        response = self.client.post(
            reverse("portal_support_ticket_reply"),
            {"ticket_id": other.ticket_id, "from_area": "parent", "body": "Peek", "author": "Ada"},
        )
        self.assertEqual(response.status_code, 302)
        self.assertFalse(SupportMessage.objects.filter(ticket=other).exists())

    def test_parent_can_reply_to_own_ticket(self):
        ticket = self._ticket(family=self.family_18, unit=self.school_18)
        self._parent_login(self.parent_18)
        response = self.client.post(
            reverse("portal_support_ticket_reply"),
            {"ticket_id": ticket.ticket_id, "from_area": "admin", "body": "Thanks", "author": "YEA Support"},
        )
        self.assertEqual(response.status_code, 302)
        message = SupportMessage.objects.get(ticket=ticket)
        self.assertFalse(message.is_admin)
        self.assertNotEqual(message.author, "YEA Support")

    def test_parent_reply_authorized_for_verified_household(self):
        """Correct household ownership: family FK matches even if the legacy slug disagrees."""
        ticket = SupportTicket.objects.create(
            ticket_id="tkt-own-fk-stale-slug",
            from_area="parent",
            family=self.family_18,
            from_name=self.family_18.name,
            unit=self.school_18,
            subject="Help",
            category="other",
            preview_family_slug=self.family_26.slug,
        )
        self.assertTrue(parent_may_access_support_ticket(ticket, self.family_18))
        self.assertFalse(parent_may_access_support_ticket(ticket, self.family_26))
        self._parent_login(self.parent_18)
        response = self.client.post(
            reverse("portal_support_ticket_reply"),
            {"ticket_id": ticket.ticket_id, "body": "Still mine"},
        )
        self.assertEqual(response.status_code, 302)
        self.assertTrue(SupportMessage.objects.filter(ticket=ticket).exists())

    def test_parent_cannot_reply_when_family_fk_conflicts_with_legacy_slug(self):
        """Verified household FK wins when it disagrees with preview_family_slug."""
        ticket = SupportTicket.objects.create(
            ticket_id="tkt-conflict-fk-slug",
            from_area="parent",
            family=self.family_26,
            from_name=self.family_26.name,
            unit=self.school_26,
            subject="Help",
            category="other",
            preview_family_slug=self.family_18.slug,
        )
        self.assertFalse(parent_may_access_support_ticket(ticket, self.family_18))
        self.assertTrue(parent_may_access_support_ticket(ticket, self.family_26))
        self._parent_login(self.parent_18)
        response = self.client.post(
            reverse("portal_support_ticket_reply"),
            {"ticket_id": ticket.ticket_id, "body": "Peek via slug"},
        )
        self.assertEqual(response.status_code, 302)
        self.assertFalse(SupportMessage.objects.filter(ticket=ticket).exists())
        ticket.refresh_from_db()
        self.assertEqual(ticket.family_id, self.family_26.pk)
        self.assertEqual(SupportMessage.objects.count(), 0)

        self._parent_login(self.parent_26)
        owned = self.client.post(
            reverse("portal_support_ticket_reply"),
            {"ticket_id": ticket.ticket_id, "body": "Actual household"},
        )
        self.assertEqual(owned.status_code, 302)
        self.assertTrue(SupportMessage.objects.filter(ticket=ticket).exists())

    def test_parent_cannot_reply_when_ownership_information_missing(self):
        ticket = SupportTicket.objects.create(
            ticket_id="tkt-missing-ownership",
            from_area="parent",
            family=None,
            from_name="Unknown",
            unit=self.school_18,
            subject="Help",
            category="other",
            preview_family_slug="",
        )
        self.assertFalse(parent_may_access_support_ticket(ticket, self.family_18))
        self.assertFalse(parent_may_access_support_ticket(ticket, self.family_26))
        self._parent_login(self.parent_18)
        response = self.client.post(
            reverse("portal_support_ticket_reply"),
            {"ticket_id": ticket.ticket_id, "body": "Guess"},
        )
        self.assertEqual(response.status_code, 302)
        self.assertFalse(SupportMessage.objects.filter(ticket=ticket).exists())
        ticket.refresh_from_db()
        self.assertIsNone(ticket.family_id)
        self.assertEqual(ticket.preview_family_slug, "")
        self.assertEqual(ticket.subject, "Help")
        self.assertEqual(ticket.status, "Open")

    def test_parent_can_reply_to_historical_ticket_with_independent_slug(self):
        """Null family FK remains accessible when the parent-originated slug matches."""
        ticket = SupportTicket.objects.create(
            ticket_id="tkt-historical-slug",
            from_area="parent",
            family=None,
            from_name=self.family_18.name,
            unit=self.school_18,
            subject="Help",
            category="other",
            preview_family_slug=self.family_18.slug,
        )
        self.assertTrue(parent_may_access_support_ticket(ticket, self.family_18))
        self.assertFalse(parent_may_access_support_ticket(ticket, self.family_26))
        self._parent_login(self.parent_18)
        response = self.client.post(
            reverse("portal_support_ticket_reply"),
            {"ticket_id": ticket.ticket_id, "body": "Following up"},
        )
        self.assertEqual(response.status_code, 302)
        self.assertTrue(SupportMessage.objects.filter(ticket=ticket).exists())

        other_ticket = SupportTicket.objects.create(
            ticket_id="tkt-historical-other-slug",
            from_area="parent",
            family=None,
            from_name=self.family_26.name,
            unit=self.school_26,
            subject="Help",
            category="other",
            preview_family_slug=self.family_26.slug,
        )
        self.assertFalse(parent_may_access_support_ticket(other_ticket, self.family_18))
        self.assertTrue(parent_may_access_support_ticket(other_ticket, self.family_26))
        denied = self.client.post(
            reverse("portal_support_ticket_reply"),
            {"ticket_id": other_ticket.ticket_id, "body": "Not mine"},
        )
        self.assertEqual(denied.status_code, 302)
        self.assertFalse(SupportMessage.objects.filter(ticket=other_ticket).exists())

    def _historical_ticket(self, *, ticket_id, unit, slug, family=None, from_area="parent"):
        return SupportTicket.objects.create(
            ticket_id=ticket_id,
            from_area=from_area,
            family=family,
            from_name="Historical",
            unit=unit,
            subject="Help",
            category="other",
            preview_family_slug=slug,
        )

    def _listed_ticket_ids(self, family):
        return {row["id"] for row in get_support_tickets_live("parent", family=family)}

    def _support_page(self, ticket_id=None):
        url = reverse("portal_parent_page", kwargs={"page": "support"})
        if ticket_id:
            url = f"{url}?ticket={ticket_id}"
        return self.client.get(url)

    def _page_ticket_ids(self, response):
        tickets = response.context["support_tickets"]
        return {row["id"] for row in tickets}

    def test_identical_slug_at_other_school_does_not_grant_historical_access(self):
        """Same family slug at School 18 and School 26 is not interchangeable."""
        ticket_26 = self._historical_ticket(
            ticket_id="tkt-hist-rivera-26",
            unit=self.school_26,
            slug="rivera",
        )
        ticket_18 = self._historical_ticket(
            ticket_id="tkt-hist-rivera-18",
            unit=self.school_18,
            slug="rivera",
        )
        self.assertEqual(self.family_18.slug, self.family_26_rivera.slug)
        self.assertNotEqual(self.family_18.unit_id, self.family_26_rivera.unit_id)

        self.assertTrue(parent_may_access_support_ticket(ticket_18, self.family_18))
        self.assertFalse(parent_may_access_support_ticket(ticket_18, self.family_26_rivera))
        self.assertTrue(parent_may_access_support_ticket(ticket_26, self.family_26_rivera))
        self.assertFalse(parent_may_access_support_ticket(ticket_26, self.family_18))

        self.assertEqual(self._listed_ticket_ids(self.family_18), {ticket_18.ticket_id})
        self.assertEqual(self._listed_ticket_ids(self.family_26_rivera), {ticket_26.ticket_id})
        opened_as_18 = get_support_ticket_live(
            ticket_26.ticket_id, "parent", family=self.family_18
        )
        self.assertEqual(opened_as_18["id"], ticket_18.ticket_id)
        self.assertEqual(
            get_support_ticket_live(ticket_26.ticket_id, "parent", family=self.family_26_rivera)["id"],
            ticket_26.ticket_id,
        )

        self._parent_login(self.parent_18)
        listed = self._support_page(ticket_26.ticket_id)
        self.assertEqual(listed.status_code, 200)
        self.assertIn(ticket_18.ticket_id, self._page_ticket_ids(listed))
        self.assertNotIn(ticket_26.ticket_id, self._page_ticket_ids(listed))
        active = listed.context["active_ticket"]
        self.assertIsNotNone(active)
        self.assertNotEqual(active["id"], ticket_26.ticket_id)

        denied = self.client.post(
            reverse("portal_support_ticket_reply"),
            {"ticket_id": ticket_26.ticket_id, "body": "Cross-school slug"},
        )
        self.assertEqual(denied.status_code, 302)
        self.assertFalse(SupportMessage.objects.filter(ticket=ticket_26).exists())
        ticket_26.refresh_from_db()
        self.assertIsNone(ticket_26.family_id)
        self.assertEqual(ticket_26.preview_family_slug, "rivera")
        self.assertEqual(ticket_26.unit_id, self.school_26.pk)
        self.assertEqual(ticket_26.status, "Open")

        self._parent_login(self.parent_26_rivera)
        owned_page = self._support_page(ticket_26.ticket_id)
        self.assertEqual(owned_page.status_code, 200)
        self.assertEqual(self._page_ticket_ids(owned_page), {ticket_26.ticket_id})
        self.assertNotIn(ticket_18.ticket_id, self._page_ticket_ids(owned_page))
        self.assertEqual(owned_page.context["active_ticket"]["id"], ticket_26.ticket_id)
        allowed = self.client.post(
            reverse("portal_support_ticket_reply"),
            {"ticket_id": ticket_26.ticket_id, "body": "Following up at 26"},
        )
        self.assertEqual(allowed.status_code, 302)
        self.assertTrue(SupportMessage.objects.filter(ticket=ticket_26).exists())
        self.assertFalse(SupportMessage.objects.filter(ticket=ticket_18).exists())

    def test_correct_household_and_school_ownership_lists_and_replies(self):
        ticket = SupportTicket.objects.create(
            ticket_id="tkt-owned-18-stale-slug",
            from_area="parent",
            family=self.family_18,
            from_name=self.family_18.name,
            unit=self.school_18,
            subject="Help",
            category="other",
            preview_family_slug=self.family_26.slug,
        )
        self.assertTrue(parent_may_access_support_ticket(ticket, self.family_18))
        self.assertFalse(parent_may_access_support_ticket(ticket, self.family_26_rivera))
        self.assertIn(ticket.ticket_id, self._listed_ticket_ids(self.family_18))
        self.assertNotIn(ticket.ticket_id, self._listed_ticket_ids(self.family_26_rivera))

        self._parent_login(self.parent_18)
        page = self._support_page(ticket.ticket_id)
        self.assertEqual(page.context["active_ticket"]["id"], ticket.ticket_id)
        response = self.client.post(
            reverse("portal_support_ticket_reply"),
            {"ticket_id": ticket.ticket_id, "body": "Own school"},
        )
        self.assertEqual(response.status_code, 302)
        self.assertTrue(SupportMessage.objects.filter(ticket=ticket).exists())

        self._parent_login(self.parent_26_rivera)
        other_page = self._support_page(ticket.ticket_id)
        self.assertNotIn(ticket.ticket_id, self._page_ticket_ids(other_page))
        self.client.post(
            reverse("portal_support_ticket_reply"),
            {"ticket_id": ticket.ticket_id, "body": "Same slug other school"},
        )
        self.assertEqual(SupportMessage.objects.filter(ticket=ticket).count(), 1)

    def test_conflicting_school_ownership_denies_listing_and_reply(self):
        ticket = SupportTicket.objects.create(
            ticket_id="tkt-fk-18-unit-26",
            from_area="parent",
            family=self.family_18,
            from_name=self.family_18.name,
            unit=self.school_26,
            subject="Help",
            category="other",
            preview_family_slug="rivera",
        )
        self.assertFalse(parent_may_access_support_ticket(ticket, self.family_18))
        self.assertFalse(parent_may_access_support_ticket(ticket, self.family_26_rivera))
        self.assertNotIn(ticket.ticket_id, self._listed_ticket_ids(self.family_18))
        self.assertNotIn(ticket.ticket_id, self._listed_ticket_ids(self.family_26_rivera))

        before = (ticket.family_id, ticket.unit_id, ticket.preview_family_slug, ticket.status)
        for user in (self.parent_18, self.parent_26_rivera):
            self._parent_login(user)
            page = self._support_page(ticket.ticket_id)
            self.assertNotIn(ticket.ticket_id, self._page_ticket_ids(page))
            self.client.post(
                reverse("portal_support_ticket_reply"),
                {"ticket_id": ticket.ticket_id, "body": "Conflict"},
            )
        ticket.refresh_from_db()
        self.assertEqual(
            (ticket.family_id, ticket.unit_id, ticket.preview_family_slug, ticket.status),
            before,
        )
        self.assertFalse(SupportMessage.objects.filter(ticket=ticket).exists())

    def test_missing_or_ambiguous_historical_ownership_is_denied(self):
        blank = self._historical_ticket(
            ticket_id="tkt-hist-blank",
            unit=self.school_18,
            slug="",
        )
        staff_origin = self._historical_ticket(
            ticket_id="tkt-hist-staff-origin",
            unit=self.school_18,
            slug="rivera",
            from_area="staff",
        )
        self.assertFalse(parent_may_access_support_ticket(blank, self.family_18))
        self.assertFalse(parent_may_access_support_ticket(staff_origin, self.family_18))
        self.assertNotIn(blank.ticket_id, self._listed_ticket_ids(self.family_18))
        self.assertNotIn(staff_origin.ticket_id, self._listed_ticket_ids(self.family_18))

        self._parent_login(self.parent_18)
        page = self._support_page(blank.ticket_id)
        self.assertNotIn(blank.ticket_id, self._page_ticket_ids(page))
        self.assertNotIn(staff_origin.ticket_id, self._page_ticket_ids(page))
        for ticket in (blank, staff_origin):
            self.client.post(
                reverse("portal_support_ticket_reply"),
                {"ticket_id": ticket.ticket_id, "body": "Guess"},
            )
            ticket.refresh_from_db()
            self.assertIsNone(ticket.family_id)
            self.assertFalse(SupportMessage.objects.filter(ticket=ticket).exists())

    def test_parent_listing_without_family_context_is_empty(self):
        self._historical_ticket(
            ticket_id="tkt-hist-needs-family",
            unit=self.school_18,
            slug="rivera",
        )
        self.assertEqual(get_support_tickets_live("parent", preview_family="rivera"), [])
        self.assertIsNone(get_support_ticket_live("tkt-hist-needs-family", "parent", preview_family="rivera"))

    def test_staff_can_create_and_cannot_impersonate_admin(self):
        _login(self.client, self.staff_18, "staff", "school-18")
        response = self.client.post(
            reverse("portal_support_ticket_create"),
            {"from_area": "admin", "subject": "Site issue", "body": "Need admin", "from_name": "YEA Support"},
        )
        self.assertEqual(response.status_code, 302)
        ticket = SupportTicket.objects.get()
        self.assertEqual(ticket.from_area, "staff")
        self.assertEqual(ticket.from_name, "Unit 18 Staff")

    def test_staff_cannot_reply_to_other_school_ticket(self):
        ticket = self._ticket(family=self.family_26, unit=self.school_26)
        _login(self.client, self.staff_18, "staff", "school-18")
        self.client.post(
            reverse("portal_support_ticket_reply"),
            {"ticket_id": ticket.ticket_id, "from_area": "staff", "body": "Cross school"},
        )
        self.assertFalse(SupportMessage.objects.filter(ticket=ticket).exists())

    def test_admin_can_reply_to_any_ticket(self):
        ticket = self._ticket(family=self.family_26, unit=self.school_26)
        _login(self.client, self.admin_user, "admin")
        response = self.client.post(
            reverse("portal_support_ticket_reply"),
            {"ticket_id": ticket.ticket_id, "from_area": "parent", "body": "We can help"},
        )
        self.assertEqual(response.status_code, 302)
        message = SupportMessage.objects.get(ticket=ticket)
        self.assertTrue(message.is_admin)

    def test_multi_site_staff_can_reply_at_assigned_schools(self):
        ticket = self._ticket(family=self.family_26, unit=self.school_26)
        _login(self.client, self.multi_staff, "staff", "school-26")
        response = self.client.post(
            reverse("portal_support_ticket_reply"),
            {"ticket_id": ticket.ticket_id, "body": "On site 26"},
        )
        self.assertEqual(response.status_code, 302)
        self.assertTrue(SupportMessage.objects.filter(ticket=ticket).exists())

    def test_unauthenticated_team_message_does_not_write(self):
        response = self.client.post(
            reverse("portal_team_message_send"),
            {"portal_area": "admin", "subject": "All staff", "body": "Hello"},
        )
        self.assertEqual(response.status_code, 302)
        self.assertFalse(MessageThread.objects.exists())

    def test_parent_cannot_send_team_message(self):
        self._parent_login(self.parent_18)
        response = self.client.post(
            reverse("portal_team_message_send"),
            {"portal_area": "admin", "subject": "Sneak", "body": "Hi"},
        )
        self.assertEqual(response.status_code, 403)
        self.assertFalse(MessageThread.objects.exists())

    def test_staff_can_send_team_message_for_own_site(self):
        _login(self.client, self.staff_18, "staff", "school-18")
        response = self.client.post(
            reverse("portal_team_message_send"),
            {"portal_area": "admin", "subject": "Coverage", "body": "Need a sub"},
        )
        self.assertEqual(response.status_code, 302)
        thread = MessageThread.objects.get()
        self.assertEqual(thread.unit_id, self.school_18.pk)
        self.assertFalse(thread.messages.get().is_admin)

    def test_staff_cannot_reply_other_site_thread(self):
        thread = MessageThread.objects.create(
            legacy_id="other-site",
            subject="26 notes",
            unit=self.school_26,
        )
        _login(self.client, self.staff_18, "staff", "school-18")
        self.client.post(
            reverse("portal_team_message_send"),
            {"thread_id": thread.legacy_id, "body": "Cross"},
        )
        self.assertFalse(TeamMessage.objects.filter(thread=thread).exists())

    def test_inactive_staff_cannot_create_support(self):
        _login(self.client, self.inactive_staff, "staff", "school-18")
        response = self.client.post(
            reverse("portal_support_ticket_create"),
            {"subject": "Still here", "body": "Should fail"},
        )
        self.assertEqual(response.status_code, 302)
        self.assertIn("/portal/", response.url)
        self.assertFalse(SupportTicket.objects.exists())

    def test_ai_account_cannot_create_support(self):
        _login(self.client, self.ai_user, "admin")
        response = self.client.post(
            reverse("portal_support_ticket_create"),
            {"from_area": "admin", "subject": "AI", "body": "No"},
        )
        self.assertEqual(response.status_code, 403)
        self.assertFalse(SupportTicket.objects.exists())


class PreviewProductionGuardTests(TestCase):
    @override_settings(
        PORTAL_PREVIEW_MODE=True,
        SITE_URL="http://127.0.0.1:8000",
        ALLOWED_HOSTS=["localhost", "testserver", "127.0.0.1"],
    )
    def test_local_preview_still_allowed(self):
        self.assertTrue(portal_preview_mode())
        self.assertFalse(preview_bypass_forbidden())
        assert_preview_configuration_safe()

    @override_settings(
        PORTAL_PREVIEW_MODE=True,
        SITE_URL="https://yeanj.org",
        ALLOWED_HOSTS=["yeanj.org", "testserver"],
    )
    def test_production_preview_flag_does_not_bypass_auth(self):
        self.assertFalse(portal_preview_mode())
        self.assertTrue(preview_bypass_forbidden())
        with self.assertRaises(ImproperlyConfigured):
            assert_preview_configuration_safe()
        response = self.client.get(reverse("portal_staff_page", kwargs={"page": "dashboard"}))
        self.assertEqual(response.status_code, 302)
        self.assertIn("/portal/staff/login/", response.url)

    @override_settings(PORTAL_PREVIEW_MODE=False, SITE_URL="https://yeanj.org", ALLOWED_HOSTS=["yeanj.org"])
    def test_production_without_preview_flag_is_safe(self):
        self.assertFalse(portal_preview_mode())
        self.assertFalse(preview_bypass_forbidden())
        assert_preview_configuration_safe()

    @override_settings(
        PORTAL_PREVIEW_MODE=True,
        SITE_URL="http://127.0.0.1:8000",
        ALLOWED_HOSTS=["localhost", "testserver", "127.0.0.1"],
    )
    def test_isolated_preview_still_renders_staff_dashboard(self):
        response = self.client.get(reverse("portal_staff_page", kwargs={"page": "dashboard"}))
        self.assertEqual(response.status_code, 200)


@override_settings(PORTAL_PREVIEW_MODE=False)
class FourCsAuthorizationTests(P2FixtureMixin, TestCase):
    def setUp(self):
        self._p2_setup()
        self.profile_18 = PortalAgencyProfile.objects.create(
            unit=self.school_18,
            family=self.family_18,
            child=self.child_18,
            auth_number="A-18",
            weekly_copay=Decimal("26.50"),
        )
        self.week_18 = PortalAgencyContractWeek.objects.create(
            profile=self.profile_18,
            week_start=date(2026, 9, 7),
            week_end=date(2026, 9, 11),
            agency_amount=Decimal("110.00"),
            parent_amount=Decimal("26.50"),
        )
        self.profile_26 = PortalAgencyProfile.objects.create(
            unit=self.school_26,
            family=self.family_26,
            child=self.child_26,
            auth_number="A-26",
            weekly_copay=Decimal("26.50"),
        )
        self.week_26 = PortalAgencyContractWeek.objects.create(
            profile=self.profile_26,
            week_start=date(2026, 9, 7),
            week_end=date(2026, 9, 11),
            agency_amount=Decimal("110.00"),
            parent_amount=Decimal("26.50"),
        )

    def test_unauthenticated_week_post_does_not_change_record(self):
        response = self.client.post(
            reverse("portal_agency_week_received"),
            {"portal_area": "admin", "week_id": str(self.week_18.pk), "received": "1"},
        )
        self.assertEqual(response.status_code, 302)
        self.week_18.refresh_from_db()
        self.assertFalse(self.week_18.received)

    def test_authorized_staff_can_mark_received_at_assigned_school(self):
        _login(self.client, self.staff_18, "staff", "school-18")
        response = self.client.post(
            reverse("portal_agency_week_received"),
            {"portal_area": "staff", "week_id": str(self.week_18.pk), "received": "1"},
        )
        self.assertEqual(response.status_code, 302)
        self.week_18.refresh_from_db()
        self.assertTrue(self.week_18.received)

    def test_staff_cannot_mark_other_school_week(self):
        _login(self.client, self.staff_18, "staff", "school-18")
        self.client.post(
            reverse("portal_agency_week_received"),
            {"portal_area": "staff", "week_id": str(self.week_26.pk), "received": "1"},
        )
        self.week_26.refresh_from_db()
        self.assertFalse(self.week_26.received)

    def test_program_director_without_billing_cannot_modify_4cs(self):
        _login(self.client, self.pd_no_billing, "staff", "school-18")
        response = self.client.post(
            reverse("portal_agency_week_received"),
            {"portal_area": "staff", "week_id": str(self.week_18.pk), "received": "1"},
        )
        self.assertEqual(response.status_code, 403)
        self.week_18.refresh_from_db()
        self.assertFalse(self.week_18.received)

    def test_admin_can_edit_contract_dates(self):
        _login(self.client, self.admin_user, "admin")
        response = self.client.post(
            reverse("portal_agency_contract_dates"),
            {
                "portal_area": "admin",
                "profile_id": str(self.profile_18.pk),
                "auth_start": "2026-09-01",
                "auth_end": "2026-09-18",
            },
        )
        self.assertEqual(response.status_code, 302)
        self.profile_18.refresh_from_db()
        self.assertEqual(self.profile_18.auth_end, date(2026, 9, 18))

    def test_staff_cannot_delete_other_school_contract(self):
        _login(self.client, self.staff_18, "staff", "school-18")
        self.client.post(
            reverse("portal_agency_contract_delete"),
            {"portal_area": "staff", "profile_id": str(self.profile_26.pk)},
        )
        self.assertTrue(PortalAgencyProfile.objects.filter(pk=self.profile_26.pk).exists())

    def test_multi_site_staff_can_mark_assigned_school_26(self):
        _login(self.client, self.multi_staff, "staff", "school-26")
        response = self.client.post(
            reverse("portal_agency_week_received"),
            {"portal_area": "staff", "week_id": str(self.week_26.pk), "received": "1"},
        )
        self.assertEqual(response.status_code, 302)
        self.week_26.refresh_from_db()
        self.assertTrue(self.week_26.received)

    def test_ai_cannot_modify_4cs_week(self):
        _login(self.client, self.ai_user, "admin")
        response = self.client.post(
            reverse("portal_agency_week_received"),
            {"portal_area": "admin", "week_id": str(self.week_18.pk), "received": "1"},
        )
        self.assertEqual(response.status_code, 403)
        self.week_18.refresh_from_db()
        self.assertFalse(self.week_18.received)


@override_settings(PORTAL_PREVIEW_MODE=False)
class FamilyPlanAuthorizationTests(P2FixtureMixin, TestCase):
    def setUp(self):
        self._p2_setup()
        post_charge(
            self.family_18,
            self.child_18.name,
            "tuition",
            "40.00",
            date(2026, 9, 8),
            "Weekly tuition",
            notify=False,
        )

    def _plan_post(self, user, area, **extra):
        _login(self.client, user, area, "school-18")
        payload = {
            "portal_area": area,
            "action": "update_plan",
            "child_name": self.child_18.name,
            "billing_plan": "Weekly",
            "billing_amount": "55.00",
            "billing_type": "Private pay",
        }
        payload.update(extra)
        return self.client.post(
            reverse("portal_staff_billing_action", kwargs={"family_slug": "rivera"}),
            payload,
        )

    def test_unauthenticated_plan_post_does_not_change(self):
        before = self.child_18.billing_amount
        response = self.client.post(
            reverse("portal_staff_billing_action", kwargs={"family_slug": "rivera"}),
            {"portal_area": "admin", "action": "update_plan", "child_name": self.child_18.name, "billing_amount": "99"},
        )
        self.assertEqual(response.status_code, 302)
        self.assertIn("/portal/", response.url)
        self.child_18.refresh_from_db()
        self.assertEqual(self.child_18.billing_amount, before)

    def test_admin_can_edit_family_plan(self):
        response = self._plan_post(self.admin_user, "admin")
        self.assertEqual(response.status_code, 302)
        self.child_18.refresh_from_db()
        self.assertEqual(self.child_18.billing_amount, Decimal("55.00"))

    def test_authorized_staff_can_edit_family_plan(self):
        response = self._plan_post(self.staff_18, "staff")
        self.assertEqual(response.status_code, 302)
        self.child_18.refresh_from_db()
        self.assertEqual(self.child_18.billing_amount, Decimal("55.00"))

    def test_staff_without_plan_permission_cannot_edit(self):
        before = self.child_18.billing_amount
        response = self._plan_post(self.staff_no_perm, "staff")
        self.assertEqual(response.status_code, 302)
        self.child_18.refresh_from_db()
        self.assertEqual(self.child_18.billing_amount, before)
        self.assertFalse(PortalChildBillingPlan.objects.filter(child=self.child_18).exists())

    def test_viewing_billing_does_not_grant_plan_edit(self):
        _login(self.client, self.staff_no_perm, "staff", "school-18")
        page = self.client.get(reverse("portal_staff_family_billing", kwargs={"family_slug": "rivera"}))
        self.assertEqual(page.status_code, 200)
        before = self.child_18.billing_amount
        self._plan_post(self.staff_no_perm, "staff")
        self.child_18.refresh_from_db()
        self.assertEqual(self.child_18.billing_amount, before)

    def test_staff_without_plan_permission_can_still_record_cash(self):
        _login(self.client, self.staff_no_perm, "staff", "school-18")
        payments_before = PortalLedgerEntry.objects.filter(family=self.family_18, entry_type="payment").count()
        response = self.client.post(
            reverse("portal_staff_billing_action", kwargs={"family_slug": "rivera"}),
            {
                "portal_area": "staff",
                "action": "payment",
                "child_name": self.child_18.name,
                "amount": "10.00",
                "method": "cash",
                "date": "2026-09-09",
            },
        )
        self.assertEqual(response.status_code, 302)
        self.assertEqual(
            PortalLedgerEntry.objects.filter(family=self.family_18, entry_type="payment").count(),
            payments_before + 1,
        )

    def test_staff_cannot_edit_other_school_plan(self):
        _login(self.client, self.staff_18, "staff", "school-18")
        before = self.child_26.billing_amount
        self.client.post(
            reverse("portal_staff_billing_action", kwargs={"family_slug": "lee"}),
            {
                "portal_area": "staff",
                "action": "update_plan",
                "child_name": self.child_26.name,
                "billing_plan": "Weekly",
                "billing_amount": "88.00",
                "billing_type": "Private pay",
            },
        )
        self.child_26.refresh_from_db()
        self.assertEqual(self.child_26.billing_amount, before)

    def test_ai_cannot_edit_family_plan(self):
        before = self.child_18.billing_amount
        response = self._plan_post(self.ai_user, "admin")
        self.assertEqual(response.status_code, 403)
        self.child_18.refresh_from_db()
        self.assertEqual(self.child_18.billing_amount, before)


@override_settings(PORTAL_PREVIEW_MODE=False)
class WaitlistApprovalAuthorizationTests(P2FixtureMixin, TestCase):
    def setUp(self):
        self._p2_setup()
        self.app_18 = _make_application(self.family_18, location="school_18", status="waitlist")
        self.app_26 = _make_application(self.family_26, location="school_26", status="waitlist")

    def _approve(self, user, app, area="staff", unit_slug="school-18"):
        _login(self.client, user, area, unit_slug)
        url_name = "portal_admin_application_review" if area == "admin" else "portal_staff_application_review"
        return self.client.post(
            reverse(url_name, kwargs={"app_slug": str(app.reference)}),
            {"action": "approve", "member_start_date": "2026-09-15", "membership_amount": "0"},
        )

    def test_unauthenticated_approve_does_not_enroll(self):
        response = self.client.post(
            reverse("portal_staff_application_review", kwargs={"app_slug": str(self.app_18.reference)}),
            {"action": "approve", "member_start_date": "2026-09-15"},
        )
        self.assertEqual(response.status_code, 302)
        self.assertIn("/portal/staff/login/", response.url)
        self.app_18.refresh_from_db()
        self.assertEqual(self.app_18.status, "waitlist")

    def test_admin_can_approve_waitlist(self):
        response = self._approve(self.admin_user, self.app_18, area="admin")
        self.assertEqual(response.status_code, 302)
        self.app_18.refresh_from_db()
        self.assertEqual(self.app_18.status, "approved")

    def test_authorized_staff_can_approve_waitlist_at_assigned_school(self):
        response = self._approve(self.staff_18, self.app_18)
        self.assertEqual(response.status_code, 302)
        self.app_18.refresh_from_db()
        self.assertEqual(self.app_18.status, "approved")

    def test_staff_without_waitlist_permission_cannot_approve(self):
        response = self._approve(self.staff_no_perm, self.app_18)
        self.assertEqual(response.status_code, 302)
        self.app_18.refresh_from_db()
        self.assertEqual(self.app_18.status, "waitlist")

    def test_staff_cannot_approve_other_school_waitlist(self):
        response = self._approve(self.staff_18, self.app_26, unit_slug="school-18")
        self.assertEqual(response.status_code, 302)
        self.app_26.refresh_from_db()
        self.assertEqual(self.app_26.status, "waitlist")

    def test_multi_site_staff_can_approve_school_26(self):
        response = self._approve(self.multi_staff, self.app_26, unit_slug="school-26")
        self.assertEqual(response.status_code, 302)
        self.app_26.refresh_from_db()
        self.assertEqual(self.app_26.status, "approved")

    def test_ai_cannot_approve_waitlist(self):
        response = self._approve(self.ai_user, self.app_18, area="admin")
        self.assertEqual(response.status_code, 403)
        self.app_18.refresh_from_db()
        self.assertEqual(self.app_18.status, "waitlist")


@override_settings(PORTAL_PREVIEW_MODE=False)
class AccountBalanceSchoolScopeTests(P2FixtureMixin, TestCase):
    def setUp(self):
        self._p2_setup()
        post_charge(
            self.family_18, self.child_18.name, "tuition", "35.00", date(2026, 9, 8), "Tuition 18", notify=False
        )
        post_charge(
            self.family_26, self.child_26.name, "tuition", "45.00", date(2026, 9, 8), "Tuition 26", notify=False
        )

    def test_unauthenticated_mark_paid_does_not_write(self):
        response = self.client.post(
            reverse("portal_staff_account_balance_paid"),
            {"child_id": str(self.child_18.pk), "is_paid": "1"},
        )
        self.assertEqual(response.status_code, 302)
        self.assertFalse(PortalAccountBalancePaidMark.objects.exists())

    def test_admin_can_mark_paid(self):
        _login(self.client, self.admin_user, "admin")
        response = self.client.post(
            reverse("portal_account_balance_paid"),
            {"child_id": str(self.child_26.pk), "is_paid": "1"},
        )
        self.assertEqual(response.status_code, 302)
        self.assertTrue(PortalAccountBalancePaidMark.objects.get(child=self.child_26).is_paid)

    def test_authorized_staff_can_mark_paid_at_assigned_school(self):
        _login(self.client, self.staff_18, "staff", "school-18")
        response = self.client.post(
            reverse("portal_staff_account_balance_paid"),
            {"child_id": str(self.child_18.pk), "is_paid": "1"},
        )
        self.assertEqual(response.status_code, 302)
        self.assertTrue(PortalAccountBalancePaidMark.objects.get(child=self.child_18).is_paid)
        self.assertEqual(
            PortalLedgerEntry.objects.filter(family=self.family_18, entry_type="charge").count(),
            1,
        )

    def test_staff_cannot_mark_paid_other_school_by_pk(self):
        _login(self.client, self.staff_18, "staff", "school-18")
        self.client.post(
            reverse("portal_staff_account_balance_paid"),
            {"child_id": str(self.child_26.pk), "is_paid": "1"},
        )
        self.assertFalse(PortalAccountBalancePaidMark.objects.filter(child=self.child_26).exists())

    def test_program_director_without_billing_cannot_mark_paid(self):
        _login(self.client, self.pd_no_billing, "staff", "school-18")
        response = self.client.post(
            reverse("portal_staff_account_balance_paid"),
            {"child_id": str(self.child_18.pk), "is_paid": "1"},
        )
        self.assertEqual(response.status_code, 403)
        self.assertFalse(PortalAccountBalancePaidMark.objects.exists())

    def test_multi_site_staff_can_mark_paid_at_both_assigned_schools(self):
        _login(self.client, self.multi_staff, "staff", "school-26")
        self.client.post(
            reverse("portal_staff_account_balance_paid"),
            {"child_id": str(self.child_26.pk), "is_paid": "1"},
        )
        self.assertTrue(PortalAccountBalancePaidMark.objects.get(child=self.child_26).is_paid)
        self.client.post(
            reverse("portal_staff_account_balance_paid"),
            {"child_id": str(self.child_18.pk), "is_paid": "1"},
        )
        self.assertTrue(PortalAccountBalancePaidMark.objects.get(child=self.child_18).is_paid)

    def test_parent_cannot_mark_paid(self):
        self.client.force_login(self.parent_18)
        session = self.client.session
        session[PORTAL_AUTH_SESSION_KEY] = "parent"
        session.save()
        response = self.client.post(
            reverse("portal_staff_account_balance_paid"),
            {"child_id": str(self.child_18.pk), "is_paid": "1"},
        )
        self.assertEqual(response.status_code, 302)
        self.assertFalse(PortalAccountBalancePaidMark.objects.exists())

    def test_ai_cannot_mark_paid(self):
        _login(self.client, self.ai_user, "admin")
        response = self.client.post(
            reverse("portal_staff_account_balance_paid"),
            {"child_id": str(self.child_18.pk), "is_paid": "1"},
        )
        self.assertEqual(response.status_code, 403)
        self.assertFalse(PortalAccountBalancePaidMark.objects.exists())

    def test_cash_payment_still_works_for_authorized_staff(self):
        _login(self.client, self.staff_18, "staff", "school-18")
        response = self.client.post(
            reverse("portal_staff_billing_action", kwargs={"family_slug": "rivera"}),
            {
                "portal_area": "staff",
                "action": "payment",
                "child_name": self.child_18.name,
                "amount": "35.00",
                "method": "cash",
                "date": "2026-09-09",
            },
        )
        self.assertEqual(response.status_code, 302)
        self.assertEqual(
            PortalLedgerEntry.objects.filter(family=self.family_18, entry_type="payment").count(),
            1,
        )


@override_settings(PORTAL_PREVIEW_MODE=False)
class LoginProtectionTests(P2FixtureMixin, TestCase):
    def setUp(self):
        self._p2_setup()

    def test_existing_ip_lockout_still_applies(self):
        url = reverse("portal_staff_login")
        with self.settings(PORTAL_LOGIN_RATE_LIMIT=2, PORTAL_LOGIN_RATE_WINDOW_SECONDS=900):
            self.client.post(url, {"username": "nope", "password": "wrong"})
            self.client.post(url, {"username": "nope", "password": "wrong"})
            response = self.client.post(url, {"username": "nope", "password": "wrong"})
        self.assertContains(response, "Too many sign-in attempts")

    def test_account_lockout_across_ips(self):
        url = reverse("portal_staff_login")
        with self.settings(
            PORTAL_LOGIN_RATE_LIMIT=8,
            PORTAL_LOGIN_ACCOUNT_RATE_LIMIT=2,
            PORTAL_LOGIN_IP_RATE_LIMIT=40,
            PORTAL_LOGIN_RATE_WINDOW_SECONDS=900,
        ):
            self.client.post(url, {"username": "unit18", "password": "wrong"}, REMOTE_ADDR="10.0.0.1")
            self.client.post(url, {"username": "unit18", "password": "wrong"}, REMOTE_ADDR="10.0.0.2")
            locked = self.client.post(url, {"username": "unit18", "password": "wrong"}, REMOTE_ADDR="10.0.0.3")
            self.assertContains(locked, "Too many sign-in attempts")
            ok = self.client.post(
                url, {"username": "unit18", "password": "StaffPass123"}, REMOTE_ADDR="10.0.0.3"
            )
            self.assertContains(ok, "Too many sign-in attempts")

    def test_shared_school_ip_allows_other_accounts(self):
        url = reverse("portal_staff_login")
        with self.settings(
            PORTAL_LOGIN_RATE_LIMIT=8,
            PORTAL_LOGIN_ACCOUNT_RATE_LIMIT=8,
            PORTAL_LOGIN_IP_RATE_LIMIT=40,
            PORTAL_LOGIN_RATE_WINDOW_SECONDS=900,
        ):
            for _ in range(3):
                self.client.post(url, {"username": "nope", "password": "wrong"}, REMOTE_ADDR="10.1.1.1")
            response = self.client.post(
                url, {"username": "unit18", "password": "StaffPass123"}, REMOTE_ADDR="10.1.1.1"
            )
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.url, reverse("portal_staff_page", kwargs={"page": "dashboard"}))

    def test_invalid_login_does_not_reveal_account_existence(self):
        missing = self.client.post(reverse("portal_parent_login"), {"username": "ghost", "password": "wrong"})
        unlinked = self.client.post(
            reverse("portal_parent_login"), {"username": "unit18", "password": "StaffPass123"}
        )
        self.assertContains(missing, "Invalid username or password.")
        self.assertContains(unlinked, "Invalid username or password.")
        self.assertNotContains(unlinked, "linked to a parent")
        self.assertNotContains(missing, "linked to a parent")

    def test_legitimate_parent_and_admin_login_still_work(self):
        parent = self.client.post(
            reverse("portal_parent_login"), {"username": "rivera", "password": "ParentPass123"}
        )
        self.assertEqual(parent.status_code, 302)
        self.client.logout()
        admin = self.client.post(
            reverse("portal_admin_login"), {"username": "yeaadmin", "password": "AdminPass123"}
        )
        self.assertEqual(admin.status_code, 302)

    def test_lockout_expires_with_window_not_permanent(self):
        url = reverse("portal_staff_login")
        with self.settings(PORTAL_LOGIN_RATE_LIMIT=1, PORTAL_LOGIN_RATE_WINDOW_SECONDS=1):
            self.client.post(url, {"username": "nope", "password": "wrong"})
            locked = self.client.post(url, {"username": "nope", "password": "wrong"})
            self.assertContains(locked, "Too many sign-in attempts")
            cache.clear()
            later = self.client.post(url, {"username": "unit18", "password": "StaffPass123"})
        self.assertEqual(later.status_code, 302)

    def test_password_reset_rate_limit_is_generic(self):
        url = reverse("portal_parent_password_reset")
        with self.settings(PORTAL_PASSWORD_RESET_RATE_LIMIT=1, PORTAL_PASSWORD_RESET_RATE_WINDOW_SECONDS=900):
            first = self.client.post(url, {"email": "rivera@example.com"})
            self.assertEqual(first.status_code, 302)
            second = self.client.post(url, {"email": "rivera@example.com"})
        self.assertContains(second, "Too many password reset attempts")
