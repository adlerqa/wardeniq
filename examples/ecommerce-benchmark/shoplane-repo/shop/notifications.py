OUTBOX = []


def send_order_confirmation(order):
    """Queue the confirmation email with the order number, the items and the total."""
    OUTBOX.append({"to": order.owner, "subject": f"Your ShopLane order {order.number}",
                   "items": order.items, "total_cents": order.total_cents})


def send_cancel_notice(order):
    OUTBOX.append({"to": order.owner, "subject": "Your order was cancelled",
                   "body": "The refund will arrive in 3 business days."})
