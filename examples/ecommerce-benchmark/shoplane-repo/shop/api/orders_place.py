from datetime import datetime, timezone

from fastapi import APIRouter, Depends, Header, HTTPException

from shop import stock
from shop.auth import current_user
from shop.payments import charge_and_create_order

router = APIRouter()


@router.post("/api/v2/orders", status_code=201)
def place_order(body: dict, idempotency_key: str = Header(None), user=Depends(current_user)):
    if not idempotency_key:
        raise HTTPException(400, {"error": "idempotency_key_missing",
                                  "message": "Send an Idempotency-Key header."})
    reservation = stock.find_reservation(body.get("reservation_id"))
    if reservation is None or reservation.expires_at < datetime.now(timezone.utc):
        raise HTTPException(409, {"error": "reservation_expired",
                                  "message": "Your items are no longer reserved. Please check your cart."})
    return charge_and_create_order(user, reservation, body, idempotency_key)
