# Webhook delivery

Deliver an event from an operator-owned spool to an HTTP or HTTPS endpoint.
Event files are named by ID, with one to 64 ASCII letters or digits. An accepted
response creates a SQLite receipt for the event ID and URL. Further attempts at
the same destination reuse that receipt.

```bash
delivery_dir=$(mktemp -d)
mkdir "$delivery_dir/spool"
printf '%s' '{"event":"order placed"}' > "$delivery_dir/spool/order7"
python3 -m examples.delivery --spool "$delivery_dir/spool" \
  --db "$delivery_dir/receipts.db" --url http://127.0.0.1:8000/events order7
```

Run the command against a webhook receiver. It sends the original bytes and an
`Idempotency-Key` header carrying the event ID. The CLI exits with 0 after
delivery or a duplicate receipt, 1 for a retryable response or transport failure,
and 2 for a missing event, rejected response, or local error. Payloads stay in
the spool for inspection and manual retry. The receiver can use the idempotency
key to deduplicate a POST if delivery succeeds and its response is lost.

The dispatch proof constrains the return value to the supported outcomes.
Virtual scenarios check the HTTP request body, filesystem payload, receipt
store, and captured stdout. Each dispatch sees its selected spool entry as
the virtual file `event`. Simulation replays an accepted delivery. Native
tests run the CLI against a loopback HTTP server and verify what SQLite records
after rejection, retry, acceptance, and a duplicate attempt.
[Dispatch contract](dispatch.py.v.md) · [Loopback test](test_delivery.py)

```bash
uv run antivenin verify examples/delivery --json
uv run pytest examples/delivery -q
```
