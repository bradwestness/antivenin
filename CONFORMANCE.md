# VerifiedMark Core 0.5 conformance

Antivenin (`v0.6.0`) implements the mandatory `verifiedmark-core/0.5` rules for the frozen
[`verifiedmark-python/0.4` profile](https://github.com/bradwestness/verifiedmark/blob/v0.5.0/profiles/python.md),
pinned in CI to VerifiedMark [`v0.5.0`](https://github.com/bradwestness/verifiedmark/tree/v0.5.0)
(`ae5132446998ae684436a29dc481da227708d18f` / `ae513244`, PyPI `verifiedmark==0.5.0`).
Its CLI emits `verifiedmark-report/0.5` with per-subject `evidence[]`,
`summary.stub_checks`, `summary.unchecked_exports`, and
`extensions.core_conformance = "complete"` (and `verifiedmark-ast/0.5` via MCP
`verifiedmark_parse`), passing all 70/70 Core structural fixtures, 15/15 Python verdict
vectors (`conformance/python-verdicts.json`), and the default, `--wide`,
`--probe-03`, `--probe-04`, and `--probe-05` shared execution checks.
[VerifiedMark Core 0.5](https://github.com/bradwestness/verifiedmark/blob/v0.5.0/SPEC.md)

## Known scope boundaries

- **Cross-profile foreign imports:** Attested `.wasm.v.md`/`.trn.v.md` specs
  with a `verifiedmark-report/0.4` `evidence[]` entry attesting the sibling
  `.wasm` artifact via `artifact.digest` (`sha256:` or `blake3:`) and
  `artifact.abi` execute natively via Antivenin's zero-dependency WebAssembly
  1.0 runtime over portable `bool`, `i32`, and `i64` exports across examples,
  scenarios, fuzzing, sequences, and simulations. Non-Wasm foreign profiles
  (`.rs.v.md`, `.cs.v.md`, `.go.v.md`, `.ts.v.md`) and `.wasm.v.md`/`.trn.v.md`
  specs without an attested `.wasm` binary remain proof-only assume-guarantee
  contract models.
- **Optional `coverage` and `mutation` stages:** Opt-in `--coverage` and
  `--mutation` report `summary.branch_coverage` and
  `summary.mutation_completeness`, and `--min-coverage <PCT>` /
  `--min-mutation <PCT>` enforce canonical `coverage` and `mutation` failure
  gates with typed witnesses per `SPEC.md` §12 and `ORACLE.md` §1.3 #4.

## Checks

Run the pinned Core `0.5` structural corpus, report fixtures, and 15/15
Python verdict vectors against the reference parser and Antivenin:

```bash
uv run python scripts/check_conformance.py /path/to/verifiedmark --require-full
python /path/to/verifiedmark/scripts/check-shared-execution.py python antivenin verify --json
python /path/to/verifiedmark/scripts/check-shared-execution.py --wide python antivenin verify --json
python /path/to/verifiedmark/scripts/check-shared-execution.py --probe-04 python antivenin verify --json
python /path/to/verifiedmark/scripts/check-shared-execution.py --probe-05 python antivenin verify --json
```

The audit checks the `verifiedmark-core/0.5` document and report
fixtures, executes all 15/15 `verifiedmark-python/0.4` verdict vectors, and
runs the local Python conformance corpus. CI runs the audit with
`--require-full` alongside default, `--wide`, `--probe-03`, `--probe-04`, and
`--probe-05` shared execution checks on Python 3.10 and 3.14, pinned to
VerifiedMark `v0.5.0` (`ae513244`).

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
| §5–7, types and proof | Checked, unbounded, and bit-vector arithmetic, binary64 operations, string and byte predicates, bounded quantifiers (`forall`, `exists`, `count`), `permutation`, checked indexing, `- Unchecked: \`<reason>\``, no silent prose, balanced example-only `bool` coverage, and invariants on frozen records and wrapped values |
| §8, executable acceptance tests | Typed table, Case, and file fixtures, all four standard fuzz generators (with 1-run distinct-endpoint rejection), virtual database, filesystem, HTTP (with cumulative and `in last call` count assertions), clock, RNG and stdout, modeled `Then fails with "<fault>"` assertions, plus seeded simulation with per-seed immutable `let` bindings and replay |
| §9, diagrams | Exhaustive Mermaid state machines, participant-aware sequence calls (`participant`/`actor Alias as workspace/module`, rejecting duplicate aliases) and stdout assertions across local and imported modules, and closed-world capability-labelled dependency topology |
| §10, composition | Module and named-type interface refinement with contract-based modular abstraction, module and class bindings, transitive local imports, shared record invariants, capability forwarding, `verifiedmark-report/0.5` (plus `0.4`/`0.3`) `evidence[]`-checked Rust, .NET, WASM (`.wasm.v.md`/`.trn.v.md`), Go, and TypeScript spec imports via `--attestations` receipt bundles or sibling `.verified.json` sidecars, and native execution of digest- and ABI-attested import-free `.wasm` binaries over portable `bool`/`i32`/`i64` exports |
| §11–12, tests and reports | Native Boolean and unit suites, consistent `## Expect Failure` across `parse` through `vacuity` (rejecting inconclusive solver outcomes), Full-Count Verification Invariant, Stage 10 `vacuity` trivial-stub non-vacuity checks (`summary.stub_checks` and `summary.unchecked_exports`), opt-in `--min-coverage` / `--min-mutation` enforcement gates with canonical `coverage` / `mutation` diagnostics and witnesses, structured `evidence[]`, typed counterexamples, and replay witnesses |

The frozen report and Markdown fixtures establish parser and schema parity.
Executable fixtures exercise actual Python functions and checker behavior. The
foreign import corpus includes an attestation produced by Plimsoll, and
`antivenin verify --attestations <FILE>` accepts orchestrator receipt bundles
alongside sibling `<spec>.verified.json` sidecars for any conforming verifier
emitting a passing `verifiedmark-report/0.4` receipt with eligible `evidence[]`.
When a `.wasm.v.md` or `.trn.v.md` evidence entry includes `artifact.digest`
and `artifact.abi` for the sibling `.wasm` binary, Antivenin verifies the
artifact digest and ABI at `dependencies` and executes its exported
`bool`/`i32`/`i64` functions natively; other foreign profiles provide
proof-only assume-guarantee contract models over portable Core types.

Verified source uses the typed Python subset described in the profile.
Unsupported Python constructs fail closed. The profile defines ordinary Python
imports for verified local calls.
