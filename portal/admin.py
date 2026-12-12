from django.contrib import admin

from .forms import DjangoAdminAuthenticationForm
from .models import (
    AttendanceRecord,
    PortalActivityEvent,
    PortalAIAuditEvent,
    PortalAIRequest,
    PortalBillingDefaultRule,
    PortalOrgSetting,
    PortalOutsideProgram,
    PortalCalendarActivity,
    PortalBillingPlanArchive,
    PortalBillingRun,
    PortalChild,
    PortalChildBillingPlan,
    PortalEmailTemplate,
    PortalFamily,
    PortalFamilyNote,
    PortalFeeRule,
    PortalMemberGroup,
    PortalParentEmail,
    PortalParentEmailAttachment,
    PortalPaymentPlan,
    PortalProcessingFee,
    PortalProgram,
    PortalScholarshipFund,
    PortalUnit,
)


@admin.register(PortalUnit)
class PortalUnitAdmin(admin.ModelAdmin):
    list_display = ("name", "slug", "is_active")


@admin.register(PortalProgram)
class PortalProgramAdmin(admin.ModelAdmin):
    list_display = ("name", "unit", "start_time", "end_time", "is_active")
    list_filter = ("unit",)


@admin.register(PortalFamily)
class PortalFamilyAdmin(admin.ModelAdmin):
    list_display = ("name", "unit", "primary_contact", "status", "balance")
    list_filter = ("unit", "status")
    prepopulated_fields = {"slug": ("name",)}


@admin.register(PortalFamilyNote)
class PortalFamilyNoteAdmin(admin.ModelAdmin):
    list_display = ("created_at", "author_name", "family", "child", "unit")
    list_filter = ("unit",)
    search_fields = ("author_name", "body", "family__name", "child__name")
    readonly_fields = ("created_at",)


@admin.register(PortalChild)
class PortalChildAdmin(admin.ModelAdmin):
    list_display = ("name", "family", "unit", "grade", "is_active")
    list_filter = ("unit", "family__unit", "is_active")


@admin.register(PortalChildBillingPlan)
class PortalChildBillingPlanAdmin(admin.ModelAdmin):
    list_display = ("child", "description", "program_key", "billing_plan", "billing_amount", "auto_charge", "sort_order")
    list_filter = ("billing_plan", "auto_charge", "program_key")
    search_fields = ("child__name", "description")


@admin.register(PortalBillingPlanArchive)
class PortalBillingPlanArchiveAdmin(admin.ModelAdmin):
    list_display = ("child", "program_key", "reason", "effective_date", "archived_at")
    list_filter = ("program_key",)
    search_fields = ("child__name", "reason")
    readonly_fields = ("snapshot", "archived_at")


@admin.register(PortalBillingRun)
class PortalBillingRunAdmin(admin.ModelAdmin):
    list_display = ("started_at", "trigger", "status", "posted_count", "skipped_count", "error_count", "dry_run")
    list_filter = ("trigger", "status", "dry_run")
    readonly_fields = ("summary", "error_text", "started_at", "finished_at")


@admin.register(AttendanceRecord)
class AttendanceRecordAdmin(admin.ModelAdmin):
    list_display = ("child", "date", "care", "status", "check_in_time", "check_out_time", "method")
    list_filter = ("date", "care", "status", "program")


@admin.register(PortalFeeRule)
class PortalFeeRuleAdmin(admin.ModelAdmin):
    """Org-wide fee catalog — membership, late fees, drop-in rates, etc."""

    list_display = ("name", "key", "display", "amount", "frequency", "period")
    list_filter = ("frequency",)
    search_fields = ("name", "key", "notes")
    ordering = ("name",)
    fieldsets = (
        (
            None,
            {
                "fields": ("key", "name", "amount", "display"),
                "description": (
                    "Set amounts here for the school year. The membership fee (key: membership) "
                    "posts to a family account when staff approves an enrollment application. "
                    "Other rules are reference defaults until automated billing is wired up."
                ),
            },
        ),
        ("Schedule & notes", {"fields": ("frequency", "period", "notes")}),
    )


@admin.register(PortalPaymentPlan)
class PortalPaymentPlanAdmin(admin.ModelAdmin):
    list_display = ("name", "interval", "is_active")
    list_filter = ("is_active",)


@admin.register(PortalProcessingFee)
class PortalProcessingFeeAdmin(admin.ModelAdmin):
    list_display = ("name", "percent", "flat_amount", "is_active")
    list_filter = ("is_active",)


@admin.register(PortalBillingDefaultRule)
class PortalBillingDefaultRuleAdmin(admin.ModelAdmin):
    list_display = (
        "role_name",
        "can_add_charge",
        "can_delete_charge",
        "can_add_credit",
        "can_edit_family_plans",
        "can_approve_applications",
        "can_approve_waitlist",
        "can_edit_applications",
        "can_delete_attendance",
    )


