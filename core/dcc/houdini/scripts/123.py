# CGPipeline Houdini bootstrap — runs once when Houdini starts with an empty scene.
# Found because this folder's parent is on HOUDINI_PATH; cgpipeline_houdini is importable
# because the parent is also on PYTHONPATH. Init is wrapped so a failure never blocks
# Houdini startup.
import os
import sys

try:
    import hou
    if hou.isUIAvailable():
        _d = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        if _d not in sys.path:
            sys.path.append(_d)
        import cgpipeline_houdini
        cgpipeline_houdini.boot()
except Exception as _e:
    try:
        print("CGPipeline bootstrap (123.py) failed: %s" % _e)
    except Exception:
        pass
