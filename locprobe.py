"""Standalone Location Services / CoreWLAN probe for macOS Pythons.

Needs only pyobjc-framework-CoreWLAN (which pulls in pyobjc-core and Cocoa).

    python locprobe.py            # read-only: never triggers a prompt
    python locprobe.py --request  # also request authorization (may prompt)
    python locprobe.py --json     # one JSON line instead of text

Prints the interpreter identity, the code signature, CoreLocation
authorization before and after running the run loop, and live CoreWLAN scan
counts. Exit status: 0 if the scan exposes BSSIDs, 2 if not.
"""

import json
import os
import platform
import subprocess
import sys

import objc
from Foundation import NSBundle, NSDate, NSRunLoop

STATUS = {0: "notDetermined", 1: "restricted", 2: "denied",
          3: "authorizedAlways", 4: "authorizedWhenInUse"}


def spin(seconds):
    NSRunLoop.currentRunLoop().runUntilDate_(
        NSDate.dateWithTimeIntervalSinceNow_(seconds))


def codesign(path):
    out = subprocess.run(["/usr/bin/codesign", "-dv", "--verbose=4", path],
                         capture_output=True, text=True).stderr
    info = {}
    for line in out.splitlines():
        key, _, value = line.partition("=")
        if key in ("Identifier", "Signature", "TeamIdentifier", "Info.plist"):
            info[key] = value
        elif key == "CodeDirectory v":
            info["flags"] = value.split("flags=")[1].split()[0]
        elif key == "Authority" and "Authority" not in info:
            info["Authority"] = value
    ok = subprocess.run(["/usr/bin/codesign", "--verify", "--strict", path],
                        capture_output=True).returncode == 0
    info["valid"] = ok
    return info


def main():
    request = "--request" in sys.argv
    g = {}
    objc.loadBundle("CoreLocation", g, scan_classes=False,
                    bundle_path="/System/Library/Frameworks/CoreLocation.framework")
    objc.loadBundle("CoreWLAN", g, scan_classes=False,
                    bundle_path="/System/Library/Frameworks/CoreWLAN.framework")
    bundle = NSBundle.mainBundle()
    result = {
        "macos": platform.mac_ver()[0],
        "python": platform.python_version(),
        "pyobjc": objc.__version__,
        "sys_executable": sys.executable,
        "realpath": os.path.realpath(sys.executable),
        "bundle_id": bundle.bundleIdentifier(),
        "bundle_path": bundle.bundlePath(),
        "bundle_executable": bundle.executablePath(),
    }
    result["codesign"] = codesign(result["bundle_executable"] or result["realpath"])

    manager = objc.lookUpClass("CLLocationManager").alloc().init()
    result["status_before_runloop"] = manager.authorizationStatus()
    spin(1.0)
    result["status_after_runloop"] = manager.authorizationStatus()
    if request:
        manager.requestWhenInUseAuthorization()
        manager.startUpdatingLocation()
        for _ in range(60):  # up to 30 s for the user to answer a prompt
            spin(0.5)
            if manager.authorizationStatus() != 0:
                break
        manager.stopUpdatingLocation()
        result["status_after_request"] = manager.authorizationStatus()

    iface = objc.lookUpClass("CWWiFiClient").sharedWiFiClient().interface()
    nets, _ = iface.scanForNetworksWithName_error_(None, None)
    nets = list(nets or [])
    result["scan"] = {"networks": len(nets),
                      "ssid": sum(1 for n in nets if n.ssid()),
                      "bssid": sum(1 for n in nets if n.bssid())}

    if "--json" in sys.argv:
        print(json.dumps(result, default=str))
    else:
        for key, value in result.items():
            if key.startswith("status"):
                value = "%s (%s)" % (STATUS.get(value, "?"), value)
            print("%-22s %s" % (key + ":", value))
    return 0 if result["scan"]["bssid"] else 2


if __name__ == "__main__":
    sys.exit(main())
