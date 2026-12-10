"""YEA AI Administrative Assistant: view-only access plus Jakera-only approvals.

ChatGPT, API, and MCP wiring are intentionally not implemented here. This module
is the in-portal account, permission fence, request queue, and audit trail.
User-submitted text on a request is untrusted data, never an instruction.
"""

from __future__ import annotations

import hashlib
import json
import re
from functools import wraps

from django.http import HttpResponseForbidden
from django.utils import timezone

from .member_admin import is_placeholder_unit
from .models import PortalAIAuditEvent, PortalAIRequest, PortalOrgSetting, PortalStaffAccount, PortalUnit

ROLE_AI_ASSISTANT = "AI Administrative Assistant"

SENSITIVE_KEY_RE = re.compile(
    r"(password|passwd|secret|token|api[_-]?key|authorization|ssn|social|"
    r"bank|routing|account_number|card|cvc|cvv|iban|medical|diagnos|"
    r"background|cari|chri|credential|environ)",
    re.I,
)

PROHIBITED_CATEGORIES = {
    "payment",
    "refund",
    "delete_record",
    "password",
    "permission",
    "security",
    "query",
}

BLOCKED_GET_PREFIXES = (
    "/portal/staff/reports/medical/",
    "/portal/admin/staff-compliance/",
    "/portal/admin/billing-permissions/",
    "/admin/",
)

ALLOWED_AI_WRITE_PREFIXES = (
    "/portal/admin/logout/",
    "/portal/staff/logout/",
    "/portal/admin/ai-assistant/",
)

AI_LOGIN_USERNAME = "yea-ai"


def _account(user):
    if not user or not getattr(user, "is_authenticated", False):
        return None
    from .staff_auth import get_staff_account_any

    return get_staff_account_any(user)


def is_ai_account(account):
    return bool(account and getattr(account, "is_ai_account", False))


def is_ai_assistant_user(user):
    account = _account(user)
    return bool(is_ai_account(account) and account.is_active and not account.ai_suspended)


def is_ai_suspended(user):
    account = _account(user)
    return bool(is_ai_account(account) and (account.ai_suspended or not account.is_active))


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
    if setting.ai_approver_id:
        return user.pk == setting.ai_approver_id
    return False


def can_manage_ai_account(user):
    return can_approve_ai_requests(user)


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
    if isinstance(value, str) and SENSITIVE_KEY_RE.search(value) and len(value) < 80:
        return "[redacted]"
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
    PortalAIAuditEvent.objects.create(
        actor=actor if actor and getattr(actor, "is_authenticated", False) else None,
        actor_username=display_username(getattr(actor, "username", "") or "")[:150],
        actor_name=(account.display_name if account else actor_display_name(actor))[:200],
        actor_role=(account.role if account else "")[:64],
        event_type=event_type[:64],
        request=ai_request,
        details=redact_value({"text": details}) if not isinstance(details, str) else (details or "")[:4000],
        page_path=((getattr(request, "path", "") or "") if request is not None else "")[:255],
        ip_address=client_ip(request),
    )


