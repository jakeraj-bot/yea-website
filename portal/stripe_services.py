import logging
from decimal import Decimal

from django.conf import settings

from core.stripe_config import member_stripe, member_stripe_configured

from .processing_fees import checkout_line_items

logger = logging.getLogger(__name__)


def stripe_configured():
    return member_stripe_configured()


def family_checkout_slug(family):
    """Stripe metadata must be a string. Fall back to family id when slug is blank."""
    slug = (getattr(family, "slug", None) or "").strip()
    if slug:
        return slug
    pk = getattr(family, "pk", None)
    return f"family-{pk}" if pk else ""


def _checkout_success_url(request):
    """Stripe requires a literal {CHECKOUT_SESSION_ID} — build_absolute_uri encodes braces."""
    return request.build_absolute_uri("/portal/parent/payment/success/") + "?session_id={CHECKOUT_SESSION_ID}"


def _stripe():
    return member_stripe()


def _valid_customer_email(value):
    email = (value or "").strip()
    if "@" in email and "." in email.split("@")[-1]:
        return email
    return ""


def parent_checkout_email(account=None, family=None):
    """Email Stripe can accept. Blank parent User.email used to fail Checkout for some families."""
    if account and getattr(account, "user", None):
        email = _valid_customer_email(account.user.email)
        if email:
            return email
    family = family or getattr(account, "family", None)
    if not family:
        return ""
    from .member_admin import parent_email_for_family

    return _valid_customer_email(parent_email_for_family(family))


def checkout_error_message(exc):
    raw = str(exc or "").strip()
    lowered = raw.lower()
    name = type(exc).__name__.lower() if exc is not None else ""
    if any(word in lowered for word in ("timeout", "timed out", "connection")) or "connection" in name:
        return (
            "Card checkout took too long to start. Wait a few seconds and try Pay with Stripe again. "
            "If it still fails, contact YEA at 609-357-8608."
        )
    if "email" in lowered:
        return (
            "We could not start card checkout because this account has no valid email. "
            "Add an email under Account settings, or contact YEA at 609-357-8608."
        )
    if "no such customer" in lowered or "resource_missing" in lowered:
        return "We could not start card checkout. Try Pay with Stripe again. If it still fails, contact YEA."
    if "amount" in lowered and any(word in lowered for word in ("invalid", "zero", "minimum", "positive")):
        return "Enter at least $0.50 to pay by card."
    if raw and getattr(settings, "DEBUG", False):
        return f"We could not start Stripe checkout: {raw}"
    return (
        "We could not start Stripe checkout. Try again, or contact YEA at 609-357-8608 "
        "to pay in the office."
    )


def get_or_create_customer(account):
    stripe = _stripe()
    email = parent_checkout_email(account)
    family = getattr(account, "family", None)
    if account.stripe_customer_id:
        try:
            customer = stripe.Customer.retrieve(account.stripe_customer_id)
            if getattr(customer, "deleted", False):
                raise ValueError("deleted Stripe customer")
            if email and not (getattr(customer, "email", None) or ""):
                try:
                    stripe.Customer.modify(customer.id, email=email)
                except Exception:
                    pass
            return customer
        except Exception:
            account.stripe_customer_id = ""
            account.save(update_fields=["stripe_customer_id"])
    create_kwargs = {
        "name": ((getattr(family, "name", None) or "").strip() or "YEA family"),
        "metadata": _string_metadata(
            {
                "family_slug": family_checkout_slug(family),
                "portal": "parent",
            }
        ),
    }
    if email:
        create_kwargs["email"] = email
    customer = stripe.Customer.create(**create_kwargs)
    account.stripe_customer_id = customer.id
    account.save(update_fields=["stripe_customer_id"])
    return customer


def _family_parent_account(family):
    try:
        return family.parent_account
    except Exception:
        return None


