from fastapi import APIRouter, Depends

from shop import carts, catalog
from shop.errors import api_error

router = APIRouter()

MESSAGES = {
    "cart_full": "Your cart can hold up to 20 different items.",
    "quantity_limit_exceeded": "You can buy up to 10 of each item.",
}


def _view(cart):
    return {"items": [{"sku": i.sku, "quantity": i.quantity, "unit_price_cents": i.unit_price_cents,
                       "line_total_cents": i.line_total_cents} for i in cart.items],
            "item_subtotal_cents": cart.item_subtotal_cents, "discount_cents": cart.discount_cents,
            "total_cents": cart.total_cents, "coupon": cart.coupon}


@router.get("/api/v2/cart")
def read_cart(cart=Depends(carts.current_cart)):
    return _view(cart)


@router.post("/api/v2/cart/items", status_code=201)
def add_to_cart(body: dict, cart=Depends(carts.current_cart)):
    sku = body.get("sku")
    if not catalog.exists(sku):
        api_error(404, "sku_not_found", "We could not find this item.")
    code = carts.add_item(cart, sku, int(body.get("quantity", 1)))
    if code == "cart_full":
        api_error(409, code, MESSAGES[code])
    if code:
        api_error(422, code, MESSAGES[code])
    return _view(cart)


@router.patch("/api/v2/cart/items/{sku}")
def change_quantity(sku: str, body: dict, cart=Depends(carts.current_cart)):
    code = carts.set_quantity(cart, sku, int(body.get("quantity", 1)))
    if code == "sku_not_found":
        api_error(404, code, "We could not find this item.")
    if code:
        api_error(422, code, MESSAGES[code])
    return _view(cart)


@router.delete("/api/v2/cart/items/{sku}", status_code=204)
def remove_from_cart(sku: str, cart=Depends(carts.current_cart)):
    item = cart.find(sku)
    if item is None:
        api_error(404, "sku_not_found", "We could not find this item.")
    cart.items.remove(item)
