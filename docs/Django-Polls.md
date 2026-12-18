# Django Polls case study

Antivenin's Django example uses familiar poll questions and choices to verify
when a signed-in user may cast a ballot. A pure function checks the time window
and prior-vote flag. A database uniqueness constraint on `(poll, voter)`
prevents duplicate ballots when two requests overlap.

## Run the checks

From the repository root, run the contract proof and the Django tests.

```bash
uv run antivenin verify examples/django-polls --json
uv run --group polls python examples/django-polls/manage.py test polls --noinput
```

The case study shows a mutation that makes a repeat voter eligible at the
opening instant. All seven Markdown examples still pass. Z3 finds the repeat
voter at the exact boundary, and a separate Django test exercises concurrent
requests against the database.

- [Full case study](https://github.com/bradwestness/antivenin/blob/main/examples/django-polls/CASE_STUDY.md)
- [Run the Django app](https://github.com/bradwestness/antivenin/tree/main/examples/django-polls#run-the-app)
- [Read the voting contract](https://github.com/bradwestness/antivenin/blob/main/examples/django-polls/polls/eligibility.py.v.md)