def checkout_customer_kwargs(family, account=None):
    """Attach a Stripe customer when possible; never block card checkout on a missing email."""
    account = account or _family_parent_account(family)
    if account:
        try:
            return {"customer": get_or_create_customer(account).id}
        except Exception:
            logger.warning(
                "stripe customer unavailable family=%s",
                family_checkout_slug(family) or getattr(family, "pk", ""),
            )
    email = parent_checkout_email(account, family)
    if email:
        return {"customer_email": email}
    return {}


def _string_metadata(metadata):
    """Stripe rejects None metadata values. Never include card numbers or secrets."""
    clean = {}
    for key, value in (metadata or {}).items():
        if value in (None, ""):
            continue
        clean[str(key)] = str(value)
    return clean


def _is_transient_stripe_error(exc):
    name = type(exc).__name__.lower()
    text = str(exc or "").lower()
    return (
        "timeout" in text
        or "timed out" in text
        or "connection" in text
        or "apiconnection" in name
        or name.endswith("connectionerror")
    )


def _create_checkout_session(stripe, **kwargs):
    kwargs["metadata"] = _string_metadata(kwargs.get("metadata"))
    last_exc = None
    for attempt in range(2):
        try:
            return stripe.checkout.Session.create(**kwargs)
        except Exception as exc:
            last_exc = exc
            if attempt == 0 and _is_transient_stripe_error(exc):
                logger.warning("stripe checkout retry after transient error")
                continue
            raise
    raise last_exc


def list_saved_payment_methods(customer_id):
    if not stripe_configured() or not customer_id:
        return []
    stripe = _stripe()
    try:
        methods = stripe.PaymentMethod.list(customer=customer_id, type="card")
    except Exception:
        return []
    cards = []
    for index, pm in enumerate(methods.data):
        brand = (pm.card.brand or "Card").title()
        cards.append(
            {
                "type": "card",
                "label": f"{brand} ending {pm.card.last4}",
                "expires": f"{pm.card.exp_month:02d}/{pm.card.exp_year}",
                "default": index == 0,
                "stripe_id": pm.id,
            }
        )
    return cards


def create_balance_checkout_session(request, payment, account=None):
    stripe = _stripe()
    line_items = checkout_line_items(
        payment,
        f"YEA family balance — {payment.family.name}",
        f"Program balance payment (${payment.amount})",
    )
    session = _create_checkout_session(
        stripe,
        mode="payment",
        line_items=line_items,
        success_url=_checkout_success_url(request),
        cancel_url=request.build_absolute_uri("/portal/parent/payment/"),
        metadata={
            "portal_payment_id": str(payment.pk),
            "family_slug": family_checkout_slug(payment.family),
            "payment_kind": payment.payment_kind,
        },
        **checkout_customer_kwargs(payment.family, account),
    )
    payment.stripe_session_id = session.id
    payment.save(update_fields=["stripe_session_id"])
    return session


def create_dropin_checkout_session(request, payment, account=None):
    stripe = _stripe()
    description = f"{payment.dropin_child} · {payment.dropin_program} · {payment.dropin_location}"
    if payment.dropin_date:
        description += f" · {payment.dropin_date}"
    line_items = checkout_line_items(
        payment,
        f"Drop-in — {payment.dropin_program}",
        description,
    )
    session = _create_checkout_session(
        stripe,
        mode="payment",
        line_items=line_items,
        success_url=_checkout_success_url(request),
        cancel_url=request.build_absolute_uri("/portal/parent/payment/?source=dropin"),
        metadata={
            "portal_payment_id": str(payment.pk),
            "family_slug": family_checkout_slug(payment.family),
            "payment_kind": "dropin",
        },
        **checkout_customer_kwargs(payment.family, account),
    )
    payment.stripe_session_id = session.id
    payment.save(update_fields=["stripe_session_id"])
    return session


