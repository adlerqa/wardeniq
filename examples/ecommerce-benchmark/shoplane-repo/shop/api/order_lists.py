from fastapi import APIRouter, Depends

from shop import orders
from shop.auth import current_user
from shop.errors import api_error

router = APIRouter()


@router.get("/api/v2/orders")
def list_orders(limit: int = 20, cursor: str = "", user=Depends(current_user)):
    if limit < 1 or limit > 100:
        api_error(422, "limit_out_of_range", "The limit must be between 1 and 100.")
    mine = [o for o in orders.ORDERS.values() if o.owner == user["id"]]
    mine.sort(key=lambda o: o.id, reverse=True)
    start = int(cursor[2:]) if cursor.startswith("c_") else 0
    page = mine[start:start + limit]
    next_cursor = f"c_{start + limit}" if start + limit < len(mine) else None
    return {"orders": [{"order_id": o.id, "order_number": o.number, "status": o.status} for o in page],
            "next_cursor": next_cursor}


@router.get("/api/v2/orders/{order_id}/tracking")
def tracking(order_id: str, user=Depends(current_user)):
    order = orders.load_order_for(user, order_id)
    if order.status not in ("shipped", "delivered"):
        api_error(409, "not_shipped", "Your tracking number will be shown after your order ships.")
    return {"carrier": "ExampleCarrier", "tracking_number": "1Z999"}
