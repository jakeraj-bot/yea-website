from django.core.management.base import BaseCommand, CommandError

from portal.billing_scheduler import (
    describe_billing_run,
    execute_scheduled_billing,
    preview_scheduled_billing,
)


class Command(BaseCommand):
    help = (
        "Post child billing-plan charges that are due today and advance the next date. "
        "Use --dry-run first after deploy. --dry-run is read-only: it does not write "
        "ledger rows, plans, billing-run records, or scheduler locks. "
        "The in-process scheduler stays off until PORTAL_BILLING_SCHEDULER=1. "
        "Page loads never post charges."
    )

    def add_arguments(self, parser):
        parser.add_argument(
            "--dry-run",
            action="store_true",
            help=(
                "Read-only preview of primary and extra plans. Does not post, lock, "
                "or record a billing run. Results may change before execution."
            ),
        )

    def handle(self, *args, **options):
        if options.get("dry_run"):
            preview = preview_scheduled_billing(trigger="command")
            self._write_items(preview.items, preview=True)
            kind, text = describe_billing_run(preview)
            self.stdout.write(text)
            self.stdout.write(
                f"Preview {preview.status}: would post {preview.posted_count}, "
                f"skipped {preview.skipped_count}, zero-copay {preview.zero_copay_count}, "
                f"review {preview.review_count}, errors {preview.error_count}."
            )
            if preview.error_count:
                raise CommandError(text)
            return

        run = execute_scheduled_billing(trigger="command")
        kind, text = describe_billing_run(run)
        if kind == "error" or (run is not None and run.status in {"failed", "skipped_lock"}):
            if run is not None:
                self._write_items(run.summary or [], preview=False)
            raise CommandError(text)
        if run is None:
            raise CommandError(text)
        self._write_items(run.summary or [], preview=False)
        style = {
            "warning": self.style.WARNING,
            "success": self.style.SUCCESS,
            "info": lambda line: line,
            "error": self.style.ERROR,
        }.get(kind, lambda line: line)
        self.stdout.write(style(text))
        self.stdout.write(
            f"Run {run.status}: posted {run.posted_count}, skipped {run.skipped_count}, "
            f"errors {run.error_count}."
        )

    def _write_items(self, items, preview=False):
        if not items:
            if preview:
                self.stdout.write("No scheduled plan charges would be due.")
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
            elif item.get("status") in {"skipped", "review"}:
                self.stdout.write(self.style.WARNING(line))
            else:
                self.stdout.write(line if preview else self.style.SUCCESS(line))
