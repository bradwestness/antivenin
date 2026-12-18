# Roadmap

Forward-looking priorities for **Antivenin** in **Now / Next / Later** order.
Shipped items move to [CHANGELOG.md](CHANGELOG.md).

## Now

- Add `antivenin init --vscode` to merge Explorer nesting into existing
  workspace settings. Nest `module.py` under `module.py.v.md` while preserving
  ordinary Python module paths.
- Add opt-in `antivenin init --collapse-verified` to write exact
  `linguist-generated` rules for selected verified modules. Keep application
  adapters, tests, and database code visible in GitHub diffs.
- Add a CI pairing check for every collapsed implementation. Require a matching
  behavior spec and verify each pair. Give a clear failure if the spec is
  removed, even when other specs in the repository still pass.

## Next

- Build and install the Antivenin wheel in a clean environment, then smoke-test
  the CLI and opt-in pytest collector. Add a solver check that reports the Z3
  executable and version.
- Stabilize and pin the published Python profile version. Pin the shared Python
  verdict vectors alongside the frozen Core corpus and run both in CI.
- Support immutable Python module constants. A minimal pair declares
  `MAX_UNITS = 10`, returns `MAX_UNITS` from `limit() -> int`, and specifies
  `Returns result == 10`. The expected verdict is `ok`. Antivenin currently
  rejects the assignment at `capabilities`, so Warehouse uses a private helper.
- Support `from __future__ import annotations` for signatures with supported
  types. A paired `value(x: int) -> int` returning `x` should verify with or
  without that import. [VerifiedMark #47](https://github.com/bradwestness/verifiedmark/issues/47)
- Model bounded `int.from_bytes` calls. Start with a two-byte payload and
  `int.from_bytes(payload, "big")`, with a contract that proves the result
  equals `256 * load_u8(payload, 0) + load_u8(payload, 1)`.
  [VerifiedMark #46](https://github.com/bradwestness/verifiedmark/issues/46)
- Report the exact proof obligation when Z3 times out and allow a configurable
  solver budget. Improve performance on numeric bounds over decoded bytes.
  A minimal pair returns `256 * frame[0] + frame[1]` from `value(frame: bytes)`
  with `Given len(frame) == 2` and `Returns 0 <= result <= 65535`. The expected
  verdict is `ok`. Antivenin currently reaches the solver time limit on the range
  obligation. The telemetry example proves the exact decoding expressions and
  checks the 16-bit values against `struct` in a native test.
- Exercise and document how Django views and CLI entry points validate exact
  built-in types and `Given` clauses before calling a verified core. Expand the
  [Django Polls case study](examples/django-polls/CASE_STUDY.md) to show the
  boundary. If adapters repeat the same checks, add optional Python guards
  that callers invoke explicitly.

## Later

- Add a persistent proof cache keyed by the verifier, solver, profile, and
  checked source and dependency snapshots.
- Expose the VerifiedMark MCP oracle for spec parsing and verification.
- Surface counterexamples inline and provide contract previews in editor hovers.
- Add optional Core coverage and mutation metrics to verification reports.