def create_field_trip_checkout_session(request, payment, signup):
    stripe = _stripe()
    trip = signup.trip
    line_items = checkout_line_items(
        payment,
        f"Field trip — {trip.title}",
        f"{signup.child.name} · {trip.location} · {trip.trip_date.isoformat()}",
    )
    session = _create_checkout_session(
        stripe,
        mode="payment",
        line_items=line_items,
        success_url=_checkout_success_url(request),
        cancel_url=request.build_absolute_uri("/portal/parent/field-trips/"),
        metadata={
            "portal_payment_id": str(payment.pk),
            "family_slug": family_checkout_slug(payment.family),
            "payment_kind": "field_trip",
            "field_trip_signup_id": str(signup.pk),
        },
        **checkout_customer_kwargs(payment.family),
    )
    payment.stripe_session_id = session.id
    payment.save(update_fields=["stripe_session_id"])
    return session


def create_drop_off_checkout_session(request, payment, booking):
    stripe = _stripe()
    when = booking.care_date.isoformat()
    line_items = checkout_line_items(
        payment,
        f"Drop-off — {booking.slot_label}",
        f"{booking.child.name} · {when} · {booking.start_time.strftime('%-I:%M %p').lstrip('0')}",
    )
    session = _create_checkout_session(
        stripe,
        mode="payment",
        line_items=line_items,
        success_url=_checkout_success_url(request),
        cancel_url=request.build_absolute_uri("/portal/parent/drop-off/"),
        metadata={
            "portal_payment_id": str(payment.pk),
            "family_slug": family_checkout_slug(payment.family),
            "payment_kind": "drop_off",
            "drop_off_booking_id": str(booking.pk),
        },
        **checkout_customer_kwargs(payment.family),
    )
    payment.stripe_session_id = session.id
    payment.save(update_fields=["stripe_session_id"])
    return session


def create_staff_balance_checkout_session(request, payment, *, success_url, cancel_url, note="", child_name=""):
    """Start Stripe Checkout for a staff/admin card payment. Card is entered on Stripe."""
    stripe = _stripe()
    line_items = checkout_line_items(
        payment,
        f"YEA family balance — {payment.family.name}",
        (note or "").strip() or f"Program balance payment (${payment.amount})",
    )
    create_kwargs = {
        "mode": "payment",
        "line_items": line_items,
        "success_url": success_url,
        "cancel_url": cancel_url,
        "metadata": {
            "portal_payment_id": str(payment.pk),
            "family_slug": family_checkout_slug(payment.family),
            "payment_kind": payment.payment_kind,
            "initiated_by": "staff",
            "staff_note": (note or "")[:200],
            "child_name": (child_name or "")[:120],
        },
    }
    create_kwargs.update(checkout_customer_kwargs(payment.family, _family_parent_account(payment.family)))
    session = _create_checkout_session(stripe, **create_kwargs)
    payment.stripe_session_id = session.id
    payment.save(update_fields=["stripe_session_id"])
    return session


def create_setup_checkout_session(request, account):
    stripe = _stripe()
    customer = get_or_create_customer(account)
    session = _create_checkout_session(
        stripe,
        mode="setup",
        customer=customer.id,
        payment_method_types=["card"],
        success_url=request.build_absolute_uri("/portal/parent/account/?card_saved=1"),
        cancel_url=request.build_absolute_uri("/portal/parent/account/"),
        metadata={"family_slug": family_checkout_slug(account.family), "portal": "parent_setup"},
    )
    return session