@admin.register(PortalScholarshipFund)
class PortalScholarshipFundAdmin(admin.ModelAdmin):
    list_display = ("name", "is_active")
    list_filter = ("is_active",)


@admin.register(PortalEmailTemplate)
class PortalEmailTemplateAdmin(admin.ModelAdmin):
    list_display = ("name", "key", "is_enabled", "updated_at")
    list_filter = ("is_enabled",)


class PortalParentEmailAttachmentInline(admin.TabularInline):
    model = PortalParentEmailAttachment
    extra = 0
    readonly_fields = ("original_name", "content_type", "size", "file")


@admin.register(PortalParentEmail)
class PortalParentEmailAdmin(admin.ModelAdmin):
    list_display = ("subject", "sender_name", "sent_at", "unit", "family")
    list_filter = ("source", "unit", "sent_at")
    search_fields = ("subject", "sender_name", "body")
    readonly_fields = (
        "family",
        "unit",
        "sent_by",
        "sender_name",
        "recipients",
        "subject",
        "body",
        "attachment_names",
        "source",
        "sent_at",
    )
    inlines = [PortalParentEmailAttachmentInline]


@admin.register(PortalCalendarActivity)
class PortalCalendarActivityAdmin(admin.ModelAdmin):
    list_display = ("name", "activity_date", "start_time", "end_time", "unit")
    list_filter = ("unit", "activity_date")
    search_fields = ("name",)


@admin.register(PortalMemberGroup)
class PortalMemberGroupAdmin(admin.ModelAdmin):
    list_display = ("name", "unit")
    list_filter = ("unit",)
    search_fields = ("name",)


@admin.register(PortalActivityEvent)
class PortalActivityEventAdmin(admin.ModelAdmin):
    list_display = ("created_at", "actor_name", "action_label", "object_label")
    list_filter = ("action", "actor_role")
    search_fields = ("actor_name", "actor_username", "object_label", "delete_reason")
    readonly_fields = (
        "actor",
        "actor_username",
        "actor_name",
        "actor_role",
        "unit",
        "created_at",
        "action",
        "action_label",
        "object_type",
        "object_label",
        "page_path",
        "details",
        "delete_reason",
    )


@admin.register(PortalAIRequest)
class PortalAIRequestAdmin(admin.ModelAdmin):
    list_display = ("public_id", "category", "status", "submitted_at", "reviewed_by")
    list_filter = ("status", "category")
    search_fields = ("public_id", "proposed_action", "object_label")
    readonly_fields = (
        "public_id",
        "category",
        "status",
        "submitted_at",
        "proposed_action",
        "object_type",
        "object_id",
        "object_label",
        "original_payload",
        "proposed_payload",
        "reason",
        "impact_note",
        "snapshot_hash",
        "idempotency_key",
        "submitted_by",
        "reviewed_by",
        "reviewed_at",
        "review_note",
        "executed_at",
        "execution_error",
        "cancelled_at",
        "reversed_at",
        "stale",
        "applied_fields",
    )

    def has_add_permission(self, request):
        return False

    def has_view_permission(self, request, obj=None):
        from .ai_assistant import can_approve_ai_requests

        return can_approve_ai_requests(request.user)

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(PortalAIAuditEvent)
class PortalAIAuditEventAdmin(admin.ModelAdmin):
    list_display = ("created_at", "actor_name", "event_type", "request")
    list_filter = ("event_type",)
    search_fields = ("actor_name", "details", "event_type")
    readonly_fields = (
        "created_at",
        "actor",
        "actor_username",
        "actor_name",
        "actor_role",
        "event_type",
        "request",
        "details",
        "page_path",
        "ip_address",
    )

    def has_add_permission(self, request):
        return False

    def has_view_permission(self, request, obj=None):
        from .ai_assistant import can_approve_ai_requests

        return can_approve_ai_requests(request.user)

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(PortalOrgSetting)
class PortalOrgSettingAdmin(admin.ModelAdmin):
    exclude = ("ai_approver", "ai_assistant_user")
    list_display = (
        "program_director_can_see_billing",
        "practice_parent_enabled",
        "portal_sending_email",
        "portal_bcc_email",
        "send_charge_posted_emails",
    )


@admin.register(PortalOutsideProgram)
class PortalOutsideProgramAdmin(admin.ModelAdmin):
    list_display = ("name", "email", "phone", "category", "charge_amount", "last_used_on")
    list_filter = ("category",)
    search_fields = ("name", "email", "phone", "description", "notes")


admin.site.login_form = DjangoAdminAuthenticationForm
