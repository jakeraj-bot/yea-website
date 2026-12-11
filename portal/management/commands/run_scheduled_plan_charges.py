from django.core.management.base import BaseCommand

from portal.billing_services import due_plan_charge_children, run_due_plan_charges


class Command(BaseCommand):
    help = (
        "Post child billing-plan charges that are due today and advance the next date. "
        "This is the authorized scheduler for weekly and monthly automatic posting. "
        "Page loads never post charges. Render currently has no cron job; run this "
        "command on the existing web service, or use Post due charges on Member billing."
    )

    def add_arguments(self, parser):
        parser.add_argument(
            "--dry-run",
            action="store_true",
            help="List due plans without posting ledger entries.",
        )

    def handle(self, *args, **options):
        if options.get("dry_run"):
            due = due_plan_charge_children()
            if not due:
                self.stdout.write("No scheduled plan charges were due.")
                return
            self.stdout.write(f"{len(due)} child plan(s) would post:")
            for child in due:
                self.stdout.write(
                    f"{child.family.slug} · {child.name}: ${child.billing_amount} next {child.next_charge_date}"
                )
            return
        posted = run_due_plan_charges()
        if not posted:
            self.stdout.write("No scheduled plan charges were due.")
            return
        for child in posted:
            self.stdout.write(
                self.style.SUCCESS(
                    f"{child.family.slug} · {child.name}: ${child.billing_amount} posted, next {child.next_charge_date}"
                )
            )
