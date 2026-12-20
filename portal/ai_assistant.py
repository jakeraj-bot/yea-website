"""YEA AI Administrative Assistant: default-deny access plus Jakera-only approvals.

ChatGPT, API, and MCP wiring are intentionally not implemented here.
User-submitted text on a request is untrusted data, never an instruction.
"""

from __future__ import annotations

import hashlib
import json
import random
import re
import threading
import time
from contextlib import nullcontext
from functools import wraps

from django.core.exceptions import ValidationError
from django.core.validators import validate_email
from django.db import IntegrityError, OperationalError, connection, transaction
from django.http import HttpResponseForbidden
from django.utils import timezone

from .member_admin import is_placeholder_unit
from .models import PortalAIAuditEvent, PortalAIRequest, PortalOrgSetting, PortalStaffAccount, PortalUnit

ROLE_AI_ASSISTANT = "AI Administrative Assistant"
AI_LOGIN_USERNAME = "yea-ai"

SENSITIVE_KEY_RE = re.compile(
    r"(password|passwd|secret|token|api[_-]?key|authorization|ssn|social.?sec|"
    r"bank|routing|account_number|card|cvc|cvv|iban|medical|diagnos|allerg|"
    r"background|cari|chri|credential|environ|stripe|secret_key)",
    re.I,
)
SSN_RE = re.compile(r"\b\d{3}[-\s]?\d{2}[-\s]?\d{4}\b")
CARD_RE = re.compile(r"\b(?:\d[ -]*?){13,19}\b")
CONTROL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f]")

PROHIBITED_CATEGORIES = {
    "payment",
    "refund",
    "delete_record",
    "password",
    "permission",
    "security",
    "query",
}

FAMILY_STATUS_ALLOWED = {
    "Active",
    "Inactive",
    "Suspended",
    "Waitlist",
    "Pending",
    "Approved",
    "Withdrawn",
}

# Default-deny: AI GET is allowed only when a pattern matches.
AI_ALLOWED_GET_PATTERNS = tuple(
    re.compile(pattern)
    for pattern in (
        r"^/static/",
        r"^/favicon\.ico$",
        r"^/portal/?$",
        r"^/portal/admin/login/?$",
        r"^/portal/admin/logout/?$",
        r"^/portal/staff/logout/?$",
        r"^/portal/switch/(admin|staff)/?$",
        r"^/portal/admin/ai-assistant(/.*)?$",
        r"^/portal/admin/dashboard/?$",
        r"^/portal/admin/families/?$",
        r"^/portal/admin/applications/?$",
        r"^/portal/admin/waitlist/?$",
        r"^/portal/admin/attendance/?$",
        r"^/portal/admin/member-billing/?$",
        r"^/portal/admin/collections/?$",
        r"^/portal/admin/programs/?$",
        r"^/portal/admin/units/?$",
        r"^/portal/admin/program-calendar/?$",
        r"^/portal/admin/reports/?$",
        r"^/portal/admin/reports/(ledger|balances|inactive-children|payments|plans|missing-plans|four-cs|scholarships|scheduled)/?$",
        r"^/portal/admin/reports/print/(attendance|weekly-attendance|owed-weeks|four-cs-payout|financial)/?",
        r"^/portal/admin/reports/financial/?$",
        r"^/portal/admin/reports/print/owed-weeks/?$",
        r"^/portal/admin/reports/print/four-cs-payout/?$",
        r"^/portal/admin/activity-calendar(/.*)?$",
        r"^/portal/admin/groups/?$",
        r"^/portal/admin/groups/\d+/?$",
        r"^/portal/admin/family/[^/]+/(billing|attendance|agency|plans)/?$",
        r"^/portal/admin/activity/?$",
        r"^/portal/staff/dashboard/?$",
        r"^/portal/staff/families/?$",
        r"^/portal/staff/applications/?$",
        r"^/portal/staff/waitlist/?$",
        r"^/portal/staff/attendance/?$",
        r"^/portal/staff/member-billing/?$",
        r"^/portal/staff/programs/?$",
        r"^/portal/staff/reports/?$",
        r"^/portal/staff/reports/(attendance|weekly-attendance|attendance-by-grade)/?",
        r"^/portal/staff/family/[^/]+/(billing|attendance|agency|plans)/?$",
    )
)

AI_ALLOWED_WRITE_PATTERNS = tuple(
    re.compile(pattern)
    for pattern in (
        r"^/portal/admin/login/?$",
        r"^/portal/admin/logout/?$",
        r"^/portal/staff/logout/?$",
        r"^/portal/staff/unit/switch/?$",
        r"^/portal/admin/ai-assistant/new/?$",
    )
)