def confirm_checkout_payment(session_id, family=None, require_family=False):
    if not stripe_configured() or not session_id:
        return None
    if session_id in {"{CHECKOUT_SESSION_ID}", "%7BCHECKOUT_SESSION_ID%7D"}:
        return None
    if require_family and family is None:
        return None
    from .models import PortalPayment
    from .parent_services import record_successful_payment

    existing = PortalPayment.objects.filter(stripe_session_id=session_id).select_related("family").first()
    if existing is not None and family is not None and existing.family_id != family.pk:
        return None

    stripe = _stripe()
    try:
        session = stripe.checkout.Session.retrieve(session_id, expand=["payment_intent"])
    except Exception:
        return None
    if session.payment_status != "paid":
        return None
    metadata = getattr(session, "metadata", None) or {}
    payment_id = metadata.get("portal_payment_id") if hasattr(metadata, "get") else None
    payment = None
    if payment_id:
        payment = PortalPayment.objects.filter(pk=payment_id).select_related("family").first()
    if not payment:
        payment = PortalPayment.objects.filter(stripe_session_id=session_id).select_related("family").first()
    if not payment:
        return None
    if family is not None and payment.family_id != family.pk:
        return None
    if payment.status == PortalPayment.STATUS_PAID:
        return payment
    from .processing_fees import apply_fee_to_payment, apply_stripe_session_totals

    if getattr(session, "amount_total", None):
        apply_stripe_session_totals(payment, session)
    elif not payment.total_charged:
        apply_fee_to_payment(payment)
    method_label = "Card"
    payment_intent = getattr(session, "payment_intent", None)
    intent_id = payment_intent if isinstance(payment_intent, str) else getattr(payment_intent, "id", "")
    if intent_id and not payment.stripe_payment_intent_id:
        payment.stripe_payment_intent_id = intent_id
        payment.save(update_fields=["stripe_payment_intent_id"])
    payment_method_id = getattr(payment_intent, "payment_method", None) if payment_intent and not isinstance(payment_intent, str) else None
    if payment_method_id:
        try:
            pm = stripe.PaymentMethod.retrieve(payment_method_id)
            if pm.card:
                method_label = f"{(pm.card.brand or 'Card').title()} ending {pm.card.last4}"
        except Exception:
            pass
    staff_note = metadata.get("staff_note") if hasattr(metadata, "get") else ""
    child_name = metadata.get("child_name") if hasattr(metadata, "get") else ""
    try:
        return record_successful_payment(
            payment,
            method_label=method_label,
            ledger_note=staff_note or "",
            child_name=child_name or "",
        )
    except Exception:
        return None


def reconcile_pending_stripe_payments_for_family(family):
    """Apply paid Stripe checkout sessions that never reached the success page."""
    if not stripe_configured() or not family:
        return []
    from .models import PortalPayment

    try:
        pending = list(
            PortalPayment.objects.filter(
                family=family,
                status=PortalPayment.STATUS_PENDING,
            ).exclude(stripe_session_id="")
        )
    except Exception:
        return []
    reconciled = []
    for payment in pending:
        try:
            confirmed = confirm_checkout_payment(payment.stripe_session_id)
        except Exception:
            continue
        if confirmed and confirmed.status == PortalPayment.STATUS_PAID:
            reconciled.append(confirmed)
    return reconciled


def _event_field(event, key, default=None):
    if event is None:
        return default
    if isinstance(event, dict):
        return event.get(key, default)
    if hasattr(event, "get"):
        try:
            return event.get(key, default)
        except TypeError:
            pass
    return getattr(event, key, default)


def handle_member_stripe_webhook(payload, signature):
    """Process Stripe webhook events for member portal payments.

    Always acknowledge valid (or unsigned local) events so Stripe does not
    retry with HTTP 500. Stripe Python 15 Event objects do not have .get().
    """
    if not stripe_configured():
        return False
    stripe = _stripe()
    secret = (settings.MEMBER_STRIPE_WEBHOOK_SECRET or "").strip()
    if secret:
        try:
            event = stripe.Webhook.construct_event(payload, signature, secret)
        except Exception:
            return False
    else:
        import json

        try:
            event = json.loads(payload)
        except (TypeError, ValueError):
            return False
    if _event_field(event, "type") != "checkout.session.completed":
        return True
    data = _event_field(event, "data") or {}
    session = _event_field(data, "object") or {}
    if _event_field(session, "payment_status") != "paid":
        return True
    session_id = _event_field(session, "id")
    if session_id:
        try:
            confirm_checkout_payment(session_id)
        except Exception:
            pass
    return True


