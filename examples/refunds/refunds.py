"""Refund eligibility rules for captured payments."""


def can_refund(amount_cents: int, *, captured_cents: int, refunded_cents: int = 0) -> bool:
    remaining = captured_cents - refunded_cents
    return 0 < amount_cents <= remaining