AI_ADMIN_PAGE_ALLOW = {
    "dashboard",
    "families",
    "applications",
    "waitlist",
    "attendance",
    "member-billing",
    "collections",
    "programs",
    "units",
    "program-calendar",
    "reports",
    "activity",
}

AI_STAFF_PAGE_ALLOW = {
    "dashboard",
    "families",
    "applications",
    "waitlist",
    "attendance",
    "member-billing",
    "programs",
    "reports",
}

# Default-deny for report slugs. Anything not listed is inaccessible to the AI account.
AI_ALLOWED_REPORT_SLUGS = {
    "ledger",
    "balances",
    "inactive-children",
    "payments",
    "plans",
    "missing-plans",
    "four-cs",
    "scholarships",
    "scheduled",
    "financial",
}

SENSITIVE_PAIR_RE = re.compile(
    r"(?i)\b(?:password|passwd|secret|token|api[_-]?key|authorization|ssn|social.?sec|"
    r"bank|routing|account_number|card|cvc|cvv|iban|medical|diagnos|allerg|"
    r"background|cari|chri|credential|environ|stripe|secret_key)\b\s*[:=]\s*\S+"
)
EMAIL_RE = re.compile(r"\b[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}\b", re.I)


def _account(user):
    if not user or not getattr(user, "is_authenticated", False):
        return None
    from .staff_auth import get_staff_account_any

    return get_staff_account_any(user)


def is_ai_account(account):
    return bool(account and getattr(account, "is_ai_account", False))


def request_is_ai_account(request):
    """True for the dedicated yea-ai login, including a suspended session."""
    return is_ai_account(_account(getattr(request, "user", None)))


def is_ai_assistant_user(user):
    account = _account(user)
    return bool(is_ai_account(account) and account.is_active and not account.ai_suspended)


def is_ai_suspended(user):
    account = _account(user)
    return bool(is_ai_account(account) and (account.ai_suspended or not account.is_active))


def set_ai_assistant_suspended(suspend):
    """Block or restore the dedicated AI login, including Django is_active.

    Call this before rolling the web service back to code that predates the AI
    role. Old get_staff_account only checks staff is_active, so an unsuspended
    AI login would open the staff portal as an ordinary account.
    """
    account = PortalStaffAccount.objects.filter(is_ai_account=True).select_related("user").first()
    if not account:
        return None
    account.ai_suspended = bool(suspend)
    account.is_active = not bool(suspend)
    account.save(update_fields=["ai_suspended", "is_active"])
    user = account.user
    if user.is_active == bool(suspend):
        user.is_active = not bool(suspend)
        user.save(update_fields=["is_active"])
    for attr in ("_yea_staff_account", "_yea_staff_account_any"):
        if hasattr(user, attr):
            delattr(user, attr)
    return account


def org_ai_settings():
    return PortalOrgSetting.load()


def can_approve_ai_requests(user):
    """Only the designated approver (Jakera) may approve. The AI account never can."""
    if not user or not getattr(user, "is_authenticated", False):
        return False
    if is_ai_assistant_user(user) or is_ai_account(_account(user)):
        return False
    from .staff_auth import is_org_admin_account, is_portal_admin

    if not is_portal_admin(user) or not is_org_admin_account(_account(user)):
        return False
    setting = org_ai_settings()
    if not setting.ai_approver_id:
        return False
    return user.pk == setting.ai_approver_id


def can_manage_ai_account(user):
    return can_approve_ai_requests(user)


def can_view_ai_audit(user):
    return can_approve_ai_requests(user)


def ai_request_is_open_for_decision(row):
    """Approve / reject / revise are only valid while the request is still pending.

    Failed requests have no safe retry from this form: a new request must be submitted.
    In-flight approved rows are not shown as approvable because the server only claims pending.
    """
    return getattr(row, "status", "") == PortalAIRequest.STATUS_PENDING


def ai_request_can_be_cancelled(row):
    return getattr(row, "status", "") in {
        PortalAIRequest.STATUS_PENDING,
        PortalAIRequest.STATUS_DRAFT,
        PortalAIRequest.STATUS_APPROVED,
        PortalAIRequest.STATUS_FAILED,
    }


def redact_text(value):
    text = CONTROL_RE.sub("", str(value or ""))
    text = SSN_RE.sub("[redacted]", text)
    text = CARD_RE.sub("[redacted]", text)
    text = SENSITIVE_PAIR_RE.sub("[redacted]", text)
    if SENSITIVE_KEY_RE.search(text):
        return "[redacted]"
    return text[:4000]


