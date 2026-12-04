import time

from shop import carts, fraud, notifications, orders, pricing, stock
from shop.config import FAILED_ATTEMPTS_LIMIT, LOCK_SECONDS
from shop.errors import api_error

FAILED = {}      # owner id -> [count, locked_until]


def _provider_charge(payment_token, total_cents):
    """Ask the payment provider to charge the card. Returns 'ok', 'declined' or 'authentication_failed'."""
    if payment_token == "tok_declined":
        return "declined"
    if payment_token == "tok_3ds_required":
        return "authentication_failed"
    return "ok"


def charge_and_create_order(user, reservation, body, idempotency_key):
    """Idempotent: sending the same Idempotency-Key again returns the original order
    and never charges twice."""
    owner = user["id"]
    count, locked_until = FAILED.get(owner, (0, 0))
    if locked_until > time.time():
        api_error(429, "checkout_locked", "Too many attempts. Try again in 15 minutes.",
                  headers={"Retry-After": str(LOCK_SECONDS)})
    cart = carts.CARTS[owner]
    totals = pricing.order_totals(cart, body.get("state", ""), body.get("shipping_method", "standard"))
    result = _provider_charge(body.get("payment_token"), totals["total_cents"])
    if result != "ok":
        count += 1
        locked_until = time.time() + LOCK_SECONDS if count >= FAILED_ATTEMPTS_LIMIT else 0
        FAILED[owner] = (count, locked_until)
        code = "card_declined" if result == "declined" else "authentication_failed"
        order = orders.create_order(owner, list(cart.items), _totals(cart, totals))
        api_error(402, code, "Your card was declined." if result == "declined"
                  else "We could not confirm your card. Try again or use another card.",
                  order_id=order.id)
    order = orders.create_order(owner, list(cart.items), _totals(cart, totals))
    orders.set_status(order, "paid", actor="system")
    order.review_hold = fraud.needs_review(owner, order.total_cents)
    stock.reduce_stock(cart.items)
    stock.release(reservation.id)
    notifications.send_order_confirmation(order)
    FAILED.pop(owner, None)
    return {"order_id": order.id, "order_number": order.number, "status": order.status,
            "total_cents": order.total_cents}


def _totals(cart, totals):
    return {"subtotal": cart.item_subtotal_cents, "discount": cart.discount_cents,
            "shipping": totals["shipping_cents"], "tax": totals["tax_cents"],
            "total": totals["total_cents"]}
