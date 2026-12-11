from django.core.management.base import BaseCommand

from portal.billing_scheduler import execute_scheduled_billing


class Command(BaseCommand):
    help = (
        "Post child billing-plan charges that are due today and advance the next date. "
        "This is the authorized command for weekly, biweekly, and monthly automatic posting. "
        "On Render, the existing web process also runs this on a timer so charges post "
        "unattended. Page loads never post charges."
    )

    def add_arguments(self, parser):
        parser.add_argument(
            "--dry-run",
            action="store_true",
            help="Preview primary and extra plans without posting ledger entries.",
        )

    def handle(self, *args, **options):
        run = execute_scheduled_billing(dry_run=bool(options.get("dry_run")), trigger="command")
        if run is None or run.status == "skipped_lock":
            self.stdout.write(
                self.style.WARNING(
                    (run.error_text if run else "") or "Another billing run is in progress."
                )
            )
            return
        items = run.summary or []
        if not items:
            self.stdout.write("No scheduled plan charges were due.")
            return
        for item in items:
            line = (
                f"{item.get('family') or ''} · {item.get('child') or ''}: "
                f"{item.get('program') or item.get('plan') or ''} "
                f"{item.get('service_period') or item.get('description') or ''} "
                f"${item.get('amount') or '—'} "
                f"[{item.get('status')}]"
            )
            if item.get("discount"):
                line += f" discount ${item['discount']}"
            if item.get("copay"):
                line += f" copay ${item['copay']}"
            if item.get("duplicate"):
                line += " duplicate-prevented"
            if item.get("reason"):
                line += f" — {item['reason']}"
            if item.get("status") == "error":
                self.stdout.write(self.style.ERROR(line))
            elif item.get("status") == "skipped":
                self.stdout.write(self.style.WARNING(line))
            else:
                self.stdout.write(self.style.SUCCESS(line) if not run.dry_run else line)
        self.stdout.write(
            f"Run {run.status}: posted {run.posted_count}, skipped {run.skipped_count}, errors {run.error_count}."
        )
