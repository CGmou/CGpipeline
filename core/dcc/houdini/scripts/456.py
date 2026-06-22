# CGPipeline Houdini bootstrap — runs on every hip load (including a file passed on the
# command line). boot() is idempotent, so running from both 123.py and 456.py is safe and
# guarantees init whether Houdini opened empty or with a task file.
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
        print("CGPipeline bootstrap (456.py) failed: %s" % _e)
    except Exception:
        pass
