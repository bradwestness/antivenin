Welcome to the Antivenin wiki!

**Antivenin** (`v0.4.0`) verifies ordinary typed Python modules against adjacent
[VerifiedMark](https://verifiedmark.westness.cc/) (`*.py.v.md`) contracts using
Z3, with zero decorators or runtime Antivenin imports in application code. It
implements the frozen [`verifiedmark-python/0.2`](https://github.com/bradwestness/verifiedmark/blob/v0.3.0/profiles/python.md)
profile on [VerifiedMark Core 0.3](https://github.com/bradwestness/verifiedmark/blob/v0.3.0/SPEC.md)
(pinned to `verifiedmark==0.3.0`), emits `verifiedmark-report/0.3` with
structured `evidence[]`, and passes all 15/15 Python verdict vectors plus the
default, `--wide`, and `--probe-03` shared execution checks.

## Quick start

Use Python 3.10 or later and a `z3` executable on your `PATH` (or select a
specific solver binary with `ANTIVENIN_Z3` or `--z3`). Run Antivenin directly
from [PyPI](https://pypi.org/project/antivenin/) with
[uvx](https://docs.astral.sh/uv/) or install it into your environment:

```bash
# Run directly from PyPI without installing
uvx antivenin verify ./src

# Or install Antivenin v0.4.0 from PyPI
pip install antivenin
antivenin doctor
antivenin verify ./src --json
```

To collect Markdown example rows alongside normal unit tests in pytest, install
with pytest (`pip install "antivenin[pytest]"`) and enable the plugin in
`pyproject.toml`:

```toml
[tool.pytest.ini_options]
addopts = "-p antivenin.pytest_plugin"
```

To run the repository's example suite from a local checkout:

```bash
git clone https://github.com/bradwestness/antivenin
cd antivenin
uv run antivenin verify examples --json
```

## Editor, review, and agent tools

- `antivenin init --vscode` nests paired `*.py` files under `*.py.v.md` in VS
  Code and can optionally collapse verified files in GitHub pull requests via
  `--collapse-verified`.
- `antivenin lsp` provides contract hovers and live verification diagnostics
  with counterexamples over stdio LSP.
- `antivenin mcp` exposes the VerifiedMark MCP Oracle tools (`ORACLE.md`) for
  AI coding agents.

## Documentation

- [Spec format (`verifiedmark-python/0.2`)](Spec-Format) covers native Python
  signatures, integer widths, dataclass invariants, capability ports, Mermaid
  diagrams, local composition, and pytest integration.
- [Django Polls case study](Django-Polls) shows how a verified voting policy
  works alongside a database uniqueness constraint.
- [Canonical Python profile (`profiles/python.md`)](https://github.com/bradwestness/verifiedmark/blob/v0.3.0/profiles/python.md)
  is the normative upstream specification for `verifiedmark-python/0.2`.
- [Conformance status (`v0.3.0`)](https://github.com/bradwestness/antivenin/blob/main/CONFORMANCE.md)
  details Core 0.3 compliance, 15/15 verdict vectors, and shared execution checks.
- [PyPI package (`antivenin`)](https://pypi.org/project/antivenin/) and
  [Project site](https://antivenin.westness.cc/).
