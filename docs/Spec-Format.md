# Spec format

Put a `module.py.v.md` beside its matching `module.py`. A behavior heading uses
the Python signature, including annotations, defaults, and positional-only or
keyword-only markers. Each public function has a heading. Underscore-prefixed
helpers can be called from verified functions.

## A voting contract

The [Django Polls spec](https://github.com/bradwestness/antivenin/blob/main/examples/django-polls/polls/eligibility.py.v.md)
declares one pure function with an inclusive opening time and an exclusive
closing time.

```markdown
# Ballot eligibility

## Permissions

- Only: `pure`

## Behavior

### `can_cast_ballot(opens_at: int, closes_at: int, *, now: int, already_voted: bool = False) -> bool`

- Given `opens_at < closes_at`
- Returns `result == (opens_at <= now and now < closes_at and not already_voted)`

| opens_at | closes_at | now | already_voted | returns |
| --- | --- | --- | --- | --- |
| 100 | 200 | 100 | | true |
| 100 | 200 | 200 | false | false |
```

`Given` constrains the inputs to the proof. `Returns` must hold for every
admitted input. Use `When … returns` to state conditional guarantees. In a
table, a blank input cell invokes the Python default. Write `None` explicitly
when you want to pass it to a nullable parameter.

## Check the pair

```bash
uv run antivenin verify examples/django-polls --json
```

A refutation reports the failed claim and its witness. For a project that uses
pytest, add `-p antivenin.pytest_plugin` to `addopts` under
`[tool.pytest.ini_options]` to collect Markdown example rows. Use
`antivenin verify` to run both the proofs and examples.

Antivenin implements the released `verifiedmark-python/0.1` profile and the
mandatory VerifiedMark Core 0.2.0 rules. See the [Core conformance audit](https://github.com/bradwestness/antivenin/blob/main/CONFORMANCE.md).