def next_public_id():
    last = (
        PortalAIRequest.objects.filter(public_id__startswith="YEA-AI-")
        .order_by("-public_id")
        .values_list("public_id", flat=True)
        .first()
    )
    number = 1
    if last:
        try:
            number = int(last.split("-")[-1]) + 1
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
        }
    if object_type == "child" and object_id:
        child = PortalChild.objects.filter(pk=object_id).select_related("family").first()
        if not child:
            return {}
        return {
            "name": child.name,
            "grade": child.grade,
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


def submit_ai_request(user, *, category, proposed_action, reason="", impact_note="", object_type="", object_id="", object_label="", original_payload=None, proposed_payload=None, idempotency_key="", status=None):
    if category in PROHIBITED_CATEGORIES:
        raise ValueError("That action is not allowed for the AI assistant.")
    valid = {item[0] for item in PortalAIRequest.CATEGORY_CHOICES}
    if category not in valid:
        raise ValueError("Unknown request category.")
    key = (idempotency_key or "").strip()
    if key:
        existing = PortalAIRequest.objects.filter(
            submitted_by=user,
            idempotency_key=key,
            status__in=[
                PortalAIRequest.STATUS_DRAFT,
                PortalAIRequest.STATUS_PENDING,
                PortalAIRequest.STATUS_APPROVED,
            ],
        ).first()
        if existing:
            return existing, False
    original = redact_value(original_payload or current_record_snapshot(object_type, object_id))
    proposed = redact_value(proposed_payload or {})
    row = PortalAIRequest.objects.create(
        public_id=next_public_id(),
        category=category,
        status=status or PortalAIRequest.STATUS_PENDING,
        proposed_action=(proposed_action or "")[:255],
        object_type=(object_type or "")[:64],
        object_id=str(object_id or "")[:64],
        object_label=(object_label or "")[:255],
        original_payload=original,
        proposed_payload=proposed,
        reason=(reason or "")[:8000],
        impact_note=(impact_note or "")[:4000],
        snapshot_hash=snapshot_hash(original),
        idempotency_key=key[:64],
        submitted_by=user,
    )
    return row, True


def record_is_stale(ai_request):
    if not ai_request.object_type or not ai_request.object_id:
        return False
    current = current_record_snapshot(ai_request.object_type, ai_request.object_id)
    if not current:
        return True
    return snapshot_hash(current) != (ai_request.snapshot_hash or "")


def execute_ai_request(ai_request):
    """Run only the approved action. Unknown or prohibited work fails closed."""
    from core.email_service import send_site_email

    from .models import PortalChild, PortalFamily

    category = ai_request.category
    payload = ai_request.proposed_payload or {}
    if category in PROHIBITED_CATEGORIES:
        raise ValueError("This action is prohibited.")
    if category == PortalAIRequest.CATEGORY_RECOMMENDATION:
        return "Recommendation recorded. No records were changed."
    if category == PortalAIRequest.CATEGORY_REPORT:
        return "Report request recorded. No records were changed."
    if category == PortalAIRequest.CATEGORY_TASK:
        return "Task recorded for Jakera. No records were changed."
    if category == PortalAIRequest.CATEGORY_COMMUNICATION:
        recipients = payload.get("recipients") or []
        if isinstance(recipients, str):
            recipients = [part.strip() for part in recipients.split(",") if part.strip()]
        subject = (payload.get("subject") or ai_request.proposed_action or "YEA notice")[:200]
        body = payload.get("body") or ai_request.reason or ""
        if not recipients or not body:
            raise ValueError("Approved communication needs recipients and a message body.")
        sent = send_site_email(subject, body, recipients, fail_silently=False)
        return f"Sent communication to {sent} recipient(s)."
    if category == PortalAIRequest.CATEGORY_ENROLLMENT:
        allowed = {"primary_contact", "status", "program_label"}
        if ai_request.object_type == "family" and ai_request.object_id:
            family = PortalFamily.objects.filter(pk=ai_request.object_id).first()
            if not family:
                raise ValueError("Family was not found.")
            fields = [key for key in allowed if key in payload]
            if not fields:
                raise ValueError("No allowed enrollment fields were approved.")
            for key in fields:
                setattr(family, key, str(payload.get(key) or "")[:120])
            family.save(update_fields=fields)
            return f"Updated family {family.name}."
        if ai_request.object_type == "child" and ai_request.object_id:
            child = PortalChild.objects.filter(pk=ai_request.object_id).first()
            if not child:
                raise ValueError("Child was not found.")
            if "grade" in payload:
                child.grade = str(payload.get("grade") or "")[:16]
                child.save(update_fields=["grade"])
                return f"Updated grade for {child.name}."
        raise ValueError("Enrollment update is missing an allowed field.")
    if category in {
        PortalAIRequest.CATEGORY_EMPLOYEE_ATTENDANCE,
        PortalAIRequest.CATEGORY_BILLING,
        PortalAIRequest.CATEGORY_SCHEDULE,
        PortalAIRequest.CATEGORY_STUDENT_ATTENDANCE,
    }:
        return (
            "Approval recorded. This change is not auto-applied; complete it in the existing "
            "portal screens using only the approved fields."
        )
    raise ValueError("This approved action has no executor.")


def reverse_ai_request(ai_request):
    """Undo an eligible executed enrollment change using the stored original values."""
    from .models import PortalChild, PortalFamily

    if ai_request.status != PortalAIRequest.STATUS_EXECUTED:
        raise ValueError("Only an executed request can be reversed.")
    if ai_request.category != PortalAIRequest.CATEGORY_ENROLLMENT:
        raise ValueError("Only enrollment updates can be reversed from this queue.")
    original = ai_request.original_payload or {}
    if ai_request.object_type == "family" and ai_request.object_id:
        family = PortalFamily.objects.filter(pk=ai_request.object_id).first()
        if not family:
            raise ValueError("Family was not found.")
        fields = []
        for key in ("primary_contact", "status", "program_label"):
            if key in original:
                setattr(family, key, str(original.get(key) or "")[:120])
                fields.append(key)
        if not fields:
            raise ValueError("No original enrollment values are stored to reverse.")
        family.save(update_fields=fields)
        return f"Reversed family {family.name}."
    if ai_request.object_type == "child" and ai_request.object_id and "grade" in original:
        child = PortalChild.objects.filter(pk=ai_request.object_id).first()
        if not child:
            raise ValueError("Child was not found.")
        child.grade = str(original.get("grade") or "")[:16]
        child.save(update_fields=["grade"])
        return f"Reversed grade for {child.name}."
    raise ValueError("This executed request cannot be reversed automatically.")


def path_is_blocked_get(path):
    path = path or ""
    return any(path.startswith(prefix) for prefix in BLOCKED_GET_PREFIXES)


def path_is_allowed_ai_write(path):
    path = path or ""
    return any(path.startswith(prefix) for prefix in ALLOWED_AI_WRITE_PREFIXES)


def default_home_unit():
    from .attendance_service import DEFAULT_UNIT_SLUG

    unit = PortalUnit.objects.filter(slug=DEFAULT_UNIT_SLUG, is_active=True).first()
    if unit and not is_placeholder_unit(unit):
        return unit
    for candidate in PortalUnit.objects.filter(is_active=True).order_by("id"):
        if not is_placeholder_unit(candidate):
            return candidate
    return PortalUnit.objects.filter(is_active=True).order_by("id").first()


def find_default_approver():
    from django.contrib.auth import get_user_model

    from .staff_auth import is_portal_admin

    User = get_user_model()
    for username in ("admin:yeaadmin", "staff:yeaadmin", "yeaadmin"):
        user = User.objects.filter(username__iexact=username).first()
        if user and is_portal_admin(user) and not is_ai_account(_account(user)):
            return user
    for account in PortalStaffAccount.objects.filter(is_active=True).select_related("user"):
        if is_ai_account(account):
            continue
        label = f"{account.display_name} {account.user.get_full_name()}".lower()
        if "jakera" in label or "jacobs" in label:
            from .staff_auth import is_portal_admin

            if is_portal_admin(account.user):
                return account.user
    from .staff_auth import is_portal_admin

    for account in PortalStaffAccount.objects.filter(role="Portal admin", is_active=True).select_related("user"):
        if not is_ai_account(account) and is_portal_admin(account.user):
            return account.user
    return None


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
