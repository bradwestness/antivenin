# antivenin_site_client/main

Pure-Terrane browser WebAssembly controller for `antivenin.westness.cc` (`Only: alloc, dom`),
mounted automatically by `terrane.boot.mjs`.

## Permissions
- Only: `alloc, dom`

## Dependencies
- `std/core` (allow: `pure`)
- `std/alloc` (allow: `alloc`)
- `ext/browser` (allow: `alloc, dom`)

## Limits
- Wasm size: <= 64 KB
- Memory: <= 2 MB
- Fuel: <= 2,000,000
- Overflow: checked

## Behavior

### `is_copy_ok(status: bytes) -> bool`

Returns `true` iff clipboard write status `status` equals `"ok"`.

| status | returns |
| --- | --- |
| "ok" | true |
| "err" | false |
| "" | false |

### `mount() -> unit`

Wires `#theme-toggle` via `ext/browser/ux::mount_theme_toggle` and `#copy-install`
to copy `#install-cmd` text via `ext/browser/device::clipboard_write`, toggling the
`"copied"` feedback class for `1600` ms on success.

- Unchecked: `browser DOM event listeners, clipboard, and timer host FFI`
