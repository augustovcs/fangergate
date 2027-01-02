from shop.pricing import total


def test_total_applies_coupon_as_percentage():
    assert total([50.0, 50.0], coupon=10) == 90.0


def test_total_without_coupon():
    assert total([1.25, 2.25]) == 3.5
