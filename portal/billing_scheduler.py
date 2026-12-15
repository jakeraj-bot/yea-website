"""Unattended recurring billing on the existing Render web process.

Render's Starter blueprint only runs gunicorn — there is no cron service in
render.yaml. A daemon thread on that process posts due weekly/monthly/biweekly
charges without a paid Cron Job. Duplicate posting is blocked by a database
lock plus per-plan select_for_update.

Limitations:
- Default is off. Enable PORTAL_BILLING_SCHEDULER=1 only after migrations and a
  read-only preview of overdue plans. Unattended runs skip next_charge_date
  values more than 8 days overdue and post at most one period per plan.
- If every web worker is down, posting waits until a worker starts again.
- Gunicorn recycles workers; the lock expires so a crashed holder cannot block
  billing indefinitely.
- A paid Render Cron Job is more isolated from web restarts. Do not add it
  without an explicit infrastructure decision — it is a separate service.
"""

from __future__ import annotations

import logging
import os
import re
import sys
import threading
import time
import traceback
import uuid
from datetime import timedelta

from django.db import connection, transaction
from django.utils import timezone

logger = logging.getLogger(__name__)

ADVISORY_LOCK_KEY = 918273645
DEFAULT_INTERVAL_SECONDS = 15 * 60
START_DELAY_SECONDS = 60
LOCK_TTL_SECONDS = 10 * 60

_thread = None
_thread_lock = threading.Lock()


WEB_PROCESS_NAMES = ("gunicorn", "uwsgi", "daphne", "hypercorn", "granian")
_SENSITIVE_ERROR_MARKERS = (
    "password",
    "secret",
    "token",
    "postgres://",
    "postgresql://",
    "mysql://",
    "sqlite://",
    "mongodb://",
    "redis://",
    "amqp://",
    "api_key",
    "apikey",
    "sk_live",
    "sk_test",
    "authorization",
    "bearer ",
)
_TECHNICAL_ERROR_MARKERS = (
    "traceback",
    "psycopg",
    "operationalerror",
    "django.db",
    "select ",
    "insert ",
    "update ",
    "from portal_",
)
_SECRET_VALUE_RE = re.compile(
    r"(?i)(password|secret|token|api[_-]?key|authorization|bearer)\s*[:=]\s*\S+"
)
_URL_RE = re.compile(r"(?i)\b(?:postgres|postgresql|mysql|mongodb|redis|amqp|https?)://\S+")
_SK_RE = re.compile(r"\bsk_(?:live|test)_[A-Za-z0-9]+")


def scheduler_enabled():
    raw = os.environ.get("PORTAL_BILLING_SCHEDULER", "").strip().lower()
    if raw in {"0", "false", "no", "off"}:
        return False
    if raw in {"1", "true", "yes", "on"}:
        return True
    return False


def _argv0_name():
    return os.path.basename(sys.argv[0] or "").lower()


def _is_web_serving_process():
    """Allow only gunicorn/uwsgi-style servers and the runserver reloader child."""
    if os.environ.get("RUN_MAIN") == "true":
        return True
    name = _argv0_name()
    if any(name == proc or name.startswith(f"{proc}.") for proc in WEB_PROCESS_NAMES):
        return True
    args_l = [part.lower() for part in sys.argv]
    if "-m" in args_l:
        idx = args_l.index("-m")
        if idx + 1 < len(args_l) and args_l[idx + 1].split(".")[0] in WEB_PROCESS_NAMES:
            return True
    return False


def _management_command_running():
    """True for manage.py / django-admin, including commands not on a denylist."""
    if os.environ.get("RUN_MAIN") == "true":
        return False
    name = _argv0_name()
    if name in {"manage.py", "django-admin", "django-admin.py", "django"}:
        return True
    if any(part.lower().endswith("manage.py") for part in sys.argv[:2]):
        return True
    return False


def should_start_in_process():
    """Start unattended billing only in an intended web worker, and only when enabled."""
    if "test" in sys.argv or os.environ.get("DJANGO_TEST") == "1":
        return False
    if not scheduler_enabled():
        return False
    if "--dry-run" in sys.argv:
        return False
    if _management_command_running():
        return False
    return _is_web_serving_process()


