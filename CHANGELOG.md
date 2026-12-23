# Changelog

## Unreleased

## [0.6.0] - 2026-12-22

- Pin to frozen VerifiedMark `v0.5.0` (`ae513244`, PyPI `verifiedmark==0.5.0`) for `verifiedmark-core/0.5`, `verifiedmark-report/0.5`, `verifiedmark-ast/0.5`, and frozen `verifiedmark-python/0.4`.
- Target VerifiedMark Core `0.5` (`verifiedmark-core/0.5`, `verifiedmark-report/0.5`, `verifiedmark-ast/0.5`) and `verifiedmark-python/0.4` (`verifiedmark>=0.5.0,<0.6`):
  - Support `- Unchecked: \`<reason>\`` on `## Behavior` exports (rejecting empty, un-backticked, duplicate, or `## Interface`/`## Tests` directives, serializing `unchecked_reason` in AST JSON, and reporting `summary.unchecked_exports`).
  - Enforce Core `0.5` §6.1 no silent prose and §6.5 balanced concrete-only `bool` coverage (including constant-substituted `bool` cells) at `parse`.
  - Support Core `0.5` §6.3 `exists(i, lo, hi, body)`, `count(i, lo, hi, body)`, and `permutation(a, b)` parsing, binder/arity validation, and Z3 SMT lowering across proofs, fuzzing, and simulations.
  - Implement Stage 10 `vacuity` trivial-stub non-vacuity checks (`true`/`false` for `bool`, `0` for integers, `""` for `str`/`bytes`) on non-`- Unchecked` `## Behavior` exports, emitting `summary.stub_checks`, `witness: { "kind": "vacuity", "actual": ... }`, and accepting `vacuity` in `## Expect Failure`.
  - Preserve backward-compatible federation receipt ingestion across `verifiedmark-report/0.5`, `0.4`, and `0.3` (`verifiedmark-core/0.5`, `0.4`, `0.3`).
  - Pin CI to frozen VerifiedMark `v0.5.0` (`ae513244`) and run `check-shared-execution.py --probe-05 python`.

## [0.5.0] - 2026-12-21

- Pin to frozen VerifiedMark `v0.4.0` (`e2b7189c`, PyPI `verifiedmark==0.4.0`) for `verifiedmark-core/0.4`, `verifiedmark-report/0.4`, and frozen `verifiedmark-python/0.3`.
- Target VerifiedMark Core `0.4` (`verifiedmark-core/0.4`, `verifiedmark-report/0.4`, `verifiedmark-ast/0.4`) and `verifiedmark-python/0.3`:
  - Support dedicated `proc` capability in `## Permissions` (`#94`) via `verifiedmark>=0.4.0`.
  - Support optional `stdin` and `stderr` in inline example tables, `#### Case:`, `#### Scenario:`, and `VirtualHost` (`#93`).
  - Enforce Core `0.4` parse-time validation for `#### Case:` `returns.<field>` / `after <param>` (`#95`), `#### Scenario:` `proc` call-count and inbound `http response status` assertions (`#96`), and strict `## Expect Failure` stages (`#97`).
  - Accept both `verifiedmark-report/0.4` (`verifiedmark-core/0.4`) and `verifiedmark-report/0.3` (`verifiedmark-core/0.3`) foreign federation receipts across all sibling profiles.
  - Pin CI to frozen VerifiedMark `v0.4.0` (`e2b7189c`) and run `check-shared-execution.py --probe-04 python`.

## [0.4.0] - 2026-12-19

- Pin to frozen VerifiedMark `v0.3.0` (`ba12cc5e`, PyPI `verifiedmark==0.3.0`)
  for `verifiedmark-core/0.3`, `verifiedmark-report/0.3`, and frozen
  `verifiedmark-python/0.2` (`profile_status: "frozen"`).
- Target VerifiedMark Core `0.3` (`verifiedmark-core/0.3`), Report `0.3`
  (`verifiedmark-report/0.3`), and `verifiedmark-python/0.2`: emit structured
  per-subject `evidence[]` (`spec`, `spec_digest`, `core`, `profile`,
  `effective_policy`, `checked_inputs`, `eligible`) alongside `digests`, and
  validate `verifiedmark-report/0.3` `evidence[]` (plus `artifact.digest` and
  `artifact.abi` for executable `.wasm` imports) across cross-profile
  `## Imports`.
- Enforce Core `0.3` deterministic execution & diagram rules:
  - Reject 1-run `#### Fuzz` blocks with distinct standard-generator endpoints
    at `parse` (`#43`).
  - Support cumulative and `in last call` scoped HTTP request count assertions
    in `#### Scenario:` (`#67`).
  - Support `Then fails with "<fault>"` settling modeled Python exceptions in
    `#### Scenario:` while never allowing infrastructure, unresolved-effect,
    budget, or violated-precondition errors to satisfy `fails with` (`#68`).
  - Support immutable per-seed `let <ident> = <expr>` bindings in
    `#### Simulate` (`#70`).
  - Resolve explicit `participant` / `actor <Alias> as <workspace/module>`
    bindings in Mermaid sequences at `dependencies` and reject duplicate
    participant aliases at `parse` (`#45`).

## [0.3.0] - 2026-12-18

- Add a zero-dependency pure-Python WebAssembly 1.0 binary decoder and
  stack-machine evaluator for import-free `.wasm` modules over portable `bool`,
  `i32`, and `i64` exports; validate sibling `.wasm` binaries against
  `extensions.artifact_digests` (`sha256:` or `blake3:`) at `dependencies`
  (failing closed on missing, stale, substituted, or workspace-escaping
  artifacts) and execute imported Wasm exports natively across examples,
  scenarios, fuzzing, Mermaid sequences, and simulations.
