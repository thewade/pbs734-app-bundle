# App-bundled uv-managed Python vs macOS Location Services

Investigation of [python-build-standalone#734](https://github.com/astral-sh/python-build-standalone/issues/734):
can wrapping a uv-managed (python-build-standalone, PBS) interpreter in an
application bundle restore Location Services and therefore CoreWLAN
SSIDs and BSSIDs, without a framework build or a Developer ID certificate?

**Yes, with three conditions:**

1. The binary must be **re-signed** (ad-hoc is enough) with the bundle ID as
   its signing identifier. A `.app` folder and `Info.plist` alone are not
   enough.
2. **`locationd` must be able to read the app bundle from disk.** This fails
   inside a home directory with the default `drwxr-x---` permissions.
3. **Each update resets the grant**, because an ad-hoc signature's
   designated requirement is its cdhash.

Environment: macOS 27.2.1 (26B131), Apple Silicon, uv 0.11.33, CPython
3.12.13 and 3.10.20 from PBS, PyObjC 13.1. Tested 2026-12-17.

## How macOS decides (from `locationd` and `airportd` logs)

1. The app's own `CLLocationManager` registers with `locationd`. The client
   is keyed by bundle ID only if the **code signature** carries that
   identifier with Info.plist bound. Otherwise it is keyed by executable path
   (`com.apple.locationd.executable-/…`). A path-keyed client cannot be
   prompted or authorized (`Registration: FailedUnavailable`).
2. For a CoreWLAN scan, `airportd` does not trust the client. It calls
   `CLInternalGetAuthorizationStatusForAppWithAuditToken`, and `locationd`
   maps the audit token to a bundle by reading the executable's bundle on
   disk. `locationd` runs as `_locationd`, so the lookup fails whenever a
   folder above the bundle is closed to other users. A home directory with
   the default `drwxr-x---` permissions is such a folder
   (`get_verified_requirement … err 100013`, i.e. EACCES). Whether Developer
   ID signing changes this is untested. It then falls back
   to the path key, which has no grant. Result: `Location Services disabled
   for non-entitled client` → `Filtering BSSID… Filtering SSID…`, even though
   the app itself sees `authorizedAlways`.
3. The stored grant is bound to the signature's designated requirement. For
   ad-hoc signatures that is the cdhash. A different binary under the same
   bundle ID logs `stored requirement is not equal to this new requirement`
   and **resets the grant for that bundle ID**, which also breaks the
   previously working binary. `/var/db/locationd/clients.plist` shows this
   directly: Homebrew's `org.python.python` entry stores
   `Requirement = cdhash H"…"`, while the Command Line Tools'
   `com.apple.python3` entry stores `identifier "com.apple.python3" and
   anchor apple`, which survives updates. After the update test, the
   `i-launcher` entry was no longer authorized.

The signature *type* is not what decides access: ad-hoc Homebrew Python
(`org.python.python`, in `/opt/homebrew`) works once allowed.

## Test matrix

Unless noted, the "binary" is a byte-for-byte copy of PBS `bin/python3.12`.
"home" means inside `/Users/<you>` (default `drwxr-x---`); "outside" means
`/Users/Shared/…`, which `locationd` can read.

| # | Configuration | Re-signed | Location | Prompt | Status | SSID / BSSID |
|---|---|---|---|---|---|---|
| 0 | Unmodified uv-managed `bin/python3.12` | – | home | no | 0 | **0 / 0** |
| A | `.app` with copied binary + Info.plist (#734 style) | no | home | **no** | 0 | 0 / 0 |
| A' | same, outside home | no | outside | no | 0 | 0 / 0 |
| B, C, F | hard-linked / symlinked binary / lib copied into bundle | no | home | – | 0 | 0 / 0 (path-keyed) |
| I | `<install>/Python.app` + ad-hoc sign + launcher | yes | home | **yes** | 3 | **0 / 0** (audit-token lookup EACCES) |
| I' | same bundle copied outside home | yes | outside | (granted) | 3 | **all / all** (after ~1-2 s) |
| J | per-venv `<venv>/Python.app` + launcher | yes | home | yes | 3 | 0 / 0 |
| J' | same venv outside home | yes | outside | (granted) | 3 | **all / all** |
| K | second per-venv bundle, never granted | yes | outside | – | 0 | 0 / 0 (**isolated**) |
| N | like J, **no** `NSLocation*UsageDescription` | yes | outside | **yes** | 3 | **all / all** |
| U | `uv venv --python I'/bin/python3.12` (symlink into bundle) | – | venv in home, binary outside | – | 3 | **all / all** |
| U2 | `uvx --python I'` and `uv run --python I'` | – | env in `~/.cache` | – | 3 | **all / all** |
| V | update: 3.10 binary in a bundle reusing I's bundle ID | yes | outside | – | **0** | 0 / 0, and **I' reset to 0** |
| T | per-venv bundle with 44 KB `Py_BytesMain` exe linking `libpython3.12.dylib` | yes | outside | **yes** | 3 | **all / all** |
| R | `repro.sh`: same binary bytes, bundled + ad-hoc signed | yes | outside | **yes** | 3 | **all / all** (before: 0 / 0) |
| R' | `repro.sh --dest <inside home>` | yes | home | **yes** | 3 | **0 / 0** |

"all" means every network returned a BSSID. Networks without an SSID were
hidden networks.

Other observations:

- `NSBundle.mainBundle()` inside the process reports the bundle for the
  launcher and direct cases. For a venv whose `bin/python` is a symlink into
  the bundle, it reports `None`, yet authorization works, because the daemons
  only look at the real binary. In-process checks are therefore not reliable
  indicators.
- Just creating a `CLLocationManager` from a bundled binary adds the app
  (switched off) to System Settings > Location Services.
- PBS honours `__PYVENV_LAUNCHER__` (non-framework build), so a
  `pythonw.c`-style launcher keeps venvs working. uv's own venvs do not need
  it: `uv venv` symlinks `bin/python` to `sys._base_executable`, which is the
  in-bundle binary.
- Putting `lib/` inside the signed bundle breaks the seal as soon as Python
  writes `__pycache__`. Keep `Python.app` next to `lib/`; CPython finds the
  stdlib by walking up from the executable.
- Notifications (the original #734 test) were not reproduced here.

## Minimum change

Inside a PBS install, with no rebuild and no certificate:

```
<install>/Python.app/Contents/Info.plist   CFBundleIdentifier, CFBundleExecutable,
                                           CFBundlePackageType=APPL (CFBundleName for display)
<install>/Python.app/Contents/MacOS/python3.12   copy of bin/python3.12 (or a tiny
                                           Py_BytesMain exe linking lib/libpython3.12.dylib)
codesign --force --sign - --identifier <CFBundleIdentifier> <install>/Python.app
```

Run that binary, a symlink to it, or a launcher that execs it. The install
must be somewhere **`locationd` can read**: every folder above it traversable
by other users. That excludes a default home directory; for example use
`UV_PYTHON_INSTALL_DIR=/Users/Shared/uv/python`.

## Upstream assessment

| Concern | Per-interpreter bundle | Per-venv bundle |
|---|---|---|
| Who builds it | PBS could ship `Python.app` in the archive (signed); or uv adds it at install time | uv at `uv venv` time |
| Permission isolation | one grant shared by every venv using that interpreter | isolated per venv (verified, K) |
| Prompts | once per interpreter (and per update) | once per venv; uv recreates venvs often (`uvx` cache) → repeated prompts and many Settings entries |
| Storage | +17 MB (static binary copy), or ~44 KB with a libpython-linked exe | same per venv; needs the small exe to be practical |
| Discovery / venvs | `sys._base_executable` resolves into the bundle; `uv venv` symlinks work unchanged | needs a launcher or relinked `bin/python` in the venv |
| Updates | ad-hoc: every patch update resets the grant; a stable requirement needs a real signature (identifier + team) | same, per venv |
| Readable by `locationd` | default install dir is in `$HOME` (`drwxr-x---`) → does not work unless moved | venvs normally live in `$HOME` → does not work |

Assessment:

- The readability constraint (default home directories are closed to
  `_locationd`) makes a **uv-only, ad-hoc approach ineffective for default
  layouts**. Per-venv bundles in particular fail for typical
  project venvs.
- The most practical path is for **PBS to ship
  `Python.app/Contents/MacOS/python3.X`** (a small executable linked against
  the shipped `libpython`, or a copy) **signed with Astral's Developer ID
  and a stable bundle ID**. A stable bundle ID would be per minor version,
  e.g. `sh.astral.python.3.12`. The designated requirement (identifier +
  team) then survives patch updates.
- **uv would** symlink/launch through it and document a
  `UV_PYTHON_INSTALL_DIR` that `locationd` can read for privacy-sensitive
  use. Whether the audit-token lookup still fails for a Developer-ID-signed
  bundle in an unreadable location is **untested** (no certificate
  available).
- A framework build is not required.

Open questions:

1. Does a Developer ID signature avoid the EACCES problem in unreadable
   locations such as a default home directory, e.g.
   because `locationd` can then validate from the running process instead of
   the file? (For comparison, apps in `~/Applications` launched via
   LaunchServices get their identity from the launch.)
2. Should bundle IDs be per minor version or per patch version? This decides
   whether updates re-prompt.
3. Does ad-hoc + custom designated requirement (identifier only) persist
   across updates? Not tested; it would also make the identity spoofable, so
   it is not recommended.

## Files

- `locprobe.py`: standalone probe (bundle ID, signature, CoreLocation
  status before/after the run loop, CoreWLAN counts); `--request` prompts.
- `repro.sh`: builds a bundle from your uv Python and compares before/after.
- `make_bundle.sh`, `launcher.c`, `tiny_main.c`: the matrix variants.
- `probe_with_logs.sh`: probe plus the relevant `locationd`/`airportd` lines.
- `interactive_grant.sh`: the prompt round used for variants A, I, J and N.
- `comment-734.md`: summary posted to #734.
- `tools/locationd_cleanup.py`: optional removal of this experiment's
  Location Services entries (see Cleanup).

## Cleanup

Files: `rm -rf /Users/Shared/pbs734 /Users/Shared/pbs734-repro build deps*`.

### Optional: remove the test entries from Location Services

The test apps stay listed in System Settings > Privacy & Security > Location
Services. `tccutil` does not cover Location Services, and Apple has [no
supported way](https://developer.apple.com/forums/thread/757858) to remove a
single app. `tools/locationd_cleanup.py` removes only this experiment's
entries from `/var/db/locationd/clients.plist`, without a global reset.

**Unsupported:** it edits an implementation detail of `locationd`. Tested on
macOS 27.2.1 (26B131); it removed 16 of 59 entries and kept the other 43
unchanged.

It selects entries by the exact bundle IDs used here (`dev.pbs734.*`,
`org.example.pbs-test`) or by executable paths under this folder,
`/Users/Shared/pbs734/` and `/Users/Shared/pbs734-repro/`.
`--include-uv-managed` also selects path-keyed uv-managed Pythons under
`~/.local/share/uv/python/`. Those are never authorized, and any uv-managed
Python that touches CoreLocation recreates them.

1. Inspect (read-only; `sudo` is enough). It lists what would be removed and
   why, plus the Python-related entries it keeps (Homebrew,
   Command Line Tools):

   ```sh
   sudo /usr/bin/python3 -I tools/locationd_cleanup.py inspect
   ```

2. Apply. On macOS 27 the kernel's System Policy denies creating files in
   `/var/db/locationd` even for root
   (`deny(1) file-write-create /private/var/db/locationd/…`) unless the app
   running the command has Full Disk Access.
   1. Grant Terminal Full Disk Access **temporarily** (System Settings >
      Privacy & Security > Full Disk Access).
   2. Reopen Terminal, then run:

      ```sh
      sudo /usr/bin/python3 -I tools/locationd_cleanup.py apply
      ```

   3. Revoke Full Disk Access afterwards.

   Apply first checks that it can write, before changing anything. After you
   type `remove`, it:
   - copies the file to `clients.plist.pbs734-<time>.bak` (same owner and
     mode);
   - pauses `locationd` (SIGSTOP) so it cannot persist its in-memory state;
   - writes the file atomically with the original format, owner and mode,
     after checking that every other entry is unchanged;
   - restarts `locationd` (SIGKILL, then launchd restarts it);
   - re-reads the file and warns if a removed entry came back or an unrelated
     one went missing.

3. Roll back if needed (also needs Full Disk Access):

   ```sh
   sudo /usr/bin/python3 -I tools/locationd_cleanup.py rollback [BACKUP]
   ```

Reopen System Settings afterwards to see the updated list. The backup stays in
`/var/db/locationd`. Once you no longer need it, remove it with Full Disk
Access still on. Use the exact name printed by apply: your shell cannot expand
a wildcard in that folder. Or let root expand it:

```sh
sudo sh -c 'rm /var/db/locationd/clients.plist.pbs734-*.bak'
```

## License

MIT. See `LICENSE`.
