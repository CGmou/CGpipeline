"""DaVinci Resolve: send shots to an edit timeline for the final cut / delivery.

    from core import resolve
    resolve.send_shots(shots, timeline_name="SQ010 dailies", project_name=None, fps=24)

Each shot is {"name", "task", "version", "item"} where item is a review media item
(sequence / movie / still, see core/review.py). The shots are imported into a Media Pool bin
("MuffinPipeline/<timeline>") and laid out on a new timeline in the given order: the
playlist order, so a playlist built in cut order becomes the cut.

Talks to a RUNNING Resolve through its scripting API (DaVinciResolveScript + fusionscript):
Resolve Studio, with Preferences › System › General › External scripting using = Local.
Pure stdlib apart from that API; no Qt.
"""

import os
import sys


class ResolveError(Exception):
    pass


def _api_paths():
    if sys.platform.startswith("win"):
        api = os.environ.get("RESOLVE_SCRIPT_API") or os.path.join(
            os.environ.get("PROGRAMDATA", r"C:\ProgramData"), "Blackmagic Design", "DaVinci Resolve", "Support",
            "Developer", "Scripting")
        lib = os.environ.get("RESOLVE_SCRIPT_LIB") or r"C:\Program Files\Blackmagic Design\DaVinci Resolve\fusionscript.dll"
    elif sys.platform == "darwin":
        api = os.environ.get("RESOLVE_SCRIPT_API") or \
            "/Library/Application Support/Blackmagic Design/DaVinci Resolve/Developer/Scripting"
        lib = os.environ.get("RESOLVE_SCRIPT_LIB") or \
            "/Applications/DaVinci Resolve/DaVinci Resolve.app/Contents/Libraries/Fusion/fusionscript.so"
    else:
        api = os.environ.get("RESOLVE_SCRIPT_API") or "/opt/resolve/Developer/Scripting"
        lib = os.environ.get("RESOLVE_SCRIPT_LIB") or "/opt/resolve/libs/Fusion/fusionscript.so"
    return api, lib


def available():
    """True when Resolve's scripting module is installed on this machine."""
    api, lib = _api_paths()
    return os.path.exists(os.path.join(api, "Modules", "DaVinciResolveScript.py")) and os.path.exists(lib)


def _module():
    try:
        import DaVinciResolveScript as dvr
        return dvr
    except ImportError:
        pass
    api, lib = _api_paths()
    mod_dir = os.path.join(api, "Modules")
    if not os.path.exists(os.path.join(mod_dir, "DaVinciResolveScript.py")):
        raise ResolveError("DaVinci Resolve's scripting files weren't found. Is DaVinci Resolve installed?")
    os.environ.setdefault("RESOLVE_SCRIPT_API", api)
    os.environ.setdefault("RESOLVE_SCRIPT_LIB", lib)
    if mod_dir not in sys.path:
        sys.path.append(mod_dir)
    try:
        import DaVinciResolveScript as dvr
    except ImportError as e:
        raise ResolveError(f"Couldn't load DaVinci Resolve's scripting module: {e}")
    return dvr


def connect():
    """The running Resolve, or ResolveError with what to do about it."""
    dvr = _module()
    app = dvr.scriptapp("Resolve")
    if app is None:
        raise ResolveError("Couldn't reach DaVinci Resolve. Start Resolve (Studio), and check "
                           "Preferences > System > General > External scripting using = Local.")
    return app


def media_spec(item):
    """ImportMedia entry for a review media item: a dict with the frame range for an image
    sequence, a plain path for a movie or still."""
    kind = item.get("kind")
    if kind == "sequence" and item.get("prefix") is not None:
        pad = int(item.get("pad") or 4)
        folder = item.get("dir") or os.path.dirname(item.get("path", ""))
        path = os.path.join(folder, f"{item['prefix']}%0{pad}d{item['ext']}")   # e.g. sh010.%04d.exr
        return {"FilePath": path.replace("\\", "/"), "StartIndex": int(item["first"]), "EndIndex": int(item["last"])}
    # movies / stills: a plain path. (Resolve 21's {"FilePath": …} form only imports sequences;
    # for a movie it returns nothing.)
    return item["path"].replace("\\", "/")


def _folder(media_pool, parent, name):
    for sub in parent.GetSubFolderList() or []:
        if sub.GetName() == name:
            return sub
    return media_pool.AddSubFolder(parent, name)


def _unique_timeline_name(project, name):
    existing = set()
    for i in range(1, int(project.GetTimelineCount() or 0) + 1):
        tl = project.GetTimelineByIndex(i)
        if tl:
            existing.add(tl.GetName())
    if name not in existing:
        return name
    n = 2
    while f"{name} ({n})" in existing:
        n += 1
    return f"{name} ({n})"


def send_shots(shots, timeline_name, project_name=None, fps=None, app=None):
    """Import the shots and build a timeline. project_name None = the project open in
    Resolve; otherwise that project is opened (created if missing). Returns a summary."""
    app = app or connect()
    pm = app.GetProjectManager()
    if project_name:
        project = pm.LoadProject(project_name) or pm.CreateProject(project_name)
        if not project:
            raise ResolveError(f"Couldn't open or create the Resolve project '{project_name}'.")
        if fps and int(project.GetTimelineCount() or 0) == 0:
            project.SetSetting("timelineFrameRate", str(fps))   # only before the first timeline
    else:
        project = pm.GetCurrentProject()
        if not project:
            raise ResolveError("No project is open in DaVinci Resolve.")
    media_pool = project.GetMediaPool()
    root = media_pool.GetRootFolder()
    bin_ = _folder(media_pool, _folder(media_pool, root, "MuffinPipeline"), timeline_name)
    media_pool.SetCurrentFolder(bin_)

    clips, missing = [], []
    for shot in shots:
        item = shot.get("item") or {}
        if not item.get("path") or not (os.path.exists(item["path"]) or item.get("kind") == "sequence"):
            missing.append(shot.get("name", "?"))
            continue
        imported = media_pool.ImportMedia([media_spec(item)]) or []
        if not imported:
            missing.append(shot.get("name", "?"))
            continue
        clip = imported[0]
        try:
            clip.SetClipProperty("Clip Name", f"{shot.get('name', '')}_{shot.get('task', '')}_{shot.get('version', '')}")
            clip.SetMetadata({"Shot": shot.get("name", ""), "Comments": f"{shot.get('task', '')} {shot.get('version', '')}"})
        except Exception:
            pass
        clips.append(clip)
    if not clips:
        raise ResolveError("None of the shots could be imported into Resolve" +
                           (f" (missing: {', '.join(missing)})." if missing else "."))
    name = _unique_timeline_name(project, timeline_name)
    timeline = media_pool.CreateTimelineFromClips(name, clips)
    if not timeline:
        raise ResolveError("Resolve imported the media but couldn't create the timeline.")
    project.SetCurrentTimeline(timeline)
    try:
        app.OpenPage("edit")
    except Exception:
        pass
    return {"project": project.GetName(), "timeline": name, "clips": len(clips), "missing": missing}
