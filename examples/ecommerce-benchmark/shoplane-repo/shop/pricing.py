from shop.config import (EXPRESS_SHIPPING_CENTS, FREE_SHIPPING_FROM_CENTS,
                         STANDARD_SHIPPING_CENTS)

TAX_RATE_PERCENT = {"NY": 8.0, "CA": 7.25, "TX": 6.25, "FL": 6.0}
NO_SALES_TAX = {"DE", "MT", "NH", "OR"}
SHIPPING_TAXABLE = {"NY", "TX"}


def shipping_cents(method, item_subtotal_cents):
    """Price of a shipping method for a cart."""
    if method == "express":
        return EXPRESS_SHIPPING_CENTS
    if item_subtotal_cents >= FREE_SHIPPING_FROM_CENTS:
        return 0
    return STANDARD_SHIPPING_CENTS


def tax_cents(state, taxable_cents):
    """Sales tax for a whole order, rounded half up to the cent."""
    if state in NO_SALES_TAX:
        return 0
    rate = TAX_RATE_PERCENT.get(state, 0.0)
    exact = taxable_cents * rate / 100.0
    return int(exact + 0.5)


def order_totals(cart, state, method):
    shipping = shipping_cents(method, cart.item_subtotal_cents)
    taxable = cart.item_subtotal_cents - cart.discount_cents
    if state in SHIPPING_TAXABLE:
        taxable += shipping
    tax = tax_cents(state, taxable)
    total = cart.item_subtotal_cents - cart.discount_cents + shipping + tax
    return {"shipping_cents": shipping, "tax_cents": tax, "total_cents": total}
