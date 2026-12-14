from datetime import date, time

from django.db import models


class PortalUnit(models.Model):
    slug = models.SlugField(unique=True)
    name = models.CharField(max_length=120)
    is_active = models.BooleanField(default=True)
    program_type = models.CharField(max_length=32, blank=True, default="after_school")
    address = models.CharField(max_length=255, blank=True)
    city = models.CharField(max_length=120, blank=True)
    phone = models.CharField(max_length=32, blank=True)
    manager_name = models.CharField(max_length=120, blank=True)
    capacity = models.PositiveIntegerField(default=0)

    class Meta:
        ordering = ["name"]

    def __str__(self):
        return self.name


class PortalProgram(models.Model):
    unit = models.ForeignKey(PortalUnit, on_delete=models.CASCADE, related_name="programs")
    name = models.CharField(max_length=120)
    start_time = models.TimeField()
    end_time = models.TimeField()
    is_active = models.BooleanField(default=True)
    program_type = models.CharField(max_length=32, blank=True, default="after_school")
    season = models.CharField(max_length=64, blank=True)
    start_date = models.DateField(null=True, blank=True)
    end_date = models.DateField(null=True, blank=True)
    reg_open = models.DateField(null=True, blank=True)
    reg_close = models.DateField(null=True, blank=True)
    age_min = models.CharField(max_length=16, blank=True)
    age_max = models.CharField(max_length=16, blank=True)
    capacity = models.PositiveIntegerField(default=0)
    description = models.TextField(blank=True)
    status_label = models.CharField(max_length=64, blank=True, default="Active")

    class Meta:
        ordering = ["name"]

    def __str__(self):
        return f"{self.name} · {self.unit.name}"


class PortalFamily(models.Model):
    unit = models.ForeignKey(PortalUnit, on_delete=models.CASCADE, related_name="families")
    slug = models.SlugField()
    name = models.CharField(max_length=120)
    primary_contact = models.CharField(max_length=120, blank=True)
    balance = models.DecimalField(max_digits=10, decimal_places=2, default=0)
    billing_type = models.CharField(max_length=64, blank=True)
    program_label = models.CharField(max_length=120, blank=True)
    status = models.CharField(max_length=64, default="Active")
    is_suspended = models.BooleanField(default=False)
    suspend_reason = models.CharField(max_length=64, blank=True)
    suspend_note = models.TextField(blank=True)
    suspended_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["name"]
        unique_together = [("unit", "slug")]

    def __str__(self):
        return self.name


class PortalChild(models.Model):
    family = models.ForeignKey(PortalFamily, on_delete=models.CASCADE, related_name="children")
    unit = models.ForeignKey(
        "PortalUnit",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="enrolled_children",
        help_text="Program site this child attends. One family account can have children in different units.",
    )
    name = models.CharField(max_length=120)
    grade = models.CharField(max_length=20, blank=True)
    school = models.CharField(max_length=120, blank=True)
    is_active = models.BooleanField(default=True)
    note = models.CharField(max_length=255, blank=True)
    billing_plan = models.CharField(max_length=64, default="Weekly")
    billing_amount = models.DecimalField(max_digits=10, decimal_places=2, null=True, blank=True)
    weekly_rate = models.DecimalField(max_digits=10, decimal_places=2, null=True, blank=True)
    auto_charge = models.BooleanField(default=False)
    next_charge_date = models.DateField(null=True, blank=True)
    last_auto_charge_date = models.DateField(null=True, blank=True)
    charge_weekday = models.PositiveSmallIntegerField(null=True, blank=True)
    charge_month_day = models.PositiveSmallIntegerField(null=True, blank=True)
    is_drop_off = models.BooleanField(default=False)
    withdrawn_on = models.DateField(null=True, blank=True)
    withdrawal_reason = models.CharField(
        max_length=64,
        blank=True,
        default="",
        db_default="",
    )
    billing_cleared = models.BooleanField(
        default=False,
        db_default=False,
        help_text="True after withdrawal removes recurring plans so sync cannot recreate them.",
    )

    class Meta:
        ordering = ["name"]

    def __str__(self):
        return self.name

    def save(self, *args, **kwargs):
        if not self.unit_id and self.family_id:
            family_unit_id = getattr(self.family, "unit_id", None)
            if family_unit_id:
                self.unit_id = family_unit_id
        super().save(*args, **kwargs)


