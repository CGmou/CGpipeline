"""One-time installer: make MuffinPipeline load automatically every time Houdini starts.

Run once with any Python:

    python install_houdini.py

It writes a small Houdini *package* file (muffinpipeline.json) into the `packages` folder
of every Houdini user-preferences directory it finds (e.g. Documents/houdini21.0). The
package puts core/dcc/houdini on HOUDINI_PATH — so Houdini discovers the MuffinPipeline shelf,
Python Panel and startup scripts — and on PYTHONPATH so those scripts can import the
integration module. After this, MuffinPipeline loads on every Houdini launch, with no need to
go through the dashboard.

Safe to re-run: it overwrites only its own muffinpipeline.json. To uninstall, delete that file
from each Houdini prefs `packages` folder.

See: https://www.sidefx.com/docs/houdini/ref/plugins.html (Packages)
"""
import os
import sys
import glob
import json
import platform


def dcc_houdini_dir():
    here = os.path.dirname(os.path.abspath(__file__))
    return os.path.normpath(os.path.join(here, "core", "dcc", "houdini"))


def houdini_pref_dirs():
    """All Houdini user-preference dirs on this machine (one per installed version)."""
    home = os.path.expanduser("~")
    system = platform.system()
    if system == "Windows":
        roots = [os.path.join(home, "Documents", "houdini*")]
    elif system == "Darwin":
        roots = [os.path.join(home, "Library", "Preferences", "houdini", "*")]
    else:  # Linux
        roots = [os.path.join(home, "houdini*")]
    found = []
    for pattern in roots:
        for p in glob.glob(pattern):
            # Only version dirs like houdini21.0 / houdini20.5 (a number after the name).
            base = os.path.basename(p.rstrip("/\\"))
            if os.path.isdir(p) and any(ch.isdigit() for ch in base):
                found.append(p)
    return sorted(found)


def build_package(dcc_dir):
    """A Houdini package: `path` adds the folder to HOUDINI_PATH (so scripts/,
    python_panels/ and toolbar/ are discovered); `env` prepends it to PYTHONPATH so the
    startup scripts can `import muffinpipeline_houdini`."""
    fwd = dcc_dir.replace("\\", "/")
    return {
        "path": fwd,
        "env": [
            {"PYTHONPATH": {"value": fwd, "method": "prepend"}}
        ],
    }


def main():
    dcc_dir = dcc_houdini_dir()
    if not os.path.isdir(dcc_dir):
        print("ERROR: could not find core/dcc/houdini next to this script:")
        print("  " + dcc_dir)
        return 1

    pref_dirs = houdini_pref_dirs()
    if not pref_dirs:
        print("ERROR: no Houdini user-preference directories found.")
        print("Launch Houdini once (so its prefs folder is created), then re-run this.")
        return 1

    package = build_package(dcc_dir)
    written, removed = [], []
    for pref in pref_dirs:
        packages_dir = os.path.join(pref, "packages")
        os.makedirs(packages_dir, exist_ok=True)
        # This tool used to be called CGPipeline, and its package pointed at the
        # same folder — leaving it behind would load every shelf and panel twice.
        legacy = os.path.join(packages_dir, "cgpipeline.json")
        if os.path.isfile(legacy):
            try:
                os.remove(legacy)
                removed.append(legacy)
            except OSError as exc:
                print("  ! could not remove " + legacy + ": " + str(exc))
        target = os.path.join(packages_dir, "muffinpipeline.json")
        with open(target, "w", encoding="utf-8") as f:
            json.dump(package, f, indent=4)
        written.append(target)

    print("MuffinPipeline installed for Houdini.")
    print("  Plugin folder : " + dcc_dir)
    for w in written:
        print("  Package       : " + w)
    for r in removed:
        print("  Removed old   : " + r)
    print("")
    print("Restart Houdini. The MuffinPipeline shelf loads automatically; add the panel via")
    print("the Pane menu > New Pane Tab Type > Python Panel > MuffinPipeline (or the shelf's")
    print("'Panel' button).")
    return 0


if __name__ == "__main__":
    sys.exit(main())
