# Binary telemetry importer

Import binary sensor readings from a file or standard input. The importer emits
accepted readings as JSON Lines on standard output. Standard error gets one
JSON object per duplicate or malformed record, followed by the batch totals.
The CLI uses only the Python standard library.

## Try the sample batch

Run from the repository root:

```bash
python3 -m examples.telemetry examples/telemetry/fixtures/batch.bin
```

The sample includes a duplicate with a different value, a bad body length, and
a truncated last record. The accepted readings are:

```jsonl
{"sensor_id": 7, "sequence": 258, "milliunits": -100}
{"sensor_id": 9, "sequence": 1, "milliunits": -32768}
```

The final diagnostic is `{"accepted": 2, "duplicates": 1, "malformed": 2}`.
The exit status is 0 for a batch without malformed records, 1 if any record is
malformed, and 2 for an I/O or command-line error. Use `-` in place of a file
path to read standard input. Duplicates alone do not cause a nonzero exit.

## Binary format

The batch is a sequence of records. Each starts with a one-byte frame size,
followed by that many bytes. A valid telemetry frame is exactly eight bytes.

| Frame offset | Field |
| --- | --- |
| 0–1 | Magic bytes `TM` |
| 2 | Declared body length, 5 |
| 3 | Unsigned sensor ID |
| 4–5 | Unsigned sequence number, big-endian |
| 6–7 | Signed reading in milliunits, big-endian two's complement |

A complete record with an invalid frame is skipped using its outer size.
An outer record that runs past the end of the stream is reported once, and
import stops there. Diagnostic offsets point to the size byte and start at zero.
The importer keeps the first valid reading for each `(sensor_id, sequence)`
within the current batch. It reads one frame at a time and retains only seen keys.

## What the checks cover

The [frame contract](frame.py.v.md) proves that every byte access stays in bounds,
that the decoder accepts exactly the specified size and header, and that both
16-bit fields decode according to the wire format and stay within their declared
ranges. The examples exercise binary
file fixtures, signed boundaries, and deterministic byte fuzzing. The [native
tests](test_telemetry.py) compare every 16-bit signed and unsigned value against
Python's `struct` and exercise short reads, duplicate keys, recovery after an
invalid frame, and the CLI's file and standard input paths.

A decoder that accidentally admits seven-byte frames can read past the end of
the signed value. The regression test changes the guard and checks the resulting
proof witness. One counterexample is `54 4d 05 00 00 00 00`, which has a valid
magic and body-length byte but is missing the final reading byte.

```bash
uv run antivenin verify examples/telemetry --json
uv run pytest examples/telemetry -q
```
