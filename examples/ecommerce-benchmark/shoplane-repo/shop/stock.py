import uuid

STOCK = {"LAMP-01": 50, "RUG-02": 50, "PHONE-03": 3, "SALE-04": 20, "CLR-05": 20}
RESERVATIONS = {}


class Reservation:
    def __init__(self, items, expires_at):
        self.id = "rsv_" + uuid.uuid4().hex[:8]
        self.items = items
        self.expires_at = expires_at


def available(sku):
    held = sum(i.quantity for r in RESERVATIONS.values() for i in r.items if i.sku == sku)
    return STOCK.get(sku, 0) - held


def hold(items, expires_at):
    reservation = Reservation(list(items), expires_at)
    RESERVATIONS[reservation.id] = reservation
    return reservation


def find_reservation(reservation_id):
    return RESERVATIONS.get(reservation_id)


def release(reservation_id):
    RESERVATIONS.pop(reservation_id, None)


def reduce_stock(items):
    for item in items:
        STOCK[item.sku] = STOCK.get(item.sku, 0) - item.quantity
