"""CLI helper to push a single task's status and/or thumbnail up to Kitsu.

Invoked as a fire-and-forget subprocess by the DCC addons (which may not have
gazu in their own Python). Runs in the system Python that has gazu installed and
reads the saved Kitsu credentials from the MuffinPipeline settings.

Usage:
    python core/kitsu_sync.py --registry <registry.json> --entity <name>
        --category Assets|Shots --task-type <MuffinPipeline task type>
        [--status <status>] [--comment <text>] [--author <user>]
        [--preview <movie | image | one frame of a sequence>] [--attach <file>]...
        (--thumbnail is the old name for --preview)

Silent no-op (exit 0) when not connectable, not linked, or anything is missing —
it must never disrupt the DCC.
"""

import os
import sys
import json
import argparse

# Make `core` importable when run as a standalone script.
_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(_HERE)
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)
if __name__ == "__main__":   # run as its own process: use the bundled packages (gazu) in vendor/
    import vendor_path
    vendor_path.activate()

from core.kitsu import KitsuManager, CGP_TO_KITSU_TASK_TYPE  # noqa: E402
# Absolute import: this file runs as a standalone script (no parent package), so the
# old `from . import paths` raised ImportError and silently killed every DCC sync.
from core import paths  # noqa: E402


def _log(msg):
    print(f"MuffinPipeline kitsu_sync: {msg}")


def _load_settings():
    settings_path = paths.system_file("settings.json")
    try:
        with open(settings_path, "r") as f:
            return json.load(f)
    except Exception:
        return {}


def _find_kitsu_id(registry_path):
    """Look up the Kitsu project id for the project that owns this registry."""
    project_root = os.path.normpath(os.path.dirname(registry_path))
    projects_root = os.path.dirname(project_root)
    index = os.path.join(projects_root, "project_index.json")
    try:
        with open(index, "r") as f:
            projects = json.load(f)
    except Exception:
        return None
    for p in projects:
        if os.path.normpath(p.get("path", "")) == project_root:
            return p.get("kitsu_id") or (p.get("kitsu_unlinked") or {}).get("kitsu_id")
    return None


_MOVIE_EXT = (".mov", ".mp4", ".mkv", ".avi", ".webm", ".mxf")
_WEB_STILL = (".png", ".jpg", ".jpeg")


def _ffmpeg():
    import shutil
    return shutil.which("ffmpeg")


