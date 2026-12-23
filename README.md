[![Antivenin Logo](https://raw.githubusercontent.com/bradwestness/antivenin/main/assets/icon.png)](https://antivenin.westness.cc/)

# Antivenin · VerifiedMark for Python

Write contracts and examples in Markdown beside an ordinary Python module. Antivenin
checks signatures and verifies the implementation with Z3. An opt-in pytest plugin
collects Markdown examples alongside Python tests.

[Project site](https://antivenin.westness.cc/) · [Wiki](https://github.com/bradwestness/antivenin/wiki)

## Try it

Use Python 3.10 or later and a `z3` executable on `PATH`. Install Antivenin
and its Python dependencies from PyPI:

```bash
python -m pip install antivenin
antivenin doctor
```

Set `ANTIVENIN_Z3` or pass `--z3` to select a specific executable.
Use `antivenin verify --timeout-ms` to change the time budget per solver query.
Use `antivenin verify --cache-dir ~/.cache/antivenin` to reuse proved
obligations from a trusted local directory. Antivenin reruns the examples.

To run the included examples from a checkout, use [uv](https://docs.astral.sh/uv/):

```bash
uv run antivenin doctor
uv run antivenin check examples
uv run antivenin verify examples --json
uv run pytest
```

## Examples

- [Django Polls](examples/django-polls/README.md) puts a verified voting rule
  inside a Django app with sign-in, ballots, and public results. The
  [case study](examples/django-polls/CASE_STUDY.md) shows a bug the Markdown
  examples miss and explains how the database handles overlapping votes.
- [Refund eligibility](examples/refunds/refunds.py.v.md) is a single Python
  module and its companion spec. Its first example leaves `refunded_cents`
  blank to exercise the declared default. The [limit example](examples/refunds/refund_limit.py.v.md)
  uses an optional argument, a private helper, and a named scalar fixture.
- [Lending](examples/lending/README.md) runs deterministic scenarios over
  ordinary injected clock and database callables, then replays a seeded simulation.
- [Warehouse fulfillment](examples/warehouse/README.md) runs a SQLite-backed
  CLI with verified stock accounting and an exhaustive order state machine.
  Its case study includes an oversell witness and a concurrent reservation test.
- [File fixtures](examples/files/header.py.v.md) tests a byte prefix against
  the contents of an adjacent binary file.
- [Binary telemetry](examples/telemetry/README.md) streams a batch of sensor
  readings through a verified frame decoder and reports duplicates and malformed data.
- [CSV calibration](examples/calibration/README.md) verifies binary64 conversion
  and classifies optional sensor readings against channel-specific bands.
- [Webhook delivery](examples/delivery/README.md) exercises virtual HTTP, files,
  receipts, and stdout with executable scenarios and deterministic replay.
- [Transit fare capping](examples/transit_fares/README.md) proves capped fares
  with checked arithmetic, a tariff interface binding, and a closed dependency graph.
- [Quote interfaces](examples/interfaces/) proves a capped quote implementation
  against its own contract and the sibling interface's contract.

For a project that already uses pytest, enable Markdown collection in
`pyproject.toml` after adding Antivenin to its development environment:

```toml
[tool.pytest.ini_options]
addopts = "-p antivenin.pytest_plugin"
```

Run pytest on the directory containing the specs or include it in `testpaths`.
Pytest executes the selected example rows. Run `antivenin verify` to prove the
contracts and run the examples as a combined check.

## Spec-first review

In a Git repository, `antivenin init --vscode` nests paired Python modules
under their specs in the VS Code Explorer. To collapse selected verified files
in GitHub pull requests, give their paths explicitly:

```bash
uv run antivenin init --vscode --collapse-verified examples/refunds/refund_limit.py
uv run antivenin verify --check-pairs examples --json
```

The initializer merges workspace settings and writes exact rules to a managed
block in `.gitattributes`. Remove a rule from that block to expand the file by
default again. `--check-pairs` checks Git's effective attributes and verifies
the matching behavior specs, including pairs outside the requested paths.

## Editor and agent tools

Launch `uv run antivenin lsp` from the workspace root using an editor's stdio
language client. The server shows contract clauses on hover and publishes
diagnostics with counterexamples when a paired file opens or saves.

Launch `uv run antivenin mcp` from the workspace root to use the VerifiedMark
Oracle tools. The server supports the MCP 2025-11-25 stdio handshake and
provides workspace verification, focused SMT proofs, parsing, and an authoring
guide. The Python oracle uses the paired source, declared overflow mode, and
spec seeds. Full verification can produce a verification receipt. A focused
proof provides its own report and diagnostics.

## Coverage and mutation checks

```bash
uv run antivenin verify --coverage --mutation examples/refunds --json
```

Coverage counts conditional bytecode edges exercised by the declared examples,
scenarios, fuzz cases, and simulations. Mutation checks sample up to 16
deterministic edits per standalone pure module. The report counts killed and
surviving mutants after filtering equivalents, with skipped and truncated
counts under `extensions.measurements`. Pass `--min-coverage <PCT>` or
`--min-mutation <PCT>` to enforce minimum completeness thresholds at the
canonical `coverage` and `mutation` pipeline stages.

## Python profile

Antivenin implements [VerifiedMark Core 0.5](https://github.com/bradwestness/verifiedmark/blob/v0.5.0/SPEC.md)
and the frozen [`verifiedmark-python/0.4` profile](https://github.com/bradwestness/verifiedmark/blob/v0.5.0/profiles/python.md)
(pinned to `verifiedmark==0.5.0`). It emits `verifiedmark-report/0.5`
with structured `evidence[]`, `summary.stub_checks` / `summary.unchecked_exports`, source locations,
and concrete inputs on refutation. Unsupported
constructs are verification errors. See [Core conformance status and checks](CONFORMANCE.md).

- Pair `module.py.v.md` with `module.py`. Use plain top-level Python functions
  and declare the exported signatures. Plain functions also serve as helpers.
  Declare pure functions with
  `` - Only: `pure` `` under `## Permissions`.
- Verified functions can read module-level scalar literals such as `MAX_UNITS = 10`.
  Supported signatures also work with `from __future__ import annotations`.
- Use `int.from_bytes(payload, "big")` or `"little"` with a proved payload
  length of at most eight bytes. `signed=True` and `signed=False` select the
  ordinary Python interpretation.
- Match the Python signature, including positional-only and keyword-only markers
  and literal defaults. The proof assumes exact built-in `int`, `bool`, `str`, and
  `bytes` inputs. A return or parameter can also be `int | None` or
  `bool | None`. An explicit `is None` or `is not None` check can guard a
  later operand of `and` or `or`, as in `status is None or status >= 500`.
  Boundary validation remains the caller's responsibility.
- Use `i32` or `i64` in Markdown and `Annotated[int, "i32"]` or
  `Annotated[int, "i64"]` in Python for signed integer boundaries. Ordinary
  `int` is unbounded by default and uses a signed 64-bit boundary under explicit
  `checked` or `bv` limits. Python `float` maps to Core `f64`.
- Pair `## Invariants` with frozen dataclasses. The verifier assumes the
  invariant on entry and proves it for each returned record.
- Use Core `Given`, `Returns`, and `When ... returns` clauses over supported
  expressions. A proof assumes `Given` and rejects inconsistent preconditions.
- Use one Markdown table per function with a column for each parameter and a
  `returns` column. A blank input cell omits a defaulted argument. Scalar
  `Case` blocks, named scalar constants, typed text and binary file fixtures,
  and deterministic integer, bytes, ASCII, and buffer fuzz generators work.
- Use isolated deterministic scenarios for functions with the clock,
  database, filesystem, HTTP, RNG, and stdout ports. Simulations sweep seeds and
  replay the first seed. Reports
  distinguish exercised scenarios from formal proofs. Standalone pure
  `## Tests` suites can assert native success and match an expected failure by
  stage and diagnostic text.
- Use `_package.py.v.md` for inherited directory permissions. An enclosed spec
  can narrow its parent ceiling. Use `## Implements` for interface refinement,
  `## Bindings` for defaults, and `## Imports` for checked dependencies.

See [CONTRIBUTING.md](CONTRIBUTING.md) for verification commands.
