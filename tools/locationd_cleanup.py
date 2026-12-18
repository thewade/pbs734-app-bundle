#!/usr/bin/python3 -I
"""Remove the pbs734 experiment entries from macOS Location Services.

UNSUPPORTED: edits /var/db/locationd/clients.plist, an implementation detail
of locationd (Apple DTS: "there is no good supported way to reset the Location
privilege"). It never resets Location Services globally and keeps every
unrelated entry byte-for-byte equal after parsing.

    sudo /usr/bin/python3 -I tools/locationd_cleanup.py inspect [--include-uv-managed]
    sudo /usr/bin/python3 -I tools/locationd_cleanup.py apply   [--include-uv-managed]
    sudo /usr/bin/python3 -I tools/locationd_cleanup.py rollback [BACKUP]

inspect   read-only: list the entries that would be removed and why, plus
          Python-related entries that are NOT selected (e.g. Homebrew).
apply     back up, remove only the selected entries, validate, write
          atomically with the original owner/mode, restart locationd, and
          check that the entries did not come back.
rollback  restore a backup (default: the newest) and restart locationd.

Needs root (sudo). inspect works with sudo alone. apply and rollback also
need Full Disk Access for the app running them (e.g. Terminal): on macOS 27
the kernel's System Policy denies creating files in /var/db/locationd
otherwise. Grant it temporarily and revoke it afterwards.
"""

import argparse
import datetime
import glob
import os
import plistlib
import pwd
import shutil
import signal
import subprocess
import sys
import time

DB_DIR = "/var/db/locationd"
CLIENTS = os.path.join(DB_DIR, "clients.plist")
BACKUP_GLOB = CLIENTS + ".pbs734-*.bak"
SERVICE = "system/com.apple.locationd"

BUNDLE_IDS = [
    "dev.pbs734.test.a-copy",
    "dev.pbs734.test.b-hardlink",
    "dev.pbs734.test.c-symlink",
    "dev.pbs734.test.d-nousage",
    "dev.pbs734.test.e-adhoc",
    "dev.pbs734.test.f-libcopy",
    "dev.pbs734.test.g-libcopy-adhoc",
    "dev.pbs734.test.h-inside",
    "dev.pbs734.test.i-launcher",
    "dev.pbs734.test.j-venv",
    "dev.pbs734.test.k-venv",
    "dev.pbs734.test.n-nousage",
    "dev.pbs734.test.t-tiny",
    "dev.pbs734.repro.cpython-3.12.13-macos-aarch64-none",
    "dev.pbs734.repro.home",
    "org.example.pbs-test",
]
BUNDLE_ID_PREFIXES = ["dev.pbs734."]


def user_home():
    name = os.environ.get("SUDO_USER")
    if name:
        return pwd.getpwnam(name).pw_dir
    return os.path.expanduser("~")


def path_prefixes(include_uv):
    home = user_home()
    prefixes = [
        os.path.join(home, "Projects", "pbs734-app-bundle") + "/",
        "/Users/Shared/pbs734/",
        "/Users/Shared/pbs734-repro/",
    ]
    if include_uv:
        prefixes.append(os.path.join(home, ".local", "share", "uv", "python") + "/")
    return prefixes


def strings_in(value):
    """Every string inside a plist value (keys included), recursively."""
    if isinstance(value, str):
        yield value
    elif isinstance(value, bytes):
        try:
            yield value.decode("utf-8")
        except UnicodeDecodeError:
            pass
    elif isinstance(value, dict):
        for key, item in value.items():
            yield str(key)
            for text in strings_in(item):
                yield text
    elif isinstance(value, (list, tuple)):
        for item in value:
            for text in strings_in(item):
                yield text


def match_reason(key, entry, prefixes):
    """Why this entry belongs to the experiments, or None."""
    for text in [key] + list(strings_in(entry)):
        for bundle_id in BUNDLE_IDS:
            if text == bundle_id or ("i%s:" % bundle_id) in text:
                return "bundle id %s" % bundle_id
        for prefix in BUNDLE_ID_PREFIXES:
            if text.startswith(prefix):
                return "bundle id prefix %s (%s)" % (prefix, text)
        for prefix in prefixes:
            if prefix in text:
                return "path under %s" % prefix
    return None


