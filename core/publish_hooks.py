"""What every DCC publish does afterwards, in one place:

  * version the files it just wrote (core/assets.py: numbered copies + ledger)
  * remember which published assets this task's scene uses ("which shots use this model?")
  * log a "publish" event in the project's activity log (core/activity.py)

    publish_hooks.after_publish("Maya", pub_dir, started, scene_file)

Never raises: a publish has already happened when this runs. Relative imports only.
"""

import json
import os
import time


def _task_from_env():
    reg = os.environ.get("CGP_REGISTRY_PATH", "")
    tid = os.environ.get("CGP_TASK_ID", "")
    try:
        with open(reg, "r", encoding="utf-8") as f:
            task = next((t for t in json.load(f).get("tasks", []) if t.get("id") == tid), None)
    except (OSError, ValueError):
        task = None
    return (os.path.dirname(reg) if reg else ""), task


def after_publish(dcc, pub_dir, started=None, scene_file="", files=None, user=None):
    """Returns {live_path: version} for the files versioned."""
    out = {}
    try:
        from . import assets, activity
    except ImportError:
        from core import assets, activity
    project, task = _task_from_env()
    user = user or os.environ.get("CGP_USER", "") or activity.default_user()
    try:
        if files:
            out = assets.record_publish(files, user=user, task=task, source=scene_file)
        elif pub_dir:
            out = assets.record_folder(pub_dir, started or (time.time() - 120), user=user, task=task,
                                       source=scene_file)
    except Exception as e:
        print(f"MuffinPipeline: versioning failed: {e}")
    try:
        loaded = [r["path"] for r in assets.inventory(dcc)]
        assets.record_usage(project, task, loaded)
    except Exception as e:
        print(f"MuffinPipeline: usage index failed: {e}")
    try:
        if project:
            versions = sorted(set(out.values()))
            activity.log_event(project, "publish", user, task, dcc=dcc, path=pub_dir,
                               files=[os.path.basename(p) for p in out],
                               version=versions[-1] if versions else None)
    except Exception as e:
        print(f"MuffinPipeline: activity log failed: {e}")
    return out
