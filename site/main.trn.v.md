# antivenin_site/main

Pure-Terrane static site builder CLI for `antivenin.westness.cc`.
Renders `index.html` and `sitemap.xml` from compile-time verified Tarmac
`antivenin_site/views/*.trn.{html,xml}` templates, audits all internal links and `#anchor`
fragments via `ext/slipform/site_index::ssg_check_links`, emits `<out>/terrane.boot.mjs` via
`ext/browser/bridge::boot_module_js()`, copies static assets (`styles.css`, `CNAME`,
`robots.txt`, and `assets/*`) into `<out>`, and supports `--serve [--port <N>]` zero-Node
live-reload preview via `ext/slipform/serve::slipform_serve`.

## Permissions
- Only: `alloc, async, clock, io, fs, net, rng`

## Dependencies
- `std` (allow: `alloc, async, clock, io, fs, net, rng`)
- `ext/slipform` (allow: `alloc, async, clock, io, fs, net, rng`)
- `ext/browser` (allow: `alloc`)

## Limits
- Wasm size: <= 768 KB
- Memory: <= 16 MB
- Fuel: <= 200,000,000
- Overflow: checked

## Behavior

### `main(args: string) -> int`

Runs the static site build targeting relative output directory `args` (defaulting to
`"site-dist"` when omitted), auditing internal links and `#anchor` targets and returning `1`
if any are broken. Pass `--serve` (with optional `--port <N>`, default `8080`) to build the
site and launch Slipform's live-reload preview server on `127.0.0.1:<port>`. Returns `0` on
success or `1` on error.

- Returns `result == 0 or result == 1`