def scheduler_interval_seconds():
    try:
        return max(60, int(os.environ.get("PORTAL_BILLING_SCHEDULER_INTERVAL", DEFAULT_INTERVAL_SECONDS)))
    except (TypeError, ValueError):
        return DEFAULT_INTERVAL_SECONDS


def _is_lock_contention(exc):
    text = str(exc).lower()
    return any(token in text for token in ("locked", "deadlock", "lock wait timeout"))


def _try_advisory_lock():
    if connection.vendor != "postgresql":
        return True
    with connection.cursor() as cursor:
        cursor.execute("SELECT pg_try_advisory_lock(%s)", [ADVISORY_LOCK_KEY])
        row = cursor.fetchone()
    return bool(row and row[0])


def _release_advisory_lock():
    if connection.vendor != "postgresql":
        return
    try:
        with connection.cursor() as cursor:
            cursor.execute("SELECT pg_advisory_unlock(%s)", [ADVISORY_LOCK_KEY])
    except Exception:
        logger.exception("Could not release billing advisory lock")
        try:
            # Drop the session so a reused pooled connection cannot keep the lock.
            connection.close()
        except Exception:
            logger.exception("Could not close the billing connection after an unlock failure")


def acquire_billing_run_lock(token, ttl_seconds=LOCK_TTL_SECONDS):
    from .models import PortalBillingSchedulerLock

    attempts = 8 if connection.vendor == "sqlite" else 1
    delay = 0.05
    for attempt in range(attempts):
        if not _try_advisory_lock():
            return False
        now = timezone.now()
        try:
            with transaction.atomic():
                PortalBillingSchedulerLock.objects.get_or_create(
                    pk=1,
                    defaults={"holder": "", "acquired_at": None, "expires_at": None},
                )
                lock = PortalBillingSchedulerLock.objects.select_for_update().get(pk=1)
                if lock.holder and lock.expires_at and lock.expires_at > now and lock.holder != token:
                    _release_advisory_lock()
                    return False
                lock.holder = token
                lock.acquired_at = now
                lock.expires_at = now + timedelta(seconds=ttl_seconds)
                lock.save(update_fields=["holder", "acquired_at", "expires_at"])
                return True
        except Exception as exc:
            _release_advisory_lock()
            if _is_lock_contention(exc) and attempt + 1 < attempts:
                time.sleep(delay)
                delay = min(delay * 2, 0.4)
                continue
            if _is_lock_contention(exc):
                logger.info("Billing scheduler lock busy: %s", exc)
            else:
                logger.exception("Could not acquire billing scheduler lock")
            return False
    return False


def release_billing_run_lock(token):
    from .models import PortalBillingSchedulerLock

    try:
        with transaction.atomic():
            lock = PortalBillingSchedulerLock.objects.select_for_update().filter(pk=1).first()
            if lock and (not lock.holder or lock.holder == token):
                lock.holder = ""
                lock.acquired_at = None
                lock.expires_at = None
                lock.save(update_fields=["holder", "acquired_at", "expires_at"])
    except Exception:
        logger.exception("Could not release billing scheduler row lock")
    _release_advisory_lock()


class BillingPreview:
    """In-memory read-only preview. Never persisted as a PortalBillingRun."""

    is_preview = True
    dry_run = True

    def __init__(self, items, trigger="command"):
        self.trigger = trigger
        self.summary = list(items or [])
        self.items = self.summary
        self.posted_count = _status_count(self.summary, "would_post")
        self.skipped_count = _status_count(self.summary, "skipped")
        self.error_count = _status_count(self.summary, "error")
        self.review_count = _status_count(self.summary, "review")
        self.zero_copay_count = _status_count(self.summary, "zero_copay")
        self.status = "preview_failed" if self.error_count else "preview"
        self.error_text = ""
        if self.error_count:
            self.error_text = "Preview listed plans that need review before posting."
        self.finished_at = None
        self.lock_token = ""


def _status_count(items, status):
    return sum(1 for item in (items or []) if item.get("status") == status)


