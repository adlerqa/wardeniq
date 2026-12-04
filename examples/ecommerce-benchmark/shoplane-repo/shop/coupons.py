from datetime import date

COUPONS = {}


class Coupon:
    def __init__(self, code, kind, value, expires_on):
        self.code = code
        self.kind = kind
        self.value = value
        self.expires_on = expires_on

    def is_expired(self):
        return self.expires_on < date.today()

    def discount_for(self, subtotal_cents):
        if self.kind == "percent":
            return subtotal_cents * self.value // 100
        return min(self.value, subtotal_cents)


def find_coupon(code):
    return COUPONS.get(code.upper())
