# AGENTS.md · Antivenin

Antivenin is a development tool for ordinary Python applications. It implements
the released `verifiedmark-python/0.1` profile on VerifiedMark Core 0.2, verifies
contracts with Z3, and runs Markdown examples through the CLI and pytest.

## Repository layout

- `src/antivenin/` contains the Python profile adapter, source analysis, proof
  engine, CLI, and pytest collector.
- `examples/refunds/` exercises Python signatures and defaulted arguments in a
  small standalone module.
- `examples/django-polls/` is the reference app. The paired eligibility rule
  verifies the voting window. Django tests exercise request handling and the
  database constraint for one ballot per account per poll.
- `tests/` covers the verifier, reports, counterexamples, and pytest collection.
- `docs/` is the source for the GitHub wiki. Edit pages here and update
  `docs/_Sidebar.md` when navigation changes. The wiki publishing workflow
  mirrors this directory from `main`.
- `site/` is the project landing page. The Pages workflow deploys it to
  `https://antivenin.westness.cc`.

## Engineering invariants

- Treat Markdown `Given`, `Returns`, and `When` clauses as authoritative.
  Implementations must satisfy the specified postconditions for every input
  admitted by the spec.
- Analyze source before importing or executing it. Execute examples from the
  same checked source snapshot, and preserve Python's argument binding,
  including parameter kinds and defaults.
- Fail closed with explicit diagnostics for unsupported syntax, effects, and
  proof semantics. A solver timeout or unknown result is a failed verification.
- Reuse the pinned VerifiedMark Core parser and report validator. Emit
  deterministic `verifiedmark-report/0.2` diagnostics and concrete witnesses.
  Use deterministic test inputs and explicit synchronization for race tests.
- Keep production Python files within 500 lines and Ruff complexity at 10 or
  below. Verified application code should import and run like ordinary Python
  with Antivenin installed only for development.

## Spec-first workflow

1. **Write the spec before the Python.** For every new verified module or change
   to its observable behavior, edit the adjacent `<module>.py.v.md` before
   touching `<module>.py`. State the signature, permissions, preconditions, and
   promised behavior. Add examples for boundaries and Python call behavior
   that matters, such as omitting a defaulted keyword argument.
2. **Demonstrate the regression before the fix.** For a behavior fix, run the
   revised spec against the old implementation and confirm the expected failure,
   including the witness when available. If behavior is already specified, keep
   the contract and add a focused reproducer. Changes to the supported Python
   subset start with a minimal paired fixture and an expected verdict before
   changing the verifier.
3. **Verify the implementation.** Run `antivenin verify <spec-or-directory>`
   for the changed pair and run the relevant application tests. Keep proofs
   focused on modeled behavior and exercise framework wiring, request handling,
   persistence, and concurrency with native tests.
4. **Report gaps.** When the current profile cannot express or verify a
   requirement, describe the exact gap and the remaining verification scope in
   the delivery summary. Supplement the proof with a focused native test where
   appropriate and keep the unsupported construct an explicit verifier error.

## Dogfooding and upstream feedback

- When touching pure decision, classification, or validation logic in
  Antivenin, prefer to pair it with a spec where the supported Python subset
  fits. Run the project's own verifier against the pair.
- After a significant feature, parser or proof change, or example-app change,
  exercise the affected behavior through a normal Python call, the CLI, or
  pytest as appropriate. Use Refunds for signature and argument-binding work
  and Django Polls for behavior that crosses the application boundary. For
  verifier soundness changes, show a realistic incorrect implementation that
  the verifier rejects and check its reported stage or witness.
- Include a brief dogfooding note in the delivery summary or PR. State what
  ran, what friction it exposed, and whether the issue belongs to Antivenin,
  the Python profile, or VerifiedMark Core. Capture actionable unresolved
  gaps in `ROADMAP.md` with a minimal reproduction and the expected verdict.
- Prepare portable conformance fixtures for upstream spec issues. Follow
  `../verifiedmark/VERSIONING.md` when proposing Core or profile changes and
  preserve frozen specs and published schemas.

## Review and repository hygiene

- Use focused semantic branches. Run the repository's `review-loop` workflow
  for nontrivial parser, proof, capability, or contract changes before opening
  a pull request.
- Record notable changes under `Unreleased` in `CHANGELOG.md`. Update the
  README, case study, and tests in the same change when their behavior or
  examples are affected. Keep `ROADMAP.md` focused on remaining work.

## Verification

```bash
uv run python scripts/check_file_sizes.py
uv run ruff format --check
uv run ruff check
uv run pytest -q
uv run antivenin verify --check-pairs src/antivenin examples conformance --json
uv run python scripts/check_conformance.py /path/to/verifiedmark-v0.2.0 --python-vectors /path/to/verifiedmark-v0.2.2
uv run --group polls python examples/django-polls/manage.py makemigrations --check --dry-run
uv run --group polls python examples/django-polls/manage.py test polls --noinput
```