def redact_error_text(value):
    """Redact secrets and email addresses from errors and audit details."""
    text = redact_text(value)
    if text == "[redacted]":
        return text
    return EMAIL_RE.sub("[redacted]", text)[:4000]


def redact_value(value):
    if isinstance(value, dict):
        redacted = {}
        for key, item in value.items():
            if SENSITIVE_KEY_RE.search(str(key or "")):
                redacted[key] = "[redacted]"
            else:
                redacted[key] = redact_value(item)
        return redacted
    if isinstance(value, list):
        return [redact_value(item) for item in value]
    if isinstance(value, str):
        return redact_text(value)
    return value


def snapshot_hash(payload):
    blob = json.dumps(redact_value(payload or {}), sort_keys=True, default=str)
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()


def client_ip(request):
    if request is None:
        return None
    forwarded = (request.META.get("HTTP_X_FORWARDED_FOR") or "").split(",")[0].strip()
    return forwarded or request.META.get("REMOTE_ADDR") or None


def log_ai_event(request=None, *, user=None, event_type, details="", ai_request=None):
    from .activity_log import actor_display_name
    from .usernames import display_username

    actor = user
    if actor is None and request is not None:
        actor = getattr(request, "user", None)
    account = _account(actor) if actor else None
    if isinstance(details, str):
        stored = redact_error_text(details)
    else:
        stored = json.dumps(redact_value(details), default=str)[:4000]
        stored = EMAIL_RE.sub("[redacted]", stored)[:4000]
    PortalAIAuditEvent.objects.create(
        actor=actor if actor and getattr(actor, "is_authenticated", False) else None,
        actor_username=display_username(getattr(actor, "username", "") or "")[:150],
        actor_name=(account.display_name if account else actor_display_name(actor))[:200],
        actor_role=(account.role if account else "")[:64],
        event_type=event_type[:64],
        request=ai_request,
        details=stored,
        page_path=((getattr(request, "path", "") or "") if request is not None else "")[:255],
        ip_address=client_ip(request),
    )


def next_public_id():
    last = (
        PortalAIRequest.objects.select_for_update()
        .order_by("-id")
        .values_list("public_id", flat=True)
        .first()
    )
    number = 1
    if last:
        try:
            number = int(str(last).split("-")[-1]) + 1
        except (TypeError, ValueError):
            number = PortalAIRequest.objects.count() + 1
    return f"YEA-AI-{number:06d}"


def current_record_snapshot(object_type, object_id):
    from .models import PortalChild, PortalFamily, PortalProgram

    if object_type == "family" and object_id:
        family = PortalFamily.objects.filter(pk=object_id).first()
        if not family:
            return {}
        return {
            "name": family.name,
            "primary_contact": family.primary_contact,
            "status": family.status,
            "billing_type": family.billing_type,
            "program_label": family.program_label,
            "is_suspended": family.is_suspended,
        }
    if object_type == "child" and object_id:
        child = PortalChild.objects.filter(pk=object_id).select_related("family").first()
        if not child:
            return {}
        return {
            "name": child.name,
            "grade": child.grade,
            "school": child.school,
            "is_active": child.is_active,
            "family": child.family.name,
        }
    if object_type == "program" and object_id:
        program = PortalProgram.objects.filter(pk=object_id).first()
        if not program:
            return {}
        return {
            "name": program.name,
            "is_active": program.is_active,
            "start_time": str(program.start_time),
            "end_time": str(program.end_time),
        }
    return {}


def record_is_stale(ai_request):
    if not ai_request.object_type or not ai_request.object_id:
        return False
    current = current_record_snapshot(ai_request.object_type, ai_request.object_id)
    if not current:
        return True
    return snapshot_hash(current) != (ai_request.snapshot_hash or "")


def lock_ai_target(ai_request):
    """Lock the family/child row before stale checks or enrollment writes."""
    from .models import PortalChild, PortalFamily

    if ai_request.object_type == "family" and ai_request.object_id:
        return PortalFamily.objects.select_for_update().filter(pk=ai_request.object_id).first()
    if ai_request.object_type == "child" and ai_request.object_id:
        return PortalChild.objects.select_for_update().filter(pk=ai_request.object_id).first()
    return None


def _clean_text(value, limit):
    text = CONTROL_RE.sub("", str(value or "")).strip()
    return text[:limit]


