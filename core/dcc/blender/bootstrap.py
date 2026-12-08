"""MuffinPipeline Blender bootstrap — passed as `blender <file> --python bootstrap.py` by
the hub launcher (core/launcher.py), so the add-on is loaded straight from this repo on
any Blender version, without installing it into each Blender's add-ons folder.

- If the add-on is already enabled as an installed add-on (muffinpipeline_blender), do
  nothing.
- If the pre-rename add-on (cgpipeline_blender) is enabled, disable it first: it
  registers the same class names and talks to the old cgpipeline_system folder.
"""
import os
import sys

import bpy

_HERE = os.path.dirname(os.path.abspath(__file__))


def _boot():
    try:
        import addon_utils
        enabled = {m.__name__ for m in addon_utils.modules() if addon_utils.check(m.__name__)[1]}
    except Exception:
        addon_utils, enabled = None, set()

    if "muffinpipeline_blender" in enabled:
        print("MuffinPipeline: add-on already enabled; bootstrap skipped.")
        return
    if addon_utils and "cgpipeline_blender" in enabled:
        try:
            addon_utils.disable("cgpipeline_blender", default_set=False)
            print("MuffinPipeline: disabled the old cgpipeline_blender add-on for this session.")
        except Exception as e:
            print(f"MuffinPipeline: could not disable old cgpipeline_blender: {e}")

    if hasattr(bpy.types.WindowManager, "cgp_props"):
        print("MuffinPipeline: pipeline properties already registered; bootstrap skipped.")
        return
    if _HERE not in sys.path:
        sys.path.insert(0, _HERE)
    import muffinpipeline_blender
    muffinpipeline_blender.register()
    print("MuffinPipeline: Blender integration loaded from " + _HERE)


try:
    _boot()
except Exception as _e:
    import traceback
    traceback.print_exc()
    print(f"MuffinPipeline: Blender bootstrap failed: {_e}")
