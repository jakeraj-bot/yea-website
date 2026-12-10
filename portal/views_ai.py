"""AI Administrative Assistant queue. Jakera approves; the AI account cannot."""

from django.contrib import messages
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_GET, require_http_methods, require_POST

from .ai_assistant import (
    ROLE_AI_ASSISTANT,
    StaleRequestError,
    ai_request_can_be_cancelled,
    ai_request_is_open_for_decision,
    approver_login_required,
    can_approve_ai_requests,
    can_manage_ai_account,
    can_view_ai_audit,
    decide_ai_request,
    is_ai_assistant_user,
    log_ai_event,
    record_is_stale,
    redact_error_text,
    reverse_ai_request,
    submit_ai_request,
)
from .models import PortalAIAuditEvent, PortalAIRequest, PortalOrgSetting, PortalStaffAccount
from .staff_auth import admin_login_required
from .views import _portal_context


def _ai_context(request, title, **extra):
    ctx = _portal_context("admin", title, request=request, admin_page_slug="ai-assistant", page_guide_key="ai-assistant", **extra)
    ctx["ai_categories"] = PortalAIRequest.CATEGORY_CHOICES
    ctx["ai_statuses"] = PortalAIRequest.STATUS_CHOICES
    return ctx


@admin_login_required
@require_GET
def ai_assistant_home(request):
    if not (is_ai_assistant_user(request.user) or can_approve_ai_requests(request.user)):
        messages.error(request, "AI assistant tools are limited to the assistant account and Jakera Jacobs.")
        return redirect("portal_admin_page", page="dashboard")
    status = (request.GET.get("status") or "").strip()
    rows = PortalAIRequest.objects.select_related("submitted_by", "reviewed_by")
    if status:
        rows = rows.filter(status=status)
    setting = PortalOrgSetting.load()
    account = PortalStaffAccount.objects.filter(is_ai_account=True).select_related("user").first()
    audit_events = []
    if can_view_ai_audit(request.user):
        audit_events = list(PortalAIAuditEvent.objects.select_related("request")[:25])
    return render(
        request,
        "portal/admin/ai_assistant.html",
        _ai_context(
            request,
            "AI assistant",
            requests=list(rows[:100]),
            status_filter=status,
            ai_account=account,
            ai_approver=setting.ai_approver,
            audit_events=audit_events,
        ),
    )


@admin_login_required
@require_http_methods(["GET", "POST"])
def ai_request_create(request):
    if not is_ai_assistant_user(request.user):
        messages.error(request, "Only the AI assistant account can submit these requests.")
        return redirect("portal_ai_assistant")
    if request.method == "POST":
        try:
            row, created = submit_ai_request(
                request.user,
                category=request.POST.get("category", "").strip(),
                proposed_action=request.POST.get("proposed_action", "").strip(),
                reason=request.POST.get("reason", "").strip(),
                impact_note=request.POST.get("impact_note", "").strip(),
                object_type=request.POST.get("object_type", "").strip(),
                object_id=request.POST.get("object_id", "").strip(),
                object_label=request.POST.get("object_label", "").strip(),
                proposed_payload={
                    key: value
                    for key, value in {
                        "subject": request.POST.get("subject", "").strip(),
                        "body": request.POST.get("body", "").strip(),
                        "recipients": request.POST.get("recipients", "").strip(),
                        "primary_contact": request.POST.get("primary_contact", "").strip(),
                        "status": request.POST.get("family_status", "").strip(),
                        "program_label": request.POST.get("program_label", "").strip(),
                        "grade": request.POST.get("grade", "").strip(),
                    }.items()
                    if value
                },
                idempotency_key=request.POST.get("idempotency_key", "").strip(),
            )
        except ValueError as exc:
            messages.error(request, redact_error_text(str(exc)))
            return render(request, "portal/admin/ai_request_form.html", _ai_context(request, "Propose an action"))
        log_ai_event(
            request,
            event_type="request_submitted" if created else "request_duplicate",
            details=f"{row.public_id} {row.category}",
            ai_request=row,
        )
        if created:
            messages.success(request, f"Submitted {row.public_id} for Jakera Jacobs to review.")
        else:
            messages.info(request, f"This is a duplicate of {row.public_id}, which is already in the queue.")
        return redirect("portal_ai_request_detail", public_id=row.public_id)
    return render(request, "portal/admin/ai_request_form.html", _ai_context(request, "Propose an action"))