def _review_count_for_run(run):
    return _status_count(getattr(run, "summary", None) or [], "review")


def _redact_log_text(text):
    """Strip credentials and connection strings from log lines."""
    out = _URL_RE.sub("[redacted-url]", str(text or ""))
    out = _SK_RE.sub("[redacted-key]", out)
    out = _SECRET_VALUE_RE.sub(lambda match: f"{match.group(1)}=[redacted]", out)
    return out[:4000]


def _looks_sensitive_or_technical(text):
    lowered = str(text or "").lower()
    if any(marker in lowered for marker in _SENSITIVE_ERROR_MARKERS):
        return True
    if any(marker in lowered for marker in _TECHNICAL_ERROR_MARKERS):
        return True
    if "://" in str(text or ""):
        return True
    if "\n" in str(text or "") or len(str(text or "")) > 240:
        return True
    return False


def public_billing_failure_text(exc=None, text=""):
    """Operator-facing failure copy. Secrets and connection strings stay in logs."""
    raw = str(exc or text or "").strip()
    if exc is not None or _looks_sensitive_or_technical(raw):
        name = type(exc).__name__ if exc is not None else "Error"
        return f"Billing run failed ({name}). Check server logs for details."
    if len(raw) > 240:
        raw = raw[:240] + "…"
    return raw or "Billing run failed. Check server logs for details."


def public_plan_exception_reason(exc):
    """Sanitize a per-plan exception for previews, summaries, and operator output."""
    raw = str(exc or "").strip()
    logger.error(
        "Plan billing failed (%s): %s\n%s",
        type(exc).__name__,
        _redact_log_text(raw),
        _redact_log_text(traceback.format_exc()),
    )
    if _looks_sensitive_or_technical(raw) or not isinstance(exc, ValueError):
        return f"Plan billing failed ({type(exc).__name__}). Check server logs."
    return raw[:240]


def describe_billing_run(run):
    """(messages-level, text) for admin/command output. Failed runs are never 'no due charges'."""
    if run is None:
        return "error", "Billing could not start. Another run may be in progress."
    if getattr(run, "is_preview", False):
        preview_note = (
            "PREVIEW ONLY — no charges, plans, locks, or billing-run records were written. "
            "Results may change before execution."
        )
        if run.error_count:
            return "error", f"{preview_note} Preview listed {run.error_count} error(s)."
        return "info", preview_note
    from .models import PortalBillingRun

    if run.status == PortalBillingRun.STATUS_SKIPPED_LOCK:
        return "warning", "Another billing run is already in progress. Try again in a few minutes."
    if getattr(run, "summary_save_failed", False):
        if run.posted_count:
            posted_bit = (
                f"{run.posted_count} charge(s) already posted were kept and were not rolled back. "
            )
        else:
            posted_bit = "No charges were posted. "
        return (
            "error",
            posted_bit
            + "The billing-run history row could not be saved. "
            "The scheduler lock was released. Check server logs.",
        )
    reviews = _review_count_for_run(run)
    zeros = _status_count(run.summary or [], "zero_copay")
    failed = run.status == PortalBillingRun.STATUS_FAILED or bool(run.error_text) or run.error_count
    if failed:
        return (
            "error",
            (
                f"Billing run failed. Posted {run.posted_count} charge(s); "
                f"{run.error_count} error(s); {reviews} plan(s) need review. "
                "See billing run history and server logs."
            ),
        )
    extras = []
    if reviews:
        extras.append(f"{reviews} plan(s) need review")
    if zeros:
        extras.append(f"{zeros} zero-copay period(s)")
    if run.skipped_count:
        extras.append(f"{run.skipped_count} skipped")
    extra = f" {'; '.join(extras)}." if extras else ""
    if run.posted_count:
        return "success", f"Posted {run.posted_count} scheduled plan charge(s).{extra}"
    if extras:
        return "warning", f"No charges were posted.{extra}"
    return "info", "No scheduled plan charges were due."


