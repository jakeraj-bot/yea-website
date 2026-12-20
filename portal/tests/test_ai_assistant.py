import sqlite3
import time
from concurrent.futures import ThreadPoolExecutor
from queue import Queue
from threading import Barrier, Event
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.management import CommandError, call_command
from django.db import connection, transaction
from django.db.utils import OperationalError
from django.test import TestCase, TransactionTestCase, override_settings
from django.urls import reverse

from portal.ai_assistant import (
    ROLE_AI_ASSISTANT,
    _is_sqlite_transient_lock,
    can_approve_ai_requests,
    decide_ai_request,
    is_ai_assistant_user,
    redact_error_text,
    redact_text,
    set_ai_assistant_suspended,
    submit_ai_request,
)
from portal.models import (
    PortalAIAuditEvent,
    PortalAIRequest,
    PortalFamily,
    PortalOrgSetting,
    PortalParentAccount,
    PortalStaffAccount,
    PortalUnit,
)
from portal.staff_auth import PORTAL_AUTH_SESSION_KEY, is_portal_admin


AI_PASSWORD = "YEA-Queue-Review-9kP2!"


def _create_ai_assistant(approver="yeaadmin", password=AI_PASSWORD):
    with patch(
        "portal.management.commands.create_ai_assistant.getpass",
        side_effect=[password, password],
    ):
        call_command("create_ai_assistant", "--approver", approver)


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
        _create_ai_assistant()
        self.ai_user = get_user_model().objects.get(username="admin:yea-ai")
        self.ai_account = self.ai_user.portal_staff_account
        self.family = PortalFamily.objects.create(
            unit=self.unit,
            slug="test-family",
            name="Test Family",
            primary_contact="Parent One",
            status="Active",
            program_label="After-School",
        )
        self.parent_user = User.objects.create_user(
            username="parent:queue",
            password="ParentPass123456",
            email="parent@example.com",
        )
        PortalParentAccount.objects.create(user=self.parent_user, family=self.family)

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
        stripe_report = self.client.get(reverse("portal_admin_data_report", kwargs={"report_slug": "stripe-settlement"}))
        self.assertEqual(stripe_report.status_code, 403)
        profile = self.client.get(reverse("portal_admin_family_detail", kwargs={"family_slug": self.family.slug}))
        self.assertEqual(profile.status_code, 403)

    def test_ai_cannot_post_staff_or_billing_changes(self):
        self._login(self.ai_user)
        before = PortalStaffAccount.objects.count()
        response = self.client.post(reverse("portal_admin_staff_invite"), {"name": "x", "email": "x@example.com", "role": "Unit staff"})
        self.assertEqual(response.status_code, 403)
        self.assertEqual(PortalStaffAccount.objects.count(), before)
        billing = self.client.post(
            reverse("portal_admin_family_billing", kwargs={"family_slug": self.family.slug}),
            {"amount": "1"},
        )
        self.assertEqual(billing.status_code, 403)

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
        row.refresh_from_db()
        self.assertEqual(row.status, PortalAIRequest.STATUS_PENDING)

    def test_ordinary_save_cannot_change_ai_approver(self):
        User = get_user_model()
        other = User.objects.create_user(username="admin:other", password="OtherPass123456")
        PortalStaffAccount.objects.create(
            user=other,
            unit=self.unit,
            display_name="Other Admin",
            role="Portal admin",
            all_units_access=True,
            is_active=True,
        )
        setting = PortalOrgSetting.load()
        original = setting.ai_approver_id
        setting.ai_approver = other
        setting.save()
        setting.refresh_from_db()
        self.assertEqual(setting.ai_approver_id, original)

    def test_jakera_recommendation_is_recorded_not_executed(self):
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
        self.assertEqual(row.status, PortalAIRequest.STATUS_RECORDED)
        self.assertEqual(row.reviewed_by, self.admin_user)
        self.assertTrue(PortalAIAuditEvent.objects.filter(event_type="request_recorded").exists())

    def test_task_approval_is_manual_action_required(self):
        row, _ = submit_ai_request(
            self.ai_user,
            category=PortalAIRequest.CATEGORY_TASK,
            proposed_action="Follow up with a family",
        )
        self._login(self.admin_user)
        self.client.post(
            reverse("portal_ai_request_review", kwargs={"public_id": row.public_id}),
            {"action": "approve"},
        )
        row.refresh_from_db()
        self.assertEqual(row.status, PortalAIRequest.STATUS_MANUAL)
        detail = self.client.get(reverse("portal_ai_request_detail", kwargs={"public_id": row.public_id}))
        self.assertContains(detail, "Approved – Manual Action Required")
        self.assertNotContains(detail, 'name="action" value="approve"')
        self.assertNotContains(detail, 'name="action" value="revise"')
        self.assertNotContains(detail, "Cancel request")
        self.assertNotContains(detail, 'name="action" value="reject"')

    def test_duplicate_approval_does_not_execute_twice(self):
        row, _ = submit_ai_request(
            self.ai_user,
            category=PortalAIRequest.CATEGORY_ENROLLMENT,
            proposed_action="Update contact",
            object_type="family",
            object_id=str(self.family.pk),
            proposed_payload={"primary_contact": "Parent Two"},
        )
        self._login(self.admin_user)
        url = reverse("portal_ai_request_review", kwargs={"public_id": row.public_id})
        first = self.client.post(url, {"action": "approve"})
        second = self.client.post(url, {"action": "approve"})
        self.assertEqual(first.status_code, 302)
        self.assertEqual(second.status_code, 302)
        row.refresh_from_db()
        self.assertEqual(row.status, PortalAIRequest.STATUS_EXECUTED)
        self.family.refresh_from_db()
        self.assertEqual(self.family.primary_contact, "Parent Two")

    def test_stale_record_requires_review_again(self):
        row, _ = submit_ai_request(
            self.ai_user,
            category=PortalAIRequest.CATEGORY_ENROLLMENT,
            proposed_action="Update contact",
            object_type="family",
            object_id=str(self.family.pk),
            proposed_payload={"primary_contact": "Parent Two"},
        )
        self.family.primary_contact = "Changed Later"
        self.family.save(update_fields=["primary_contact"])
        self._login(self.admin_user)
        before = self.client.get(reverse("portal_ai_request_detail", kwargs={"public_id": row.public_id}))
        self.assertContains(before, "The underlying record changed after this request was written")
        self.assertContains(before, 'name="action" value="approve"')
        self.client.post(
            reverse("portal_ai_request_review", kwargs={"public_id": row.public_id}),
            {"action": "approve"},
        )
        row.refresh_from_db()
        self.assertTrue(row.stale)
        self.assertEqual(row.status, PortalAIRequest.STATUS_PENDING)
        self.family.refresh_from_db()
        self.assertEqual(self.family.primary_contact, "Changed Later")
        detail = self.client.get(reverse("portal_ai_request_detail", kwargs={"public_id": row.public_id}))
        self.assertContains(detail, "needs review again")
        self.assertContains(detail, "The underlying record changed after this request was written")
        self.assertContains(detail, 'name="action" value="approve"')
        self.assertContains(detail, "Changed Later")
        second = self.client.post(
            reverse("portal_ai_request_review", kwargs={"public_id": row.public_id}),
            {"action": "approve"},
        )
        self.assertEqual(second.status_code, 302)
        row.refresh_from_db()
        self.assertEqual(row.status, PortalAIRequest.STATUS_EXECUTED)
        self.assertFalse(row.stale)
        self.family.refresh_from_db()
        self.assertEqual(self.family.primary_contact, "Parent Two")
        done = self.client.get(reverse("portal_ai_request_detail", kwargs={"public_id": row.public_id}))
        self.assertNotContains(done, 'name="action" value="approve"')
        self.assertNotContains(done, "The underlying record changed after this request was written")
        self.assertContains(done, "Reverse enrollment change")

    def test_pending_request_still_shows_decision_buttons(self):
        row, _ = submit_ai_request(
            self.ai_user,
            category=PortalAIRequest.CATEGORY_TASK,
            proposed_action="Follow up with a family",
        )
        self._login(self.admin_user)
        detail = self.client.get(reverse("portal_ai_request_detail", kwargs={"public_id": row.public_id}))
        self.assertContains(detail, 'name="action" value="approve"')
        self.assertContains(detail, 'name="action" value="revise"')
        self.assertContains(detail, 'name="action" value="reject"')

    def test_reversal_skips_later_legitimate_changes(self):
        row, _ = submit_ai_request(
            self.ai_user,
            category=PortalAIRequest.CATEGORY_ENROLLMENT,
            proposed_action="Update contact",
            object_type="family",
            object_id=str(self.family.pk),
            proposed_payload={"primary_contact": "Parent Two"},
        )
        self._login(self.admin_user)
        self.client.post(
            reverse("portal_ai_request_review", kwargs={"public_id": row.public_id}),
            {"action": "approve"},
        )
        self.family.refresh_from_db()
        self.family.primary_contact = "Parent Three"
        self.family.save(update_fields=["primary_contact"])
        response = self.client.post(reverse("portal_ai_request_reverse", kwargs={"public_id": row.public_id}))
        self.assertEqual(response.status_code, 302)
        row.refresh_from_db()
        self.family.refresh_from_db()
        self.assertNotEqual(row.status, PortalAIRequest.STATUS_REVERSED)
        self.assertEqual(self.family.primary_contact, "Parent Three")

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

    def test_existing_approved_request_is_reused(self):
        first, created = submit_ai_request(
            self.ai_user,
            category=PortalAIRequest.CATEGORY_TASK,
            proposed_action="Approved task",
            idempotency_key="approved-1",
        )
        self.assertTrue(created)
        first.status = PortalAIRequest.STATUS_APPROVED
        first.save(update_fields=["status"])
        second, created_again = submit_ai_request(
            self.ai_user,
            category=PortalAIRequest.CATEGORY_TASK,
            proposed_action="Approved task again",
            idempotency_key="approved-1",
        )
        self.assertFalse(created_again)
        self.assertEqual(first.pk, second.pk)
        self.assertEqual(second.status, PortalAIRequest.STATUS_APPROVED)
        self.assertEqual(
            PortalAIRequest.objects.filter(submitted_by=self.ai_user, idempotency_key="approved-1").count(),
            1,
        )

    def test_closed_request_allows_new_row_for_same_key(self):
        for status in (
            PortalAIRequest.STATUS_EXECUTED,
            PortalAIRequest.STATUS_CANCELLED,
            PortalAIRequest.STATUS_REJECTED,
        ):
            key = f"closed-{status}"
            first, created = submit_ai_request(
                self.ai_user,
                category=PortalAIRequest.CATEGORY_TASK,
                proposed_action=f"Closed {status}",
                idempotency_key=key,
            )
            self.assertTrue(created)
            first.status = status
            first.save(update_fields=["status"])
            second, created_again = submit_ai_request(
                self.ai_user,
                category=PortalAIRequest.CATEGORY_TASK,
                proposed_action=f"Closed {status} retry",
                idempotency_key=key,
            )
            self.assertTrue(created_again)
            self.assertNotEqual(first.pk, second.pk)
            self.assertEqual(second.status, PortalAIRequest.STATUS_PENDING)

    def test_distinct_keys_create_separate_requests(self):
        first, _ = submit_ai_request(
            self.ai_user,
            category=PortalAIRequest.CATEGORY_TASK,
            proposed_action="First key",
            idempotency_key="key-one",
        )
        second, created = submit_ai_request(
            self.ai_user,
            category=PortalAIRequest.CATEGORY_TASK,
            proposed_action="Second key",
            idempotency_key="key-two",
        )
        self.assertTrue(created)
        self.assertNotEqual(first.pk, second.pk)
        self.assertEqual(
            PortalAIRequest.objects.filter(submitted_by=self.ai_user, idempotency_key__in=["key-one", "key-two"]).count(),
            2,
        )

    def test_same_key_is_scoped_to_submitter(self):
        User = get_user_model()
        other_user = User.objects.create_user(
            username="admin:yea-ai-b",
            password=AI_PASSWORD,
            first_name="YEA",
            last_name="Assistant B",
        )
        PortalStaffAccount.objects.create(
            user=other_user,
            unit=self.unit,
            display_name="YEA Assistant B",
            role=ROLE_AI_ASSISTANT,
            all_units_access=True,
            is_active=True,
            is_ai_account=True,
        )
        first, _ = submit_ai_request(
            self.ai_user,
            category=PortalAIRequest.CATEGORY_TASK,
            proposed_action="Shared key for A",
            idempotency_key="shared-key",
        )
        second, created = submit_ai_request(
            other_user,
            category=PortalAIRequest.CATEGORY_TASK,
            proposed_action="Shared key for B",
            idempotency_key="shared-key",
        )
        self.assertTrue(created)
        self.assertNotEqual(first.pk, second.pk)
        self.assertEqual(first.submitted_by_id, self.ai_user.pk)
        self.assertEqual(second.submitted_by_id, other_user.pk)

    def test_non_ai_user_cannot_submit_even_with_matching_key(self):
        submit_ai_request(
            self.ai_user,
            category=PortalAIRequest.CATEGORY_TASK,
            proposed_action="AI owned",
            idempotency_key="guarded-key",
        )
        with self.assertRaises(ValueError):
            submit_ai_request(
                self.admin_user,
                category=PortalAIRequest.CATEGORY_TASK,
                proposed_action="Admin should not submit",
                idempotency_key="guarded-key",
            )
        self.assertEqual(
            PortalAIRequest.objects.filter(idempotency_key="guarded-key").count(),
            1,
        )

    def test_prohibited_categories_remain_blocked(self):
        before = PortalAIRequest.objects.count()
        for category in ("payment", "refund", "permission", "security"):
            with self.assertRaises(ValueError):
                submit_ai_request(
                    self.ai_user,
                    category=category,
                    proposed_action="Should be blocked",
                    idempotency_key=f"blocked-{category}",
                )
        self.assertEqual(PortalAIRequest.objects.count(), before)

    def test_communication_rejects_invalid_recipients(self):
        with self.assertRaises(ValueError):
            submit_ai_request(
                self.ai_user,
                category=PortalAIRequest.CATEGORY_COMMUNICATION,
                proposed_action="Email parents",
                proposed_payload={"recipients": "not-an-email", "body": "Hello", "subject": "Hi"},
            )
        self.assertFalse(
            PortalAIRequest.objects.filter(category=PortalAIRequest.CATEGORY_COMMUNICATION).exists()
        )

    def test_sensitive_text_is_redacted(self):
        self.assertIn("[redacted]", redact_text("SSN 123-45-6789"))
        self.assertIn("[redacted]", redact_text("4111 1111 1111 1111"))

    def test_audit_events_cannot_be_deleted_or_bulk_updated(self):
        event = PortalAIAuditEvent.objects.create(event_type="test", details="keep")
        with self.assertRaises(PermissionError):
            event.delete()
        event.details = "changed"
        with self.assertRaises(PermissionError):
            event.save()
        with self.assertRaises(PermissionError):
            PortalAIAuditEvent.objects.all().delete()
        with self.assertRaises(PermissionError):
            PortalAIAuditEvent.objects.all().update(details="x")

    def test_ai_cannot_see_audit_log(self):
        PortalAIAuditEvent.objects.create(event_type="secret", details="keep")
        self._login(self.ai_user)
        response = self.client.get(reverse("portal_ai_assistant"))
        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, "secret")

    def test_suspend_blocks_login_area(self):
        self.ai_account.ai_suspended = True
        self.ai_account.is_active = False
        self.ai_account.save(update_fields=["ai_suspended", "is_active"])
        self._login(self.ai_user)
        response = self.client.get(reverse("portal_admin_page", kwargs={"page": "dashboard"}))
        self.assertEqual(response.status_code, 403)

    def test_suspend_deactivates_django_user_before_code_rollback(self):
        from portal.staff_auth import get_staff_account

        set_ai_assistant_suspended(True)
        self.ai_user.refresh_from_db()
        self.ai_account.refresh_from_db()
        self.assertFalse(self.ai_user.is_active)
        self.assertFalse(self.ai_account.is_active)
        self.assertTrue(self.ai_account.ai_suspended)
        self.assertIsNone(get_staff_account(self.ai_user))

    def test_suspend_invalidates_existing_ai_session(self):
        self._login(self.ai_user)
        before = self.client.get(reverse("portal_admin_page", kwargs={"page": "dashboard"}))
        self.assertEqual(before.status_code, 200)
        set_ai_assistant_suspended(True)
        after = self.client.get(reverse("portal_admin_page", kwargs={"page": "dashboard"}))
        self.assertFalse(after.wsgi_request.user.is_authenticated)
        self.assertNotEqual(after.status_code, 200)

    def test_invite_cannot_create_ai_role(self):
        from portal.admin_services import invite_staff_user

        with self.assertRaises(ValueError):
            invite_staff_user("Bot", "bot@yeanj.org", ROLE_AI_ASSISTANT, unit_slug="school-18")

    def test_prohibited_categories_cannot_be_submitted(self):
        with self.assertRaises(ValueError):
            submit_ai_request(self.ai_user, category="payment", proposed_action="Charge a card")
        with self.assertRaises(ValueError):
            submit_ai_request(self.ai_user, category="refund", proposed_action="Issue a refund")

    def test_create_command_requires_approver_and_hidden_password(self):
        with self.assertRaises(CommandError):
            call_command("create_ai_assistant")

    def test_create_command_refuses_to_convert_existing_staff(self):
        User = get_user_model()
        User.objects.create_user(username="admin:regular", password="RegularPass123456")
        PortalStaffAccount.objects.create(
            user=User.objects.get(username="admin:regular"),
            unit=self.unit,
            display_name="Regular",
            role="Unit staff",
            is_active=True,
        )
        with patch(
            "portal.management.commands.create_ai_assistant.getpass",
            side_effect=[AI_PASSWORD, AI_PASSWORD],
        ):
            with self.assertRaises(CommandError):
                call_command("create_ai_assistant", "--approver", "yeaadmin", "--username", "regular")

    def test_parent_staff_admin_logins_still_work(self):
        User = get_user_model()
        staff = User.objects.create_user(username="staff:unit18", password="StaffPass123456")
        PortalStaffAccount.objects.create(
            user=staff,
            unit=self.unit,
            display_name="Unit Staff",
            role="Unit director",
            is_active=True,
        )
        self._login(self.parent_user, "parent")
        self.assertEqual(self.client.get(reverse("portal_parent_page", kwargs={"page": "dashboard"})).status_code, 200)
        self._login(staff, "staff")
        self.assertEqual(self.client.get(reverse("portal_staff_page", kwargs={"page": "dashboard"})).status_code, 200)
        self._login(self.admin_user, "admin")
        self.assertEqual(self.client.get(reverse("portal_admin_page", kwargs={"page": "dashboard"})).status_code, 200)
        self.assertEqual(self.client.get(reverse("portal_admin_page", kwargs={"page": "staff-compliance"})).status_code, 200)

    def test_create_command_refuses_existing_regular_user(self):
        User = get_user_model()
        User.objects.create_user(username="admin:plain", password="PlainPass123456")
        with patch(
            "portal.management.commands.create_ai_assistant.getpass",
            side_effect=[AI_PASSWORD, AI_PASSWORD],
        ):
            with self.assertRaises(CommandError):
                call_command("create_ai_assistant", "--approver", "yeaadmin", "--username", "plain")
        self.assertFalse(PortalStaffAccount.objects.filter(user__username="admin:plain", is_ai_account=True).exists())

    def test_create_command_requires_matching_django_password(self):
        with patch(
            "portal.management.commands.create_ai_assistant.getpass",
            side_effect=["short", "short"],
        ):
            with self.assertRaises(CommandError):
                call_command("create_ai_assistant", "--approver", "yeaadmin", "--username", "yea-ai-weak")
        self.assertFalse(get_user_model().objects.filter(username="admin:yea-ai-weak").exists())
        with patch(
            "portal.management.commands.create_ai_assistant.getpass",
            side_effect=[AI_PASSWORD, "Different-Queue-9kP2!"],
        ):
            with self.assertRaises(CommandError):
                call_command("create_ai_assistant", "--approver", "yeaadmin", "--username", "yea-ai-mismatch")
        self.assertFalse(get_user_model().objects.filter(username="admin:yea-ai-mismatch").exists())

    def test_create_command_validates_approver_before_creating(self):
        before = get_user_model().objects.count()
        with patch(
            "portal.management.commands.create_ai_assistant.getpass",
            side_effect=[AI_PASSWORD, AI_PASSWORD],
        ):
            with self.assertRaises(CommandError):
                call_command("create_ai_assistant", "--approver", "missing-approver", "--username", "yea-ai-new")
        self.assertEqual(get_user_model().objects.count(), before)
        self.assertFalse(get_user_model().objects.filter(username="admin:yea-ai-new").exists())

    def test_org_setting_queryset_cannot_reassign_approver(self):
        User = get_user_model()
        other = User.objects.create_user(username="admin:intruder", password="OtherPass123456")
        original = PortalOrgSetting.load().ai_approver_id
        PortalOrgSetting.objects.all().update(ai_approver=other, practice_parent_enabled=True)
        setting = PortalOrgSetting.load()
        self.assertEqual(setting.ai_approver_id, original)

    def test_direct_urls_and_alternate_endpoints_are_denied(self):
        self._login(self.ai_user)
        blocked = [
            reverse("portal_admin_family_email", kwargs={"family_slug": self.family.slug}),
            reverse("portal_admin_family_notes", kwargs={"family_slug": self.family.slug}),
            reverse("portal_admin_family_pickup", kwargs={"family_slug": self.family.slug}),
            reverse("portal_staff_medical_report"),
            reverse("portal_admin_data_report", kwargs={"report_slug": "stripe-settlement"}) + "?format=csv",
            reverse("portal_admin_data_report", kwargs={"report_slug": "member-information"}) + "?format=csv",
            reverse("portal_admin_member_information_report"),
            reverse("portal_admin_emergency_contact_report"),
            reverse("portal_staff_emergency_contact_report"),
            "/admin/",
            reverse("portal_parent_page", kwargs={"page": "dashboard"}),
            reverse("portal_staff_unit_switch") + "?unit_slug=school-18",
            reverse("portal_admin_page", kwargs={"page": "staff"}),
            reverse("portal_admin_page", kwargs={"page": "email-settings"}),
        ]
        for url in blocked:
            response = self.client.get(url)
            self.assertEqual(response.status_code, 403, url)

    def test_blocked_writes_leave_database_unchanged(self):
        from portal.models import AttendanceRecord, PortalFamilyNote

        notes_before = PortalFamilyNote.objects.count()
        attendance_before = AttendanceRecord.objects.count()
        contact = self.family.primary_contact
        self._login(self.ai_user)
        self.assertEqual(
            self.client.post(
                reverse("portal_staff_attendance_checkin"),
                {"child_name": "Test Child", "date": "2026-12-10"},
            ).status_code,
            403,
        )
        self.assertEqual(
            self.client.post(
                reverse("portal_admin_family_note_add", kwargs={"family_slug": self.family.slug}),
                {"body": "secret note"},
            ).status_code,
            403,
        )
        self.assertEqual(
            self.client.post(
                reverse("portal_ai_request_review", kwargs={"public_id": "YEA-AI-000001"}),
                {"action": "approve"},
            ).status_code,
            403,
        )
        self.assertEqual(PortalFamilyNote.objects.count(), notes_before)
        self.assertEqual(AttendanceRecord.objects.count(), attendance_before)
        self.family.refresh_from_db()
        self.assertEqual(self.family.primary_contact, contact)

    def test_attendance_page_does_not_expose_medical_report(self):
        self._login(self.ai_user)
        response = self.client.get(reverse("portal_admin_page", kwargs={"page": "attendance"}))
        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, "Medical report (PDF)")
        self.assertNotContains(response, "portal-med-tooltip")

    def test_other_admin_cannot_view_audit_or_change_approver(self):
        User = get_user_model()
        other = User.objects.create_user(username="admin:second", password="OtherPass123456")
        PortalStaffAccount.objects.create(
            user=other,
            unit=self.unit,
            display_name="Second Admin",
            role="Portal admin",
            all_units_access=True,
            is_active=True,
        )
        PortalAIAuditEvent.objects.create(event_type="secret-audit", details="keep")
        self._login(other)
        home = self.client.get(reverse("portal_ai_assistant"))
        self.assertNotEqual(home.status_code, 200)
        self.assertNotContains(home, "secret-audit", status_code=home.status_code)
        self.assertEqual(
            self.client.post(reverse("portal_ai_account_suspend"), {"suspend": "1"}).status_code,
            403,
        )
        self.ai_account.refresh_from_db()
        self.assertFalse(self.ai_account.ai_suspended)

    def test_unique_public_ids_and_communication_stays_manual(self):
        ids = {
            submit_ai_request(self.ai_user, category=PortalAIRequest.CATEGORY_TASK, proposed_action=f"Task {index}")[0].public_id
            for index in range(5)
        }
        self.assertEqual(len(ids), 5)
        row, _ = submit_ai_request(
            self.ai_user,
            category=PortalAIRequest.CATEGORY_COMMUNICATION,
            proposed_action="Email parents",
            proposed_payload={"recipients": "parent@example.com", "body": "Hello", "subject": "Hi"},
        )
        self._login(self.admin_user)
        url = reverse("portal_ai_request_review", kwargs={"public_id": row.public_id})
        with patch("core.email_service.send_site_email", return_value=1) as send_mail:
            self.assertEqual(self.client.post(url, {"action": "approve"}).status_code, 302)
            self.assertEqual(self.client.post(url, {"action": "approve"}).status_code, 302)
            self.assertEqual(send_mail.call_count, 0)
        row.refresh_from_db()
        self.assertEqual(row.status, PortalAIRequest.STATUS_MANUAL)

    def test_communication_rejects_unrelated_recipient(self):
        with self.assertRaises(ValueError) as raised:
            submit_ai_request(
                self.ai_user,
                category=PortalAIRequest.CATEGORY_COMMUNICATION,
                proposed_action="Email a stranger",
                proposed_payload={"recipients": "outsider@example.com", "body": "Hello", "subject": "Hi"},
            )
        self.assertNotIn("outsider@example.com", str(raised.exception))
        self.assertFalse(PortalAIRequest.objects.filter(category=PortalAIRequest.CATEGORY_COMMUNICATION).exists())

    def test_error_text_redacts_emails(self):
        self.assertIn("[redacted]", redact_error_text("failed for parent@example.com"))
        self.assertNotIn("parent@example.com", redact_error_text("failed for parent@example.com"))

    def test_enrollment_invalid_status_fails_without_saving(self):
        row, _ = submit_ai_request(
            self.ai_user,
            category=PortalAIRequest.CATEGORY_ENROLLMENT,
            proposed_action="Bad status",
            object_type="family",
            object_id=str(self.family.pk),
            proposed_payload={"status": "Not-A-Status"},
        )
        original = self.family.status
        self._login(self.admin_user)
        self.client.post(reverse("portal_ai_request_review", kwargs={"public_id": row.public_id}), {"action": "approve"})
        row.refresh_from_db()
        self.family.refresh_from_db()
        self.assertEqual(row.status, PortalAIRequest.STATUS_FAILED)
        self.assertEqual(self.family.status, original)
        detail = self.client.get(reverse("portal_ai_request_detail", kwargs={"public_id": row.public_id}))
        self.assertContains(detail, "cannot be approved again")
        self.assertNotContains(detail, 'name="action" value="approve"')
        self.assertNotContains(detail, 'name="action" value="revise"')
        self.assertNotContains(detail, 'name="action" value="reject"')
        retry = self.client.post(
            reverse("portal_ai_request_review", kwargs={"public_id": row.public_id}),
            {"action": "approve"},
        )
        self.assertEqual(retry.status_code, 302)
        row.refresh_from_db()
        self.assertEqual(row.status, PortalAIRequest.STATUS_FAILED)
        self.family.refresh_from_db()
        self.assertEqual(self.family.status, original)

    def test_browser_form_submits_supported_enrollment_fields(self):
        self._login(self.ai_user)
        form = self.client.get(reverse("portal_ai_request_create"))
        self.assertEqual(form.status_code, 200)
        for field in ("primary_contact", "family_status", "program_label", "grade"):
            self.assertContains(form, f'name="{field}"')
        response = self.client.post(
            reverse("portal_ai_request_create"),
            {
                "category": PortalAIRequest.CATEGORY_ENROLLMENT,
                "proposed_action": "Update family contact from the form",
                "object_type": "family",
                "object_id": str(self.family.pk),
                "object_label": self.family.name,
                "reason": "Parent asked for the listed contact name.",
                "impact_note": "No fee change.",
                "primary_contact": "Parent Two",
                "family_status": "Active",
                "program_label": "After-School",
            },
        )
        self.assertEqual(response.status_code, 302)
        row = PortalAIRequest.objects.get(category=PortalAIRequest.CATEGORY_ENROLLMENT)
        self.assertEqual(row.proposed_payload.get("primary_contact"), "Parent Two")
        self.assertEqual(row.proposed_payload.get("status"), "Active")
        self.assertEqual(row.proposed_payload.get("program_label"), "After-School")

    def test_review_errors_do_not_show_raw_exception_text(self):
        row, _ = submit_ai_request(
            self.ai_user,
            category=PortalAIRequest.CATEGORY_ENROLLMENT,
            proposed_action="Update contact",
            object_type="family",
            object_id=str(self.family.pk),
            proposed_payload={"primary_contact": "Parent Two"},
        )
        self._login(self.admin_user)
        with patch(
            "portal.ai_assistant.execute_ai_request",
            side_effect=RuntimeError("smtp password hunter2 for parent@example.com"),
        ):
            response = self.client.post(
                reverse("portal_ai_request_review", kwargs={"public_id": row.public_id}),
                {"action": "approve"},
                follow=True,
            )
        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, "hunter2")
        self.assertNotContains(response, "parent@example.com")
        self.assertNotContains(response, "smtp password")
        row.refresh_from_db()
        self.assertEqual(row.status, PortalAIRequest.STATUS_FAILED)
        self.assertNotIn("hunter2", row.execution_error)
        self.assertNotIn("parent@example.com", row.execution_error)

    def test_reason_redacts_structured_secrets(self):
        self.assertEqual(redact_text("password: hunter2"), "[redacted]")
        self.assertIn("[redacted]", redact_text("Please use ssn: 123-45-6789 on file"))


