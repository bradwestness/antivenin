"""The voting policy used by the Django app."""


def can_cast_ballot(
    opens_at: int, closes_at: int, *, now: int, already_voted: bool = False
) -> bool:
    return opens_at <= now < closes_at and not already_voted
