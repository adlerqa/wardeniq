from shop.coupons import Coupon


def test_percent_coupon_takes_ten_percent():
    coupon = Coupon("SAVE10", "percent", 10, None)
    assert coupon.discount_for(10000) == 1000