def _close_thread_connections():
    from django.db import connection as db_connection

    from portal.tests.thread_db import close_thread_db

    db_connection.close()
    close_thread_db()


@override_settings(PORTAL_PREVIEW_MODE=False)
class AIAssistantConcurrencyTests(TransactionTestCase):
    """Simultaneous approval and unique-constraint coverage for SQLite and PostgreSQL."""

    def tearDown(self):
        _close_thread_connections()
        super().tearDown()

    def setUp(self):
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
            unit=self.unit,
            slug="test-family",
            name="Test Family",
            primary_contact="Parent One",
            status="Active",
            program_label="After-School",
        )

    def _run_threads(self, worker, count=2):
        try:
            with ThreadPoolExecutor(max_workers=count) as pool:
                futures = [pool.submit(worker) for _ in range(count)]
                return [item.result(timeout=15) for item in futures]
        finally:
            _close_thread_connections()

    def test_simultaneous_approval_executes_enrollment_once(self):
        row, _ = submit_ai_request(
            self.ai_user,
            category=PortalAIRequest.CATEGORY_ENROLLMENT,
            proposed_action="Update contact",
            object_type="family",
            object_id=str(self.family.pk),
            proposed_payload={"primary_contact": "Parent Two"},
        )

        def approve():
            last = None
            try:
                for _attempt in range(8):
                    try:
                        return decide_ai_request(
                            user=self.admin_user, public_id=row.public_id, action="approve"
                        )
                    except OperationalError as exc:
                        last = exc
                        time.sleep(0.05)
                    except Exception as exc:
                        return exc
                return last
            finally:
                _close_thread_connections()

        outcomes = self._run_threads(approve)
        successes = [item for item in outcomes if not isinstance(item, Exception)]
        failures = [item for item in outcomes if isinstance(item, Exception)]
        self.assertEqual(len(successes), 1, outcomes)
        self.assertEqual(len(failures), 1, outcomes)
        row.refresh_from_db()
        self.assertEqual(row.status, PortalAIRequest.STATUS_EXECUTED)
        self.family.refresh_from_db()
        self.assertEqual(self.family.primary_contact, "Parent Two")

    def test_simultaneous_submit_respects_open_idempotency(self):
        key = "concurrent-task-1"
        barrier = Barrier(2, timeout=5)

        def submit():
            try:
                barrier.wait(timeout=5)
                return submit_ai_request(
                    self.ai_user,
                    category=PortalAIRequest.CATEGORY_TASK,
                    proposed_action="Same concurrent task",
                    idempotency_key=key,
                )
            except Exception as exc:
                return exc
            finally:
                _close_thread_connections()

        outcomes = self._run_threads(submit)
        committed = list(
            PortalAIRequest.objects.filter(
                submitted_by=self.ai_user,
                idempotency_key=key,
            ).order_by("pk")
        )
        outcome_repr = []
        created_rows = []
        reused_rows = []
        errors = []
        for item in outcomes:
            if isinstance(item, tuple) and len(item) == 2 and hasattr(item[0], "pk"):
                row, was_created = item
                outcome_repr.append(f"tuple created={was_created} pk={row.pk} public_id={row.public_id}")
                (created_rows if was_created else reused_rows).append(row)
            else:
                errors.append(item)
                outcome_repr.append(repr(item))

        self.assertEqual(
            len(committed),
            1,
            msg=(
                "committed="
                f"{[(row.pk, row.public_id, row.status) for row in committed]} "
                f"outcomes={outcome_repr}"
            ),
        )
        self.assertEqual(errors, [], msg=f"worker errors={outcome_repr}")
        self.assertEqual(len(created_rows), 1, msg=f"outcomes={outcome_repr}")
        self.assertEqual(len(reused_rows), 1, msg=f"outcomes={outcome_repr}")
        ids = {row.pk for row in created_rows + reused_rows}
        self.assertEqual(ids, {committed[0].pk}, msg=f"outcomes={outcome_repr}")
        self.assertEqual({row.public_id for row in created_rows + reused_rows}, {committed[0].public_id})
        self.assertEqual(committed[0].status, PortalAIRequest.STATUS_PENDING)
        self.assertEqual(committed[0].submitted_by_id, self.ai_user.pk)

    def test_simultaneous_distinct_keys_create_two_requests(self):
        barrier = Barrier(2, timeout=5)
        keys = Queue()
        keys.put("distinct-a")
        keys.put("distinct-b")

        def submit():
            try:
                key = keys.get()
                barrier.wait(timeout=5)
                return submit_ai_request(
                    self.ai_user,
                    category=PortalAIRequest.CATEGORY_TASK,
                    proposed_action="Distinct concurrent task",
                    idempotency_key=key,
                )
            except Exception as exc:
                return exc
            finally:
                _close_thread_connections()

        outcomes = self._run_threads(submit)
        errors = [item for item in outcomes if not (isinstance(item, tuple) and len(item) == 2)]
        created = [item[0] for item in outcomes if isinstance(item, tuple) and item[1] is True]
        self.assertEqual(errors, [], msg=f"outcomes={outcomes}")
        self.assertEqual(len(created), 2, msg=f"outcomes={outcomes}")
        self.assertEqual({row.idempotency_key for row in created}, {"distinct-a", "distinct-b"})
        self.assertEqual(
            PortalAIRequest.objects.filter(
                submitted_by=self.ai_user,
                idempotency_key__in=["distinct-a", "distinct-b"],
            ).count(),
            2,
        )

    def test_stale_check_sees_locked_family_row(self):
        row, _ = submit_ai_request(
            self.ai_user,
            category=PortalAIRequest.CATEGORY_ENROLLMENT,
            proposed_action="Update contact",
            object_type="family",
            object_id=str(self.family.pk),
            proposed_payload={"primary_contact": "Parent Two"},
        )
        first_holds_lock = Event()

        def changer():
            try:
                with transaction.atomic():
                    locked = PortalFamily.objects.select_for_update().get(pk=self.family.pk)
                    first_holds_lock.set()
                    time.sleep(0.2)
                    locked.primary_contact = "Changed During Approve"
                    locked.save(update_fields=["primary_contact"])
            finally:
                _close_thread_connections()

        def approve():
            try:
                return decide_ai_request(user=self.admin_user, public_id=row.public_id, action="approve")
            except Exception as exc:
                return exc
            finally:
                _close_thread_connections()

        try:
            with ThreadPoolExecutor(max_workers=2) as pool:
                change_future = pool.submit(changer)
                self.assertTrue(first_holds_lock.wait(2))
                approve_future = pool.submit(approve)
                change_future.result(timeout=5)
                approved = approve_future.result(timeout=5)
        finally:
            _close_thread_connections()

        row.refresh_from_db()
        self.family.refresh_from_db()
        self.assertEqual(self.family.primary_contact, "Changed During Approve")
        self.assertTrue(row.stale or isinstance(approved, Exception))
        self.assertNotEqual(row.status, PortalAIRequest.STATUS_EXECUTED)
        self.assertNotEqual(self.family.primary_contact, "Parent Two")


