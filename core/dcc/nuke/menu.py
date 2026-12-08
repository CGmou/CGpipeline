# MuffinPipeline Nuke bootstrap — Nuke runs menu.py from every NUKE_PATH folder in GUI
# sessions. The hub launcher puts this folder on NUKE_PATH. Wrapped so a pipeline
# problem never stops Nuke from starting.
try:
    import muffinpipeline_nuke
    muffinpipeline_nuke.boot()
except Exception as _e:
    import traceback
    traceback.print_exc()
    print("MuffinPipeline bootstrap (menu.py) failed: %s" % _e)
