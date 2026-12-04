from fastapi import APIRouter, Depends, HTTPException

from shop.carts import current_cart
from shop.coupons import find_coupon

router = APIRouter()
MINIMUM_SUBTOTAL_CENTS = 2500


def _error(status, code, message):
    raise HTTPException(status_code=status, detail={"error": code, "message": message})


@router.post("/api/v2/cart/coupon")
def apply_coupon(body: dict, cart=Depends(current_cart)):
    code = str(body.get("code", "")).strip().upper()
    if cart.coupon is not None:
        _error(409, "coupon_already_applied", "Only one code can be used per order.")
    coupon = find_coupon(code)
    if coupon is None or coupon.is_expired():
        _error(422, "coupon_invalid", "This code is not valid.")
    if cart.item_subtotal_cents < MINIMUM_SUBTOTAL_CENTS:
        missing = (MINIMUM_SUBTOTAL_CENTS - cart.item_subtotal_cents) / 100
        _error(422, "coupon_minimum_not_met", f"Add ${missing:.2f} more to use this code.")
    discount = coupon.discount_for(cart.item_subtotal_cents)
    cart.coupon = coupon.code
    cart.discount_cents = discount
    return {"discount": discount / 100, "total": cart.total_cents / 100}
