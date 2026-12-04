import itertools

from shop import audit

ORDERS = {}
_NUMBERS = itertools.count(4821)
TRANSITIONS = {"pending_payment": {"paid", "cancelled"}, "paid": {"packed", "cancelled"},
               "packed": {"shipped", "cancelled"}, "shipped": {"delivered"},
               "delivered": {"refunded"}, "cancelled": {"refunded"}}


class Order:
    def __init__(self, owner, items, totals):
        number = next(_NUMBERS)
        self.id = f"ord_{number}"
        self.number = f"SL-{number:08d}"
        self.owner = owner
        self.items = items
        self.status = "pending_payment"
        self.review_hold = False
        self.delivered_on = None
        self.subtotal = totals["subtotal"]
        self.discount = totals["discount"]
        self.shipping = totals["shipping"]
        self.tax = totals["tax"]
        self.total = totals["total"]

    @property
    def total_cents(self):
        return self.total


def create_order(owner, items, totals):
    order = Order(owner, items, totals)
    ORDERS[order.id] = order
    return order


def find_order(order_id):
    return ORDERS.get(order_id)


def load_order_for(user, order_id):
    """The order of this caller, or an error."""
    from shop.errors import api_error
    order = ORDERS.get(order_id)
    if order is None:
        api_error(404, "order_not_found", "We could not find this order.")
    if order.owner != user["id"]:
        api_error(403, "forbidden", "This order belongs to another customer.")
    return order


def save(order):
    ORDERS[order.id] = order


def set_status(order, new_status, actor):
    """Change the status the allowed way and write the change to the audit log."""
    if new_status not in TRANSITIONS.get(order.status, set()):
        raise ValueError(f"not allowed: {order.status} -> {new_status}")
    audit.record(actor, order.id, order.status, new_status)
    order.status = new_status


def create_return(order, items, reason):
    return {"return_id": f"ret_{order.id}", "status": "requested", "items": items, "reason": reason[:500]}
