from dataclasses import dataclass


@dataclass(frozen=True)
class NoDiscount:
    def discount(self, cents: int) -> int:
        return 0


@dataclass(frozen=True)
class CappedDiscount:
    limit: int

    def discount(self, cents: int) -> int:
        return cents if cents <= self.limit else self.limit


def under_cap(cents: int) -> int:
    return CappedDiscount(250).discount(cents)
