"""A quote limited by a caller-supplied cap."""


def quote(cents: int, *, limit: int) -> int:
    return cents if cents <= limit else limit