class PortalChildBillingPlan(models.Model):
    """One billing schedule for a child. A child can have after-care plus before-care."""

    child = models.ForeignKey(PortalChild, on_delete=models.CASCADE, related_name="billing_plans")
    description = models.CharField(max_length=120, blank=True)
    billing_plan = models.CharField(max_length=64, default="Weekly")
    billing_amount = models.DecimalField(max_digits=10, decimal_places=2, null=True, blank=True)
    weekly_rate = models.DecimalField(max_digits=10, decimal_places=2, null=True, blank=True)
    auto_charge = models.BooleanField(default=False)
    next_charge_date = models.DateField(null=True, blank=True)
    last_auto_charge_date = models.DateField(null=True, blank=True)
    charge_weekday = models.PositiveSmallIntegerField(null=True, blank=True)
    charge_month_day = models.PositiveSmallIntegerField(null=True, blank=True)
    billing_kind = models.CharField(max_length=32, blank=True)
    sort_order = models.PositiveSmallIntegerField(default=1)
    program_key = models.CharField(
        max_length=32,
        blank=True,
        default="",
        db_default="",
        db_index=True,
        help_text="Enrollment program this plan bills: after_school, before_care, summer_camp, drop_off.",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["sort_order", "pk"]

    def __str__(self):
        label = self.description or self.billing_plan or "Plan"
        return f"{self.child.name} · {label}"


class PortalBillingPlanArchive(models.Model):
    """Snapshot of a recurring plan removed during withdrawal. Ledger rows stay."""

    child = models.ForeignKey(PortalChild, on_delete=models.CASCADE, related_name="billing_plan_archives")
    family = models.ForeignKey(PortalFamily, on_delete=models.CASCADE, related_name="billing_plan_archives")
    program_key = models.CharField(max_length=32, blank=True)
    source_plan_id = models.PositiveIntegerField(null=True, blank=True)
    reason = models.CharField(max_length=120, blank=True)
    effective_date = models.DateField(null=True, blank=True)
    snapshot = models.JSONField(default=dict, blank=True)
    archived_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-archived_at"]

    def __str__(self):
        return f"{self.child.name} · archived {self.program_key or 'plan'}"


class PortalBillingSchedulerLock(models.Model):
    """Singleton row so gunicorn workers do not run overlapping billing jobs."""

    holder = models.CharField(max_length=64, blank=True)
    acquired_at = models.DateTimeField(null=True, blank=True)
    expires_at = models.DateTimeField(null=True, blank=True)

    def __str__(self):
        return self.holder or "idle"


class PortalBillingRun(models.Model):
    TRIGGER_SCHEDULER = "scheduler"
    TRIGGER_COMMAND = "command"
    TRIGGER_ADMIN = "admin"
    STATUS_STARTED = "started"
    STATUS_SUCCESS = "success"
    STATUS_FAILED = "failed"
    STATUS_SKIPPED_LOCK = "skipped_lock"

    started_at = models.DateTimeField(auto_now_add=True)
    finished_at = models.DateTimeField(null=True, blank=True)
    trigger = models.CharField(max_length=32, default=TRIGGER_COMMAND)
    status = models.CharField(max_length=32, default=STATUS_STARTED)
    dry_run = models.BooleanField(default=False)
    posted_count = models.PositiveIntegerField(default=0)
    skipped_count = models.PositiveIntegerField(default=0)
    error_count = models.PositiveIntegerField(default=0)
    summary = models.JSONField(default=list, blank=True)
    error_text = models.TextField(blank=True)
    lock_token = models.CharField(max_length=64, blank=True)

    class Meta:
        ordering = ["-started_at"]

    def __str__(self):
        return f"{self.trigger} · {self.status} · {self.started_at}"


class AttendanceRecord(models.Model):
    STATUS_EXPECTED = "expected"
    STATUS_PRESENT = "present"
    STATUS_ABSENT = "absent"
    STATUS_CHOICES = [
        (STATUS_EXPECTED, "Expected"),
        (STATUS_PRESENT, "Present"),
        (STATUS_ABSENT, "Absent"),
    ]
    CARE_AFTER = "after"
    CARE_BEFORE = "before"
    CARE_CHOICES = [
        ("", "After-care"),
        (CARE_AFTER, "After-care"),
        (CARE_BEFORE, "Before-care"),
    ]

    child = models.ForeignKey(PortalChild, on_delete=models.CASCADE, related_name="attendance_records")
    program = models.ForeignKey(PortalProgram, on_delete=models.CASCADE, related_name="attendance_records")
    date = models.DateField()
    care = models.CharField(max_length=16, blank=True, default="", choices=CARE_CHOICES, db_index=True)
    status = models.CharField(max_length=16, choices=STATUS_CHOICES, default=STATUS_EXPECTED)
    check_in_time = models.TimeField(null=True, blank=True)
    check_out_time = models.TimeField(null=True, blank=True)
    method = models.CharField(max_length=32, blank=True)
    note = models.TextField(blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["child__name"]
        unique_together = [("child", "program", "date", "care")]

    def __str__(self):
        return f"{self.child.name} · {self.date} · {self.status}"


class PortalIncident(models.Model):
    legacy_id = models.CharField(max_length=64, blank=True, unique=True, null=True)
    child = models.ForeignKey(PortalChild, on_delete=models.CASCADE, related_name="incidents")
    unit = models.ForeignKey(PortalUnit, on_delete=models.CASCADE, related_name="incidents")
    date = models.DateField()
    time = models.TimeField(null=True, blank=True)
    incident_type = models.CharField(max_length=64)
    severity = models.CharField(max_length=32)
    summary = models.CharField(max_length=255)
    location = models.CharField(max_length=120, blank=True)
    staff_reported = models.CharField(max_length=120, blank=True, default="Staff")
    parent_notified = models.BooleanField(default=False)
    parent_notified_time = models.TimeField(null=True, blank=True)
    details = models.TextField(blank=True)
    follow_up = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-date", "-time"]

    def __str__(self):
        return f"{self.child.name} · {self.incident_type}"


class PortalFamilyNote(models.Model):
    """Staff/admin notes on a child or household. Parents never see these."""

    family = models.ForeignKey(PortalFamily, on_delete=models.CASCADE, related_name="staff_notes")
    child = models.ForeignKey(
        PortalChild,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="staff_notes",
    )
    unit = models.ForeignKey(
        PortalUnit,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="family_notes",
    )
    author = models.ForeignKey(
        "auth.User",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="family_notes_authored",
    )
    author_name = models.CharField(max_length=200)
    author_role = models.CharField(max_length=64, blank=True)
    body = models.TextField()
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at", "-pk"]

    def __str__(self):
        who = self.author_name or "Staff"
        return f"{who} · {self.family.name}"


class SupportTicket(models.Model):
    ticket_id = models.CharField(max_length=32, unique=True)
    from_area = models.CharField(max_length=16)
    family = models.ForeignKey(PortalFamily, null=True, blank=True, on_delete=models.SET_NULL)
    from_name = models.CharField(max_length=120)
    from_detail = models.CharField(max_length=255, blank=True)
    unit = models.ForeignKey(PortalUnit, on_delete=models.CASCADE, related_name="support_tickets")
    subject = models.CharField(max_length=255)
    category = models.CharField(max_length=32, default="other")
    status = models.CharField(max_length=32, default="Open")
    preview_family_slug = models.CharField(max_length=64, blank=True)
    unread_for_admin = models.PositiveIntegerField(default=0)
    unread_for_user = models.PositiveIntegerField(default=0)
    updated_at = models.DateTimeField(auto_now=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-updated_at"]

    def __str__(self):
        return self.subject


class SupportMessage(models.Model):
    ticket = models.ForeignKey(SupportTicket, on_delete=models.CASCADE, related_name="messages")
    author = models.CharField(max_length=120)
    role = models.CharField(max_length=64)
    body = models.TextField()
    is_admin = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["created_at"]


class SupportAttachment(models.Model):
    message = models.ForeignKey(SupportMessage, on_delete=models.CASCADE, related_name="attachments")
    file = models.ImageField(upload_to="portal/support/%Y/%m/")
    label = models.CharField(max_length=255, blank=True)

    def __str__(self):
        return self.label or self.file.name


class MessageThread(models.Model):
    legacy_id = models.SlugField(unique=True)
    subject = models.CharField(max_length=255)
    category = models.CharField(max_length=32, default="general")
    unit = models.ForeignKey(PortalUnit, on_delete=models.CASCADE, related_name="message_threads")
    priority = models.CharField(max_length=16, default="normal")
    unread_for_staff = models.PositiveIntegerField(default=0)
    unread_for_admin = models.PositiveIntegerField(default=0)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-updated_at"]


class TeamMessage(models.Model):
    thread = models.ForeignKey(MessageThread, on_delete=models.CASCADE, related_name="messages")
    author = models.CharField(max_length=120)
    role = models.CharField(max_length=120)
    body = models.TextField()
    is_admin = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["created_at"]


class PortalAnnouncement(models.Model):
    legacy_id = models.CharField(max_length=64, blank=True, unique=True, null=True)
    title = models.CharField(max_length=255)
    body = models.TextField(blank=True)
    body_html = models.TextField(blank=True)
    unit = models.ForeignKey(PortalUnit, on_delete=models.CASCADE, related_name="announcements")
    audience = models.CharField(max_length=255, blank=True)
    channels = models.JSONField(default=list)
    status = models.CharField(max_length=32, default="Draft")
    style = models.CharField(max_length=32, default="info")
    posted_date = models.DateField(null=True, blank=True)

    class Meta:
        ordering = ["-posted_date", "title"]


class PortalNewsletter(models.Model):
    legacy_id = models.CharField(max_length=64, blank=True, unique=True, null=True)
    title = models.CharField(max_length=255)
    unit = models.ForeignKey(PortalUnit, on_delete=models.CASCADE, related_name="newsletters")
    template_id = models.CharField(max_length=64, blank=True)
    subject = models.CharField(max_length=255, blank=True)
    body = models.TextField(blank=True)
    sections = models.JSONField(default=list, blank=True)
    status = models.CharField(max_length=32, default="Draft")
    sent_date = models.DateField(null=True, blank=True)
    recipients_label = models.CharField(max_length=64, blank=True)

    class Meta:
        ordering = ["-sent_date", "title"]


class PortalStaffRole(models.Model):
    name = models.CharField(max_length=64, unique=True)
    is_system = models.BooleanField(default=False)

    class Meta:
        ordering = ["name"]

    def __str__(self):
        return self.name


class PortalBillingDefaultRule(models.Model):
    role_name = models.CharField(max_length=64, unique=True)
    can_add_charge = models.BooleanField(default=True)
    can_delete_charge = models.BooleanField(default=False)
    can_add_credit = models.BooleanField(default=False)
    can_edit_family_plans = models.BooleanField(default=False)
    can_approve_applications = models.BooleanField(default=False)
    can_approve_waitlist = models.BooleanField(default=False)
    can_edit_applications = models.BooleanField(default=False)
    can_delete_attendance = models.BooleanField(default=False)
    is_custom = models.BooleanField(default=False)

    class Meta:
        ordering = ["role_name"]

    def __str__(self):
        return self.role_name


class PortalStaffAccount(models.Model):
    user = models.OneToOneField(
        "auth.User",
        on_delete=models.CASCADE,
        related_name="portal_staff_account",
    )
    unit = models.ForeignKey(PortalUnit, on_delete=models.CASCADE, related_name="staff_accounts")
    display_name = models.CharField(max_length=120)
    role = models.CharField(max_length=64, default="Unit staff")
    all_units_access = models.BooleanField(default=False)
    accessible_units = models.ManyToManyField(PortalUnit, blank=True, related_name="staff_with_access")
    can_add_charge = models.BooleanField(default=True)
    can_delete_charge = models.BooleanField(default=False)
    can_add_credit = models.BooleanField(default=False)
    can_edit_family_plans = models.BooleanField(default=False)
    can_approve_applications = models.BooleanField(default=False)
    can_approve_waitlist = models.BooleanField(default=False)
    can_edit_applications = models.BooleanField(
        default=False,
        help_text="Allow this person to edit a family's application (names, school, contacts, program). Portal admin can always edit applications.",
    )
    can_delete_attendance = models.BooleanField(
        default=False,
        help_text="Allow this person to delete a mistaken attendance mark. Portal admin can always delete attendance.",
    )
    can_see_billing = models.BooleanField(
        default=False,
        help_text="When this person is a Program director, allow billing even if the org toggle is off.",
    )
    charge_type_permissions = models.JSONField(default=dict, blank=True)
    is_active = models.BooleanField(default=True)
    is_ai_account = models.BooleanField(
        default=False,
        db_default=False,
        help_text="Dedicated YEA AI Administrative Assistant. View-only; changes need Jakera's approval.",
    )
    ai_suspended = models.BooleanField(
        default=False,
        db_default=False,
        help_text="Immediately blocks the AI assistant from signing in or proposing actions.",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["display_name"]

    def __str__(self):
        return f"{self.display_name} · {self.unit.name}"

    @property
    def login_username(self):
        from .usernames import display_username

        return display_username(self.user.username)


class PortalParentAccount(models.Model):
    user = models.OneToOneField(
        "auth.User",
        on_delete=models.CASCADE,
        related_name="portal_parent_account",
    )
    family = models.OneToOneField(
        PortalFamily,
        on_delete=models.CASCADE,
        related_name="parent_account",
    )
    stripe_customer_id = models.CharField(max_length=255, blank=True)
    autopay_enabled = models.BooleanField(default=False)
    autopay_day = models.CharField(max_length=64, blank=True)
    email_receipts = models.BooleanField(default=True)
    email_reminders = models.BooleanField(default=True)
    sms_reminders = models.BooleanField(default=False)
    profile_photo = models.ImageField(upload_to="portal/parent-photos/%Y/%m/", blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["family__name"]

    def __str__(self):
        return f"{self.login_username} · {self.family.name}"

    @property
    def login_username(self):
        from .usernames import display_username

        return display_username(self.user.username)


class PortalLedgerEntry(models.Model):
    family = models.ForeignKey(PortalFamily, on_delete=models.CASCADE, related_name="ledger_entries")
    child_name = models.CharField(max_length=120, blank=True)
    date = models.DateField()
    entry_type = models.CharField(max_length=32)
    description = models.CharField(max_length=255)
    amount = models.DecimalField(max_digits=10, decimal_places=2)
    fee_amount = models.DecimalField(max_digits=10, decimal_places=2, default=0)
    is_manual = models.BooleanField(default=False)
    reference_number = models.CharField(max_length=64, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-date", "-created_at"]

    def __str__(self):
        return f"{self.family.name} · {self.description}"


class PortalPayment(models.Model):
    STATUS_PENDING = "pending"
    STATUS_PAID = "paid"
    STATUS_FAILED = "failed"
    STATUS_CHOICES = [
        (STATUS_PENDING, "Pending"),
        (STATUS_PAID, "Paid"),
        (STATUS_FAILED, "Failed"),
    ]

    family = models.ForeignKey(PortalFamily, on_delete=models.CASCADE, related_name="payments")
    receipt_no = models.CharField(max_length=32, blank=True)
    amount = models.DecimalField(max_digits=10, decimal_places=2)
    fee_amount = models.DecimalField(max_digits=10, decimal_places=2, default=0)
    total_charged = models.DecimalField(max_digits=10, decimal_places=2, default=0)
    method_label = models.CharField(max_length=120, blank=True)
    reference_number = models.CharField(max_length=64, blank=True)
    payment_kind = models.CharField(max_length=32, default="balance")
    dropin_child = models.CharField(max_length=120, blank=True)
    dropin_program = models.CharField(max_length=120, blank=True)
    dropin_location = models.CharField(max_length=120, blank=True)
    dropin_date = models.CharField(max_length=64, blank=True)
    dropin_booking = models.ForeignKey(
        "dropin.DropInBooking",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="portal_payments",
    )
    stripe_session_id = models.CharField(max_length=255, blank=True)
    stripe_payment_intent_id = models.CharField(max_length=255, blank=True)
    stripe_charge_id = models.CharField(max_length=255, blank=True)
    stripe_bank_status = models.CharField(max_length=64, blank=True)
    stripe_bank_date = models.DateField(null=True, blank=True)
    stripe_settlement_checked_at = models.DateTimeField(null=True, blank=True)
    stripe_payout_id = models.CharField(max_length=255, blank=True)
    stripe_payout_descriptor = models.CharField(max_length=255, blank=True)
    stripe_payout_amount = models.DecimalField(max_digits=10, decimal_places=2, null=True, blank=True)
    refunded_amount = models.DecimalField(max_digits=10, decimal_places=2, default=0)
    status = models.CharField(max_length=16, choices=STATUS_CHOICES, default=STATUS_PENDING)
    paid_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return self.receipt_no or f"Payment {self.pk}"


class PortalAgencyProfile(models.Model):
    """One 4Cs contract for a child. A child can have more than one (old + new)."""

    unit = models.ForeignKey(PortalUnit, on_delete=models.CASCADE, related_name="agency_profiles")
    family = models.ForeignKey(PortalFamily, on_delete=models.CASCADE, related_name="agency_profiles")
    child = models.ForeignKey(PortalChild, on_delete=models.CASCADE, related_name="agency_profiles")
    agency = models.ForeignKey(
        "PortalAgency",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="child_profiles",
    )
    auth_number = models.CharField(max_length=64, blank=True)
    auth_start = models.DateField(null=True, blank=True)
    auth_end = models.DateField(null=True, blank=True)
    daily_agency_rate = models.DecimalField(max_digits=10, decimal_places=2, default=0)
    weekly_agency_rate = models.DecimalField(max_digits=10, decimal_places=2, default=0)
    weekly_agency_overridden = models.BooleanField(default=False)
    daily_copay = models.DecimalField(max_digits=10, decimal_places=2, default=0)
    weekly_copay = models.DecimalField(max_digits=10, decimal_places=2, default=0)
    weekly_copay_overridden = models.BooleanField(default=False)
    use_variable_rates = models.BooleanField(default=False)
    rate_tier_key = models.CharField(max_length=64, blank=True)
    daily_copay_rates = models.JSONField(default=dict, blank=True)
    agency_balance = models.DecimalField(max_digits=10, decimal_places=2, default=0)
    notes = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["child__name"]

    def __str__(self):
        return f"{self.child.name} · {self.auth_number or '4Cs'}"


class PortalAgencyContractWeek(models.Model):
    """One school week (Mon–Fri, clipped to the contract) on a child's 4Cs agency profile."""

    profile = models.ForeignKey(
        PortalAgencyProfile,
        on_delete=models.CASCADE,
        related_name="contract_weeks",
    )
    week_start = models.DateField()
    week_end = models.DateField()
    agency_amount = models.DecimalField(max_digits=10, decimal_places=2, default=0)
    parent_amount = models.DecimalField(max_digits=10, decimal_places=2, default=0)
    agency_overridden = models.BooleanField(default=False)
    parent_overridden = models.BooleanField(default=False)
    received = models.BooleanField(default=False)
    received_at = models.DateTimeField(null=True, blank=True)
    parent_posted = models.BooleanField(default=False)
    parent_posted_on = models.DateField(null=True, blank=True)
    parent_included = models.BooleanField(default=True)
    agency_included = models.BooleanField(default=True)
    parent_included_overridden = models.BooleanField(default=False)
    agency_included_overridden = models.BooleanField(default=False)

    class Meta:
        ordering = ["week_start"]
        unique_together = [("profile", "week_start")]

    def __str__(self):
        return f"{self.profile} · {self.week_start}–{self.week_end}"


class PortalAgencyLedgerEntry(models.Model):
    profile = models.ForeignKey(PortalAgencyProfile, on_delete=models.CASCADE, related_name="ledger_entries")
    date = models.DateField()
    entry_type = models.CharField(max_length=32)
    description = models.CharField(max_length=255)
    amount = models.DecimalField(max_digits=10, decimal_places=2)
    is_manual = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-date", "-created_at"]


class PortalAgencyRemittance(models.Model):
    unit = models.ForeignKey(PortalUnit, on_delete=models.CASCADE, related_name="agency_remittances")
    date = models.DateField()
    reference = models.CharField(max_length=64)
    total_amount = models.DecimalField(max_digits=10, decimal_places=2)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-date", "-created_at"]


class PortalAgencyRemittanceAllocation(models.Model):
    remittance = models.ForeignKey(PortalAgencyRemittance, on_delete=models.CASCADE, related_name="allocations")
    profile = models.ForeignKey(PortalAgencyProfile, on_delete=models.CASCADE, related_name="remittance_allocations")
    amount = models.DecimalField(max_digits=10, decimal_places=2)

    class Meta:
        ordering = ["profile__child__name"]


class PortalProfileChangeRequest(models.Model):
    STATUS_PENDING = "pending"
    STATUS_APPROVED = "approved"
    STATUS_REJECTED = "rejected"
    STATUS_CHOICES = [
        (STATUS_PENDING, "Pending review"),
        (STATUS_APPROVED, "Approved"),
        (STATUS_REJECTED, "Rejected"),
    ]

    account = models.ForeignKey(
        PortalParentAccount,
        on_delete=models.CASCADE,
        related_name="change_requests",
    )
    changes = models.JSONField(default=dict)
    status = models.CharField(max_length=16, choices=STATUS_CHOICES, default=STATUS_PENDING)
    submitted_at = models.DateTimeField(auto_now_add=True)
    reviewed_at = models.DateTimeField(null=True, blank=True)
    reviewed_by = models.CharField(max_length=120, blank=True)
    notes = models.TextField(blank=True)

    class Meta:
        ordering = ["-submitted_at"]

    def __str__(self):
        return f"{self.account.family.name} · {self.status}"


class PortalAgency(models.Model):
    slug = models.SlugField(unique=True)
    name = models.CharField(max_length=120)
    contact_name = models.CharField(max_length=120, blank=True)
    contact_email = models.EmailField(blank=True)
    contact_phone = models.CharField(max_length=32, blank=True)
    contract_start = models.DateField(null=True, blank=True)
    contract_end = models.DateField(null=True, blank=True)
    default_weekly_rate = models.DecimalField(max_digits=10, decimal_places=2, default=0)
    remittance_schedule = models.CharField(max_length=64, blank=True, default="Monthly (1st business day)")
    rate_tiers = models.JSONField(default=list, blank=True)
    is_active = models.BooleanField(default=True)
    units = models.ManyToManyField(PortalUnit, blank=True, related_name="agencies")

    class Meta:
        ordering = ["name"]
        verbose_name_plural = "Portal agencies"

    def __str__(self):
        return self.name


class PortalFeeRule(models.Model):
    key = models.SlugField(unique=True)
    name = models.CharField(max_length=120)
    amount = models.CharField(max_length=32, blank=True)
    display = models.CharField(max_length=64, blank=True)
    frequency = models.CharField(max_length=64, blank=True)
    period = models.CharField(max_length=120, blank=True)
    notes = models.TextField(blank=True)

    class Meta:
        ordering = ["name"]

    def __str__(self):
        return self.name


class PortalPaymentPlan(models.Model):
    name = models.CharField(max_length=64)
    interval = models.CharField(max_length=32, blank=True)
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ["name"]

    def __str__(self):
        return self.name


class PortalProcessingFee(models.Model):
    name = models.CharField(max_length=64)
    percent = models.DecimalField(max_digits=5, decimal_places=2, default=0)
    flat_amount = models.DecimalField(max_digits=10, decimal_places=2, default=0)
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ["name"]

    def __str__(self):
        return self.name


class PortalTaxStatementSetting(models.Model):
    require_zero_balance = models.BooleanField(default=True)
    parents_enabled = models.BooleanField(default=True)
    staff_can_view = models.JSONField(default=list, blank=True)

    def __str__(self):
        return "Tax statement settings"


class PortalLateFeeSetting(models.Model):
    """One-row late-fee rule: payments due Friday, $15 fee as of Tuesday."""

    amount = models.DecimalField(max_digits=10, decimal_places=2, default=15)
    notify_on_charge_change = models.BooleanField(default=True)

    def __str__(self):
        return f"Late fee ${self.amount}"


class PortalScholarshipFund(models.Model):
    name = models.CharField(max_length=120)
    description = models.TextField(blank=True)
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ["name"]

    def __str__(self):
        return self.name


class PortalScholarshipAssignment(models.Model):
    child = models.ForeignKey(PortalChild, on_delete=models.CASCADE, related_name="scholarships")
    billing_plan = models.ForeignKey(
        "PortalChildBillingPlan",
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name="scholarships",
    )
    fund = models.ForeignKey(PortalScholarshipFund, on_delete=models.CASCADE, related_name="assignments")
    full_rate = models.DecimalField(max_digits=10, decimal_places=2)
    parent_amount = models.DecimalField(max_digits=10, decimal_places=2)
    start_date = models.DateField(null=True, blank=True)
    end_date = models.DateField(null=True, blank=True)
    status = models.CharField(max_length=32, default="Active")

    class Meta:
        ordering = ["-start_date"]

    def __str__(self):
        return f"{self.child.name} · {self.fund.name}"


class PortalPriorBalance(models.Model):
    name = models.CharField(max_length=160)
    child_name = models.CharField(max_length=120, blank=True)
    amount = models.DecimalField(max_digits=10, decimal_places=2)
    notes = models.TextField(blank=True)
    linked_family = models.ForeignKey(
        PortalFamily,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="prior_balances",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    linked_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["name"]

    def __str__(self):
        return f"{self.name} · ${self.amount}"


class PortalDiscountPlan(models.Model):
    KIND_AMOUNT = "amount"
    KIND_PERCENT = "percent"
    KIND_CHOICES = [(KIND_AMOUNT, "Fixed amount"), (KIND_PERCENT, "Percent")]

    name = models.CharField(max_length=120)
    kind = models.CharField(max_length=16, choices=KIND_CHOICES, default=KIND_AMOUNT)
    value = models.DecimalField(max_digits=10, decimal_places=2)
    description = models.TextField(blank=True)
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ["name"]

    def __str__(self):
        return self.name


class PortalDiscountAssignment(models.Model):
    family = models.ForeignKey(PortalFamily, on_delete=models.CASCADE, related_name="discount_assignments")
    plan = models.ForeignKey(PortalDiscountPlan, on_delete=models.CASCADE, related_name="assignments")
    child_name = models.CharField(max_length=120, blank=True)
    notes = models.CharField(max_length=255, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"{self.family.name} · {self.plan.name}"


class PortalOrgPolicy(models.Model):
    title = models.CharField(max_length=255)
    body = models.TextField(blank=True)
    version = models.CharField(max_length=32, blank=True, default="1.0")
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["title"]
        verbose_name_plural = "Portal org policies"

    def __str__(self):
        return self.title


class PortalPolicySignatureRequest(models.Model):
    STATUS_PENDING = "pending"
    STATUS_SIGNED = "signed"
    STATUS_CHOICES = [
        (STATUS_PENDING, "Pending"),
        (STATUS_SIGNED, "Signed"),
    ]

    family = models.ForeignKey(PortalFamily, on_delete=models.CASCADE, related_name="policy_requests")
    child = models.ForeignKey(PortalChild, on_delete=models.CASCADE, related_name="policy_requests")
    policy = models.ForeignKey(PortalOrgPolicy, on_delete=models.CASCADE, related_name="signature_requests")
    status = models.CharField(max_length=16, choices=STATUS_CHOICES, default=STATUS_PENDING)
    notified_at = models.DateTimeField(null=True, blank=True)
    signed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-notified_at"]
        unique_together = [("child", "policy")]

    def __str__(self):
        return f"{self.child.name} · {self.policy.title}"


class PortalCheckInSetting(models.Model):
    key = models.SlugField(unique=True)
    label = models.CharField(max_length=120)
    description = models.TextField(blank=True)
    enabled = models.BooleanField(default=False)

    class Meta:
        ordering = ["label"]

    def __str__(self):
        return self.label


class PortalWaivedAbsenceCharge(models.Model):
    family_slug = models.SlugField()
    child_name = models.CharField(max_length=120)
    week_label = models.CharField(max_length=64)
    charge_description = models.CharField(max_length=255)
    amount = models.DecimalField(max_digits=10, decimal_places=2)
    waived_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-waived_at"]
        unique_together = [("family_slug", "child_name", "week_label", "charge_description")]


class PortalFieldTrip(models.Model):
    unit = models.ForeignKey(
        PortalUnit,
        on_delete=models.CASCADE,
        related_name="field_trips",
        null=True,
        blank=True,
    )
    title = models.CharField(max_length=180)
    slug = models.SlugField(unique=True)
    trip_date = models.DateField()
    location = models.CharField(max_length=255, blank=True)
    description = models.TextField(blank=True)
    fee_amount = models.DecimalField(max_digits=10, decimal_places=2, default=0)
    permission_slip = models.TextField()
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-trip_date", "-created_at"]

    def __str__(self):
        return self.title


class PortalFieldTripSignup(models.Model):
    STATUS_PENDING = "pending"
    STATUS_SIGNED = "signed"
    STATUS_PAID = "paid"
    STATUS_CHOICES = [
        (STATUS_PENDING, "Needs signature"),
        (STATUS_SIGNED, "Signed — pay now"),
        (STATUS_PAID, "Paid"),
    ]

    trip = models.ForeignKey(PortalFieldTrip, on_delete=models.CASCADE, related_name="signups")
    child = models.ForeignKey(PortalChild, on_delete=models.CASCADE, related_name="field_trip_signups")
    family = models.ForeignKey(PortalFamily, on_delete=models.CASCADE, related_name="field_trip_signups")
    status = models.CharField(max_length=16, choices=STATUS_CHOICES, default=STATUS_PENDING)
    signature_name = models.CharField(max_length=120, blank=True)
    signed_at = models.DateTimeField(null=True, blank=True)
    payment = models.ForeignKey(
        PortalPayment,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="field_trip_signups",
    )

    class Meta:
        ordering = ["child__name"]
        unique_together = [("trip", "child")]

    def __str__(self):
        return f"{self.child.name} · {self.trip.title}"


class PortalProgramCalendar(models.Model):
    """Organization program calendar. One row is used.

    4Cs contracts still start on each child's authorization dates. Parent
    copay weeks follow program_start and skip full days off. CC week
    numbers (CC WK 1, CC WK 2, …) are stored on PortalProgramWeek rows.
    """

    program_start = models.DateField(null=True, blank=True)
    days_off = models.JSONField(default=list, blank=True)
    half_days = models.JSONField(default=list, blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Program calendar"
        verbose_name_plural = "Program calendar"

    def __str__(self):
        if self.program_start:
            return f"Program calendar · starts {self.program_start.isoformat()}"
        return "Program calendar"


class PortalProgramWeek(models.Model):
    """One numbered program week (CC WK 1, CC WK 2, …) on the calendar.

    Generated from program_start. Staff can override the week number or
    the date span (for a short first week) without changing later weeks.
    """

    calendar = models.ForeignKey(
        PortalProgramCalendar,
        on_delete=models.CASCADE,
        related_name="weeks",
    )
    week_start = models.DateField()
    week_end = models.DateField()
    week_number = models.PositiveSmallIntegerField()
    number_overridden = models.BooleanField(default=False)
    span_overridden = models.BooleanField(default=False)

    class Meta:
        ordering = ["week_start", "pk"]
        unique_together = [("calendar", "week_start")]
        verbose_name = "Program week"
        verbose_name_plural = "Program weeks"

    def __str__(self):
        return f"CC WK {self.week_number} · {self.week_start.isoformat()}–{self.week_end.isoformat()}"


class PortalProgramMonth(models.Model):
    """Which CC weeks a month bills, defaulted from that week's Thursday.

    Saving a program start date fills these from the Thursday rule.
    Staff can override the week list or count when a month should not
    follow the automatic 4- or 5-week map.
    """

    calendar = models.ForeignKey(
        PortalProgramCalendar,
        on_delete=models.CASCADE,
        related_name="months",
    )
    year = models.PositiveSmallIntegerField()
    month = models.PositiveSmallIntegerField()
    week_numbers = models.JSONField(default=list, blank=True)
    overridden = models.BooleanField(default=False)

    class Meta:
        ordering = ["year", "month", "pk"]
        unique_together = [("calendar", "year", "month")]
        verbose_name = "Program month"
        verbose_name_plural = "Program months"

    def __str__(self):
        label = date(self.year, self.month, 1).strftime("%B %Y")
        return f"{label} · Wk {', '.join(str(n) for n in (self.week_numbers or []))}"


class PortalAccountBalancePaidMark(models.Model):
    """Staff check-off on the Account Balance roster.

    This is a working-roster mark that they collected / the line is
    handled. It does not add or delete ledger payments.
    """

    child = models.OneToOneField(
        PortalChild,
        on_delete=models.CASCADE,
        related_name="account_balance_paid_mark",
    )
    family = models.ForeignKey(
        PortalFamily,
        on_delete=models.CASCADE,
        related_name="account_balance_paid_marks",
    )
    is_paid = models.BooleanField(default=False)
    updated_at = models.DateTimeField(auto_now=True)
    updated_by = models.CharField(max_length=120, blank=True)

    class Meta:
        verbose_name = "Account balance paid mark"
        verbose_name_plural = "Account balance paid marks"

    def __str__(self):
        state = "paid" if self.is_paid else "unpaid"
        return f"{self.child.name} · {state}"


class PortalDropOffSettings(models.Model):
    """Organization-wide drop-off booking rules. One row is used."""

    request_cutoff_time = models.TimeField(default=time(10, 0))
    book_ahead_days = models.PositiveSmallIntegerField(default=14)
    booking_open = models.BooleanField(default=True)
    parent_note = models.TextField(blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Drop-off settings"
        verbose_name_plural = "Drop-off settings"

    def __str__(self):
        return "Drop-off settings"


class PortalDropOffSlot(models.Model):
    WEEKDAY_CHOICES = [
        (0, "Monday"),
        (1, "Tuesday"),
        (2, "Wednesday"),
        (3, "Thursday"),
        (4, "Friday"),
    ]

    unit = models.ForeignKey(PortalUnit, on_delete=models.CASCADE, related_name="drop_off_slots")
    weekday = models.PositiveSmallIntegerField(choices=WEEKDAY_CHOICES)
    start_time = models.TimeField()
    label = models.CharField(max_length=120)
    capacity = models.PositiveIntegerField(default=10)
    price = models.DecimalField(max_digits=10, decimal_places=2, default=0)
    school_note = models.CharField(max_length=255, blank=True)
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ["unit__name", "weekday", "start_time"]

    def __str__(self):
        return f"{self.unit.name} · {self.get_weekday_display()} · {self.label}"


class PortalDropOffBooking(models.Model):
    STATUS_REQUESTED = "requested"
    STATUS_PAID = "paid"
    STATUS_CANCELLED = "cancelled"
    STATUS_CHOICES = [
        (STATUS_REQUESTED, "Requested — waiting for payment"),
        (STATUS_PAID, "Paid — pick up"),
        (STATUS_CANCELLED, "Cancelled"),
    ]

    child = models.ForeignKey(PortalChild, on_delete=models.CASCADE, related_name="drop_off_bookings")
    family = models.ForeignKey(PortalFamily, on_delete=models.CASCADE, related_name="drop_off_bookings")
    unit = models.ForeignKey(PortalUnit, on_delete=models.CASCADE, related_name="drop_off_bookings")
    slot = models.ForeignKey(
        PortalDropOffSlot,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="bookings",
    )
    care_date = models.DateField()
    start_time = models.TimeField()
    slot_label = models.CharField(max_length=120)
    amount = models.DecimalField(max_digits=10, decimal_places=2, default=0)
    status = models.CharField(max_length=16, choices=STATUS_CHOICES, default=STATUS_REQUESTED)
    payment = models.ForeignKey(
        "PortalPayment",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="drop_off_bookings",
    )
    requested_at = models.DateTimeField(auto_now_add=True)
    paid_at = models.DateTimeField(null=True, blank=True)
    parent_notified_at = models.DateTimeField(null=True, blank=True)
    cancelled_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["care_date", "start_time", "child__name"]

    def __str__(self):
        return f"{self.child.name} · {self.care_date} · {self.slot_label}"


class PortalSupportViewSession(models.Model):
    """Admin is viewing a family's parent portal to help with a support request."""

    family = models.ForeignKey(
        PortalFamily,
        on_delete=models.CASCADE,
        related_name="support_view_sessions",
    )
    admin_user = models.ForeignKey(
        "auth.User",
        on_delete=models.CASCADE,
        related_name="portal_support_views",
    )
    started_at = models.DateTimeField(auto_now_add=True)
    last_seen_at = models.DateTimeField(auto_now=True)
    expires_at = models.DateTimeField()
    ended_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-started_at"]

    def __str__(self):
        return f"{self.family.name} · support view"


class PortalParentEmail(models.Model):
    """A parent email that staff or admin sent from the portal."""

    SOURCE_FAMILY = "family"
    SOURCE_BULK = "bulk"
    SOURCE_REMINDER = "reminder"
    SOURCE_CHOICES = (
        (SOURCE_FAMILY, "Family email"),
        (SOURCE_BULK, "Email parents"),
        (SOURCE_REMINDER, "Reminder"),
    )

    family = models.ForeignKey(
        PortalFamily,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="parent_emails",
    )
    unit = models.ForeignKey(
        PortalUnit,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="parent_emails",
    )
    sent_by = models.ForeignKey(
        "auth.User",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="sent_parent_emails",
    )
    sender_name = models.CharField(max_length=160, blank=True)
    recipients = models.JSONField(default=list)
    subject = models.CharField(max_length=200)
    body = models.TextField()
    attachment_names = models.JSONField(default=list, blank=True)
    source = models.CharField(max_length=32, choices=SOURCE_CHOICES, default=SOURCE_FAMILY)
    sent_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-sent_at"]

    def __str__(self):
        return f"{self.subject} · {self.sent_at}"

    @property
    def recipients_display(self):
        names = [str(item).strip() for item in (self.recipients or []) if str(item).strip()]
        return ", ".join(names) or "—"

    @property
    def sender_display(self):
        if self.sender_name:
            return self.sender_name
        if self.sent_by_id:
            user = self.sent_by
            return (user.get_full_name() or user.username or "").strip() or "Staff"
        return "Staff"

    @property
    def has_attachments(self):
        return bool(self.attachment_names)

    @property
    def attachment_list(self):
        return [str(name) for name in (self.attachment_names or []) if str(name).strip()]


class PortalParentEmailAttachment(models.Model):
    email = models.ForeignKey(
        PortalParentEmail,
        on_delete=models.CASCADE,
        related_name="files",
    )
    file = models.FileField(upload_to="portal/parent-emails/%Y/%m/")
    original_name = models.CharField(max_length=255)
    content_type = models.CharField(max_length=120, blank=True)
    size = models.PositiveIntegerField(default=0)

    def __str__(self):
        return self.original_name


class PortalEmailTemplate(models.Model):
    KEY_STAFF_WELCOME = "staff_welcome"
    KEY_CHARGE_NOTICE = "charge_notice"
    KEY_FIRST_DAY_REMINDER = "first_day_reminder"
    KEY_BALANCE_UPDATED = "balance_updated"
    KEY_LATE_PAYMENT = "late_payment"
    KEY_APPLICATION_SUBMITTED = "application_submitted"
    KEY_APPLICATION_SUBMITTED_WAITLIST = "application_submitted_waitlist"
    KEY_APPLICATION_APPROVED = "application_approved"
    KEY_APPLICATION_APPROVED_WAITLIST = "application_approved_waitlist"
    KEY_CHOICES = (
        (KEY_STAFF_WELCOME, "Staff / admin welcome"),
        (KEY_CHARGE_NOTICE, "Charge posted"),
        (KEY_FIRST_DAY_REMINDER, "First-day payment reminder"),
        (KEY_BALANCE_UPDATED, "Balance updated"),
        (KEY_LATE_PAYMENT, "Late payment reminder"),
        (KEY_APPLICATION_SUBMITTED, "Application submitted"),
        (KEY_APPLICATION_SUBMITTED_WAITLIST, "Waitlist application submitted"),
        (KEY_APPLICATION_APPROVED, "Application approved"),
        (KEY_APPLICATION_APPROVED_WAITLIST, "Waitlist application approved"),
    )

    key = models.SlugField(unique=True, choices=KEY_CHOICES)
    name = models.CharField(max_length=120)
    subject = models.CharField(max_length=200)
    body = models.TextField()
    is_enabled = models.BooleanField(default=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["name"]

    def __str__(self):
        return self.name


class PortalActivityEvent(models.Model):
    ACTION_LOGIN = "login"
    ACTION_SAVE = "save"
    ACTION_DELETE = "delete"
    ACTION_CHARGE = "charge"
    ACTION_PAYMENT = "payment"
    ACTION_EMAIL = "email"
    ACTION_PASSWORD_RESET = "password_reset"
    ACTION_ATTENDANCE = "attendance"
    ACTION_APPLICATION = "application"
    ACTION_PLAN = "plan"
    ACTION_AGENCY = "agency"
    ACTION_OTHER = "other"
    ACTION_CHOICES = [
        (ACTION_LOGIN, "Signed in"),
        (ACTION_SAVE, "Saved"),
        (ACTION_DELETE, "Deleted"),
        (ACTION_CHARGE, "Posted a charge"),
        (ACTION_PAYMENT, "Recorded a payment"),
        (ACTION_EMAIL, "Sent email"),
        (ACTION_PASSWORD_RESET, "Reset password"),
        (ACTION_ATTENDANCE, "Attendance"),
        (ACTION_APPLICATION, "Application review"),
        (ACTION_PLAN, "Saved a plan"),
        (ACTION_AGENCY, "Saved 4Cs"),
        (ACTION_OTHER, "Other"),
    ]

    actor = models.ForeignKey(
        "auth.User",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="portal_activity_events",
    )
    actor_username = models.CharField(max_length=150)
    actor_name = models.CharField(max_length=200, blank=True)
    actor_role = models.CharField(max_length=32, blank=True)
    unit = models.ForeignKey(
        PortalUnit,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="activity_events",
    )
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)
    action = models.CharField(max_length=32, choices=ACTION_CHOICES, default=ACTION_OTHER)
    action_label = models.CharField(max_length=120)
    object_type = models.CharField(max_length=64, blank=True)
    object_label = models.CharField(max_length=255, blank=True)
    page_path = models.CharField(max_length=255, blank=True)
    details = models.TextField(blank=True)
    delete_reason = models.TextField(blank=True)

    class Meta:
        ordering = ["-created_at"]
        indexes = [
            models.Index(fields=["actor", "-created_at"]),
            models.Index(fields=["action", "-created_at"]),
        ]

    def __str__(self):
        who = self.actor_name or self.actor_username or "Someone"
        return f"{who} · {self.action_label} · {self.created_at}"


class PortalCalendarActivity(models.Model):
    name = models.CharField(max_length=160)
    activity_date = models.DateField()
    start_time = models.TimeField()
    end_time = models.TimeField(null=True, blank=True)
    unit = models.ForeignKey(PortalUnit, on_delete=models.CASCADE, related_name="calendar_activities")
    created_by = models.ForeignKey(
        "auth.User",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="created_calendar_activities",
    )
    series_id = models.UUIDField(null=True, blank=True, db_index=True)
    lesson_plan = models.FileField(upload_to="portal/activity-lesson-plans/%Y/%m/", blank=True)
    lesson_plan_name = models.CharField(max_length=255, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    members = models.ManyToManyField(
        PortalChild,
        through="PortalCalendarActivityMember",
        related_name="calendar_activities",
        blank=True,
    )

    class Meta:
        ordering = ["activity_date", "start_time", "name"]

    def __str__(self):
        return f"{self.name} · {self.activity_date}"

    @property
    def has_lesson_plan(self):
        return bool(self.lesson_plan)


class PortalCalendarActivityMember(models.Model):
    activity = models.ForeignKey(
        PortalCalendarActivity,
        on_delete=models.CASCADE,
        related_name="memberships",
    )
    child = models.ForeignKey(
        PortalChild,
        on_delete=models.CASCADE,
        related_name="calendar_activity_memberships",
    )
    added_by = models.ForeignKey(
        "auth.User",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="added_calendar_activity_members",
    )
    added_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["child__name"]
        unique_together = [("activity", "child")]

    def __str__(self):
        return f"{self.child.name} · {self.activity.name}"


class PortalMemberGroup(models.Model):
    name = models.CharField(max_length=160)
    unit = models.ForeignKey(PortalUnit, on_delete=models.CASCADE, related_name="member_groups")
    created_by = models.ForeignKey(
        "auth.User",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="created_member_groups",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    members = models.ManyToManyField(
        PortalChild,
        through="PortalMemberGroupMember",
        related_name="member_groups",
        blank=True,
    )

    class Meta:
        ordering = ["name"]

    def __str__(self):
        return f"{self.name} · {self.unit.name}"


class PortalMemberGroupMember(models.Model):
    group = models.ForeignKey(
        PortalMemberGroup,
        on_delete=models.CASCADE,
        related_name="memberships",
    )
    child = models.ForeignKey(
        PortalChild,
        on_delete=models.CASCADE,
        related_name="group_memberships",
    )
    added_by = models.ForeignKey(
        "auth.User",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="added_member_group_members",
    )
    added_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["child__name"]
        unique_together = [("group", "child")]

    def __str__(self):
        return f"{self.child.name} · {self.group.name}"


class PortalOrgSettingQuerySet(models.QuerySet):
    def update(self, **kwargs):
        kwargs.pop("ai_approver", None)
        kwargs.pop("ai_approver_id", None)
        kwargs.pop("ai_assistant_user", None)
        kwargs.pop("ai_assistant_user_id", None)
        if not kwargs:
            return 0
        return super().update(**kwargs)

    def delete(self):
        return (0, {})


class PortalOrgSetting(models.Model):
    """Singleton organization toggles for portal roles."""

    objects = PortalOrgSettingQuerySet.as_manager()

    program_director_can_see_billing = models.BooleanField(default=False)
    practice_parent_enabled = models.BooleanField(
        default=False,
        help_text="Show Open practice parent. Off on production unless an admin turns this on.",
    )
    portal_sending_email = models.EmailField(
        blank=True,
        help_text="From address for automated portal mail. Leave blank to keep the current server default.",
    )
    portal_bcc_email = models.EmailField(
        blank=True,
        help_text="Always BCC this address on mail to parents. Leave blank to use the portal sending email.",
    )
    send_charge_posted_emails = models.BooleanField(
        default=False,
        help_text=(
            "When on, parents get an automatic email every time a charge is posted "
            "(weekly plans, 4Cs copay, bulk Post today, and staff charges). Off until "
            "those emails show trustworthy amounts. Staff Email parent and Send updated "
            "balance still work."
        ),
    )
    ai_approver = models.ForeignKey(
        "auth.User",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="ai_assistant_approver_org",
        help_text="Only this person (Jakera Jacobs) may approve AI assistant requests.",
    )
    ai_assistant_user = models.ForeignKey(
        "auth.User",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="ai_assistant_org",
        help_text="The dedicated YEA AI Administrative Assistant login.",
    )

    class Meta:
        verbose_name = "Portal organization setting"

    def save(self, *args, **kwargs):
        allow_ai = kwargs.pop("allow_ai_identity_update", False)
        self.pk = 1
        update_fields = kwargs.get("update_fields")
        if not allow_ai:
            previous = type(self).objects.filter(pk=1).only("ai_approver_id", "ai_assistant_user_id").first()
            if previous:
                self.ai_approver_id = previous.ai_approver_id
                self.ai_assistant_user_id = previous.ai_assistant_user_id
            if update_fields is not None:
                kwargs["update_fields"] = [
                    field
                    for field in update_fields
                    if field not in {"ai_approver", "ai_assistant_user", "ai_approver_id", "ai_assistant_user_id"}
                ]
                if not kwargs["update_fields"]:
                    return
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        return

    @classmethod
    def load(cls):
        obj, _created = cls.objects.get_or_create(pk=1)
        return obj

    def __str__(self):
        return "Organization settings"


class PortalOutsideProgram(models.Model):
    """Vendors and partners who run programs with YEA."""

    CATEGORY_VENDOR = "vendor"
    CATEGORY_PARTNER = "partner"
    CATEGORY_CONTRACTOR = "contractor"
    CATEGORY_OTHER = "other"
    CATEGORY_CHOICES = [
        (CATEGORY_VENDOR, "Vendor"),
        (CATEGORY_PARTNER, "Partner"),
        (CATEGORY_CONTRACTOR, "Contractor"),
        (CATEGORY_OTHER, "Other"),
    ]

    name = models.CharField(max_length=180)
    email = models.EmailField(blank=True)
    phone = models.CharField(max_length=40, blank=True)
    description = models.TextField(blank=True, help_text="What they will be doing.")
    charge_amount = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        null=True,
        blank=True,
        help_text="How much they want to charge YEA.",
    )
    notes = models.TextField(blank=True)
    category = models.CharField(max_length=32, choices=CATEGORY_CHOICES, default=CATEGORY_VENDOR, blank=True)
    last_used_on = models.DateField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["name"]

    def __str__(self):
        return self.name

    @property
    def charge_display(self):
        if self.charge_amount is None:
            return "—"
        return f"${self.charge_amount:.2f}"


class PortalAIRequest(models.Model):
    """Proposed AI assistant action. Never executes until the designated approver says so."""

    CATEGORY_ENROLLMENT = "enrollment"
    CATEGORY_STUDENT_ATTENDANCE = "student_attendance"
    CATEGORY_EMPLOYEE_ATTENDANCE = "employee_attendance"
    CATEGORY_TASK = "task"
    CATEGORY_COMMUNICATION = "communication"
    CATEGORY_BILLING = "billing_correction"
    CATEGORY_SCHEDULE = "program_schedule"
    CATEGORY_REPORT = "report"
    CATEGORY_RECOMMENDATION = "recommendation"
    CATEGORY_CHOICES = [
        (CATEGORY_ENROLLMENT, "Enrollment"),
        (CATEGORY_STUDENT_ATTENDANCE, "Student attendance"),
        (CATEGORY_EMPLOYEE_ATTENDANCE, "Employee attendance"),
        (CATEGORY_TASK, "Administrative task"),
        (CATEGORY_COMMUNICATION, "Parent or staff communication"),
        (CATEGORY_BILLING, "Billing correction"),
        (CATEGORY_SCHEDULE, "Program schedule"),
        (CATEGORY_REPORT, "Report"),
        (CATEGORY_RECOMMENDATION, "Recommendation"),
    ]

    STATUS_DRAFT = "draft"
    STATUS_PENDING = "pending_approval"
    STATUS_APPROVED = "approved"
    STATUS_MANUAL = "approved_manual"
    STATUS_RECORDED = "recorded"
    STATUS_REJECTED = "rejected"
    STATUS_EXECUTED = "executed"
    STATUS_FAILED = "failed"
    STATUS_CANCELLED = "cancelled"
    STATUS_REVERSED = "reversed"
    STATUS_CHOICES = [
        (STATUS_DRAFT, "Draft"),
        (STATUS_PENDING, "Pending Approval"),
        (STATUS_APPROVED, "Approved"),
        (STATUS_MANUAL, "Approved – Manual Action Required"),
        (STATUS_RECORDED, "Recorded"),
        (STATUS_REJECTED, "Rejected"),
        (STATUS_EXECUTED, "Executed"),
        (STATUS_FAILED, "Failed"),
        (STATUS_CANCELLED, "Cancelled"),
        (STATUS_REVERSED, "Reversed"),
    ]

    public_id = models.CharField(max_length=32, unique=True, db_index=True)
    category = models.CharField(max_length=32, choices=CATEGORY_CHOICES)
    status = models.CharField(max_length=32, choices=STATUS_CHOICES, default=STATUS_PENDING, db_index=True)
    submitted_at = models.DateTimeField(auto_now_add=True)
    proposed_action = models.CharField(max_length=255)
    object_type = models.CharField(max_length=64, blank=True)
    object_id = models.CharField(max_length=64, blank=True)
    object_label = models.CharField(max_length=255, blank=True)
    original_payload = models.JSONField(default=dict, blank=True)
    proposed_payload = models.JSONField(default=dict, blank=True)
    reason = models.TextField(blank=True)
    impact_note = models.TextField(blank=True)
    snapshot_hash = models.CharField(max_length=64, blank=True)
    idempotency_key = models.CharField(max_length=64, blank=True, db_index=True)
    submitted_by = models.ForeignKey(
        "auth.User",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="ai_requests_submitted",
    )
    reviewed_by = models.ForeignKey(
        "auth.User",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="ai_requests_reviewed",
    )
    reviewed_at = models.DateTimeField(null=True, blank=True)
    review_note = models.TextField(blank=True)
    executed_at = models.DateTimeField(null=True, blank=True)
    execution_error = models.TextField(blank=True)
    cancelled_at = models.DateTimeField(null=True, blank=True)
    reversed_at = models.DateTimeField(null=True, blank=True)
    stale = models.BooleanField(default=False)
    applied_fields = models.JSONField(default=list, blank=True)

    class Meta:
        ordering = ["-submitted_at"]
        constraints = [
            models.UniqueConstraint(
                fields=["submitted_by", "idempotency_key"],
                condition=models.Q(idempotency_key__gt="")
                & models.Q(
                    status__in=[
                        "draft",
                        "pending_approval",
                        "approved",
                        "approved_manual",
                    ]
                ),
                name="portal_ai_request_open_idempotency",
            ),
        ]

    def __str__(self):
        return f"{self.public_id} · {self.get_category_display()} · {self.get_status_display()}"


class PortalAIAuditQuerySet(models.QuerySet):
    def delete(self):
        raise PermissionError("AI audit events cannot be deleted.")

    def update(self, **kwargs):
        raise PermissionError("AI audit events cannot be updated.")


class PortalAIAuditEvent(models.Model):
    """Append-only AI assistant audit. The AI account cannot edit or delete these rows."""

    objects = PortalAIAuditQuerySet.as_manager()
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)
    actor = models.ForeignKey(
        "auth.User",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="ai_audit_events",
    )
    actor_username = models.CharField(max_length=150, blank=True)
    actor_name = models.CharField(max_length=200, blank=True)
    actor_role = models.CharField(max_length=64, blank=True)
    event_type = models.CharField(max_length=64)
    request = models.ForeignKey(
        PortalAIRequest,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="audit_events",
    )
    details = models.TextField(blank=True)
    page_path = models.CharField(max_length=255, blank=True)
    ip_address = models.GenericIPAddressField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"{self.created_at} · {self.event_type}"

    def save(self, *args, **kwargs):
        if self.pk:
            raise PermissionError("AI audit events cannot be edited.")
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise PermissionError("AI audit events cannot be deleted.")