def refund_stripe_payment(payment, amount):
    """Refund a parent card payment in Stripe. Returns the refunded Decimal amount."""
    if not stripe_configured():
        raise ValueError("Member Stripe is not configured.")
    if payment.status != payment.STATUS_PAID:
        raise ValueError("Only paid card payments can be refunded.")
    remaining = (payment.amount or Decimal("0")) - (payment.refunded_amount or Decimal("0"))
    if remaining <= 0:
        raise ValueError("This payment has already been fully refunded.")
    if amount > remaining:
        raise ValueError(f"Refund cannot exceed the remaining ${remaining:.2f}.")

    stripe = _stripe()
    intent_id = payment.stripe_payment_intent_id
    if not intent_id and payment.stripe_session_id:
        try:
            session = stripe.checkout.Session.retrieve(payment.stripe_session_id)
        except Exception as exc:
            raise ValueError(f"Could not look up this Stripe payment: {exc}") from exc
        payment_intent = getattr(session, "payment_intent", None)
        intent_id = payment_intent if isinstance(payment_intent, str) else getattr(payment_intent, "id", "")
        if intent_id:
            payment.stripe_payment_intent_id = intent_id
            payment.save(update_fields=["stripe_payment_intent_id"])
    if not intent_id:
        raise ValueError("This payment has no Stripe card charge to refund.")

    charged = payment.total_charged or payment.amount
    already_refunded = payment.refunded_amount or Decimal("0")
    stripe_remaining = charged - already_refunded
    if amount >= remaining:
        stripe_amount = stripe_remaining
    else:
        stripe_amount = amount
    cents = int((stripe_amount * 100).quantize(Decimal("1")))
    if cents <= 0:
        raise ValueError("Refund amount is too small.")
    try:
        stripe.Refund.create(payment_intent=intent_id, amount=cents)
    except Exception as exc:
        raise ValueError(f"Stripe could not refund this payment: {exc}") from exc
    return amount


BANK_STATUS_LABELS = {
    "waiting_for_card": "Waiting for parent to finish card payment",
    "received_by_stripe": "Stripe received — waiting to become available",
    "waiting_for_bank": "Available in Stripe — waiting for bank payout",
    "in_transit": "On the way to the bank",
    "in_bank": "Paid out to bank",
    "not_stripe": "Not Stripe — recorded in portal",
    "unknown": "Stripe payment — bank status unavailable",
}


def bank_status_label(code):
    return BANK_STATUS_LABELS.get(code, code or "—")


def _unix_date(value):
    if not value:
        return None
    from datetime import datetime, timezone

    try:
        return datetime.fromtimestamp(int(value), tz=timezone.utc).date()
    except (TypeError, ValueError, OSError):
        return None


def _payout_charge_map(stripe, limit=15):
    """Map Stripe charge IDs to the payout that included them."""
    mapping = {}
    try:
        payouts = stripe.Payout.list(limit=limit)
    except Exception:
        return mapping
    for payout in payouts.data:
        try:
            transactions = stripe.BalanceTransaction.list(payout=payout.id, limit=100)
        except Exception:
            continue
        for txn in transactions.data:
            source = getattr(txn, "source", None)
            source_id = source if isinstance(source, str) else getattr(source, "id", "")
            if source_id:
                mapping[source_id] = payout
    return mapping


def _payout_descriptor(payout):
    return (
        (getattr(payout, "statement_descriptor", None) or "")
        or (getattr(payout, "description", None) or "")
        or ""
    ).strip()


def _payout_amount_decimal(payout):
    return Decimal(getattr(payout, "amount", 0) or 0) / Decimal("100")


SETTLEMENT_SAVE_FIELDS = [
    "stripe_payment_intent_id",
    "stripe_charge_id",
    "stripe_bank_status",
    "stripe_bank_date",
    "stripe_settlement_checked_at",
    "stripe_payout_id",
    "stripe_payout_descriptor",
    "stripe_payout_amount",
]