def _previewable(src):
    """Turn review media into something Kitsu can show. Returns (path, temp_dir).
    movie -> as is; frame sequence -> H.264 mp4 (ffmpeg); single EXR/TIF/DPX -> jpg;
    png/jpg -> as is. EXR is scene-linear, so ffmpeg applies the sRGB curve to it."""
    import subprocess
    import tempfile
    from core import review
    ext = os.path.splitext(src)[1].lower()
    if ext in _MOVIE_EXT:
        return src, None
    items = review.items_from_paths([src])
    item = items[0] if items else {"kind": "image", "path": src}
    ff = _ffmpeg()
    # EXR is scene-linear: convert to sRGB with zscale (ffmpeg 9 dropped the exr decoder's
    # apply_trc option). If a build has no zscale, retry without it (darker, but shows).
    to_srgb = ["zscale=tin=linear:t=iec61966-2-1"] if ext == ".exr" else []

    def run(vf_parts, inputs, out_args, out):
        for parts in ([*to_srgb, *vf_parts], vf_parts) if to_srgb else (vf_parts,):
            vf = ["-vf", ",".join(parts)] if parts else []
            r = subprocess.run([ff, "-y", "-loglevel", "error", *inputs, *vf, *out_args, out],
                               capture_output=True, text=True)
            if r.returncode == 0 and os.path.exists(out):
                return True
            _log("ffmpeg failed: " + (r.stderr or "").strip()[-200:])
        return False

    if item["kind"] == "sequence" and ff:
        tmp = tempfile.mkdtemp(prefix="muffin_kitsu_")
        out = os.path.join(tmp, f"{item['prefix'].rstrip('._') or 'review'}.mp4")
        pattern = os.path.join(item["dir"], f"{item['prefix']}%0{item['pad']}d{item['ext']}")
        if run(["scale=trunc(iw/2)*2:trunc(ih/2)*2", "format=yuv420p"],
               ["-framerate", "24", "-start_number", str(item["first"]), "-i", pattern],
               ["-c:v", "libx264", "-crf", "20"], out):
            return out, tmp
        src, ext = item["path"], item["ext"].lower()   # fall back to the first frame
    if ext in _WEB_STILL:
        return src, None
    if ff:
        tmp = tempfile.mkdtemp(prefix="muffin_kitsu_")
        out = os.path.join(tmp, os.path.splitext(os.path.basename(src))[0] + ".jpg")
        if run([], ["-i", src], ["-frames:v", "1"], out):
            return out, tmp
    _log(f"can't make a Kitsu preview from {os.path.basename(src)} (no ffmpeg?)")
    return None, None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--registry", required=True)
    ap.add_argument("--entity", required=True)
    ap.add_argument("--category", default="Assets")
    ap.add_argument("--task-type", dest="task_type", required=True)
    ap.add_argument("--status", default="")
    ap.add_argument("--thumbnail", default="")
    ap.add_argument("--comment", default="")
    ap.add_argument("--preview", default="",
                    help="review media: movie, image, or one frame of a sequence (encoded to mp4)")
    ap.add_argument("--attach", action="append", default=[],
                    help="file attached to the comment (e.g. a drawn-over frame); repeatable")
    ap.add_argument("--author", default="", help="pipeline user, prefixed to the comment text")
    args = ap.parse_args()

    if not KitsuManager.available():
        _log("gazu not available; skipping.")
        return 0

    kid = _find_kitsu_id(args.registry)
    if not kid:
        _log("project not linked to Kitsu; skipping.")
        return 0

    s = _load_settings()
    host, email, pw = s.get("kitsu_host", ""), s.get("kitsu_email", ""), s.get("kitsu_pass", "")
    if not (host and email and pw):
        _log("no saved Kitsu credentials (enable Remember in the Kitsu dialog); skipping.")
        return 0

    km = KitsuManager()
    ok, msg = km.connect(host, email, pw)
    if not ok:
        _log(f"connect failed: {msg}")
        return 0

    import gazu

    try:
        kproj = gazu.project.get_project(kid)
    except Exception as e:
        _log(f"could not load Kitsu project: {e}")
        return 0

    # Resolve the entity (asset or shot) by name.
    entity = None
    try:
        if args.category == "Assets":
            entity = gazu.asset.get_asset_by_name(kproj, args.entity)
        else:
            shots = gazu.shot.all_shots_for_project(kproj)
            entity = next((sh for sh in shots if sh.get("name") == args.entity), None)
    except Exception as e:
        _log(f"entity lookup failed: {e}")
    if not entity:
        _log(f"entity '{args.entity}' not found on Kitsu; skipping.")
        return 0

    # Resolve the task on that entity matching the task type.
    kitsu_tt_name = CGP_TO_KITSU_TASK_TYPE.get(args.task_type, args.task_type)
    try:
        if args.category == "Assets":
            tasks = gazu.task.all_tasks_for_asset(entity)
        else:
            tasks = gazu.task.all_tasks_for_shot(entity)
    except Exception as e:
        _log(f"task lookup failed: {e}")
        return 0
    task = next((t for t in tasks if (t.get("task_type_name") or "").lower() == kitsu_tt_name.lower()), None)
    if not task:
        _log(f"task '{kitsu_tt_name}' not found on '{args.entity}'; skipping.")
        return 0

    # One Kitsu comment carries everything: status change (or the current status), the
    # note, drawn-over frames as attachments, and the review media as its preview.
    note = args.comment.strip()
    if args.author and note:
        note = f"[{args.author}] {note}"
    preview_src = args.preview or args.thumbnail
    attachments = [a for a in args.attach if a and os.path.exists(a)]
    if not (args.status or note or preview_src or attachments):
        _log("nothing to send.")
        return 0

    status_obj = None
    if args.status:
        try:
            status_obj = gazu.task.get_task_status_by_name(args.status)
            if not status_obj:
                _log(f"Kitsu has no status named '{args.status}'; keeping the current one.")
        except Exception as e:
            _log(f"status lookup failed: {e}")
    if status_obj is None:
        try:
            full = gazu.task.get_task(task["id"])
            status_obj = gazu.task.get_task_status(full["task_status_id"])
        except Exception as e:
            _log(f"could not read the current status: {e}")
            return 0

    text = note or ("Submitted for review from MuffinPipeline" if preview_src else
                    "Status updated from MuffinPipeline" if args.status else "")
    try:
        comment = gazu.task.add_comment(task, status_obj, text, attachments=attachments or None)
        _log(f"comment posted (status {status_obj.get('name')}, {len(attachments)} attachment(s)).")
    except Exception as e:
        _log(f"comment post failed: {e}")
        return 0

    if preview_src and os.path.exists(preview_src):
        tmp_dir = None
        try:
            path, tmp_dir = _previewable(preview_src)
            if path:
                preview = gazu.task.add_preview(task, comment, path)
                try:
                    gazu.task.set_main_preview(preview)
                except Exception:
                    pass
                _log("preview uploaded to Kitsu: " + os.path.basename(path))
        except Exception as e:
            _log(f"preview upload failed: {e}")
        finally:
            if tmp_dir:
                import shutil
                shutil.rmtree(tmp_dir, ignore_errors=True)

    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as e:
        _log(f"unexpected error: {e}")
        sys.exit(0)
