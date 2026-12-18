# Antivenin · VerifiedMark for Python

Write contracts and examples in Markdown beside an ordinary Python module. Antivenin
checks signatures and verifies the implementation with Z3. An opt-in pytest plugin
collects Markdown examples alongside Python tests.

## Try it

Use Python 3.10 or later, [uv](https://docs.astral.sh/uv/), and a `z3` executable on
`PATH`. Set `ANTIVENIN_Z3` or pass `--z3` to select a specific executable.

```bash
uv run antivenin check examples
uv run antivenin verify examples --json
uv run pytest
```

The project resolves the VerifiedMark Core dependency from its pinned upstream Git
revision. To run directly against an existing checkout of VerifiedMark v0.2.0 from
this repository root:

```bash
PYTHONPATH=src:../verifiedmark/src python3 -m antivenin verify examples
```

## Examples

- [Django Polls](examples/django-polls/README.md) puts a verified voting rule
  inside a Django app with sign-in, ballots, and public results. The
  [case study](examples/django-polls/CASE_STUDY.md) shows a bug the Markdown
  examples miss and explains how the database handles overlapping votes.
- [Refund eligibility](examples/refunds/refunds.py.v.md) is a single Python
  module and its companion spec. Its first example leaves `refunded_cents`
  blank to exercise the declared default.

For a project that already uses pytest, enable Markdown collection in
`pyproject.toml` after adding Antivenin to its development environment:

```toml
[tool.pytest.ini_options]
addopts = "-p antivenin.pytest_plugin"
```

Run pytest on the directory containing the specs or include it in `testpaths`.
Pytest executes the selected example rows. Run `antivenin verify` to prove the
contracts and run the examples as a combined check.

## Draft Python profile

Antivenin implements an initial subset of [VerifiedMark Core 0.2](https://github.com/bradwestness/verifiedmark/blob/v0.2.0/SPEC.md)
under the draft ID `verifiedmark-python/0.1`. It emits `verifiedmark-report/0.2`
with source locations and concrete inputs on refutation. Unsupported
constructs are verification errors.

- Pair `module.py.v.md` with `module.py`. The module may contain a docstring and
  the plain, top-level functions declared in `## Behavior`. Declare
  `` - Only: `pure` `` under `## Permissions`.
- Match the Python signature, including positional-only and keyword-only markers
  and literal defaults. The proof assumes exact built-in `int` and `bool` inputs.
  Boundary validation remains the caller's responsibility.
- Implement with integer arithmetic (`+`, `-`, `*`), typed comparisons and
  Boolean expressions, local assignments, branches, and returns. The verifier
  checks every return path using unbounded integer arithmetic.
- Use Core `Given`, `Returns`, and `When ... returns` clauses over supported
  expressions. A proof assumes `Given` and rejects inconsistent preconditions.
- Use one Markdown table per function with a column for each parameter and a
  `returns` column. A blank input cell omits a defaulted argument.

See [CONTRIBUTING.md](CONTRIBUTING.md) for verification commands.