def summary(entry):
    """Short, non-sensitive description of an entry's identity fields."""
    if not isinstance(entry, dict):
        return type(entry).__name__
    parts = []
    for name in sorted(entry):
        value = entry[name]
        lowered = name.lower()
        if any(word in lowered for word in ("bundle", "executable", "path",
                                            "authoriz", "requirement", "name")):
            if isinstance(value, (str, int, bool)):
                parts.append("%s=%r" % (name, value))
    return ", ".join(parts) or "(fields: %s)" % ", ".join(sorted(entry)[:8])


def load(path):
    with open(path, "rb") as handle:
        data = handle.read()
    fmt = plistlib.FMT_BINARY if data.startswith(b"bplist00") else plistlib.FMT_XML
    return plistlib.loads(data), fmt


def require_root():
    if os.geteuid() != 0:
        sys.exit("run with sudo: the file is readable only by root/_locationd")


def read_clients():
    try:
        return load(CLIENTS)
    except PermissionError:
        sys.exit(
            "Operation not permitted reading %s. Give Terminal Full Disk Access "
            "temporarily (System Settings > Privacy & Security > Full Disk "
            "Access), run again, then revoke it." % CLIENTS
        )
    except FileNotFoundError:
        sys.exit("%s does not exist on this macOS version" % CLIENTS)


def select(clients, include_uv):
    if not isinstance(clients, dict):
        sys.exit("unexpected format: top level is %s, not a dict"
                 % type(clients).__name__)
    prefixes = path_prefixes(include_uv)
    selected, python_related = {}, []
    for key, entry in clients.items():
        reason = match_reason(key, entry, prefixes)
        if reason:
            selected[key] = reason
        elif any("python" in text.lower() for text in [key] + list(strings_in(entry))):
            python_related.append(key)
    return selected, python_related


def report(clients, selected, python_related):
    print("%s: %d entries" % (CLIENTS, len(clients)))
    print("\nSelected for removal (%d):" % len(selected))
    for key in sorted(selected):
        print("  - %s\n      why:    %s\n      fields: %s"
              % (key, selected[key], summary(clients[key])))
    print("\nPython-related entries NOT selected (kept) (%d):" % len(python_related))
    for key in sorted(python_related):
        print("  = %s\n      fields: %s" % (key, summary(clients[key])))


def locationd_pid():
    out = subprocess.run(["/usr/bin/pgrep", "-x", "locationd"],
                         capture_output=True, text=True).stdout.split()
    return int(out[0]) if out else None


def restart_with(write):
    """Pause locationd, call write(), then kill and restart it.

    SIGSTOP keeps locationd from persisting its in-memory state between our
    write and its exit; SIGKILL means it cannot write on the way out either.
    """
    pid = locationd_pid()
    stopped = False
    if pid:
        try:
            os.kill(pid, signal.SIGSTOP)
            stopped = True
        except OSError as error:
            print("note: could not pause locationd (%s); continuing" % error)
    try:
        write()
    except BaseException:
        if stopped:
            os.kill(pid, signal.SIGCONT)
        raise
    if pid:
        try:
            os.kill(pid, signal.SIGKILL)
        except OSError:
            subprocess.run(["/bin/launchctl", "kickstart", "-k", SERVICE])
    time.sleep(1)
    subprocess.run(["/bin/launchctl", "kickstart", SERVICE],
                   capture_output=True)
    for _ in range(20):
        if locationd_pid():
            return True
        time.sleep(0.5)
    return False


def atomic_write(data, fmt, like):
    """Write data next to CLIENTS with like's owner/mode, then rename."""
    info = os.stat(like)
    temp = CLIENTS + ".pbs734-tmp"
    with open(temp, "wb") as handle:
        plistlib.dump(data, handle, fmt=fmt, sort_keys=False)
    os.chown(temp, info.st_uid, info.st_gid)
    os.chmod(temp, info.st_mode & 0o7777)
    lint = subprocess.run(["/usr/bin/plutil", "-lint", temp],
                          capture_output=True, text=True)
    if lint.returncode != 0:
        os.unlink(temp)
        raise SystemExit("validation failed (plutil -lint): %s" % lint.stdout)
    os.rename(temp, CLIENTS)