- Add opt-in `--min-coverage <PCT>` and `--min-mutation <PCT>` enforcement
  thresholds on `antivenin verify`, emitting canonical `stage: "coverage"` and
  `stage: "mutation"` diagnostics with `witness.kind` and `summary` completeness
  telemetry conforming to `verifiedmark-report/0.2` (`SPEC.md` §12,
  `ORACLE.md` §1.3 #4).
- Skip heavy Python/Z3/Django CI steps on docs-, site-, and prose-only pull
  requests while keeping required status checks green and always running full CI
  on pushes and `*.v.md`/code changes.

## [0.2.0] - 2026-12-18

- Pin `verifiedmark==0.2.4` (`a025b2b8`) for the Core 0.2 reference parser,
  report validator, 15/15 Python verdict vectors, and shared execution checks
  (default and `--wide`).
- Add `--attestations <FILE>` on `antivenin verify` / `check` to accept
  orchestrator receipt bundles alongside sibling `.verified.json` sidecars,
  validate receipts by report schema, profile, and `sha256:`/`blake3:` spec
  digest without restricting tool names, recognize `.trn.v.md`, `.go.v.md`, and
  `.ts.v.md`, and build proof-only assume-guarantee contract callees for
  attested foreign specs over portable Core types.
- Model calls through bound `## Interface` modules and classes using the
  interface's declared `Given`/`Returns`/`When` contracts instead of leaking
  the concrete implementation's body paths.
- Dispatch Mermaid `## Sequence` calls using `participant Alias [as target]`
  bindings across local and imported modules, rejecting ambiguous or unbound
  receivers.
- Enforce consistent `## Expect Failure` `document_kind` rules across `parse`
  through `simulate` and match multiple diagnostics at the expected stage while
  continuing to reject inconclusive solver diagnostics.

## 0.1.3

- Prove filesystem confinement for files named by alphanumeric keys on Z3
  4.13.3. A positive alphanumeric precondition reduces the path check to
  non-emptiness for that key.

## 0.1.2

- Run the released Python profile vectors against the shared conformance
  corpus, including the short-circuit guard regression.
- Preserve optional-value guards across Python's short-circuit `and` and `or`
  expressions and their reachable branches.
- Add CSV calibration, webhook delivery, and transit fare capping examples to
  exercise binary64 and optional inputs, virtual ports and replay, and checked
  arithmetic with interface bindings.
- Verify Antivenin's overflow-limit policy in CI and run its Markdown examples
  with pytest.

## 0.1.1

- Recognize the released Python profile 0.1 and run its tagged verdict
  vectors in CI alongside the frozen Core 0.2.0 corpus.

## 0.1.0

- Ship on PyPI with the frozen VerifiedMark Core package as a dependency.
- Add a GitHub Actions workflow that builds and smoke-tests tagged releases
  before uploading them to PyPI through Trusted Publishing.

- Add the Antivenin CLI and experimental Python profile for pure typed functions.
- Check Python signatures, prove Markdown contracts with Z3, and collect Markdown
  example rows in pytest.
- Add `antivenin init` for editor nesting and optional GitHub diff collapsing,
  plus `verify --check-pairs` to keep collapsed Python modules covered in CI.
- Add `antivenin doctor` to inspect Z3, smoke-test a clean wheel installation,
  and run the pinned shared Python verdicts alongside the frozen Core corpus.
- Support immutable scalar bindings, postponed annotations, and bounded
  `int.from_bytes`. Prove decoded-byte ranges in Telemetry and use an ordinary
  module constant for the Warehouse stock limit.
- Add a configurable Z3 query timeout and report the obligation and source
  location when the solver cannot decide it.
- Validate Django Polls inputs at the verified policy boundary and document how
  the Django and Warehouse adapters establish their contract preconditions.
- Add an opt-in proof cache keyed by the solver binary, checked sources, spec
  and dependency snapshots, and generated SMT query.
- Add the VerifiedMark MCP oracle and an LSP server for contract hovers and
  inline verification diagnostics.
- Add optional Core branch coverage and mutation completeness reports. Mutation
  checks use proofs and concrete cases and exclude equivalent mutations.
- Add a Django polls app and case study with a verified voting policy,
  authenticated voting, and database-enforced ballot uniqueness.

- Support Python optional values, private helper calls, scalar constants, and Case examples.
- Add deterministic clock and database ports, a lending example, and native test suites.
- Add scalar fuzzing, seeded simulation with virtual resource replay, monotonic
  directory permissions, and SMT refinement of local pure interfaces.
- Require VerifiedMark Core 0.2.0 conformance in CI. The audit checks the frozen
  Core corpus and executable Python fixtures.
- Verify checked and bit-vector integer contracts, binary64 arithmetic, and
  structural invariants on frozen Python dataclasses.
- Execute Mermaid sequence diagrams and exhaustively check state machines over
  Python enums and explicit transition result variants.
- Add all four standard fuzz generators, typed stateful scenarios, and virtual
  byte-valued storage, HTTP, filesystem, RNG, clock, and stdout.
- Verify local module calls, interface bindings and topology, and require matching
  content attestations for foreign VerifiedMark specs.
- Add a streaming binary telemetry importer with a verified frame decoder,
  binary fixtures, and tests for deduplication and truncated batches.
- Carry record invariants and capability ports across checked module imports.
- Add a SQLite-backed warehouse CLI with verified stock accounting, an
  executable order lifecycle, and tests for competing reservations and rollback.
