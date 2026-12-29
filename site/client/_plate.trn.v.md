# antivenin_site_client

Pure-Terrane, Z3-verified browser WebAssembly controller (`Only: alloc, dom`) powering
client-side interactivity on **`antivenin.westness.cc`**: one-click install command
clipboard copying (`#copy-install` / `#install-cmd`) with timed confirmation feedback
and theme-toggle wiring (`ext/browser/ux::mount_theme_toggle`).

Compiled directly to `site-dist/wasm/site.wasm` and booted via `terrane.boot.mjs`
with zero hand-written JavaScript.

## Permissions
- Only: `alloc, dom`

## Dependencies
- `std/core` (allow: `pure`)
- `std/alloc` (allow: `alloc`)
- `ext/browser` (allow: `alloc, dom`)

## Entrypoint
- `main::mount`

## Limits
- Wasm size: <= 64 KB
- Memory: <= 2 MB
- Fuel: <= 2,000,000
- Overflow: checked
