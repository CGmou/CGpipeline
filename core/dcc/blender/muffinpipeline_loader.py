bl_info = {
    "name": "MuffinPipeline",
    "author": "Daniel Wee",
    "version": (0, 0, 1),
    "blender": (5, 1, 1),
    "location": "View3D > Sidebar > MuffinPipeline",
    "description": "MuffinPipeline — loads the add-on live from the pipeline repo",
    "category": "Pipeline",
}

# Thin loader installed into Blender's add-ons folder by install_blender.py. It does NOT
# contain the pipeline code: it imports muffinpipeline_blender.py from the repo folder
# below, so repo updates apply on the next Blender start without reinstalling.
# REPO_DIR is filled in by the installer.

import os
import sys

REPO_DIR = r"__REPO_DIR__"

_mod = None


def register():
    global _mod
    import bpy
    if hasattr(bpy.types.WindowManager, "cgp_props"):
        print("MuffinPipeline: already registered (e.g. by the hub's bootstrap); loader idle.")
        return
    if not os.path.isfile(os.path.join(REPO_DIR, "muffinpipeline_blender.py")):
        print(f"MuffinPipeline: repo add-on not found in {REPO_DIR} — re-run install_blender.py.")
        return
    if REPO_DIR not in sys.path:
        sys.path.insert(0, REPO_DIR)
    import muffinpipeline_blender
    _mod = muffinpipeline_blender
    _mod.register()
    print("MuffinPipeline: loaded from " + REPO_DIR)


def unregister():
    global _mod
    if _mod is not None:
        _mod.unregister()
        _mod = None