def validate_enrollment_payload(object_type, payload):
    payload = payload or {}
    if object_type == "family":
        allowed = {"primary_contact", "status", "program_label"}
        fields = {key: _clean_text(payload.get(key), 120) for key in allowed if key in payload}
        if "status" in fields and fields["status"] not in FAMILY_STATUS_ALLOWED:
            raise ValueError("That enrollment status is not allowed.")
        if not fields:
            raise ValueError("No allowed enrollment fields were approved.")
        return fields
    if object_type == "child":
        if "grade" not in payload:
            raise ValueError("No allowed enrollment fields were approved.")
        grade = _clean_text(payload.get("grade"), 16)
        return {"grade": grade}
    raise ValueError("Enrollment update is missing an allowed field.")


def authorized_portal_emails():
    """Parent logins, enrollment contacts, and active staff — not arbitrary addresses."""
    from enrollment.models import EnrollmentApplication

    from .models import PortalParentAccount, PortalStaffAccount

    emails = set()
    for value in PortalParentAccount.objects.exclude(user__email="").values_list("user__email", flat=True):
        cleaned = _clean_text(value, 254).lower()
        if cleaned:
            emails.add(cleaned)
    for value in PortalStaffAccount.objects.filter(is_active=True, is_ai_account=False).exclude(
        user__email=""
    ).values_list("user__email", flat=True):
        cleaned = _clean_text(value, 254).lower()
        if cleaned:
            emails.add(cleaned)
    for row in EnrollmentApplication.objects.values_list(
        "primary_email", "primary_email_address", "secondary_email_address"
    ):
        for value in row:
            cleaned = _clean_text(value, 254).lower()
            if cleaned and "@" in cleaned:
                emails.add(cleaned)
    return emails


def parse_communication(ai_request):
    payload = ai_request.proposed_payload or {}
    recipients = payload.get("recipients") or []
    if isinstance(recipients, str):
        recipients = [part.strip() for part in recipients.split(",") if part.strip()]
    if not recipients:
        raise ValueError("Approved communication needs recipients and a message body.")
    if len(recipients) > 20:
        raise ValueError("Too many communication recipients.")
    cleaned = []
    seen = set()
    for item in recipients:
        email = _clean_text(item, 254)
        try:
            validate_email(email)
        except ValidationError as exc:
            raise ValueError("Every communication recipient must be a valid email address.") from exc
        key = email.lower()
        if key in seen:
            continue
        seen.add(key)
        cleaned.append(email)
    allowed = authorized_portal_emails()
    for email in cleaned:
        if email.lower() not in allowed:
            raise ValueError("Every communication recipient must be an authorized portal parent or staff contact.")
    subject = _clean_text(payload.get("subject") or ai_request.proposed_action or "YEA notice", 200)
    if "\n" in subject or "\r" in subject:
        raise ValueError("Communication subject is not valid.")
    body = _clean_text(payload.get("body") or ai_request.reason or "", 8000)
    if not body:
        raise ValueError("Approved communication needs recipients and a message body.")
    return cleaned, subject, body


_OPEN_AI_REQUEST_STATUSES = (
    PortalAIRequest.STATUS_DRAFT,
    PortalAIRequest.STATUS_PENDING,
    PortalAIRequest.STATUS_APPROVED,
    PortalAIRequest.STATUS_MANUAL,
)
_SQLITE_BUSY = 5
_SQLITE_LOCKED = 6
_SQLITE_LOCK_PRIMARY_CODES = {_SQLITE_BUSY, _SQLITE_LOCKED}
_SQLITE_LOCK_MESSAGES = ("database is locked", "database table is locked")
_SUBMIT_AI_REQUEST_ATTEMPTS = 8
_SQLITE_SUBMIT_LOCK = threading.Lock()


def _sqlite_write_guard():
    if connection.vendor == "sqlite":
        return _SQLITE_SUBMIT_LOCK
    return nullcontext()


def _exception_chain(exc):
    seen = set()
    current = exc
    while current is not None and id(current) not in seen:
        seen.add(id(current))
        yield current
        current = getattr(current, "__cause__", None) or getattr(current, "__context__", None)


def _is_sqlite_transient_lock(exc):
    """True only for SQLite busy/locked table conditions, never other OperationalError."""
    if connection.vendor != "sqlite":
        return False
    for item in _exception_chain(exc):
        code = getattr(item, "sqlite_errorcode", None)
        if code is not None:
            return (int(code) & 255) in _SQLITE_LOCK_PRIMARY_CODES
    message = " ".join(str(item).lower() for item in _exception_chain(exc))
    return any(fragment in message for fragment in _SQLITE_LOCK_MESSAGES)


