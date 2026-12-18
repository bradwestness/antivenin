# VerifiedMark 0.2.0 conformance

Antivenin's draft Python profile is a **partial implementation** of
`verifiedmark-core/0.2`. Reports use `verifiedmark-report/0.2` and carry
`extensions.core_conformance = "partial"`. Core requires all mandatory rules in
Sections 2–12 for a full conformance claim. Coverage and mutation are optional.
[VerifiedMark Core 0.2.0](https://github.com/bradwestness/verifiedmark/blob/v0.2.0/SPEC.md)

## Checks

Run the release-pinned structural and report corpus against the reference parser.
Use the draft Python vector checkout to check Antivenin's implementation verdicts.

```bash
uv run python scripts/check_conformance.py /path/to/verifiedmark-v0.2.0
uv run python scripts/check_conformance.py /path/to/verifiedmark-v0.2.0 --python-vectors ../verifiedmark
uv run python scripts/check_conformance.py /path/to/verifiedmark-v0.2.0 --require-full
```

The first command checks 33 Core document fixtures and 11 report fixtures in the
frozen release. The second also checks the Python fixture manifest when available,
including negative witnesses and deterministic scenarios. The release gate
`--require-full` exits unsuccessfully while mandatory verifier features remain
open, even if every available fixture has the expected result.

## Required surface

| Core sections | Current executable checks | Remaining work |
| --- | --- | --- |
| §2–4, document structure and permissions | Source pairing, Core parser, monotonic `_package.py.v.md` permissions, source confinement, and explicit clock, database, and RNG ports | Wider host capability and manifest limit support |
| §5–7, contract and proof semantics | Unbounded, checked, and bit-vector integer contracts, signed 32- and 64-bit boundaries, binary64 operations, Booleans, strings, bytes, integer and Boolean optionals, frozen-record invariants, and private helper safety | Enum and wrapped record semantics, remaining host operations and built-ins, resource budgets, and verified calls across module boundaries |
| §8, executable acceptance tests | Example tables, scalar Case blocks, typed text and byte file fixtures, bounded integer and Boolean fuzzing, deterministic clock and integer-key database scenarios, and seeded simulation with replay | Remaining standard generators and property syntax, further scenario hosts and assertions, and fault injection |
| §9–10, diagrams and composition | Closed-world state machines, module and function sequences, standalone interfaces, and SMT refinement of sibling pure modules | Topology, cross-module linking, bindings, and attested federation |
| §11–12, tests and diagnostics | Pure native Boolean and unit tests, expected failures in test specs, witness-bearing reports and schema checks | Full pipeline ordering, expectation and standalone native-test semantics, and cross-profile attestation |

Use the fixture verdicts to establish a specific capability. A successful run
against the structural corpus exercises parsing and report validation only.