def _apply_payout_cache(payment, payout):
    """Copy payout id, bank descriptor, amount, and arrival date onto the payment."""
    if payout is None:
        return payment
    payout_status = getattr(payout, "status", "") or ""
    payment.stripe_payout_id = getattr(payout, "id", "") or payment.stripe_payout_id
    payment.stripe_payout_descriptor = _payout_descriptor(payout) or payment.stripe_payout_descriptor
    payment.stripe_payout_amount = _payout_amount_decimal(payout)
    payment.stripe_bank_date = _unix_date(getattr(payout, "arrival_date", None)) or payment.stripe_bank_date
    if payout_status == "paid":
        payment.stripe_bank_status = "in_bank"
    elif payout_status in {"in_transit", "pending"}:
        payment.stripe_bank_status = "in_transit"
    return payment


def refresh_payment_settlement(payment, payout_map=None):
    """Cache whether Stripe still holds this payment or has paid it out to the bank."""
    from django.utils import timezone

    from .models import PortalPayment

    has_stripe = bool(
        (payment.stripe_session_id or "").strip()
        or (payment.stripe_payment_intent_id or "").strip()
        or (payment.stripe_charge_id or "").strip()
    )
    if not has_stripe:
        payment.stripe_bank_status = "not_stripe"
        payment.stripe_settlement_checked_at = timezone.now()
        payment.save(update_fields=["stripe_bank_status", "stripe_settlement_checked_at"])
        return payment
    already_paid_out = bool((payment.stripe_payout_id or "").strip()) or payment.stripe_bank_status in {
        "in_bank",
        "in_transit",
    }
    if payment.status != PortalPayment.STATUS_PAID:
        # A leftover pending checkout can still be tied to a payout (same charge/PI).
        # Do not relabel that as "waiting for card" or it shows in two places.
        if already_paid_out:
            payment.stripe_settlement_checked_at = timezone.now()
            payment.save(update_fields=["stripe_settlement_checked_at"])
            return payment
        payment.stripe_bank_status = "waiting_for_card"
        payment.stripe_settlement_checked_at = timezone.now()
        payment.save(update_fields=["stripe_bank_status", "stripe_settlement_checked_at"])
        return payment
    if not stripe_configured():
        # Keep a cached payout grouping when Stripe is not configured in this environment.
        if payment.stripe_payout_id:
            payment.stripe_settlement_checked_at = timezone.now()
            payment.save(update_fields=["stripe_settlement_checked_at"])
            return payment
        payment.stripe_bank_status = "unknown"
        payment.stripe_settlement_checked_at = timezone.now()
        payment.save(update_fields=["stripe_bank_status", "stripe_settlement_checked_at"])
        return payment

    stripe = _stripe()
    charge_id = payment.stripe_charge_id
    available_on = payment.stripe_bank_date
    try:
        intent_id = payment.stripe_payment_intent_id
        if not intent_id and payment.stripe_session_id:
            session = stripe.checkout.Session.retrieve(payment.stripe_session_id, expand=["payment_intent.latest_charge.balance_transaction"])
            payment_intent = getattr(session, "payment_intent", None)
            if isinstance(payment_intent, str):
                intent_id = payment_intent
            else:
                intent_id = getattr(payment_intent, "id", "") or ""
                charge = getattr(payment_intent, "latest_charge", None) if payment_intent else None
                charge_id = charge if isinstance(charge, str) else getattr(charge, "id", "") or charge_id
                bt = getattr(charge, "balance_transaction", None) if charge and not isinstance(charge, str) else None
                available_on = _unix_date(getattr(bt, "available_on", None)) or available_on
        if intent_id and not charge_id:
            intent = stripe.PaymentIntent.retrieve(intent_id, expand=["latest_charge.balance_transaction"])
            intent_id = intent.id
            charge = getattr(intent, "latest_charge", None)
            charge_id = charge if isinstance(charge, str) else getattr(charge, "id", "") or charge_id
            bt = getattr(charge, "balance_transaction", None) if charge and not isinstance(charge, str) else None
            available_on = _unix_date(getattr(bt, "available_on", None)) or available_on
        if intent_id and not payment.stripe_payment_intent_id:
            payment.stripe_payment_intent_id = intent_id
    except Exception:
        payment.stripe_settlement_checked_at = timezone.now()
        if not payment.stripe_bank_status:
            payment.stripe_bank_status = "unknown"
        payment.save(update_fields=["stripe_bank_status", "stripe_settlement_checked_at"])
        return payment

    payout = None
    if charge_id and payout_map is not None:
        payout = payout_map.get(charge_id)
    status = "waiting_for_bank"
    today = timezone.localdate()
    if payout is not None:
        _apply_payout_cache(payment, payout)
        status = payment.stripe_bank_status or status
        available_on = payment.stripe_bank_date or available_on
    elif payment.stripe_payout_id:
        # Older payouts may fall outside the live Stripe page; keep the cached grouping.
        status = payment.stripe_bank_status or "in_bank"
        available_on = payment.stripe_bank_date or available_on
    elif available_on and available_on > today:
        status = "received_by_stripe"
    payment.stripe_charge_id = charge_id or payment.stripe_charge_id
    payment.stripe_bank_status = status
    payment.stripe_bank_date = available_on
    payment.stripe_settlement_checked_at = timezone.now()
    payment.save(update_fields=SETTLEMENT_SAVE_FIELDS)
    return payment