def _matching_open_ai_request(user, key, *, lock=False):
    if not key:
        return None
    queryset = PortalAIRequest.objects.filter(
        submitted_by=user,
        idempotency_key=key,
        status__in=_OPEN_AI_REQUEST_STATUSES,
    ).order_by("pk")
    if lock:
        queryset = queryset.select_for_update()
    return queryset.first()


def _lookup_open_after_conflict(user, key):
    try:
        return _matching_open_ai_request(user, key)
    except OperationalError as exc:
        if not _is_sqlite_transient_lock(exc):
            raise
        return None


def submit_ai_request(
    user,
    *,
    category,
    proposed_action,
    reason="",
    impact_note="",
    object_type="",
    object_id="",
    object_label="",
    original_payload=None,
    proposed_payload=None,
    idempotency_key="",
    status=None,
):
    if not is_ai_assistant_user(user):
        raise ValueError("Only the AI assistant account can submit these requests.")
    if category in PROHIBITED_CATEGORIES:
        raise ValueError("That action is not allowed for the AI assistant.")
    valid = {item[0] for item in PortalAIRequest.CATEGORY_CHOICES}
    if category not in valid:
        raise ValueError("Unknown request category.")
    key = _clean_text(idempotency_key, 64)
    original = redact_value(original_payload or current_record_snapshot(object_type, object_id))
    proposed = redact_value(proposed_payload or {})
    action_text = redact_text(_clean_text(proposed_action, 255))[:255]
    reason_text = redact_text(reason)[:8000]
    impact_text = redact_text(impact_note)[:4000]
    if category == PortalAIRequest.CATEGORY_COMMUNICATION:
        parse_communication(
            PortalAIRequest(
                proposed_payload=proposed,
                proposed_action=action_text,
                reason=reason_text,
            )
        )
    last_error = None
    last_lock_error = None
    for attempt in range(_SUBMIT_AI_REQUEST_ATTEMPTS):
        try:
            with _sqlite_write_guard():
                with transaction.atomic():
                    if key:
                        existing = _matching_open_ai_request(user, key, lock=True)
                        if existing:
                            return existing, False
                    row = PortalAIRequest.objects.create(
                        public_id=next_public_id(),
                        category=category,
                        status=status or PortalAIRequest.STATUS_PENDING,
                        proposed_action=action_text,
                        object_type=_clean_text(object_type, 64),
                        object_id=_clean_text(object_id, 64),
                        object_label=redact_text(_clean_text(object_label, 255))[:255],
                        original_payload=original,
                        proposed_payload=proposed,
                        reason=reason_text,
                        impact_note=impact_text,
                        snapshot_hash=snapshot_hash(original),
                        idempotency_key=key,
                        submitted_by=user,
                    )
                    return row, True
        except IntegrityError as exc:
            last_error = exc
            existing = _lookup_open_after_conflict(user, key)
            if existing:
                return existing, False
            continue
        except OperationalError as exc:
            if not _is_sqlite_transient_lock(exc):
                raise
            if connection.in_atomic_block:
                raise
            last_lock_error = exc
            existing = _lookup_open_after_conflict(user, key)
            if existing:
                return existing, False
            connection.close()
            time.sleep(min(0.02 * (2**attempt), 0.25) + random.random() * 0.05)
            continue
    if last_lock_error is not None and last_error is None:
        raise ValueError("Could not record that request after a database lock.") from last_lock_error
    raise ValueError("Could not record that request uniquely.") from last_error


