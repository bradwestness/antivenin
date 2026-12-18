"""Compare the arithmetic modes allowed by a VerifiedMark limit."""


def narrower_overflow(parent: str, child: str) -> bool:
    return parent == "unbounded" or parent == child
