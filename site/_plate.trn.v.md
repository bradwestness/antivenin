# antivenin_site

Pure-Terrane Slipform + Tarmac static site generator for **`antivenin.westness.cc`**,
rendering `index.html` and `sitemap.xml` from compile-time verified Tarmac templates
(`views/layouts/base.trn.html`, `views/index.trn.html`, `views/sitemap.trn.xml`),
auditing internal links and `#anchor` fragments with `ext/slipform/site_index::ssg_check_links`,
emitting `terrane.boot.mjs` from `ext/browser/bridge::boot_module_js()`, copying static
assets (`styles.css`, `CNAME`, `robots.txt`, and `assets/*`) into `<out_dir>`, and supporting
`--serve [--port <N>]` zero-Node live-reload preview via `ext/slipform/serve::slipform_serve`.

## Permissions
- Only: `alloc, async, clock, io, fs, net, rng, dom`

## Dependencies
- `std` (allow: `alloc, async, clock, io, fs, net, rng`)
- `ext/slipform` (allow: `alloc, async, clock, io, fs, net, rng`)
- `ext/browser` (allow: `alloc, dom`)

## Entrypoint
- `main`

## Limits
- Wasm size: <= 768 KB
- Memory: <= 16 MB
- Fuel: <= 200,000,000
- Overflow: checked