def execute_ai_request(ai_request):
    """Run only the approved action. Unknown or prohibited work fails closed.

    Returns (status, message).
    """
    from .models import PortalChild, PortalFamily

    category = ai_request.category
    if category in PROHIBITED_CATEGORIES:
        raise ValueError("This action is prohibited.")
    target = lock_ai_target(ai_request)
    if record_is_stale(ai_request):
        raise StaleRequestError("The underlying record changed. Review this request again.")
    if category == PortalAIRequest.CATEGORY_RECOMMENDATION:
        return PortalAIRequest.STATUS_RECORDED, "Recommendation recorded. No records were changed."
    if category == PortalAIRequest.CATEGORY_REPORT:
        return PortalAIRequest.STATUS_RECORDED, "Report request recorded. No records were changed."
    if category in {
        PortalAIRequest.CATEGORY_TASK,
        PortalAIRequest.CATEGORY_EMPLOYEE_ATTENDANCE,
        PortalAIRequest.CATEGORY_BILLING,
        PortalAIRequest.CATEGORY_SCHEDULE,
        PortalAIRequest.CATEGORY_STUDENT_ATTENDANCE,
        PortalAIRequest.CATEGORY_COMMUNICATION,
    }:
        if category == PortalAIRequest.CATEGORY_COMMUNICATION:
            recipients, _subject, _body = parse_communication(ai_request)
            return (
                PortalAIRequest.STATUS_MANUAL,
                (
                    "Approved. Send this from Email parents in the portal; "
                    f"{len(recipients)} authorized recipient(s) were recorded. "
                    "Nothing was emailed automatically."
                ),
            )
        return (
            PortalAIRequest.STATUS_MANUAL,
            "Approved. Manual action is required in the existing portal screens; nothing was changed automatically.",
        )
    if category == PortalAIRequest.CATEGORY_ENROLLMENT:
        fields = validate_enrollment_payload(ai_request.object_type, ai_request.proposed_payload)
        if ai_request.object_type == "family" and ai_request.object_id:
            family = target or PortalFamily.objects.select_for_update().filter(pk=ai_request.object_id).first()
            if not family:
                raise ValueError("Family was not found.")
            for key, value in fields.items():
                setattr(family, key, value)
            family.save(update_fields=list(fields))
            ai_request.applied_fields = list(fields)
            return PortalAIRequest.STATUS_EXECUTED, f"Updated family {family.name}."
        if ai_request.object_type == "child" and ai_request.object_id:
            child = target or PortalChild.objects.select_for_update().filter(pk=ai_request.object_id).first()
            if not child:
                raise ValueError("Child was not found.")
            child.grade = fields["grade"]
            child.save(update_fields=["grade"])
            ai_request.applied_fields = ["grade"]
            return PortalAIRequest.STATUS_EXECUTED, f"Updated grade for {child.name}."
        raise ValueError("Enrollment update is missing an allowed field.")
    raise ValueError("This approved action has no executor.")


class StaleRequestError(ValueError):
    pass


def reverse_ai_request(ai_request):
    """Undo fields this request changed, skipping fields changed again later."""
    from .models import PortalChild, PortalFamily

    if ai_request.status != PortalAIRequest.STATUS_EXECUTED:
        raise ValueError("Only an executed request can be reversed.")
    if ai_request.category != PortalAIRequest.CATEGORY_ENROLLMENT:
        raise ValueError("Only enrollment updates can be reversed from this queue.")
    original = ai_request.original_payload or {}
    proposed = ai_request.proposed_payload or {}
    applied = list(ai_request.applied_fields or [])
    if ai_request.object_type == "family" and ai_request.object_id:
        family = PortalFamily.objects.select_for_update().filter(pk=ai_request.object_id).first()
        if not family:
            raise ValueError("Family was not found.")
        keys = applied or [key for key in ("primary_contact", "status", "program_label") if key in proposed]
        restored = []
        skipped = []
        for key in keys:
            current = getattr(family, key, None)
            wrote = proposed.get(key)
            if wrote is not None and str(current) != str(wrote):
                skipped.append(key)
                continue
            if key not in original:
                skipped.append(key)
                continue
            setattr(family, key, str(original.get(key) or "")[:120])
            restored.append(key)
        if not restored:
            raise ValueError("Cannot reverse: the record was changed again after this request ran.")
        family.save(update_fields=restored)
        return f"Reversed family {family.name} fields {', '.join(restored)}."
    if ai_request.object_type == "child" and ai_request.object_id:
        child = PortalChild.objects.select_for_update().filter(pk=ai_request.object_id).first()
        if not child:
            raise ValueError("Child was not found.")
        if "grade" in (applied or ["grade"]):
            wrote = proposed.get("grade")
            if wrote is not None and str(child.grade) != str(wrote):
                raise ValueError("Cannot reverse: the record was changed again after this request ran.")
            if "grade" not in original:
                raise ValueError("No original enrollment values are stored to reverse.")
            child.grade = str(original.get("grade") or "")[:16]
            child.save(update_fields=["grade"])
            return f"Reversed grade for {child.name}."
    raise ValueError("This executed request cannot be reversed automatically.")


