# MuffinPipeline Houdini bootstrap — runs once when Houdini starts with an empty scene.
# Found because this folder's parent is on HOUDINI_PATH; muffinpipeline_houdini is importable
# because the parent is also on PYTHONPATH. Init is wrapped so a failure never blocks
# Houdini startup.
import os
import sys

try:
    import hou
    if hou.isUIAvailable():
        # Houdini exec()s 123.py/456.py without __file__; the package's PYTHONPATH entry
        # normally covers the import, so only add the folder when __file__ is known.
        _f = globals().get("__file__")
        if _f:
            _d = os.path.dirname(os.path.dirname(os.path.abspath(_f)))
            if _d not in sys.path:
                sys.path.append(_d)
        import muffinpipeline_houdini
        muffinpipeline_houdini.boot()
except Exception as _e:
    try:
        print("MuffinPipeline bootstrap (123.py) failed: %s" % _e)
    except Exception:
        pass
