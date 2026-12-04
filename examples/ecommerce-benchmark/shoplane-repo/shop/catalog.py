PRICES_CENTS = {
    "LAMP-01": 4000,
    "RUG-02": 6000,
    "PHONE-03": 30000,
    "SALE-04": 1500,
    "CLR-05": 2000,
}
CLEARANCE = {"CLR-05"}
FINAL_SALE = {"SALE-04"}


def price_of(sku):
    return PRICES_CENTS.get(sku)


def exists(sku):
    return sku in PRICES_CENTS
