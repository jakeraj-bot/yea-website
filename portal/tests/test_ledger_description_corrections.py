from datetime import date
from decimal import Decimal
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from django.urls import reverse

from portal.agency_weeks import get_program_calendar, sync_program_weeks
from portal.ledger_description_corrections import (
    apply_description_corrections,
    fingerprint_for,
    preview_description_corrections,
    proposed_auto_charge_description,
)
from portal.models import (
    PortalActivityEvent,
    PortalChild,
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


class LedgerDescriptionCorrectionTests(TestCase):
    def setUp(self):
        _start_program()
        self.unit = PortalUnit.objects.create(slug="school-18", name="School 18", is_active=True)
        self.family = PortalFamily.objects.create(
            unit=self.unit, slug="jacobs", name="Jacobs", billing_type="4Cs", status="Active"
        )
        self.child = PortalChild.objects.create(
            family=self.family, name="Jordan Jacobs", is_active=True, billing_plan="Weekly"
        )
        User = get_user_model()
        self.admin = User.objects.create_user(username="staff:descadmin", password="AdminPass123")
        PortalStaffAccount.objects.create(
            user=self.admin,
            unit=self.unit,
            display_name="Admin",
            role="Portal admin",
            all_units_access=True,
            is_active=True,
        )
        self.ai_user = User.objects.create_user(username="admin:yea-ai-desc", password="AiPass123456")
        PortalStaffAccount.objects.create(
            user=self.ai_user,
            unit=self.unit,
            display_name="YEA AI",
            role="AI administrative assistant",
            all_units_access=True,
            is_active=True,
            is_ai_account=True,
        )

    def _login(self, user=None):
        account = user or self.admin
        self.client.force_login(account)
        session = self.client.session
        session[PORTAL_AUTH_SESSION_KEY] = "admin"
        session.save()

    def _charge(self, **kwargs):
        defaults = {
            "family": self.family,
            "child_name": "Jordan Jacobs",
            "date": date(2026, 10, 8),
            "entry_type": "charge",
            "description": "CC WK 99 - Weekly Charge",
            "amount": Decimal("70.00"),
            "is_manual": False,
        }
        defaults.update(kwargs)
        return PortalLedgerEntry.objects.create(**defaults)

    def test_proposed_description_uses_calendar_not_printed_week_number(self):
        entry = self._charge(description="CC WK 99 - Weekly Charge")
        proposed, error = proposed_auto_charge_description(entry)
        self.assertEqual(error, "")
        self.assertNotIn("WK 99", proposed)
        self.assertIn("CC WK", proposed)
        self.assertIn("Weekly Charge", proposed)

    def test_does_not_flip_tuition_to_copay_from_current_family_type(self):
        entry = self._charge(description="CC WK 99 - Weekly Charge")
        proposed, error = proposed_auto_charge_description(entry)
        self.assertEqual(error, "")
        self.assertNotIn("Copay", proposed)
        self.assertIn("Weekly Charge", proposed)

    def test_preview_excludes_payments_credits_fees_and_manual(self):
        self._charge()
        PortalLedgerEntry.objects.create(
            family=self.family,
            child_name="Jordan Jacobs",
            date=date(2026, 10, 8),
            entry_type="payment",
            description="Card payment",
            amount=Decimal("-70.00"),
        )
        PortalLedgerEntry.objects.create(
            family=self.family,
            child_name="Jordan Jacobs",
            date=date(2026, 10, 8),
            entry_type="credit",
            description="Account credit",
            amount=Decimal("-10.00"),
        )
        self._charge(description="Late fee", amount=Decimal("15.00"))
        self._charge(description="Summer balance", amount=Decimal("200.00"))
        self._charge(description="CC WK 1 - Weekly Charge", is_manual=True, amount=Decimal("5.00"))
        preview = preview_description_corrections(date_from=date(2026, 10, 1), date_to=date(2026, 10, 31))
        descriptions = [row["existing"] for row in preview["rows"]]
        self.assertTrue(any("CC WK 99" in text for text in descriptions))
        self.assertFalse(any("Late fee" in text for text in descriptions))
        self.assertFalse(any("Summer" in text for text in descriptions))
        self.assertFalse(any("payment" in text.lower() for text in descriptions))
        self.assertFalse(any("credit" in text.lower() for text in descriptions))

    def test_already_correct_descriptions_are_left_out(self):
        entry = self._charge(description="CC WK 99 - Weekly Charge")
        proposed, _error = proposed_auto_charge_description(entry)
        entry.description = proposed
        entry.save(update_fields=["description"])
        preview = preview_description_corrections(date_from=date(2026, 10, 1), date_to=date(2026, 10, 31))
        self.assertEqual(preview["eligible_count"], 0)

    def test_apply_changes_description_only_and_logs(self):
        entry = self._charge(description="CC WK 99 - Weekly Charge")
        amount = entry.amount
        posted = entry.date
        preview = preview_description_corrections(date_from=date(2026, 10, 1), date_to=date(2026, 10, 31))
        self.assertEqual(preview["eligible_count"], 1)
        token = preview["rows"][0]["token"]
        request = type("Req", (), {"user": self.admin, "META": {}, "path": "/portal/admin/charge-descriptions/"})()
        result = apply_description_corrections([token], request=request)
        self.assertEqual(len(result["applied"]), 1)
        entry.refresh_from_db()
        self.assertEqual(entry.amount, amount)
        self.assertEqual(entry.date, posted)
        self.assertNotEqual(entry.description, "CC WK 99 - Weekly Charge")
        self.assertFalse(entry.description.startswith("CC WK 99"))
        self.assertTrue(
            PortalActivityEvent.objects.filter(
                object_type="ledger entry", action_label="Corrected charge description"
            ).exists()
        )

    def test_partial_month_is_review_not_eligible(self):
        from portal.ledger_description_corrections import classify_description_correction

        entry = self._charge(
            date=date(2026, 11, 30),
            description="CC WK 10, CC WK 11 - Monthly Charge",
        )
        proposed, error = proposed_auto_charge_description(entry)
        classified = classify_description_correction(entry, proposed, error)
        self.assertFalse(classified["eligible"])
        self.assertTrue(classified["review"])

    def test_proposed_must_match_token(self):
        entry = self._charge(description="CC WK 99 - Weekly Charge")
        preview = preview_description_corrections(date_from=date(2026, 10, 1), date_to=date(2026, 10, 31))
        self.assertEqual(preview["eligible_count"], 1)
        tampered = fingerprint_for(entry, proposed="not the calendar text")
        result = apply_description_corrections([tampered], request=None)
        self.assertEqual(result["applied"], [])
        entry.refresh_from_db()
        self.assertEqual(entry.description, "CC WK 99 - Weekly Charge")

    def test_stale_fingerprint_is_not_overwritten(self):
        entry = self._charge(description="CC WK 99 - Weekly Charge")
        token = fingerprint_for(entry)
        entry.description = "Staff already fixed this"
        entry.save(update_fields=["description"])
        result = apply_description_corrections([token], request=None)
        self.assertEqual(result["applied"], [])
        self.assertEqual(len(result["skipped"]), 1)
        entry.refresh_from_db()
        self.assertEqual(entry.description, "Staff already fixed this")
        self.assertEqual(entry.amount, Decimal("70.00"))

    @override_settings(PORTAL_PREVIEW_MODE=False)
    def test_admin_page_preview_and_apply(self):
        self._login()
        self._charge(description="CC WK 99 - Weekly Charge")
        url = reverse("portal_admin_page", kwargs={"page": "charge-descriptions"})
        shown = self.client.get(url, {"preview": "1", "date_from": "2026-10-01", "date_to": "2026-10-31"})
        self.assertEqual(shown.status_code, 200)
        self.assertContains(shown, "CC WK 99")
        self.assertContains(shown, "Proposed")
        row = preview_description_corrections(date_from=date(2026, 10, 1), date_to=date(2026, 10, 31))["rows"][0]
        apply_url = reverse("portal_admin_charge_descriptions_apply")
        response = self.client.post(
            apply_url,
            {
                "entry_id": str(row["id"]),
                f"token_{row['id']}": row["token"],
                "date_from": "2026-10-01",
                "date_to": "2026-10-31",
                "preview": "1",
            },
        )
        self.assertEqual(response.status_code, 302)
        entry = PortalLedgerEntry.objects.get(pk=row["id"])
        self.assertNotEqual(entry.description, "CC WK 99 - Weekly Charge")
        self.assertEqual(entry.amount, Decimal("70.00"))

    @override_settings(PORTAL_PREVIEW_MODE=False)
    def test_ai_cannot_open_or_apply(self):
        self._login(self.ai_user)
        page = self.client.get(reverse("portal_admin_page", kwargs={"page": "charge-descriptions"}))
        self.assertEqual(page.status_code, 403)
        apply = self.client.post(reverse("portal_admin_charge_descriptions_apply"), {})
        self.assertEqual(apply.status_code, 403)
