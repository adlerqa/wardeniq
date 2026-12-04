from fastapi import APIRouter, Depends, HTTPException

from shop.orders import find_order
from shop.auth import current_user

router = APIRouter()


@router.get("/api/v2/orders/{order_id}")
def get_order(order_id: str, user=Depends(current_user)):
    order = find_order(order_id)
    if order is None:
        raise HTTPException(404, {"error": "order_not_found",
                                  "message": "We could not find this order."})
    return {"order_id": order.id, "order_number": order.number, "status": order.status,
            "items": order.items, "subtotal": order.subtotal, "discount": order.discount,
            "shipping": order.shipping, "tax": order.tax, "total": order.total}
