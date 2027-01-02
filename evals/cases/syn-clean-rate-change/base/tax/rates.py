VAT = 0.20


def with_vat(net: float) -> float:
    return round(net * (1 + VAT), 2)
