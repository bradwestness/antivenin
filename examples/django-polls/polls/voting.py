"""Translate Django inputs and persist one ballot per account."""

from datetime import datetime, timedelta, timezone
from enum import Enum, auto

from django.db import IntegrityError, transaction

from .eligibility import can_cast_ballot
from .models import Ballot, Choice, Poll

EPOCH = datetime(1970, 1, 1, tzinfo=timezone.utc)
MICROSECOND = timedelta(microseconds=1)


class VoteOutcome(Enum):
    RECORDED = auto()
    ALREADY_VOTED = auto()
    OUTSIDE_WINDOW = auto()


def to_ticks(instant: datetime) -> int:
    return (instant - EPOCH) // MICROSECOND


def voting_allowed(poll: Poll, *, at: datetime, already_voted: bool = False) -> bool:
    return can_cast_ballot(
        to_ticks(poll.opens_at),
        to_ticks(poll.closes_at),
        now=to_ticks(at),
        already_voted=already_voted,
    )


def poll_status(poll: Poll, *, at: datetime) -> str:
    if at < poll.opens_at:
        return "Upcoming"
    return "Open" if voting_allowed(poll, at=at) else "Closed"


def has_voted(poll: Poll, *, voter_id: int) -> bool:
    return Ballot.objects.filter(poll=poll, voter_id=voter_id).exists()


def cast_ballot(poll: Poll, choice: Choice, *, voter_id: int, at: datetime) -> VoteOutcome:
    if choice.poll_id != poll.pk:
        raise ValueError("Choice must belong to the poll.")

    voted = has_voted(poll, voter_id=voter_id)
    if not voting_allowed(poll, at=at, already_voted=voted):
        return VoteOutcome.ALREADY_VOTED if voted else VoteOutcome.OUTSIDE_WINDOW

    try:
        with transaction.atomic():
            Ballot.objects.create(poll=poll, choice=choice, voter_id=voter_id)
    except IntegrityError:
        if has_voted(poll, voter_id=voter_id):
            return VoteOutcome.ALREADY_VOTED
        raise
    return VoteOutcome.RECORDED
