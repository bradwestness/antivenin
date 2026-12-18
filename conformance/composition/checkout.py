import pricing as gateway


def charge(cents: int) -> int:
    return gateway.total(cents)