SETTLEMENT_CACHE_SECONDS = 15 * 60


def _settlement_is_fresh(payment):
    from django.utils import timezone

    checked = getattr(payment, "stripe_settlement_checked_at", None)
    if not checked:
        return False
    return (timezone.now() - checked).total_seconds() < SETTLEMENT_CACHE_SECONDS


def refresh_stripe_settlements(payments):
    payments = list(payments)
    stale = [payment for payment in payments if not _settlement_is_fresh(payment)]
    payout_map = {}
    if stripe_configured() and any(
        payment.stripe_session_id or payment.stripe_payment_intent_id for payment in stale
    ):
        try:
            payout_map = _payout_charge_map(_stripe())
        except Exception:
            payout_map = {}
    for payment in payments:
        if _settlement_is_fresh(payment):
            continue
        try:
            refresh_payment_settlement(payment, payout_map=payout_map)
        except Exception:
            continue
    return payments


def stripe_payout_rows(limit=20):
    if not stripe_configured():
        return []
    stripe = _stripe()
    try:
        payouts = stripe.Payout.list(limit=limit)
    except Exception:
        return []
    rows = []
    for payout in payouts.data:
        amount = Decimal(getattr(payout, "amount", 0) or 0) / Decimal("100")
        status = getattr(payout, "status", "") or "unknown"
        if status == "paid":
            bank = "Paid out to bank"
        elif status == "in_transit":
            bank = "On the way to the bank"
        elif status == "pending":
            bank = "Stripe payout pending"
        else:
            bank = status.replace("_", " ").title()
        rows.append(
            {
                "date": (_unix_date(getattr(payout, "arrival_date", None)) or _unix_date(getattr(payout, "created", None)) or "").isoformat()
                if (_unix_date(getattr(payout, "arrival_date", None)) or _unix_date(getattr(payout, "created", None)))
                else "—",
                "family": "Stripe payout",
                "family_slug": "",
                "family_id": "",
                "child": "—",
                "paid_by": "Stripe → bank",
                "amount": f"{amount:.2f}",
                "method": "Bank payout",
                "status": bank,
                "bank_status": bank,
                "bank_date": (_unix_date(getattr(payout, "arrival_date", None)) or "").isoformat()
                if _unix_date(getattr(payout, "arrival_date", None))
                else "—",
            }
        )
    return rows
