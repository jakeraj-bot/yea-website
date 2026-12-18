from django.core.management.base import BaseCommand, CommandError

from portal.admin_config import ensure_admin_config_minimal
from portal.deploy_safety import live_production_site


class Command(BaseCommand):
    help = (
        "Authorized initial setup — org defaults only, no demo families or units. "
        "Not part of a routine production deploy. Leftover PORTAL_BOOTSTRAP_ON_DEPLOY "
        "does not authorize this command."
    )

    def add_arguments(self, parser):
        parser.add_argument(
            "--confirm-initial-setup",
            action="store_true",
            help=(
                "Required on the production site. Confirms this is authorized empty-system "
                "setup, not a routine deploy. Ignored leftover PORTAL_BOOTSTRAP_ON_DEPLOY "
                "is not sufficient."
            ),
        )

    def handle(self, *args, **options):
        if live_production_site() and not options["confirm_initial_setup"]:
            raise CommandError(
                "bootstrap_portal is initial setup, not a routine production deploy. "
                "Leftover PORTAL_BOOTSTRAP_ON_DEPLOY cannot authorize this on yeanj.org. "
                "Re-run with --confirm-initial-setup only for separately authorized "
                "empty-system setup."
            )
        ensure_admin_config_minimal(force=True)
        self.stdout.write(
            self.style.SUCCESS(
                "Empty portal ready — fee rules, check-in toggles, and billing defaults are set.\n"
                "No units, families, or staff yet.\n"
                "Next: python manage.py create_portal_admin --username YOURUSER --password 'YourPass123!'"
            )
        )
