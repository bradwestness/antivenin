# VerifiedMark 0.2.0 conformance

Antivenin implements the mandatory VerifiedMark Core 0.2.0 rules for the released
[`verifiedmark-python/0.1` profile](https://github.com/bradwestness/verifiedmark/blob/v0.2.1/profiles/python.md).
Its CLI emits `verifiedmark-report/0.2` with
`extensions.core_conformance = "complete"`. Coverage and mutation testing are
optional Core features. [VerifiedMark Core 0.2.0](https://github.com/bradwestness/verifiedmark/blob/v0.2.0/SPEC.md)

## Checks

Run the release-pinned structural and report corpus against the reference parser.
Use the released Python profile's verdict vectors to check Antivenin's
implementation.

```bash
uv run python scripts/check_conformance.py /path/to/verifiedmark-v0.2.0
uv run python scripts/check_conformance.py /path/to/verifiedmark-v0.2.0 --python-vectors /path/to/verifiedmark-v0.2.2
python /path/to/verifiedmark-v0.2.2/scripts/check-shared-execution.py python antivenin verify --json
uv run python scripts/check_conformance.py /path/to/verifiedmark-v0.2.0 --require-full
```

The audit checks the frozen Core document and report fixtures and runs the local
Python conformance corpus. The second command also checks the verdict vectors
from the released profile. CI runs the audit with `--require-full` on Python
3.10 and 3.14, with separate tags for the frozen Core corpus and the Python
verdict vectors.

The filesystem regression checks that a bounded alphanumeric key admits a
confined read on Z3 4.13.3. It also checks replay of a read and requires proof
failures with witnesses for unsafe inputs and derived paths.
[Filesystem proofs](tests/test_filesystem_proofs.py)

CI also proves Antivenin's own [overflow-limit policy](src/antivenin/overflow_policy.py.v.md),
which it uses for directory ceilings, imports, interface refinement, and
bindings. Pytest runs all nine combinations of the three supported modes.

```bash
uv run antivenin verify src/antivenin
```

## Executable coverage

| Core sections | What the Python corpus exercises |
| --- | --- |
| §2–4, structure and permissions | Release-pinned parser and report schema, Python source pairing, monotonic directory ceilings, and explicitly typed capability ports |
| §5–7, types and proof | Checked, unbounded, and bit-vector arithmetic, binary64 operations, string and byte predicates, bounded quantifiers, checked indexing, and invariants on frozen records and wrapped values |
| §8, executable acceptance tests | Typed table, Case, and file fixtures, all four standard fuzz generators, virtual database, filesystem, HTTP, clock, RNG and stdout, plus seeded simulation and replay |
| §9, diagrams | Exhaustive Mermaid state machines, participant-aware sequence calls and stdout assertions across local and imported modules, and closed-world capability-labelled dependency topology |
| §10, composition | Module and named-type interface refinement with contract-based modular abstraction, module and class bindings, transitive local imports, shared record invariants, capability forwarding, and digest-checked Rust, .NET, WASM (`.wasm.v.md`/`.trn.v.md`), Go, and TypeScript spec imports via `--attestations` receipt bundles or sibling `.verified.json` sidecars |
| §11–12, tests and reports | Native Boolean and unit suites, consistent `## Expect Failure` across `## Tests` and `## Behavior` (rejecting inconclusive solver outcomes), typed counterexamples and replay witnesses |

The frozen report and Markdown fixtures establish parser and schema parity.
Executable fixtures exercise actual Python functions and checker behavior. The
foreign import corpus includes an attestation produced by Plimsoll, and
`antivenin verify --attestations <FILE>` accepts orchestrator receipt bundles
alongside sibling `<spec>.verified.json` sidecars for any conforming verifier
emitting a passing `verifiedmark-report/0.2` receipt. Attested foreign specs
provide proof-only assume-guarantee contract models over portable Core types;
executing an imported foreign function requires a profile ABI for that function.

Verified source uses the typed Python subset described in the profile.
Unsupported Python constructs fail closed. The profile defines ordinary Python
imports for verified local calls.
