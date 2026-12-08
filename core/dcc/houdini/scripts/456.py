# MuffinPipeline Houdini bootstrap — runs on every hip load (including a file passed on the
# command line). boot() is idempotent, so running from both 123.py and 456.py is safe and
# guarantees init whether Houdini opened empty or with a task file.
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
        print("MuffinPipeline bootstrap (456.py) failed: %s" % _e)
    except Exception:
        pass
