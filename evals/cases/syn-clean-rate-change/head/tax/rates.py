VAT = 0.22


def with_vat(net: float) -> float:
    return round(net * (1 + VAT), 2)
