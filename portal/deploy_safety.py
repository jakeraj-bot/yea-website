"""Guards for deploy-time management commands. Never wipe yeanj.org from env flags."""

import os


LEGACY_DEPLOY_INIT_ENV_VARS = (
    "PORTAL_BOOTSTRAP_ON_DEPLOY",
    "PORTAL_ADMIN_USERNAME",
    "PORTAL_ADMIN_PASSWORD",
    "PORTAL_ADMIN_NAME",
    "WEBSITE_ADMIN_USERNAME",
    "WEBSITE_ADMIN_PASSWORD",
    "WEBSITE_ADMIN_EMAIL",
)


def live_production_site():
    from django.conf import settings

    site = (getattr(settings, "SITE_URL", "") or "").lower()
    hosts = " ".join(str(host) for host in getattr(settings, "ALLOWED_HOSTS", [])).lower()
    return "yeanj.org" in site or "yeanj.org" in hosts


def leftover_deploy_init_env_present():
    """True when historic Render/setup flags that used to run during build.sh are set.

    Those flags must not start initialization during a routine production build.
    This helper only inspects the environment; it never creates accounts or config.
    """
    if os.environ.get("PORTAL_BOOTSTRAP_ON_DEPLOY") == "True":
        return True
    if os.environ.get("PORTAL_ADMIN_USERNAME") and os.environ.get("PORTAL_ADMIN_PASSWORD"):
        return True
    if os.environ.get("WEBSITE_ADMIN_USERNAME") and os.environ.get("WEBSITE_ADMIN_PASSWORD"):
        return True
    return False


def honor_legacy_deploy_initialization():
    """Routine production builds never honor leftover initialization env vars."""
    return False


def production_runtime_auto_seed_forbidden():
    """True when request-time get_or_create seeding would rewrite production config."""
    return live_production_site()


def apply_routine_production_build_initialization():
    """Side-effect-free stand-in for the initialization block formerly in build.sh.

    Leftover PORTAL_BOOTSTRAP_ON_DEPLOY / PORTAL_ADMIN_* / WEBSITE_ADMIN_* values
    are read so tests can prove they cannot recreate admins, schools, or defaults.
    """
    leftover_deploy_init_env_present()
    if honor_legacy_deploy_initialization():
        raise RuntimeError("Routine production builds must not honor leftover setup env.")
    return {
        "bootstrap_ran": False,
        "portal_admin_created": False,
        "website_admin_created": False,
        "django_superuser_granted": False,
        "placeholder_unit_created": False,
        "config_seeded": False,
    }


def preview_bypass_forbidden():
    """True when design-preview auth bypass would run on the live production site."""
    from django.conf import settings

    if not getattr(settings, "PORTAL_PREVIEW_MODE", False):
        return False
    return live_production_site()


def assert_preview_configuration_safe():
    """Refuse process start when production would skip portal authentication.

    Isolated DEBUG / synthetic preview on non-production hosts remains allowed.
    Does not change live environment variables.
    """
    from django.core.exceptions import ImproperlyConfigured

    if preview_bypass_forbidden():
        raise ImproperlyConfigured(
            "PORTAL_PREVIEW_MODE cannot be enabled when SITE_URL or ALLOWED_HOSTS "
            "includes the production site. Disable preview mode for production."
        )


def member_wipe_allowed():
    """True only for explicit non-production staging or a local debug machine.

    Production detection always wins. STAGING_SITE=True or DEBUG=True cannot
    authorize deleting members when SITE_URL or ALLOWED_HOSTS includes yeanj.org.
    """
    from django.conf import settings

    if live_production_site():
        return False
    if getattr(settings, "STAGING_SITE", False):
        return True
    return bool(getattr(settings, "DEBUG", False))
