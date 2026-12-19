# VerifiedMark Core 0.2 conformance

Antivenin implements the mandatory `verifiedmark-core/0.2` rules for the frozen
[`verifiedmark-python/0.1` profile](https://github.com/bradwestness/verifiedmark/blob/v0.2.4/profiles/python.md),
pinned to VerifiedMark [`v0.2.4`](https://github.com/bradwestness/verifiedmark/tree/v0.2.4)
(`a025b2b819ebeb2fa2d747ce01bcbe3bc9378dea` / `a025b2b8`, PyPI `verifiedmark==0.2.4`).
Its CLI emits `verifiedmark-report/0.2` with
`extensions.core_conformance = "complete"` and passes all 15/15 Python verdict
vectors (`conformance/python-verdicts.json`) plus the default and `--wide`
shared execution checks.
[VerifiedMark Core 0.2](https://github.com/bradwestness/verifiedmark/blob/v0.2.4/SPEC.md)

## Known scope boundaries

- **Cross-profile foreign imports:** Attested `.wasm.v.md`/`.trn.v.md` specs
  with a receipt attesting the sibling `.wasm` artifact via
  `extensions.artifact_digests` (`sha256:` or `blake3:`) execute natively via
  Antivenin's zero-dependency WebAssembly 1.0 runtime over portable `bool`,
  `i32`, and `i64` exports across examples, scenarios, fuzzing, sequences, and
  simulations. Non-Wasm foreign profiles (`.rs.v.md`, `.cs.v.md`, `.go.v.md`,
  `.ts.v.md`) and `.wasm.v.md`/`.trn.v.md` specs without an attested `.wasm`
  binary remain proof-only assume-guarantee contract models.
- **Optional `coverage` and `mutation` stages:** Opt-in `--coverage` and
  `--mutation` report `summary.branch_coverage` and
  `summary.mutation_completeness`, and `--min-coverage <PCT>` /
  `--min-mutation <PCT>` enforce canonical `coverage` and `mutation` failure
  gates with typed witnesses per `SPEC.md` §12 and `ORACLE.md` §1.3 #4.

## Checks

Run the release-pinned `v0.2.4` structural corpus, report fixtures, and 15/15
Python verdict vectors against the reference parser and Antivenin:

```bash
uv run python scripts/check_conformance.py /path/to/verifiedmark-v0.2.4 --require-full
python /path/to/verifiedmark-v0.2.4/scripts/check-shared-execution.py python antivenin verify --json
python /path/to/verifiedmark-v0.2.4/scripts/check-shared-execution.py --wide python antivenin verify --json
```

The audit checks the frozen `verifiedmark-core/0.2` document and report
fixtures, executes all 15/15 `verifiedmark-python/0.1` verdict vectors, and
runs the local Python conformance corpus. CI runs the audit with
`--require-full` alongside both default and `--wide` shared execution checks on
Python 3.10 and 3.14, pinned to VerifiedMark `v0.2.4` (`a025b2b8`).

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
| §10, composition | Module and named-type interface refinement with contract-based modular abstraction, module and class bindings, transitive local imports, shared record invariants, capability forwarding, digest-checked Rust, .NET, WASM (`.wasm.v.md`/`.trn.v.md`), Go, and TypeScript spec imports via `--attestations` receipt bundles or sibling `.verified.json` sidecars, and native execution of digest-attested import-free `.wasm` binaries over portable `bool`/`i32`/`i64` exports |
| §11–12, tests and reports | Native Boolean and unit suites, consistent `## Expect Failure` across `## Tests` and `## Behavior` (rejecting inconclusive solver outcomes), opt-in `--min-coverage` / `--min-mutation` enforcement gates with canonical `coverage` / `mutation` diagnostics and witnesses, typed counterexamples and replay witnesses |

The frozen report and Markdown fixtures establish parser and schema parity.
Executable fixtures exercise actual Python functions and checker behavior. The
foreign import corpus includes an attestation produced by Plimsoll, and
`antivenin verify --attestations <FILE>` accepts orchestrator receipt bundles
alongside sibling `<spec>.verified.json` sidecars for any conforming verifier
emitting a passing `verifiedmark-report/0.2` receipt. When a `.wasm.v.md` or
`.trn.v.md` receipt includes `extensions.artifact_digests` for the sibling
`.wasm` binary, Antivenin verifies the artifact digest at `dependencies` and
executes its exported `bool`/`i32`/`i64` functions natively; other foreign
profiles provide proof-only assume-guarantee contract models over portable Core
types.

Verified source uses the typed Python subset described in the profile.
Unsupported Python constructs fail closed. The profile defines ordinary Python
imports for verified local calls.
