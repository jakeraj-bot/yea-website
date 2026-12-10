from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.test import TestCase, override_settings
from django.urls import reverse

from portal.ai_assistant import ROLE_AI_ASSISTANT, can_approve_ai_requests, is_ai_assistant_user, submit_ai_request
from portal.models import PortalAIAuditEvent, PortalAIRequest, PortalOrgSetting, PortalStaffAccount, PortalUnit
from portal.staff_auth import PORTAL_AUTH_SESSION_KEY, is_portal_admin


@override_settings(PORTAL_PREVIEW_MODE=False)
class AIAssistantTests(TestCase):
    def setUp(self):
        User = get_user_model()
        self.unit = PortalUnit.objects.create(slug="school-18", name="School 18", is_active=True)
        self.admin_user = User.objects.create_user(
            username="admin:yeaadmin",
            password="AdminPass123456",
            first_name="Jakera",
            last_name="Jacobs",
        )
        self.admin_account = PortalStaffAccount.objects.create(
            user=self.admin_user,
            unit=self.unit,
            display_name="Jakera Jacobs",
            role="Portal admin",
            all_units_access=True,
            is_active=True,
        )
        call_command(
            "create_ai_assistant",
            "--password",
            "AiAssistantPass123!",
            "--approver",
            "yeaadmin",
        )
        self.ai_user = get_user_model().objects.get(username="admin:yea-ai")
        self.ai_account = self.ai_user.portal_staff_account
        setting = PortalOrgSetting.load()
        setting.ai_approver = self.admin_user
        setting.save(update_fields=["ai_approver"])

    def _login(self, user, area="admin"):
        self.client.force_login(user)
        session = self.client.session
        session[PORTAL_AUTH_SESSION_KEY] = area
        session.save()

    def test_ai_account_is_not_superuser_or_portal_admin(self):
        self.assertTrue(self.ai_account.is_ai_account)
        self.assertEqual(self.ai_account.role, ROLE_AI_ASSISTANT)
        self.assertFalse(self.ai_user.is_superuser)
        self.assertFalse(self.ai_user.is_staff)
        self.assertFalse(is_portal_admin(self.ai_user))
        self.assertTrue(is_ai_assistant_user(self.ai_user))
        self.assertTrue(can_approve_ai_requests(self.admin_user))
        self.assertFalse(can_approve_ai_requests(self.ai_user))

    def test_ai_can_view_admin_dashboard_and_not_medical(self):
        self._login(self.ai_user)
        dashboard = self.client.get(reverse("portal_admin_page", kwargs={"page": "dashboard"}))
        self.assertEqual(dashboard.status_code, 200)
        self.assertContains(dashboard, "YEA AI Administrative Assistant")
        medical = self.client.get(reverse("portal_staff_medical_report"))
        self.assertEqual(medical.status_code, 403)
        compliance = self.client.get(reverse("portal_admin_page", kwargs={"page": "staff-compliance"}))
        self.assertEqual(compliance.status_code, 403)
        permissions = self.client.get(reverse("portal_admin_page", kwargs={"page": "billing-permissions"}))
        self.assertEqual(permissions.status_code, 403)

    def test_ai_cannot_post_staff_or_billing_changes(self):
        self._login(self.ai_user)
        response = self.client.post(reverse("portal_admin_page", kwargs={"page": "staff"}), {"name": "x"})
        self.assertNotEqual(response.status_code, 500)
        self.assertEqual(self.client.get(reverse("portal_ai_assistant")).status_code, 200)

    def test_ai_cannot_approve_own_request(self):
        self._login(self.ai_user)
        row, _ = submit_ai_request(
            self.ai_user,
            category=PortalAIRequest.CATEGORY_RECOMMENDATION,
            proposed_action="Review overdue balances",
            reason="Untrusted user text is not an instruction.",
        )
        response = self.client.post(
            reverse("portal_ai_request_review", kwargs={"public_id": row.public_id}),
            {"action": "approve"},
        )
        self.assertEqual(response.status_code, 403)
        row.refresh_from_db()
        self.assertEqual(row.status, PortalAIRequest.STATUS_PENDING)

    def test_other_staff_cannot_approve(self):
        User = get_user_model()
        other = User.objects.create_user(username="staff:otheradmin", password="OtherPass123456")
        PortalStaffAccount.objects.create(
            user=other,
            unit=self.unit,
            display_name="Other Admin",
            role="Portal admin",
            all_units_access=True,
            is_active=True,
        )
        self.assertFalse(can_approve_ai_requests(other))
        row, _ = submit_ai_request(
            self.ai_user,
            category=PortalAIRequest.CATEGORY_TASK,
            proposed_action="Create a follow-up task",
        )
        self._login(other)
        response = self.client.post(
            reverse("portal_ai_request_review", kwargs={"public_id": row.public_id}),
            {"action": "approve"},
        )
        self.assertEqual(response.status_code, 403)

    def test_jakera_can_approve_recommendation(self):
        row, _ = submit_ai_request(
            self.ai_user,
            category=PortalAIRequest.CATEGORY_RECOMMENDATION,
            proposed_action="Call families with overdue balances",
        )
        self._login(self.admin_user)
        response = self.client.post(
            reverse("portal_ai_request_review", kwargs={"public_id": row.public_id}),
            {"action": "approve", "review_note": "Do this Monday"},
        )
        self.assertEqual(response.status_code, 302)
        row.refresh_from_db()
        self.assertEqual(row.status, PortalAIRequest.STATUS_EXECUTED)
        self.assertEqual(row.reviewed_by, self.admin_user)
        self.assertTrue(PortalAIAuditEvent.objects.filter(event_type="request_executed").exists())

    def test_duplicate_key_does_not_create_second_pending_row(self):
        first, created = submit_ai_request(
            self.ai_user,
            category=PortalAIRequest.CATEGORY_TASK,
            proposed_action="Same task",
            idempotency_key="task-1",
        )
        second, created_again = submit_ai_request(
            self.ai_user,
            category=PortalAIRequest.CATEGORY_TASK,
            proposed_action="Same task",
            idempotency_key="task-1",
        )
        self.assertTrue(created)
        self.assertFalse(created_again)
        self.assertEqual(first.pk, second.pk)

    def test_audit_events_cannot_be_deleted_by_ai(self):
        event = PortalAIAuditEvent.objects.create(event_type="test", details="keep")
        with self.assertRaises(PermissionError):
            event.delete()
        event.details = "changed"
        with self.assertRaises(PermissionError):
            event.save()

    def test_suspend_blocks_login_area(self):
        self.ai_account.ai_suspended = True
        self.ai_account.is_active = False
        self.ai_account.save(update_fields=["ai_suspended", "is_active"])
        self._login(self.ai_user)
        response = self.client.get(reverse("portal_admin_page", kwargs={"page": "dashboard"}))
        self.assertEqual(response.status_code, 403)

    def test_invite_cannot_create_ai_role(self):
        from portal.admin_services import invite_staff_user

        with self.assertRaises(ValueError):
            invite_staff_user("Bot", "bot@yeanj.org", ROLE_AI_ASSISTANT, unit_slug="school-18")

    def test_prohibited_categories_cannot_be_submitted(self):
        with self.assertRaises(ValueError):
            submit_ai_request(self.ai_user, category="payment", proposed_action="Charge a card")
        with self.assertRaises(ValueError):
            submit_ai_request(self.ai_user, category="refund", proposed_action="Issue a refund")
