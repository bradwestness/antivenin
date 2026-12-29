# antivenin_site

Pure-Terrane Slipform + Tarmac static site generator for **`antivenin.westness.cc`**,
rendering `index.html` and `sitemap.xml` from compile-time verified Tarmac templates
(`views/layouts/base.trn.html`, `views/index.trn.html`, `views/sitemap.trn.xml`),
emitting `terrane.boot.mjs` from `ext/browser/bridge::boot_module_js()`, and copying
static assets (`styles.css`, `CNAME`, `robots.txt`, and `assets/*`) into `<out_dir>`.

## Permissions
- Only: `alloc, io, fs, dom`

## Dependencies
- `std` (allow: `alloc, io, fs`)
- `ext/browser` (allow: `alloc, dom`)

## Entrypoint
- `main`

## Limits
- Wasm size: <= 512 KB
- Memory: <= 16 MB
- Fuel: <= 200,000,000
- Overflow: checked
