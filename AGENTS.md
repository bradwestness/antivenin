# Antivenin

Antivenin is a development tool for ordinary Python applications. The Markdown
contract is authoritative. Analyze the source without importing the module and
reject unsupported behavior explicitly. Keep example execution on the statically
checked source snapshot and preserve native Python argument binding.

- Keep specifications in `*.py.v.md` beside the implementation.
- Emit deterministic `verifiedmark-report/0.2` diagnostics and concrete witnesses.
- Keep production Python files under 500 lines and Ruff complexity at 10 or below.
- Reuse pinned VerifiedMark Core parsing and report validation.
- Keep the draft profile and supported semantics in sync with the README and tests.
- Use focused semantic branches for changes after the initial commit.

## Verification

```bash
uv run python scripts/check_file_sizes.py
uv run ruff format --check
uv run ruff check
uv run pytest -q
uv run antivenin verify examples --json
uv run --group polls python examples/django-polls/manage.py makemigrations --check --dry-run
uv run --group polls python examples/django-polls/manage.py test polls --noinput
```

Use the repository's `review-loop` workflow for nontrivial proof, capability, or
contract changes before opening a pull request.
