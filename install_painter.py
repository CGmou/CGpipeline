"""Install MuffinPipeline for Substance 3D Painter opened directly (not from the hub).

The hub already puts core/dcc/painter on SUBSTANCE_PAINTER_PLUGINS_PATH when it launches
Painter, so this is only needed if artists open Painter from the Start menu. It writes a tiny
loader into Painter's user python/startup folder that runs this repo's plugin (repo edits
apply on the next Painter start). Run again to update, or with --uninstall to remove it.

    python install_painter.py
    python install_painter.py --uninstall
"""

import os
import sys

NAME = "muffinpipeline_loader.py"
REPO = os.path.dirname(os.path.abspath(__file__))
PLUGIN = os.path.join(REPO, "core", "dcc", "painter", "startup", "muffinpipeline_painter.py")


def startup_dir():
    return os.path.join(os.path.expanduser("~"), "Documents", "Adobe", "Adobe Substance 3D Painter", "python", "startup")


LOADER = '''"""MuffinPipeline loader (written by install_painter.py). Runs the plugin from the repo."""
import importlib.util, os
_PATH = {path!r}
_spec = importlib.util.spec_from_file_location("muffinpipeline_painter", _PATH)
_mod = importlib.util.module_from_spec(_spec) if os.path.exists(_PATH) else None
if _mod is not None:
    _spec.loader.exec_module(_mod)


def start_plugin():
    if _mod is not None:
        _mod.start_plugin()


def close_plugin():
    if _mod is not None:
        _mod.close_plugin()
'''


def main():
    target = os.path.join(startup_dir(), NAME)
    if "--uninstall" in sys.argv:
        if os.path.exists(target):
            os.remove(target)
            print(f"Removed {target}")
        else:
            print("Nothing to remove.")
        return
    os.makedirs(startup_dir(), exist_ok=True)
    with open(target, "w", encoding="utf-8") as f:
        f.write(LOADER.format(path=PLUGIN))
    print(f"Installed {target}\n-> loads {PLUGIN}")


if __name__ == "__main__":
    main()
