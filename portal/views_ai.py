"""AI Administrative Assistant queue. Jakera approves; the AI account cannot."""

from django.contrib import messages
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_GET, require_http_methods, require_POST

from .ai_assistant import (
    ROLE_AI_ASSISTANT,
    approver_login_required,
    can_approve_ai_requests,
    can_manage_ai_account,
    execute_ai_request,
    is_ai_assistant_user,
    log_ai_event,
    record_is_stale,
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
            audit_events=list(PortalAIAuditEvent.objects.select_related("request")[:25]),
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
            messages.error(request, str(exc))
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
    return render(
        request,
        "portal/admin/ai_request_detail.html",
        _ai_context(
            request,
            row.public_id,
            ai_request=row,
            request_stale=record_is_stale(row),
            request_audit=list(row.audit_events.all()[:50]),
        ),
    )


@approver_login_required
@require_POST
def ai_request_review(request, public_id):
    row = get_object_or_404(PortalAIRequest, public_id=public_id)
    action = (request.POST.get("action") or "").strip()
    note = (request.POST.get("review_note") or "").strip()
    if is_ai_assistant_user(request.user):
        return redirect("portal_ai_request_detail", public_id=public_id)
    if row.status not in {PortalAIRequest.STATUS_PENDING, PortalAIRequest.STATUS_APPROVED, PortalAIRequest.STATUS_FAILED}:
        messages.error(request, "This request is not waiting for a decision.")
        return redirect("portal_ai_request_detail", public_id=public_id)
    if action == "reject":
        row.status = PortalAIRequest.STATUS_REJECTED
        row.reviewed_by = request.user
        row.reviewed_at = timezone.now()
        row.review_note = note
        row.save(update_fields=["status", "reviewed_by", "reviewed_at", "review_note"])
        log_ai_event(request, event_type="request_rejected", details=note, ai_request=row)
        messages.success(request, f"Rejected {row.public_id}.")
        return redirect("portal_ai_request_detail", public_id=public_id)
    if action == "revise":
        row.status = PortalAIRequest.STATUS_DRAFT
        row.reviewed_by = request.user
        row.reviewed_at = timezone.now()
        row.review_note = note
        row.save(update_fields=["status", "reviewed_by", "reviewed_at", "review_note"])
        log_ai_event(request, event_type="revision_requested", details=note, ai_request=row)
        messages.success(request, f"Sent {row.public_id} back for revision.")
        return redirect("portal_ai_request_detail", public_id=public_id)
    if action != "approve":
        messages.error(request, "Choose approve, reject, or request a revision.")
        return redirect("portal_ai_request_detail", public_id=public_id)
    if record_is_stale(row):
        row.stale = True
        row.status = PortalAIRequest.STATUS_PENDING
        row.review_note = note or "Underlying record changed. Review again before it can run."
        row.save(update_fields=["stale", "status", "review_note"])
        log_ai_event(request, event_type="request_stale", details="Record changed before execution.", ai_request=row)
        messages.error(request, f"{row.public_id} is stale. The record changed — review it again.")
        return redirect("portal_ai_request_detail", public_id=public_id)
    row.status = PortalAIRequest.STATUS_APPROVED
    row.reviewed_by = request.user
    row.reviewed_at = timezone.now()
    row.review_note = note
    row.stale = False
    row.save(update_fields=["status", "reviewed_by", "reviewed_at", "review_note", "stale"])
    log_ai_event(request, event_type="request_approved", details=note, ai_request=row)
    try:
        result = execute_ai_request(row)
    except Exception as exc:
        row.status = PortalAIRequest.STATUS_FAILED
        row.execution_error = str(exc)[:4000]
        row.save(update_fields=["status", "execution_error"])
        log_ai_event(request, event_type="request_failed", details=str(exc)[:1000], ai_request=row)
        messages.error(request, f"Approved {row.public_id}, but it did not run: {exc}")
        return redirect("portal_ai_request_detail", public_id=public_id)
    row.status = PortalAIRequest.STATUS_EXECUTED
    row.executed_at = timezone.now()
    row.execution_error = ""
    row.save(update_fields=["status", "executed_at", "execution_error"])
    log_ai_event(request, event_type="request_executed", details=str(result), ai_request=row)
    messages.success(request, f"Approved and ran {row.public_id}. {result}")
    return redirect("portal_ai_request_detail", public_id=public_id)


@approver_login_required
@require_POST
def ai_request_cancel(request, public_id):
    row = get_object_or_404(PortalAIRequest, public_id=public_id)
    if row.status in {PortalAIRequest.STATUS_EXECUTED, PortalAIRequest.STATUS_REVERSED}:
        messages.error(request, "That request already ran.")
        return redirect("portal_ai_request_detail", public_id=public_id)
    row.status = PortalAIRequest.STATUS_CANCELLED
    row.cancelled_at = timezone.now()
    row.reviewed_by = request.user
    row.reviewed_at = timezone.now()
    row.save(update_fields=["status", "cancelled_at", "reviewed_by", "reviewed_at"])
    log_ai_event(request, event_type="request_cancelled", ai_request=row)
    messages.success(request, f"Cancelled {row.public_id}.")
    return redirect("portal_ai_assistant")


@approver_login_required
@require_POST
def ai_request_reverse(request, public_id):
    row = get_object_or_404(PortalAIRequest, public_id=public_id)
    try:
        result = reverse_ai_request(row)
    except ValueError as exc:
        messages.error(request, str(exc))
        return redirect("portal_ai_request_detail", public_id=public_id)
    row.status = PortalAIRequest.STATUS_REVERSED
    row.reversed_at = timezone.now()
    row.reviewed_by = request.user
    row.reviewed_at = timezone.now()
    row.save(update_fields=["status", "reversed_at", "reviewed_by", "reviewed_at"])
    log_ai_event(request, event_type="request_reversed", details=str(result), ai_request=row)
    messages.success(request, f"Reversed {row.public_id}. {result}")
    return redirect("portal_ai_request_detail", public_id=public_id)


@approver_login_required
@require_POST
def ai_account_suspend(request):
    if not can_manage_ai_account(request.user):
        return redirect("portal_ai_assistant")
    account = PortalStaffAccount.objects.filter(is_ai_account=True).first()
    if not account:
        messages.error(request, "No AI assistant account exists yet.")
        return redirect("portal_ai_assistant")
    suspend = request.POST.get("suspend") == "1"
    account.ai_suspended = suspend
    if suspend:
        account.is_active = False
    else:
        account.is_active = True
    account.save(update_fields=["ai_suspended", "is_active"])
    log_ai_event(
        request,
        event_type="account_suspended" if suspend else "account_restored",
        details=ROLE_AI_ASSISTANT,
    )
    messages.success(request, "AI assistant suspended." if suspend else "AI assistant restored.")
    return redirect("portal_ai_assistant")
