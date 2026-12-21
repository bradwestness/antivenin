# Spec format (`verifiedmark-python/0.3`)

Antivenin (`v0.5.0`, available on [PyPI](https://pypi.org/project/antivenin/))
implements the frozen [`verifiedmark-python/0.3`](https://github.com/bradwestness/verifiedmark/blob/v0.4.0/profiles/python.md)
language profile on top of
[VerifiedMark Core 0.4](https://github.com/bradwestness/verifiedmark/blob/v0.4.0/SPEC.md)
(pinned to `verifiedmark==0.4.0`). It passes all 15/15 Python verdict vectors
and the default, `--wide`, and `--probe-03` shared execution suites. See the
[Conformance status](https://github.com/bradwestness/antivenin/blob/main/CONFORMANCE.md)
for the complete audit matrix.

## Pairing and Python signatures

Place a `<module>.py.v.md` specification beside its matching ordinary
`<module>.py` module. Application modules need zero decorators and zero runtime
Antivenin imports.

- **Exact signature parity:** Behavior headings (`### \`fn(...)\``) use native
  Python signature syntax, including type annotations, positional-only (`/`),
  keyword-only (`*`), and literal defaults. Parameter names, kinds, defaults,
  and return annotations must match `<module>.py` exactly.
- **Postponed annotations:** `from __future__ import annotations` is supported.
  Antivenin resolves annotations statically from the checked AST before
  executing any code.
- **Module scalar constants:** Simple module-level scalar bindings (such as
  `MAX_UNITS = 10` initialized to literal `bool`, `int`, `float`, `str`,
  `bytes`, or `None`) can be read by verified functions. Computed initializers,
  duplicate definitions, and rebinding are rejected.
- **Private helpers:** Functions omitted from the spec remain private to the
  module, inherit the same `## Permissions`, and are analyzed with native Python
  call binding rules.

## Native types, integer bounds, and invariants

- **Integers and overflow limits:** Plain Python `int` is an unbounded
  mathematical integer under `unbounded` limits and adopts a signed 64-bit
  boundary under explicit `Overflow: checked` or `Overflow: bv`. For explicit
  fixed widths, use `i32` or `i64` in Markdown and `typing.Annotated[int, "i32"]`
  or `typing.Annotated[int, "i64"]` in Python. Integer division in contracts uses
  Python floor division (`//`).
- **Bytes and floats:** `float` maps to Core `f64` (binary64 with exact integer
  comparison), `str` measures Unicode code points, `bytes` is a sequence of
  unsigned octets, and `int.from_bytes(payload, "big" | "little", *, signed=...)`
  is supported whenever the payload is proved to have at most 8 bytes.
- **Short-circuit optional narrowing:** `T | None` models a tagged optional.
  Z3 proves presence on every path that uses the payload, including short-circuit
  guards like `status is None or status >= 500`, and rejects unsafe access with
  a concrete witness.
- **Frozen dataclasses and enums:** Pair `## Invariants` with standard-library
  `@dataclass(frozen=True)` records, `enum.Enum`, and tagged unions of frozen
  records. Invariants are assumed on entry, proved on every return, and carried
  across verified local imports. Private name mangling (`__name`) and implicit
  class-cell operations (`__class__`, zero-arg `super()`) are excluded inside
  checked record methods.

## Example contract and paired Python

A checked 64-bit refund contract pairs `refunds.py.v.md` with ordinary typed
Python in `refunds.py`:

```markdown
# shop/refunds

## Permissions

- Only: `pure`

## Limits

- Overflow: checked

## Behavior

### `can_refund(amount_cents: i64, *, captured_cents: i64, refunded_cents: i64 = 0) -> bool`

- Given `0 <= refunded_cents <= captured_cents`
- When `amount_cents <= 0`, returns `result == false`
- Returns `result == (amount_cents > 0 and amount_cents <= captured_cents - refunded_cents)`

| amount_cents | captured_cents | refunded_cents | returns |
| --- | --- | --- | --- |
| 500 | 1000 | | true |
| 1500 | 1000 | 0 | false |
| 0 | 1000 | 0 | false |
| 400 | 1000 | 500 | true |
```

```python
from typing import Annotated


def can_refund(
    amount_cents: Annotated[int, "i64"],
    *,
    captured_cents: Annotated[int, "i64"],
    refunded_cents: Annotated[int, "i64"] = 0,
) -> bool:
    if amount_cents <= 0:
        return False
    remaining = captured_cents - refunded_cents
    return amount_cents <= remaining
```

- `Given` constrains admitted proof inputs (inconsistent preconditions are
  rejected).
- `Returns` and `When ... returns` must hold for every admitted input.
- In Markdown example tables, a blank cell omits a parameter to exercise its
  Python default. Write `None` explicitly for nullable parameters.
- `#### Case` blocks, named `## Constants`, `@file(...)` text/binary fixtures,
  and deterministic `#### Fuzz` generators (`int`, `bytes`, `ascii`, `buf`) are
  supported.

See also the [Django Polls voting spec](https://github.com/bradwestness/antivenin/blob/main/examples/django-polls/polls/eligibility.py.v.md).

## Injected capability ports and scenarios

Under `Only: pure`, Antivenin inspects the full reachable module (including
module init, defaults, and decorators) before importing or executing code. To
allow controlled effects, declare capabilities in `## Permissions` and accept
explicitly typed keyword-only capability ports in the function signature:

| Capability | Python parameter | Behavior |
| :--- | :--- | :--- |
| `clock` | `clock: Callable[[], int]` | Reads UTC milliseconds since the Unix epoch. |
| `db` | `load: Callable[[int], int \| None]` | Reads an integer row by integer key (`None` if absent). |
| `db` | `store: Callable[[int, int], None]` | Writes an integer row. |
| `db` | `db_get: Callable[[str], bytes \| None]` | Reads an optional byte payload by text key. |
| `db` | `db_put: Callable[[str, bytes], None]` | Writes a byte payload by text key. |
| `fs` | `fs_read: Callable[[str], bytes \| None]` | Reads a byte payload from a confined path. |
| `fs` | `fs_write: Callable[[str, bytes], None]` | Writes a byte payload to a confined path. |
| `http` | `http_request: Callable[[str, str, bytes], bytes \| None]` | Sends method, URL, and body (`None` on timeout). |
| `http` | `http_status: Callable[[], int \| None]` | Reads the status code of the last HTTP response. |
| `rng` | `rand_int: Callable[[int, int], int]` | Draws an inclusive integer from the declared seed. |
| `io` | `write_stdout: Callable[[bytes], None]` | Appends bytes to captured standard output. |

Deterministic scenarios can seed state (`db[7] = 1000`, `db[7] is absent`,
`clock = "1970-01-01T00:00:00Z"`, `advance_clock(...)`, `seed = 7`), assert
cumulative or `in last call` HTTP request counts, and assert modeled Python
faults with `Then fails with "<fault>"` while omitting capability port
arguments in scenario call rows. Simulations support per-seed immutable
`let <ident> = <expr>` bindings and sweep seeds and replay the first seed to
verify determinism across return values, stdout, and virtual port traces.

## Mermaid diagrams and local composition

- **State machines (`stateDiagram-v2`):** Exhaustively verifies closed-world
  transitions over Python `enum.Enum` states and explicit result variants.
- **Sequences (`sequenceDiagram`):** Executes participant-aware call traces
  (`participant Alias as target`) and stdout assertions across local and
  imported modules.
- **Topology (`## Topology`):** Checks closed-world capability-labelled
  dependency graphs.
- **Directory ceilings (`_package.py.v.md`):** Composes ancestor permissions
  outermost-first; descendant specs may only narrow permissions, never widen.
- **Interfaces, bindings, and imports:** Supports `## Implements` interface
  refinement (modularly verified via interface contracts), `## Bindings`,
  normal Python local module/record imports under `## Imports`, attested
  cross-profile foreign specs via `--attestations <FILE>` or sibling
  `.verified.json` sidecars, and native execution of digest-attested
  import-free `.wasm` binaries over portable `bool`/`i32`/`i64` exports.

## Running Antivenin (`v0.5.0`)

Install from [PyPI](https://pypi.org/project/antivenin/) or run directly with
`uvx`:

```bash
# Run directly with uvx
uvx antivenin verify ./src --json

# Or install locally
pip install antivenin
antivenin doctor
antivenin verify ./src --json
```

Reports conform to `verifiedmark-report/0.4` with structured per-subject
`evidence[]`; a refutation emits diagnostics with the failed obligation, source
location, and concrete counterexample witness.

To run Markdown example tables inside pytest, add `-p antivenin.pytest_plugin`
to `addopts` under `[tool.pytest.ini_options]`. Pytest runs the selected
example rows, while `antivenin verify` runs full Z3 proofs, static capability
checks, diagrams, scenarios, and examples together.

## Further reading

- [Canonical Python profile (`verifiedmark-python/0.3`)](https://github.com/bradwestness/verifiedmark/blob/v0.4.0/profiles/python.md)
- [VerifiedMark Core 0.4 (`v0.4.0`)](https://github.com/bradwestness/verifiedmark/blob/v0.4.0/SPEC.md)
- [Antivenin Core conformance audit](https://github.com/bradwestness/antivenin/blob/main/CONFORMANCE.md)
- [Antivenin on PyPI](https://pypi.org/project/antivenin/)
