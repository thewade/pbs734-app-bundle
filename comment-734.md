I tested this for Location Services (CoreWLAN SSID/BSSID access) on macOS 27.2.1, Apple Silicon, uv 0.11.33, CPython 3.12.13 and 3.10.20 from PBS. A bundle works without a framework build or a Developer ID certificate, under three conditions:

1. **The binary has to be re-signed.** Putting the binary in `X.app/Contents/MacOS/` next to an `Info.plist` is not enough. The linker-signed binary (identifier `-`) is still keyed by its path in `locationd` and can never be prompted. After `codesign --force --sign - --identifier <CFBundleIdentifier> X.app` (ad-hoc), it is keyed by bundle ID, prompts, and can be allowed. The `NSLocation*UsageDescription` keys were not required.
2. **The binary has to live outside `$HOME`.** For a scan, `airportd` calls `CLInternalGetAuthorizationStatusForAppWithAuditToken`. `locationd` (running as `_locationd`) then reads the bundle from disk. With the default `drwxr-x---` home folder, that read fails (`get_verified_requirement … err 100013`, EACCES), so it falls back to the path key. The app reports `authorizedAlways`, but `airportd` logs `Location Services disabled for non-entitled client` and filters SSID/BSSID. The same signed bundle copied to `/Users/Shared` returns every SSID/BSSID about 1–2 s after it is first placed there. That rules out uv's default install dir and typical project `.venv`s.
3. **Grants don't survive updates with ad-hoc signing.** The stored requirement is the cdhash. A different binary under the same bundle ID logs `stored requirement is not equal to this new requirement` and resets the grant for that bundle ID, including for the old binary.

What works:
- **Per-venv bundles work, with isolated grants.** A second venv bundle stayed `notDetermined` after the first was allowed.
- **`uv venv`, `uv run --python` and `uvx --python` work unchanged** when pointed at a bundled interpreter outside `$HOME`. The venv's `bin/python` symlinks into the bundle, and the daemons only look at the real binary. `NSBundle.mainBundle()` returns `None` in that case, so in-process checks are misleading.
- **A bundle executable can be tiny.** `Py_BytesMain` linked against the shipped `lib/libpython3.12.dylib` makes a 44 KB executable instead of a 17 MB copy. PBS honours `__PYVENV_LAUNCHER__`, so a `pythonw.c`-style launcher also works.

Minimal reproduction (needs uv; puts a copy under `/Users/Shared/pbs734-repro`):

```sh
INSTALL=$(dirname "$(dirname "$(realpath "$(uv python find --managed-python 3.12)")")")
DEST=/Users/Shared/pbs734-repro/$(basename "$INSTALL")
rm -rf "$DEST"; mkdir -p "$(dirname "$DEST")"; cp -R "$INSTALL" "$DEST"
mkdir -p "$DEST/Python.app/Contents/MacOS"
cp "$DEST/bin/python3.12" "$DEST/Python.app/Contents/MacOS/"
plutil -create xml1 "$DEST/Python.app/Contents/Info.plist"
plutil -insert CFBundleIdentifier -string org.example.pbs-test "$DEST/Python.app/Contents/Info.plist"
plutil -insert CFBundleExecutable -string python3.12 "$DEST/Python.app/Contents/Info.plist"
plutil -insert CFBundlePackageType -string APPL "$DEST/Python.app/Contents/Info.plist"
codesign --force --sign - --identifier org.example.pbs-test "$DEST/Python.app"
# then run any CoreLocation request + CoreWLAN scan with:
#   "$DEST/Python.app/Contents/MacOS/python3.12"   (or a venv created from it)
```

Comparing the unmodified binary with the bundled one: 0 / 0 → every SSID/BSSID after allowing the prompt. With the same bundle under `$HOME`: still 0 / 0 after allowing. Full matrix, probe script and logs: https://github.com/thewade/pbs734-app-bundle.

Suggested direction: PBS ships `Python.app/Contents/MacOS/python3.X` (small, links the shipped libpython), **signed with a stable identity**. A Developer ID gives an identifier+team requirement that survives patch updates; ad-hoc cdhash doesn't. uv uses it as the base executable. That doesn't remove the `$HOME` limitation, so uv would also need to document or offer an install dir outside `$HOME` for privacy-sensitive use. Per-venv bundles isolate grants, but they re-prompt on every venv recreation, and venvs are usually in `$HOME`, so I'd lean towards per-interpreter.

Open questions:
- Does a Developer ID–signed bundle avoid the `$HOME` EACCES path, or is that independent of signing? I couldn't test without a certificate.
- Should the bundle ID be per minor version (e.g. `…python.3.12`) so patch updates keep the grant?
