"""Apply one trip to a running fare balance."""

from . import standard_tariff as tariff


def add_trip(spent: int, zones: int, *, cap: int = 650) -> int:
    charge = tariff.price(zones)
    total = spent + charge
    return total if total <= cap else cap