def decide_ai_request(*, user, public_id, action, note="", request=None):
    """Atomically approve/reject/revise one request. Returns (row, message)."""
    if is_ai_assistant_user(user) or is_ai_account(_account(user)):
        raise PermissionError("The AI assistant cannot approve its own requests.")
    if not can_approve_ai_requests(user):
        raise PermissionError("Only Jakera Jacobs can approve AI assistant requests.")
    action = (action or "").strip()
    note = redact_text(note)
    stale_error = None
    fail_error = None
    with transaction.atomic():
        row = (
            PortalAIRequest.objects.select_for_update()
            .filter(public_id=public_id)
            .first()
        )
        if not row:
            raise ValueError("Request was not found.")
        open_statuses = {PortalAIRequest.STATUS_PENDING}
        if action == "reject":
            updated = PortalAIRequest.objects.filter(pk=row.pk, status__in=open_statuses).update(
                status=PortalAIRequest.STATUS_REJECTED,
                reviewed_by=user,
                reviewed_at=timezone.now(),
                review_note=note,
            )
            if updated != 1:
                raise ValueError("This request is not waiting for a decision.")
            row.refresh_from_db()
            log_ai_event(request, user=user, event_type="request_rejected", details=note, ai_request=row)
            return row, f"Rejected {row.public_id}."
        if action == "revise":
            updated = PortalAIRequest.objects.filter(pk=row.pk, status__in=open_statuses).update(
                status=PortalAIRequest.STATUS_DRAFT,
                reviewed_by=user,
                reviewed_at=timezone.now(),
                review_note=note,
            )
            if updated != 1:
                raise ValueError("This request is not waiting for a decision.")
            row.refresh_from_db()
            log_ai_event(request, user=user, event_type="revision_requested", details=note, ai_request=row)
            return row, f"Sent {row.public_id} back for revision."
        if action != "approve":
            raise ValueError("Choose approve, reject, or request a revision.")
        lock_ai_target(row)
        if record_is_stale(row):
            current = current_record_snapshot(row.object_type, row.object_id) or {}
            PortalAIRequest.objects.filter(pk=row.pk, status=PortalAIRequest.STATUS_PENDING).update(
                stale=True,
                original_payload=redact_value(current),
                snapshot_hash=snapshot_hash(current) if current else "",
                review_note=note or "Underlying record changed. Review again before it can run.",
            )
            row.refresh_from_db()
            log_ai_event(request, user=user, event_type="request_stale", details="Record changed before execution.", ai_request=row)
            stale_error = StaleRequestError(f"{row.public_id} is stale. The record changed — review it again.")
        else:
            claimed = PortalAIRequest.objects.filter(
                pk=row.pk,
                status=PortalAIRequest.STATUS_PENDING,
                executed_at__isnull=True,
            ).update(
                status=PortalAIRequest.STATUS_APPROVED,
                reviewed_by=user,
                reviewed_at=timezone.now(),
                review_note=note,
                stale=False,
            )
            if claimed != 1:
                raise ValueError("This request is not waiting for a decision.")
            row.refresh_from_db()
            log_ai_event(request, user=user, event_type="request_approved", details=note, ai_request=row)
            try:
                status, result = execute_ai_request(row)
            except StaleRequestError as exc:
                PortalAIRequest.objects.filter(pk=row.pk).update(
                    status=PortalAIRequest.STATUS_PENDING,
                    stale=True,
                    review_note=note or "Underlying record changed. Review again before it can run.",
                )
                row.refresh_from_db()
                log_ai_event(request, user=user, event_type="request_stale", details="Record changed before execution.", ai_request=row)
                stale_error = exc
            except Exception as exc:
                PortalAIRequest.objects.filter(pk=row.pk).update(
                    status=PortalAIRequest.STATUS_FAILED,
                    execution_error=redact_error_text(str(exc))[:4000],
                    executed_at=None,
                )
                row.refresh_from_db()
                log_ai_event(
                    request,
                    user=user,
                    event_type="request_failed",
                    details=redact_error_text(str(exc))[:1000],
                    ai_request=row,
                )
                fail_error = exc
            else:
                updates = {
                    "status": status,
                    "execution_error": "",
                    "applied_fields": row.applied_fields or [],
                }
                if status == PortalAIRequest.STATUS_EXECUTED:
                    updates.setdefault("executed_at", timezone.now())
                    locked = PortalAIRequest.objects.filter(pk=row.pk).exclude(
                        status__in={
                            PortalAIRequest.STATUS_EXECUTED,
                            PortalAIRequest.STATUS_REVERSED,
                            PortalAIRequest.STATUS_MANUAL,
                            PortalAIRequest.STATUS_RECORDED,
                        }
                    )
                    if not locked.update(**updates):
                        row.refresh_from_db()
                        return row, f"Approved {row.public_id}. Already completed."
                    row.refresh_from_db()
                else:
                    PortalAIRequest.objects.filter(pk=row.pk).update(**updates)
                    row.refresh_from_db()
                row.refresh_from_db()
                event = "request_executed" if status == PortalAIRequest.STATUS_EXECUTED else "request_recorded"
                if status == PortalAIRequest.STATUS_MANUAL:
                    event = "request_manual"
                log_ai_event(request, user=user, event_type=event, details=result, ai_request=row)
                return row, f"Approved {row.public_id}. {result}"
    if stale_error:
        raise stale_error
    if fail_error:
        raise ValueError("Approved, but it did not run. Open the request to see the recorded error.")
    raise ValueError("This request is not waiting for a decision.")


