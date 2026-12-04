from fastapi import APIRouter, Depends, HTTPException

from shop.orders import load_order_for, save
from shop.auth import current_user

router = APIRouter()
CANCELLABLE = {"pending_payment", "paid", "packed"}


@router.post("/api/v1/orders/{order_id}/cancel")
def cancel_order_v1(order_id: str, user=Depends(current_user)):
    order = load_order_for(user, order_id)
    if order.status not in CANCELLABLE:
        raise HTTPException(409, {"error": "order_not_cancellable",
                                  "message": "This order can no longer be cancelled."})
    order.status = "cancelled"
    save(order)
    return {"status": order.status}
