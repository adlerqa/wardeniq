from fastapi import APIRouter, Depends

from shop.auth import current_user, is_customer
from shop.errors import api_error

router = APIRouter()
MAX_SAVED_CARDS = 5
CARDS = {}


def _customer_only(user):
    if not is_customer(user):
        api_error(403, "forbidden", "Sign in to use saved cards.")


@router.get("/api/v2/customers/me/cards")
def list_cards(user=Depends(current_user)):
    _customer_only(user)
    return {"cards": CARDS.get(user["id"], [])}


@router.post("/api/v2/customers/me/cards", status_code=201)
def save_card(body: dict, user=Depends(current_user)):
    _customer_only(user)
    cards = CARDS.setdefault(user["id"], [])
    if len(cards) >= MAX_SAVED_CARDS:
        api_error(409, "card_limit_reached", "You have reached the limit of saved cards. Remove one to add another.")
    card = {"card_id": f"card_{len(cards) + 1}", "brand": "visa", "last4": "4242", "expired": False}
    cards.append(card)
    return card


@router.delete("/api/v2/customers/me/cards/{card_id}", status_code=204)
def remove_card(card_id: str, user=Depends(current_user)):
    _customer_only(user)
    cards = CARDS.get(user["id"], [])
    match = next((c for c in cards if c["card_id"] == card_id), None)
    if match is None:
        api_error(404, "card_not_found", "We could not find this card.")
    cards.remove(match)
