from shop.config import FRAUD_REVIEW_FROM_CENTS

SEEN_OWNERS = set()


def needs_review(owner_id, total_cents):
    """First order of an owner above the threshold is marked for review."""
    first_order = owner_id not in SEEN_OWNERS
    SEEN_OWNERS.add(owner_id)
    return first_order and total_cents >= FRAUD_REVIEW_FROM_CENTS