def preview_scheduled_billing(today=None, trigger="command", shared_preview_week_ids=None):
    """Read-only preview using the same eligibility rules as execution.

    Does not create ledger entries, update plans, write PortalBillingRun rows,
    take the scheduler lock, or change 4Cs posting flags.

    shared_preview_week_ids is forwarded so later 4Cs targets on the same
    child cannot reuse contract weeks this dry-run would have posted.
    """
    from .billing_services import preview_due_plan_charges

    items = preview_due_plan_charges(
        today=today,
        source=trigger,
        shared_preview_week_ids=shared_preview_week_ids,
    )
    return BillingPreview(items=items, trigger=trigger)


def execute_scheduled_billing(today=None, dry_run=False, trigger="scheduler"):
    """Post due charges under the scheduler lock and record the run.

    dry_run=True is an alias for preview_scheduled_billing() and does not lock
    or persist a billing-run row. Use the management command --dry-run for the
    read-only preview; this function's default path is the audited execution.
    """
    if dry_run:
        return preview_scheduled_billing(today=today, trigger=trigger)

    from .billing_services import run_due_plan_charges_detailed
    from .models import PortalBillingRun

    token = uuid.uuid4().hex
    if not acquire_billing_run_lock(token):
        try:
            skipped = PortalBillingRun.objects.create(
                trigger=trigger,
                status=PortalBillingRun.STATUS_SKIPPED_LOCK,
                dry_run=False,
                lock_token=token,
                summary=[],
                error_text="Another billing run is already in progress.",
            )
            skipped.finished_at = timezone.now()
            skipped.save(update_fields=["finished_at"])
            return skipped
        except Exception:
            logger.info("Could not record a skipped billing run while another run holds the lock.")
            return None
    run = None
    summary_save_failed = False
    try:
        try:
            run = PortalBillingRun.objects.create(
                trigger=trigger,
                status=PortalBillingRun.STATUS_STARTED,
                dry_run=False,
                lock_token=token,
            )
            result = run_due_plan_charges_detailed(today=today, source=trigger)
            items = result["items"]
            posted = [item for item in items if item.get("status") == "posted"]
            skipped_items = [item for item in items if item.get("status") == "skipped"]
            errors = [item for item in items if item.get("status") == "error"]
            run.summary = items
            run.posted_count = len(posted)
            run.skipped_count = len(skipped_items)
            run.error_count = len(errors)
            run.status = PortalBillingRun.STATUS_FAILED if errors else PortalBillingRun.STATUS_SUCCESS
            if errors:
                run.error_text = "\n".join(
                    f"{item.get('child') or ''}: {item.get('reason') or 'error'}" for item in errors
                )
        except Exception as exc:
            logger.error(
                "Scheduled billing run failed (%s): %s\n%s",
                type(exc).__name__,
                _redact_log_text(str(exc)),
                _redact_log_text(traceback.format_exc()),
            )
            if run is not None:
                run.status = PortalBillingRun.STATUS_FAILED
                run.error_text = public_billing_failure_text(exc)
                run.error_count = max(int(run.error_count or 0), 1)
    finally:
        try:
            if run is not None:
                run.finished_at = timezone.now()
                run.save()
        except Exception:
            summary_save_failed = True
            logger.error(
                "Could not save billing run summary: %s",
                _redact_log_text(traceback.format_exc()),
            )
        finally:
            release_billing_run_lock(token)
    if run is not None:
        run.summary_save_failed = summary_save_failed
    return run


def recent_billing_runs(limit=12):
    from .models import PortalBillingRun

    return list(PortalBillingRun.objects.all()[:limit])


def _loop():
    import time

    time.sleep(START_DELAY_SECONDS)
    interval = scheduler_interval_seconds()
    while True:
        try:
            execute_scheduled_billing(trigger="scheduler")
        except Exception:
            logger.exception("In-process billing scheduler iteration failed")
        time.sleep(interval)


def start_in_process_scheduler():
    global _thread
    if not should_start_in_process():
        return False
    with _thread_lock:
        if _thread is not None and _thread.is_alive():
            return True
        _thread = threading.Thread(
            target=_loop,
            name="portal-billing-scheduler",
            daemon=True,
        )
        _thread.start()
        logger.info("Started in-process portal billing scheduler")
        return True
