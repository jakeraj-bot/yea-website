"""Guards for deploy-time management commands. Never wipe yeanj.org from env flags."""


def live_production_site():
    from django.conf import settings

    site = (getattr(settings, "SITE_URL", "") or "").lower()
    hosts = " ".join(str(host) for host in getattr(settings, "ALLOWED_HOSTS", [])).lower()
    return "yeanj.org" in site or "yeanj.org" in hosts


def member_wipe_allowed():
    """True only for explicit staging or a local debug machine. Never yeanj.org."""
    from django.conf import settings

    if live_production_site() and not getattr(settings, "STAGING_SITE", False):
        return False
    if getattr(settings, "STAGING_SITE", False):
        return True
    return bool(getattr(settings, "DEBUG", False))
