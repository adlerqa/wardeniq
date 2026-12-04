from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException

from shop.carts import current_cart
from shop import stock

router = APIRouter()
HOLD_MINUTES = 30


@router.post("/api/v2/checkout/reservations", status_code=201)
def create_reservation(cart=Depends(current_cart)):
    missing = [i.sku for i in cart.items if stock.available(i.sku) < i.quantity]
    if missing:
        raise HTTPException(409, {"error": "out_of_stock", "skus": missing,
                                  "message": "Some items are out of stock."})
    expires_at = datetime.now(timezone.utc) + timedelta(minutes=HOLD_MINUTES)
    reservation = stock.hold(cart.items, expires_at)
    return {"reservation_id": reservation.id, "expires_at": expires_at.isoformat()}
