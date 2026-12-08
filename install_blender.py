"""Install the MuffinPipeline add-on into Blender, so Blender opened directly (not from the
hub) shows the MuffinPipeline panel too.

What it does, per Blender version folder (Roaming/Blender Foundation/Blender/<ver>, or a
portable build's `portable/` folder):
  1. writes scripts/addons/muffinpipeline_loader.py — a thin loader that imports
     core/dcc/blender/muffinpipeline_blender.py from THIS repo (repo edits apply on the
     next Blender start; no reinstall needed),
  2. renames a stale pre-rename cgpipeline_blender.py there to .disabled (same classes,
     old system folder — it would clash),
  3. with --blender <exe>: runs that Blender headless to enable the add-on and save
     preferences.

Usage:
    python install_blender.py --blender "C:/path/to/blender.exe"      # detect version from exe
    python install_blender.py --version 5.3                            # only write files
    python install_blender.py --uninstall --version 5.3
"""

import argparse
import os
import re
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
DCC_DIR = os.path.join(HERE, "core", "dcc", "blender")
LOADER_SRC = os.path.join(DCC_DIR, "muffinpipeline_loader.py")
MODULE = "muffinpipeline_loader"


def roaming_root():
    if sys.platform == "win32":
        return os.path.join(os.environ.get("APPDATA", ""), "Blender Foundation", "Blender")
    if sys.platform == "darwin":
        return os.path.expanduser("~/Library/Application Support/Blender")
    return os.path.expanduser("~/.config/blender")


def exe_version(exe):
    out = subprocess.run([exe, "-b", "--factory-startup", "--version"],
                         capture_output=True, text=True, timeout=120).stdout
    m = re.search(r"Blender (\d+)\.(\d+)", out)
    if not m:
        raise SystemExit(f"Could not read the Blender version from {exe}")
    return f"{m.group(1)}.{m.group(2)}"


def config_dir(version, exe=None):
    """Portable builds keep prefs beside the exe; otherwise the per-user folder."""
    if exe:
        portable = os.path.join(os.path.dirname(exe), "portable")
        if os.path.isdir(portable):
            return portable
    return os.path.join(roaming_root(), version)


def install_files(cfg):
    addons = os.path.join(cfg, "scripts", "addons")
    os.makedirs(addons, exist_ok=True)
    with open(LOADER_SRC, "r", encoding="utf-8") as f:
        text = f.read().replace("__REPO_DIR__", DCC_DIR.replace("\\", "/"))
    target = os.path.join(addons, MODULE + ".py")
    with open(target, "w", encoding="utf-8") as f:
        f.write(text)
    print("  loader  : " + target)
    stale = os.path.join(addons, "cgpipeline_blender.py")
    if os.path.isfile(stale):
        os.replace(stale, stale + ".disabled")
        print("  disabled old add-on: " + stale + " -> .disabled")


ENABLE_EXPR = (
    "import addon_utils, bpy\n"
    "addon_utils.enable('%s', default_set=True, persistent=True)\n"
    "ok = addon_utils.check('%s')[1]\n"
    "bpy.ops.wm.save_userpref()\n"
    "print('MUFFIN_ENABLED', ok, hasattr(bpy.types.WindowManager, 'cgp_props'))\n"
) % (MODULE, MODULE)


def enable(exe):
    r = subprocess.run([exe, "-b", "--python-expr", ENABLE_EXPR],
                       capture_output=True, text=True, timeout=300)
    line = next((l for l in r.stdout.splitlines() if l.startswith("MUFFIN_ENABLED")), "")
    if line == "MUFFIN_ENABLED True True":
        print("  enabled in preferences and loaded OK")
        return True
    print("  could not confirm the add-on is enabled. Blender output:")
    print("\n".join(r.stdout.splitlines()[-25:]) + r.stderr[-2000:])
    return False


def uninstall(cfg):
    target = os.path.join(cfg, "scripts", "addons", MODULE + ".py")
    if os.path.isfile(target):
        os.remove(target)
        print("  removed " + target)
    else:
        print("  nothing installed in " + cfg)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--blender", help="blender executable (enables the add-on and saves prefs)")
    ap.add_argument("--version", help="Blender version folder, e.g. 5.3 (read from --blender if omitted)")
    ap.add_argument("--uninstall", action="store_true")
    a = ap.parse_args()
    if not (a.blender or a.version):
        ap.error("give --blender <exe> or --version <x.y>")
    if a.blender and not os.path.isfile(a.blender):
        ap.error(f"not found: {a.blender}")
    version = a.version or exe_version(a.blender)
    cfg = config_dir(version, a.blender)
    print(f"MuffinPipeline for Blender {version}  ({cfg})")
    if a.uninstall:
        uninstall(cfg)
        return
    install_files(cfg)
    if a.blender:
        if not enable(a.blender):
            sys.exit(1)
    else:
        print("  Now enable it: Edit > Preferences > Add-ons > search 'MuffinPipeline'.")
    print("Done. Start Blender; the panel is in View3D > Sidebar (N) > MuffinPipeline.")


if __name__ == "__main__":
    main()
