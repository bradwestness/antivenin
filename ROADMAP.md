# Roadmap

Forward-looking priorities for **Antivenin** in **Now / Next / Later** order.
Shipped items move to [CHANGELOG.md](CHANGELOG.md).

## Now

- Stabilize and pin a released Python profile. CI pins the current draft and
  its shared verdict vectors separately from the frozen Core corpus. The
  draft source binding and byte intrinsic proposals are tracked upstream.
  [VerifiedMark #47](https://github.com/bradwestness/verifiedmark/issues/47) ·
  [VerifiedMark #46](https://github.com/bradwestness/verifiedmark/issues/46)
- Enable index-only Antivenin installs once VerifiedMark publishes its frozen
  Core package. [VerifiedMark #49](https://github.com/bradwestness/verifiedmark/issues/49)

## Next

- Report the exact proof obligation when Z3 times out and allow a configurable
  solver budget.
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
