def total(prices: list[float], coupon: float = 0.0) -> float:
    """Sum of the prices with a percentage coupon applied."""
    subtotal = sum(prices)
    return round(subtotal * (1 - coupon / 100), 2)