def require_writable():
    """Fail early, before any change, if macOS blocks writes in DB_DIR.

    On macOS 27 root can read /var/db/locationd but the kernel's System
    Policy denies creating files there unless the responsible app (e.g.
    Terminal) has Full Disk Access.
    """
    probe = CLIENTS + ".pbs734-probe"
    try:
        with open(probe, "wb"):
            pass
        os.unlink(probe)
    except PermissionError as error:
        sys.exit(
            "Cannot write in %s (%s); nothing was changed.\n"
            "macOS allows this only when the app running the command has Full "
            "Disk Access. Grant it to Terminal temporarily (System Settings > "
            "Privacy & Security > Full Disk Access), quit and reopen Terminal, "
            "run apply again, then revoke the access." % (DB_DIR, error)
        )


def cmd_inspect(args):
    require_root()
    clients, fmt = read_clients()
    selected, python_related = select(clients, args.include_uv_managed)
    print("format: %s" % ("binary" if fmt == plistlib.FMT_BINARY else "xml"))
    print("other files in %s: %s" % (DB_DIR, ", ".join(sorted(os.listdir(DB_DIR)))))
    report(clients, selected, python_related)
    print("\nNothing was changed (inspect is read-only).")


def cmd_apply(args):
    require_root()
    require_writable()
    clients, fmt = read_clients()
    selected, python_related = select(clients, args.include_uv_managed)
    report(clients, selected, python_related)
    if not selected:
        print("\nNothing to remove.")
        return
    if not args.yes:
        answer = input("\nRemove the %d selected entries? Type 'remove': "
                       % len(selected))
        if answer.strip() != "remove":
            sys.exit("aborted; nothing changed")

    stamp = datetime.datetime.now().strftime("%Y%m%dT%H%M%S")
    backup = CLIENTS + ".pbs734-%s.bak" % stamp
    shutil.copy2(CLIENTS, backup)
    info = os.stat(CLIENTS)
    os.chown(backup, info.st_uid, info.st_gid)
    print("\nbackup: %s" % backup)

    cleaned = {key: value for key, value in clients.items() if key not in selected}
    # Validation before writing: exactly the selected keys are gone and every
    # other entry is unchanged.
    assert set(clients) - set(cleaned) == set(selected)
    assert all(cleaned[key] == clients[key] for key in cleaned)

    def write():
        # Re-read under the pause: locationd may have persisted since inspect.
        current, current_fmt = load(CLIENTS)
        result = {k: v for k, v in current.items() if k not in selected}
        atomic_write(result, current_fmt, CLIENTS)

    restarted = restart_with(write)
    print("locationd restarted: %s" % ("yes" if restarted else "NOT CONFIRMED"))

    time.sleep(3)
    after, _ = load(CLIENTS)
    back = sorted(key for key in selected if key in after)
    missing = sorted(key for key in clients if key not in selected and key not in after)
    print("entries now: %d (was %d)" % (len(after), len(clients)))
    if back:
        print("WARNING: these came back after restart: %s" % ", ".join(back))
    if missing:
        print("WARNING: unrelated entries missing: %s" % ", ".join(missing))
        print("Roll back with: sudo /usr/bin/python3 -I %s rollback %s"
              % (sys.argv[0], backup))
    if not back and not missing:
        print("OK: selected entries removed, all others kept.")
    print("Check System Settings > Privacy & Security > Location Services "
          "(reopen it to refresh).")


def cmd_rollback(args):
    require_root()
    require_writable()
    backup = args.backup
    if not backup:
        backups = sorted(glob.glob(BACKUP_GLOB))
        if not backups:
            sys.exit("no backups found (%s)" % BACKUP_GLOB)
        backup = backups[-1]
    data, fmt = load(backup)
    print("restoring %s (%d entries)" % (backup, len(data)))
    restarted = restart_with(lambda: atomic_write(data, fmt, CLIENTS))
    print("locationd restarted: %s" % ("yes" if restarted else "NOT CONFIRMED"))
    time.sleep(3)
    after, _ = load(CLIENTS)
    print("entries now: %d" % len(after))


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = parser.add_subparsers(dest="command", required=True)
    for name in ("inspect", "apply"):
        p = sub.add_parser(name)
        p.add_argument("--include-uv-managed", action="store_true",
                       help="also select path-keyed uv-managed Pythons under "
                            "~/.local/share/uv/python")
        if name == "apply":
            p.add_argument("--yes", action="store_true",
                           help="skip the confirmation prompt")
    p = sub.add_parser("rollback")
    p.add_argument("backup", nargs="?")
    args = parser.parse_args()
    {"inspect": cmd_inspect, "apply": cmd_apply,
     "rollback": cmd_rollback}[args.command](args)


if __name__ == "__main__":
    main()