def path_is_allowed_ai_get(path):
    path = path or ""
    return any(pattern.search(path) for pattern in AI_ALLOWED_GET_PATTERNS)


def path_is_allowed_ai_write(path):
    path = path or ""
    return any(pattern.search(path) for pattern in AI_ALLOWED_WRITE_PATTERNS)


def ai_access_denied_response(request):
    """View-level default-deny. None means the request may continue."""
    if not is_ai_account(_account(getattr(request, "user", None))):
        return None
    if is_ai_suspended(request.user):
        path = request.path or ""
        if path.startswith("/portal/admin/logout/") or path.startswith("/portal/staff/logout/"):
            return None
        return HttpResponseForbidden("The AI assistant account is suspended.")
    method = (request.method or "GET").upper()
    path = request.path or ""
    if method in {"POST", "PUT", "PATCH", "DELETE"}:
        if path_is_allowed_ai_write(path):
            return None
        log_ai_event(request, event_type="write_blocked", details=f"Blocked {method} {path}.")
        return HttpResponseForbidden("The AI assistant cannot change records directly.")
    if method in {"GET", "HEAD"}:
        if path_is_allowed_ai_get(path):
            return None
        log_ai_event(request, event_type="read_blocked", details=f"Blocked GET {path}.")
        return HttpResponseForbidden("This record is not available to the AI assistant.")
    return HttpResponseForbidden("This record is not available to the AI assistant.")


def default_home_unit():
    from .attendance_service import DEFAULT_UNIT_SLUG

    unit = PortalUnit.objects.filter(slug=DEFAULT_UNIT_SLUG, is_active=True).first()
    if unit and not is_placeholder_unit(unit):
        return unit
    for candidate in PortalUnit.objects.filter(is_active=True).order_by("id"):
        if not is_placeholder_unit(candidate):
            return candidate
    return PortalUnit.objects.filter(is_active=True).order_by("id").first()


def resolve_explicit_approver(approver_name):
    from django.contrib.auth import get_user_model

    from .staff_auth import is_org_admin_account, is_portal_admin
    from .usernames import portal_username

    name = (approver_name or "").strip()
    if not name:
        raise ValueError("An explicit approver login is required.")
    User = get_user_model()
    user = None
    for candidate in (portal_username("admin", name), portal_username("staff", name), name):
        user = User.objects.filter(username__iexact=candidate).first()
        if user:
            break
    if not user:
        raise ValueError("Approver login was not found.")
    if is_ai_account(_account(user)):
        raise ValueError("The AI assistant cannot be its own approver.")
    if not is_portal_admin(user) or not is_org_admin_account(_account(user)):
        raise ValueError("The approver must be Jakera's Portal admin account.")
    return user


def pending_ai_request_count():
    return PortalAIRequest.objects.filter(status=PortalAIRequest.STATUS_PENDING).count()


def ai_template_flags(request):
    user = getattr(request, "user", None)
    approver = can_approve_ai_requests(user)
    assistant = is_ai_assistant_user(user)
    pending = pending_ai_request_count() if approver or assistant else 0
    return {
        "is_ai_assistant": assistant,
        "ai_account_suspended": is_ai_suspended(user),
        "can_approve_ai_requests": approver,
        "can_view_ai_audit": can_view_ai_audit(user),
        "ai_pending_count": pending,
        "hide_medical_for_ai": assistant,
        "hide_compliance_for_ai": assistant,
    }


def ai_login_required(view_func):
    from .staff_auth import admin_login_required

    @wraps(view_func)
    def wrapper(request, *args, **kwargs):
        if not (is_ai_assistant_user(request.user) or can_approve_ai_requests(request.user)):
            return HttpResponseForbidden("AI assistant tools are limited to the assistant account and Jakera Jacobs.")
        return view_func(request, *args, **kwargs)

    return admin_login_required(wrapper)


def approver_login_required(view_func):
    from .staff_auth import admin_login_required

    @wraps(view_func)
    def wrapper(request, *args, **kwargs):
        if is_ai_assistant_user(request.user) or is_ai_account(_account(request.user)):
            return HttpResponseForbidden("The AI assistant cannot approve its own requests.")
        if not can_approve_ai_requests(request.user):
            return HttpResponseForbidden("Only Jakera Jacobs can approve AI assistant requests.")
        return view_func(request, *args, **kwargs)

    return admin_login_required(wrapper)
