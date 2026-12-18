from .discounts import CappedDiscount


def subtotal(cents: int) -> int:
    return cents - CappedDiscount(10).discount(cents)