def _sqlite_lock_error(code, message):
    inner = sqlite3.OperationalError(message)
    inner.sqlite_errorcode = code
    wrapped = OperationalError(message)
    wrapped.__cause__ = inner
    wrapped.sqlite_errorcode = code
    return wrapped


class AISubmitLockRecoveryTests(TransactionTestCase):
    """SQLite lock recovery for submit_ai_request; PostgreSQL must keep raising."""

    def tearDown(self):
        _close_thread_connections()
        super().tearDown()

    def setUp(self):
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

    def _submit(self, key):
        return submit_ai_request(
            self.ai_user,
            category=PortalAIRequest.CATEGORY_TASK,
            proposed_action="Lock recovery task",
            idempotency_key=key,
        )

    def test_lock_classifier_uses_sqlite_codes_not_unrelated_errors(self):
        busy = _sqlite_lock_error(5, "database is locked")
        locked = _sqlite_lock_error(262, "database table is locked")
        io_error = OperationalError("disk I/O error")
        missing = OperationalError("no such table: portal_portalairequest")
        cantopen = OperationalError("unable to open database file")
        if connection.vendor == "sqlite":
            self.assertTrue(_is_sqlite_transient_lock(busy))
            self.assertTrue(_is_sqlite_transient_lock(locked))
            self.assertFalse(_is_sqlite_transient_lock(io_error))
            self.assertFalse(_is_sqlite_transient_lock(missing))
            self.assertFalse(_is_sqlite_transient_lock(cantopen))
        else:
            self.assertFalse(_is_sqlite_transient_lock(busy))
            self.assertFalse(_is_sqlite_transient_lock(locked))
            self.assertFalse(_is_sqlite_transient_lock(io_error))

    def test_transient_sqlite_lock_recovers_by_creating_once(self):
        original = PortalAIRequest.objects.create
        state = {"calls": 0}

        def wrapped(**kwargs):
            state["calls"] += 1
            if state["calls"] == 1:
                raise _sqlite_lock_error(5, "database is locked")
            return original(**kwargs)

        with patch.object(PortalAIRequest.objects, "create", wrapped):
            with patch("portal.ai_assistant.time.sleep"):
                if connection.vendor != "sqlite":
                    with self.assertRaises(OperationalError):
                        self._submit("lock-create-1")
                    self.assertEqual(PortalAIRequest.objects.filter(idempotency_key="lock-create-1").count(), 0)
                    return
                row, created = self._submit("lock-create-1")
        self.assertTrue(created)
        self.assertEqual(row.idempotency_key, "lock-create-1")
        self.assertEqual(state["calls"], 2)
        self.assertEqual(PortalAIRequest.objects.filter(idempotency_key="lock-create-1").count(), 1)

    def test_transient_sqlite_lock_reuses_existing_open_request(self):
        first, created = self._submit("lock-reuse-1")
        self.assertTrue(created)
        from portal.ai_assistant import _matching_open_ai_request as real_match

        state = {"locked_calls": 0}

        def wrapped(user, key, *, lock=False):
            if lock:
                state["locked_calls"] += 1
                if state["locked_calls"] == 1:
                    raise _sqlite_lock_error(262, "database table is locked")
            return real_match(user, key, lock=lock)

        with patch("portal.ai_assistant._matching_open_ai_request", wrapped):
            with patch("portal.ai_assistant.time.sleep"):
                if connection.vendor != "sqlite":
                    with self.assertRaises(OperationalError):
                        self._submit("lock-reuse-1")
                    self.assertEqual(
                        PortalAIRequest.objects.filter(idempotency_key="lock-reuse-1").count(),
                        1,
                    )
                    return
                row, created_again = self._submit("lock-reuse-1")
        self.assertFalse(created_again)
        self.assertEqual(row.pk, first.pk)
        self.assertEqual(row.public_id, first.public_id)
        self.assertGreaterEqual(state["locked_calls"], 1)
        self.assertEqual(PortalAIRequest.objects.filter(idempotency_key="lock-reuse-1").count(), 1)

    def test_exhausted_sqlite_lock_retries_return_explicit_failure(self):
        def always_locked(**kwargs):
            raise _sqlite_lock_error(5, "database is locked")

        with patch.object(PortalAIRequest.objects, "create", always_locked):
            with patch("portal.ai_assistant.time.sleep") as slept:
                if connection.vendor != "sqlite":
                    with self.assertRaises(OperationalError):
                        self._submit("lock-exhausted")
                    self.assertFalse(slept.called)
                    return
                with self.assertRaises(ValueError) as ctx:
                    self._submit("lock-exhausted")
        self.assertIn("database lock", str(ctx.exception).lower())
        self.assertTrue(slept.called)
        self.assertEqual(PortalAIRequest.objects.filter(idempotency_key="lock-exhausted").count(), 0)

    def test_unrelated_operational_error_is_not_recovered(self):
        state = {"calls": 0}

        def boom(**kwargs):
            state["calls"] += 1
            raise OperationalError("no such table: portal_portalairequest")

        with patch.object(PortalAIRequest.objects, "create", boom):
            with patch("portal.ai_assistant.time.sleep") as slept:
                with self.assertRaises(OperationalError):
                    self._submit("unrelated-error")
        self.assertEqual(state["calls"], 1)
        self.assertFalse(slept.called)
        self.assertEqual(PortalAIRequest.objects.filter(idempotency_key="unrelated-error").count(), 0)

    def test_outer_transaction_does_not_retry_sqlite_lock(self):
        state = {"calls": 0}

        def boom(**kwargs):
            state["calls"] += 1
            raise _sqlite_lock_error(6, "database table is locked")

        with patch.object(PortalAIRequest.objects, "create", boom):
            with patch("portal.ai_assistant.time.sleep") as slept:
                with transaction.atomic():
                    with self.assertRaises(OperationalError):
                        self._submit("outer-atomic")
        self.assertEqual(state["calls"], 1)
        self.assertFalse(slept.called)
        self.assertEqual(PortalAIRequest.objects.filter(idempotency_key="outer-atomic").count(), 0)

    def test_failed_lock_attempt_rolls_back_without_partial_row(self):
        original = PortalAIRequest.objects.create
        state = {"calls": 0}

        def wrapped(**kwargs):
            state["calls"] += 1
            if state["calls"] == 1:
                original(**kwargs)
                raise _sqlite_lock_error(5, "database is locked")
            return original(**kwargs)

        with patch.object(PortalAIRequest.objects, "create", wrapped):
            with patch("portal.ai_assistant.time.sleep"):
                if connection.vendor != "sqlite":
                    with self.assertRaises(OperationalError):
                        self._submit("rollback-lock")
                    self.assertEqual(PortalAIRequest.objects.filter(idempotency_key="rollback-lock").count(), 0)
                    return
                row, created = self._submit("rollback-lock")
        self.assertTrue(created)
        self.assertEqual(PortalAIRequest.objects.filter(idempotency_key="rollback-lock").count(), 1)
        self.assertEqual(row.submitted_by_id, self.ai_user.pk)
