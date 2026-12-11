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
import sys
import threading
import time
import uuid
from datetime import timedelta

from django.conf import settings
from django.db import connection, transaction
from django.utils import timezone

logger = logging.getLogger(__name__)

ADVISORY_LOCK_KEY = 918273645
DEFAULT_INTERVAL_SECONDS = 15 * 60
START_DELAY_SECONDS = 60
LOCK_TTL_SECONDS = 10 * 60

_thread = None
_thread_lock = threading.Lock()


def scheduler_enabled():
    raw = os.environ.get("PORTAL_BILLING_SCHEDULER", "").strip().lower()
    if raw in {"0", "false", "no", "off"}:
        return False
    if raw in {"1", "true", "yes", "on"}:
        return True
    return False


def _management_command_running():
    args = sys.argv[1:4]
    blocked = {
        "test",
        "migrate",
        "makemigrations",
        "collectstatic",
        "shell",
        "createsuperuser",
        "check",
        "compilemessages",
    }
    return any(arg in blocked for arg in args)


def should_start_in_process():
    if "test" in sys.argv or os.environ.get("DJANGO_TEST") == "1":
        return False
    if not scheduler_enabled():
        return False
    if _management_command_running():
        return False
    if os.environ.get("RUN_MAIN") == "true":
        return True
    joined = " ".join(sys.argv).lower()
    if "gunicorn" in joined or "gunicorn" in sys.modules:
        return True
    if os.environ.get("RUN_MAIN") is None and not getattr(settings, "DEBUG", True):
        return True
    return False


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


def execute_scheduled_billing(today=None, dry_run=False, trigger="scheduler"):
    """Run due charges (or a dry-run) under the scheduler lock and record the run."""
    from .billing_services import preview_due_plan_charges, run_due_plan_charges_detailed
    from .models import PortalBillingRun

    token = uuid.uuid4().hex
    if not acquire_billing_run_lock(token):
        try:
            skipped = PortalBillingRun.objects.create(
                trigger=trigger,
                status=PortalBillingRun.STATUS_SKIPPED_LOCK,
                dry_run=dry_run,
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
    try:
        run = PortalBillingRun.objects.create(
            trigger=trigger,
            status=PortalBillingRun.STATUS_STARTED,
            dry_run=dry_run,
            lock_token=token,
        )
        if dry_run:
            items = preview_due_plan_charges(today=today, source=trigger)
            posted = [item for item in items if item.get("status") == "would_post"]
            skipped_items = [item for item in items if item.get("status") == "skipped"]
            errors = [item for item in items if item.get("status") == "error"]
        else:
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
        logger.exception("Scheduled billing run failed")
        if run is not None:
            run.status = PortalBillingRun.STATUS_FAILED
            run.error_text = str(exc)
    finally:
        if run is not None:
            run.finished_at = timezone.now()
            run.save()
        release_billing_run_lock(token)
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
