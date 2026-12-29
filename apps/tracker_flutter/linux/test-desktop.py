"""Exercise the installed reader via the Linux accessibility bus and keyboard."""

import subprocess
import time

import pyatspi


def names(node):
    if node.name:
        yield node.name
    for child in node:
        yield from names(child)


def wait_for(label):
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        labels = list(names(desktop))
        if any(label in name for name in labels):
            return
        time.sleep(0.2)
    raise RuntimeError(f"Missing {label!r} in AT-SPI tree: {labels[:25]}")


secret_service = subprocess.run(
    ["gdbus", "call", "--session", "--dest", "org.freedesktop.DBus",
     "--object-path", "/org/freedesktop/DBus",
     "--method", "org.freedesktop.DBus.StartServiceByName", "org.freedesktop.secrets", "0"],
    capture_output=True,
)
if b"org.freedesktop.DBus.Error.Spawn.ChildExited" not in secret_service.stderr:
    raise RuntimeError(f"Expected disabled Secret Service, got {secret_service}")

subprocess.run(["gsettings", "set", "org.gnome.desktop.interface",
                "toolkit-accessibility", "true"], check=True)
desktop = pyatspi.Registry.getDesktop(0)
subprocess.run(["gtk-launch", "org.thehumanrecord.tracker_flutter"], check=True)
subprocess.run(["xdotool", "search", "--sync", "--onlyvisible", "--name",
                "^The Human Record$", "windowfocus", "--sync"], check=True)
wait_for("Corrections")
if any("Reviewer workspace" in name for name in names(desktop)):
    raise RuntimeError("Native reviewer sign-in is exposed")
subprocess.run(["xdotool", "key", "--delay", "150", "Tab", "Tab", "Tab", "Return"],
               check=True)
wait_for("Requesting a correction")
