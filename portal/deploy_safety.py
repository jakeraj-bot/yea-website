"""Guards for deploy-time management commands. Never wipe yeanj.org from env flags."""


def live_production_site():
    from django.conf import settings

    site = (getattr(settings, "SITE_URL", "") or "").lower()
    hosts = " ".join(str(host) for host in getattr(settings, "ALLOWED_HOSTS", [])).lower()
    return "yeanj.org" in site or "yeanj.org" in hosts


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