@admin_login_required
@require_GET
def ai_request_detail(request, public_id):
    if not (is_ai_assistant_user(request.user) or can_approve_ai_requests(request.user)):
        return redirect("portal_admin_page", page="dashboard")
    row = get_object_or_404(PortalAIRequest, public_id=public_id)
    request_audit = []
    if can_view_ai_audit(request.user):
        request_audit = list(row.audit_events.all()[:50])
    return render(
        request,
        "portal/admin/ai_request_detail.html",
        _ai_context(
            request,
            row.public_id,
            ai_request=row,
            request_stale=bool(
                (row.stale or record_is_stale(row)) and ai_request_is_open_for_decision(row)
            ),
            ai_request_open=ai_request_is_open_for_decision(row),
            ai_request_cancellable=ai_request_can_be_cancelled(row),
            request_audit=request_audit,
        ),
    )


@approver_login_required
@require_POST
def ai_request_review(request, public_id):
    try:
        _row, message = decide_ai_request(
            user=request.user,
            public_id=public_id,
            action=request.POST.get("action", "").strip(),
            note=request.POST.get("review_note", "").strip(),
            request=request,
        )
    except PermissionError:
        return redirect("portal_ai_request_detail", public_id=public_id)
    except StaleRequestError as exc:
        messages.error(request, redact_error_text(str(exc)))
        return redirect("portal_ai_request_detail", public_id=public_id)
    except ValueError as exc:
        messages.error(request, redact_error_text(str(exc)))
        return redirect("portal_ai_request_detail", public_id=public_id)
    except Exception:
        messages.error(
            request,
            "That request could not be completed. No additional error detail is shown here.",
        )
        return redirect("portal_ai_request_detail", public_id=public_id)
    messages.success(request, message)
    return redirect("portal_ai_request_detail", public_id=public_id)


@approver_login_required
@require_POST
def ai_request_cancel(request, public_id):
    row = get_object_or_404(PortalAIRequest, public_id=public_id)
    if row.status in {
        PortalAIRequest.STATUS_EXECUTED,
        PortalAIRequest.STATUS_REVERSED,
        PortalAIRequest.STATUS_MANUAL,
        PortalAIRequest.STATUS_RECORDED,
    }:
        messages.error(request, "That request already ran or was recorded.")
        return redirect("portal_ai_request_detail", public_id=public_id)
    updated = PortalAIRequest.objects.filter(
        pk=row.pk,
        status__in={PortalAIRequest.STATUS_PENDING, PortalAIRequest.STATUS_DRAFT, PortalAIRequest.STATUS_APPROVED, PortalAIRequest.STATUS_FAILED},
    ).update(
        status=PortalAIRequest.STATUS_CANCELLED,
        cancelled_at=timezone.now(),
        reviewed_by=request.user,
        reviewed_at=timezone.now(),
    )
    if updated != 1:
        messages.error(request, "That request cannot be cancelled.")
        return redirect("portal_ai_request_detail", public_id=public_id)
    row.refresh_from_db()
    log_ai_event(request, event_type="request_cancelled", ai_request=row)
    messages.success(request, f"Cancelled {row.public_id}.")
    return redirect("portal_ai_assistant")


@approver_login_required
@require_POST
def ai_request_reverse(request, public_id):
    row = get_object_or_404(PortalAIRequest, public_id=public_id)
    try:
        from django.db import transaction

        with transaction.atomic():
            locked = PortalAIRequest.objects.select_for_update().get(pk=row.pk)
            result = reverse_ai_request(locked)
            locked.status = PortalAIRequest.STATUS_REVERSED
            locked.reversed_at = timezone.now()
            locked.reviewed_by = request.user
            locked.reviewed_at = timezone.now()
            locked.save(update_fields=["status", "reversed_at", "reviewed_by", "reviewed_at"])
    except ValueError as exc:
        messages.error(request, redact_error_text(str(exc)))
        return redirect("portal_ai_request_detail", public_id=public_id)
    log_ai_event(request, event_type="request_reversed", details=str(result), ai_request=locked)
    messages.success(request, f"Reversed {locked.public_id}. {result}")
    return redirect("portal_ai_request_detail", public_id=public_id)


@approver_login_required
@require_POST
def ai_account_suspend(request):
    if not can_manage_ai_account(request.user):
        return redirect("portal_ai_assistant")
    account = PortalStaffAccount.objects.filter(is_ai_account=True).select_related("user").first()
    if not account:
        messages.error(request, "No AI assistant account exists yet.")
        return redirect("portal_ai_assistant")
    suspend = request.POST.get("suspend") == "1"
    account.ai_suspended = suspend
    account.is_active = not suspend
    account.save(update_fields=["ai_suspended", "is_active"])
    log_ai_event(
        request,
        event_type="account_suspended" if suspend else "account_restored",
        details=ROLE_AI_ASSISTANT,
    )
    messages.success(request, "AI assistant suspended." if suspend else "AI assistant restored.")
    return redirect("portal_ai_assistant")
