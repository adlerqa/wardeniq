from datetime import date

from fastapi import APIRouter, Depends, HTTPException

from shop.orders import load_order_for, create_return
from shop.auth import current_user

router = APIRouter()
RETURN_WINDOW_DAYS = 30


@router.post("/api/v2/orders/{order_id}/returns", status_code=201)
def request_return(order_id: str, body: dict, user=Depends(current_user)):
    order = load_order_for(user, order_id)
    days_since_delivery = (date.today() - order.delivered_on).days
    if days_since_delivery > RETURN_WINDOW_DAYS:
        raise HTTPException(422, {"error": "return_window_closed",
                                  "message": "The 30 days to return this order have passed."})
    return create_return(order, body.get("items", []), body.get("reason", ""))
