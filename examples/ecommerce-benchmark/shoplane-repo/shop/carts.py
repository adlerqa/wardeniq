from fastapi import Depends

from shop import catalog
from shop.auth import current_user
from shop.config import MAX_LINE_ITEMS, MAX_QUANTITY

CARTS = {}


class LineItem:
    def __init__(self, sku, quantity):
        self.sku = sku
        self.quantity = quantity

    @property
    def unit_price_cents(self):
        return catalog.price_of(self.sku)

    @property
    def line_total_cents(self):
        return self.unit_price_cents * self.quantity


class Cart:
    def __init__(self, owner):
        self.owner = owner
        self.items = []
        self.coupon = None
        self.discount_cents = 0

    @property
    def item_subtotal_cents(self):
        return sum(i.line_total_cents for i in self.items)

    @property
    def total_cents(self):
        return self.item_subtotal_cents - self.discount_cents

    def find(self, sku):
        return next((i for i in self.items if i.sku == sku), None)


def current_cart(user=Depends(current_user)):
    return CARTS.setdefault(user["id"], Cart(user["id"]))


def add_item(cart, sku, quantity):
    """Add to the cart. Returns None when fine, or an error code."""
    existing = cart.find(sku)
    if existing is None and len(cart.items) >= MAX_LINE_ITEMS:
        return "cart_full"
    new_quantity = quantity + (existing.quantity if existing else 0)
    if new_quantity > MAX_QUANTITY:
        return "quantity_limit_exceeded"
    if existing:
        existing.quantity = new_quantity
    else:
        cart.items.append(LineItem(sku, quantity))
    return None


def set_quantity(cart, sku, quantity):
    item = cart.find(sku)
    if item is None:
        return "sku_not_found"
    if quantity > MAX_QUANTITY:
        return "quantity_limit_exceeded"
    if quantity == 0:
        cart.items.remove(item)
    else:
        item.quantity = quantity
    return None


def merge_guest_cart(customer_cart, guest_cart):
    """Merge a guest cart into the signed-in customer's cart."""
    dropped = 0
    for item in guest_cart.items:
        existing = customer_cart.find(item.sku)
        if existing:
            existing.quantity = min(existing.quantity + item.quantity, MAX_QUANTITY)
        elif len(customer_cart.items) < MAX_LINE_ITEMS:
            customer_cart.items.append(LineItem(item.sku, item.quantity))
        else:
            dropped += 1
    return dropped
