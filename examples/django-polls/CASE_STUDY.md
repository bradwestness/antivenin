# Case study · A verified voting window in Django

Django's introductory project uses polls to teach models, templates, and the
admin. This example uses the same familiar domain to ask a narrower question.
Exactly when may an account cast a ballot, and what happens if two requests from
that account arrive together? [Django's polls tutorial](https://docs.djangoproject.com/en/5.2/intro/tutorial01/)

## The one-function contract

The voting policy in [`eligibility.py.v.md`](polls/eligibility.py.v.md) has
three obligations. Under the precondition that opening precedes closing, a ballot
is eligible if the current time is at or after opening, strictly before closing,
and the account has yet to vote.

```markdown
- Given `opens_at < closes_at`
- Returns `result == (opens_at <= now and now < closes_at and not already_voted)`
```

The implementation in [`eligibility.py`](polls/eligibility.py) uses keyword-only
inputs, a literal default, and a chained comparison.

```python
def can_cast_ballot(
    opens_at: int, closes_at: int, *, now: int, already_voted: bool = False
) -> bool:
    return opens_at <= now < closes_at and not already_voted
```

## Validate inputs before calling the policy

[`voting.py`](polls/voting.py) converts timezone-aware datetimes to built-in
integer microseconds using exact timedelta arithmetic. `voting_allowed` checks
the built-in Boolean for `already_voted` and verifies that the opening tick
precedes the closing tick. Those checks establish the types and `Given` clause
that the proof assumes, including when a caller passes an unsaved model instance.
The caller supplies the time so tests can exercise both ends of the window.

The view gets its inputs from Django authentication and form validation. Native
tests also call the adapter directly with an unordered window, an integer vote
flag, and a naive datetime to exercise the validation independently of the view.

## What happens when two requests overlap

The [vote handler](polls/views.py) uses the account from Django authentication
and validates the choice against the current poll. The voting service reads
whether that account already has a ballot, calls the verified policy, and tries
to insert an eligible ballot.

The [models](polls/models.py) enforce an ordered voting window and a unique
`(poll, voter)` pair. Two requests can both read that there is no ballot yet.
When both attempt an insert, the database accepts one. The service handles the
losing insert after its atomic block rolls back, then checks for the existing
ballot to distinguish a duplicate vote from an unrelated database error.
[Django constraints](https://docs.djangoproject.com/en/5.2/ref/models/constraints/) ·
[Django transactions](https://docs.djangoproject.com/en/5.2/topics/db/transactions/)

The [Django tests](polls/tests.py) use two database connections to reproduce that
interleaving. Both requests read before either writes, then one commits before
the other attempts the insert using its stale decision. They also exercise the
first and last instants, choice validation, session authentication, CSRF, and
the database constraints directly.

## A bug the examples miss

The seven Markdown examples include a repeat voter inside the window. They
exercise opening and closing with a voter who has yet to vote. Imagine a change
that adds an exception to the repeat-voter check at opening:

```python
return opens_at <= now < closes_at and (not already_voted or now == opens_at)
```

All seven examples still pass. Antivenin asks Z3 whether any input that satisfies
`Given` violates `Returns`. Z3 finds a repeat voter at the exact opening
instant.

```json
{"opens_at": -8, "closes_at": -4, "now": -8, "already_voted": true}
```

The [regression test](../../tests/test_polls_case_study.py) checks the
relationship in the witness so it works with any concrete values the solver
selects. The database constraint still independently protects the stored
ballots.

Both checks run from the repository root.

```bash
uv run antivenin verify examples/django-polls --json
uv run pytest examples/django-polls -q
```

See the [quick start](README.md) for launching the app and running the Django
tests.
