#!/usr/bin/env bash
set -o errexit

pip install -r requirements.txt
python manage.py collectstatic --no-input
python manage.py migrate --no-input

# Org defaults only (fee rules, roles). Does not create demo families or reset passwords.
if [ "${PORTAL_BOOTSTRAP_ON_DEPLOY}" = "True" ]; then
  python manage.py bootstrap_portal
fi

# Member wipes and username migrations are never part of deploy. Run those
# commands by hand on a non-production database only.

# Create the first portal admin only. Existing canonical and legacy admins are
# never reset, converted, reactivated, or joined from this path.
if [ -n "${PORTAL_ADMIN_USERNAME}" ] && [ -n "${PORTAL_ADMIN_PASSWORD}" ]; then
  python manage.py create_portal_admin \
    --username "${PORTAL_ADMIN_USERNAME}" \
    --password "${PORTAL_ADMIN_PASSWORD}" \
    --name "${PORTAL_ADMIN_NAME:-YEA Admin}" \
    --if-missing
fi

if [ -n "${WEBSITE_ADMIN_USERNAME}" ] && [ -n "${WEBSITE_ADMIN_PASSWORD}" ]; then
  python manage.py create_website_admin \
    --username "${WEBSITE_ADMIN_USERNAME}" \
    --password "${WEBSITE_ADMIN_PASSWORD}" \
    --email "${WEBSITE_ADMIN_EMAIL:-}" \
    --if-missing
fi

# Restore Django /admin/ flags for the existing *active* portal admin only.
# Password is unchanged. Disabled administrators stay disabled.
python manage.py ensure_django_superuser \
  --username "${PORTAL_ADMIN_USERNAME:-yeaadmin}" \
  --require-portal-admin \
  --skip-if-missing
