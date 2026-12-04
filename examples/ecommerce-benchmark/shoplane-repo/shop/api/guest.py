from datetime import datetime, timedelta, timezone

from fastapi import APIRouter

from shop import orders
from shop.errors import api_error

router = APIRouter()
LINK_HOURS = 24
LINKS = {}      # token -> (order_id, created_at)


@router.get("/api/v2/guest/orders/{lookup_token}")
def guest_lookup(lookup_token: str):
    entry = LINKS.get(lookup_token)
    if entry is None:
        api_error(404, "order_not_found", "We could not find this order.")
    order_id, created_at = entry
    if datetime.now(timezone.utc) - created_at > timedelta(hours=LINK_HOURS):
        api_error(410, "lookup_link_expired", "This link has expired. Create an account or contact support.")
    order = orders.find_order(order_id)
    return {"order_id": order.id, "order_number": order.number, "status": order.status, "total": order.total}
