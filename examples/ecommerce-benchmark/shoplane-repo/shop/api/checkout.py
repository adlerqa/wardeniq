from fastapi import APIRouter, Depends

from shop import addresses, carts, pricing
from shop.errors import api_error

router = APIRouter()


@router.get("/api/v2/checkout/shipping-options")
def shipping_options(zip: str, po_box: bool = False, cart=Depends(carts.current_cart)):
    if not addresses.ZIP_PATTERN.match(zip):
        api_error(422, "address_invalid", "Enter a ZIP code with 5 digits or 5 digits, a hyphen and 4 digits.")
    options = [{"method": "standard", "price_cents": pricing.shipping_cents("standard", cart.item_subtotal_cents),
                "estimate_days": "5-7"}]
    if not po_box:
        options.append({"method": "express", "price_cents": pricing.shipping_cents("express", cart.item_subtotal_cents),
                        "estimate_days": "2"})
    return {"options": options}


@router.post("/api/v2/checkout/tax-estimate")
def tax_estimate(body: dict, cart=Depends(carts.current_cart)):
    totals = pricing.order_totals(cart, body.get("state", ""), body.get("shipping_method", "standard"))
    return {"tax_cents": totals["tax_cents"], "total_cents": totals["total_cents"]}


@router.post("/api/v2/addresses/validate")
def validate_address(body: dict):
    bad = addresses.validate(body)
    if bad:
        api_error(422, "address_invalid", "The address is not valid.", fields=bad)
    return {"valid": True, "suggestions": []}
