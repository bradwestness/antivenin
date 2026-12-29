# antivenin_site/main

Pure-Terrane static site builder CLI for `antivenin.westness.cc`.
Renders `index.html` and `sitemap.xml` from compile-time verified Tarmac
`antivenin_site/views/*.trn.{html,xml}` templates, emits `<out>/terrane.boot.mjs` via
`ext/browser/bridge::boot_module_js()`, and copies static assets (`styles.css`, `CNAME`,
`robots.txt`, and `assets/*`) into `<out>`.

## Permissions
- Only: `alloc, io, fs`

## Dependencies
- `std` (allow: `alloc, io, fs`)
- `ext/browser` (allow: `alloc`)

## Limits
- Wasm size: <= 512 KB
- Memory: <= 16 MB
- Fuel: <= 200,000,000
- Overflow: checked

## Behavior

### `main(args: string) -> int`

Runs the static site build targeting relative output directory `args` (defaulting to
`"site-dist"` when empty). Returns `0` on success or `1` on error.

- Returns `result == 0 or result == 1`
