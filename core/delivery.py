"""Client delivery: burn-ins on review movies, delivery presets, and the delivery run.

Burn-ins
    burnin_filter(info, fps) builds an ffmpeg filter chain (two translucent bars with
    project / shot · task top-left, version + artist top-right, date bottom-left and a
    start-frame-aware frame counter bottom-right). make_review_movie() turns a review
    media item (sequence / movie / still) into an H.264 mp4 with those burn-ins.
    reviews.encode_movie(..., burnin={...}) uses the same chain for playblasts.

Presets
    A preset is a dict:
        {"name": "ProRes 422 HQ mov",
         "kind": "movie" | "sequence",        # one file per shot, or one file per frame
         "format": "mov",                     # output extension, also the {ext} token
         "codec_args": ["-c:v", "prores_ks", ...],
         "pix_fmt": "yuv422p10le",
         "colour": "linear_to_srgb" | "none", # applied only to scene-linear sources (EXR/HDR)
         "burnins": False,
         "template": "{project}_{shot}_{task}_{version}.{ext}"}
    Naming tokens: {project} {shot} {task} {version} {frame} {ext} {date}. A template may
    contain sub-folders ("{shot}/{project}_{shot}.{frame}.{ext}"); {frame} is dropped for
    movie presets. The list lives per project in <project>/.pipeline/delivery_presets.json
    (written with the defaults the first time) so a studio can edit / add its own.

Delivery
    plan_delivery() works out, without writing anything, which version of each task goes
    out and the output paths; run_delivery() copies (renamed, md5 while copying) or
    encodes, then writes delivery_manifest_<stamp>.csv/.json into the output folder.

Pure stdlib + the ffmpeg executable (no Qt) so it can run inside DCCs too.
"""

import copy
import csv
import hashlib
import json
import os
import re
import shutil
import subprocess
import threading
from datetime import datetime



LINEAR_EXT = {".exr", ".hdr"}
TO_SRGB = "zscale=tin=linear:t=iec61966-2-1"
FONT_CANDIDATES = (
    "C:/Windows/Fonts/segoeui.ttf",
    "C:/Windows/Fonts/arial.ttf",
    "C:/Windows/Fonts/consola.ttf",
    "C:/Windows/Fonts/tahoma.ttf",
    "/System/Library/Fonts/Supplemental/Arial.ttf",
    "/Library/Fonts/Arial.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    "/usr/share/fonts/dejavu/DejaVuSans.ttf",
)
TOKENS = ("project", "shot", "task", "version", "frame", "ext", "date")

DEFAULT_PRESETS = [
    {"name": "EXR sequence (renamed)", "kind": "sequence", "format": "exr",
     "codec_args": ["-compression", "zip16"], "pix_fmt": "", "colour": "none", "burnins": False,
     "template": "{project}_{shot}_{task}_{version}.{frame}.{ext}"},
    {"name": "ProRes 422 HQ mov", "kind": "movie", "format": "mov",
     "codec_args": ["-c:v", "prores_ks", "-profile:v", "3", "-vendor", "apl0"],
     "pix_fmt": "yuv422p10le", "colour": "linear_to_srgb", "burnins": False,
     "template": "{project}_{shot}_{task}_{version}.{ext}"},
    {"name": "H.264 review mp4 with burn-ins", "kind": "movie", "format": "mp4",
     "codec_args": ["-c:v", "libx264", "-crf", "18", "-preset", "medium", "-movflags", "+faststart"],
     "pix_fmt": "yuv420p", "colour": "linear_to_srgb", "burnins": True,
     "template": "{project}_{shot}_{task}_{version}_review.{ext}"},
    {"name": "PNG stills", "kind": "sequence", "format": "png",
     "codec_args": [], "pix_fmt": "rgb24", "colour": "linear_to_srgb", "burnins": False,
     "template": "{project}_{shot}_{task}_{version}.{frame}.{ext}"},
]


# ---- small helpers ------------------------------------------------------------

def _ffmpeg():
    return shutil.which("ffmpeg")


def _flags():
    return subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0


def font_path():
    """First existing font file for drawtext ('' when none — ffmpeg then uses fontconfig)."""
    for f in FONT_CANDIDATES:
        if os.path.isfile(f):
            return f
    return ""


def _esc_opt(s):
    """Escape a value for a drawtext option inside a -vf string: level 1 (filter option
    parser: \\ ' :) then level 2 (filtergraph parser: \\ ' [ ] , ;)."""
    s = str(s)
    for ch in ("\\", "'", ":"):
        s = s.replace(ch, "\\" + ch)
    for ch in ("\\", "'", "[", "]", ",", ";"):
        s = s.replace(ch, "\\" + ch)
    return s


def escape_text(s):
    """Literal text for drawtext's text= option: neutralise text expansion (\\ and %)
    first, then the option and filtergraph levels."""
    s = str(s).replace("\r", " ").replace("\n", " ")
    s = s.replace("\\", "\\\\").replace("%", "\\%")
    return _esc_opt(s)


def project_info(project_path):
    """{"name", "fps", "color_management"} from registry.json, fps falling back to the
    hub's project_index.json entry (create_project stores fps there)."""
    info = {"name": os.path.basename(os.path.normpath(project_path)), "fps": 24.0,
            "color_management": ""}
    try:
        with open(os.path.join(project_path, "registry.json"), "r") as f:
            data = json.load(f)
        info["name"] = data.get("project_name") or info["name"]
        info["color_management"] = data.get("color_management", "")
        if data.get("fps"):
            info["fps"] = float(data["fps"])
            return info
    except (OSError, ValueError, TypeError):
        pass
    index = os.path.join(os.path.dirname(os.path.normpath(project_path)), "project_index.json")
    try:
        with open(index, "r") as f:
            for p in json.load(f):
                if os.path.normpath(p.get("path", "")) == os.path.normpath(project_path):
                    if p.get("fps"):
                        info["fps"] = float(p["fps"])
                    info["color_management"] = info["color_management"] or p.get("color_management", "")
    except (OSError, ValueError, TypeError):
        pass
    return info


# ---- burn-ins -------------------------------------------------------------------

def burnin_filter(info, fps=24.0):
    """ffmpeg filter chain (string, comma-joined) drawing the burn-ins.

    info keys (all optional): project, shot, task, version ("v003" or 3), artist, date
    (default today), start_frame (default 1), end_frame, fontfile.
    Layout: top-left "project  ·  shot · task", top-right "version  ·  artist",
    bottom-left "date  ·  fps", bottom-right frame counter (start_frame + n)."""
    info = info or {}
    ver = info.get("version", "")
    if isinstance(ver, int):
        ver = f"v{ver:03d}"
    shot_task = " · ".join(x for x in (info.get("shot", ""), info.get("task", "")) if x)
    tl = "  ·  ".join(x for x in (info.get("project", ""), shot_task) if x)
    tr = "  ·  ".join(x for x in (str(ver), info.get("artist", "")) if x)
    date = info.get("date") or datetime.now().strftime("%Y-%m-%d")
    try:
        fps_s = f"{float(fps or 24):g} fps"
    except (TypeError, ValueError):
        fps_s = ""
    bl = "  ·  ".join(x for x in (date, fps_s) if x)
    try:
        start = int(info.get("start_frame", 1))
    except (TypeError, ValueError):
        start = 1
    end = info.get("end_frame")
    pad = max(4, len(str(abs(int(end)))) if end not in (None, "") else 4)
    # counter: expansion text, so only option/graph levels are escaped
    counter_txt = _esc_opt("%{eif:n+" + str(start) + ":d:" + str(pad) + "}")
    if end not in (None, ""):
        counter_txt += escape_text(f"  /  {int(end):0{pad}d}")

    font = info.get("fontfile") or font_path()
    size = _esc_opt("max(12,h*0.026)")
    margin = _esc_opt("max(8,w*0.014)")
    base = []
    if font:
        base.append("fontfile=" + _esc_opt(font))
    base += [f"fontsize={size}", "fontcolor=white", "shadowcolor=black@0.6", "shadowx=1", "shadowy=1"]
    common = ":".join(base)
    bar = _esc_opt("max(22,ih*0.05)")
    top_y = _esc_opt("(max(22,h*0.05)-th)/2")
    bot_y = _esc_opt("h-(max(22,h*0.05)+th)/2")
    right_x = _esc_opt("w-tw-max(8,w*0.014)")
    chain = [
        f"drawbox=x=0:y=0:w=iw:h={bar}:color=black@0.55:t=fill",
        f"drawbox=x=0:y={_esc_opt('ih-max(22,ih*0.05)')}:w=iw:h={bar}:color=black@0.55:t=fill",
    ]
    for text, x, y, raw in ((tl, margin, top_y, False), (tr, right_x, top_y, False),
                            (bl, margin, bot_y, False), (counter_txt, right_x, bot_y, True)):
        if not text:
            continue
        t = text if raw else escape_text(text)
        chain.append(f"drawtext={common}:text={t}:x={x}:y={y}")
    return ",".join(chain)


# ---- ffmpeg runner -----------------------------------------------------------------

def _cancelled(cancel_flag):
    if cancel_flag is None:
        return False
    if hasattr(cancel_flag, "is_set"):
        return cancel_flag.is_set()
    if callable(cancel_flag):
        return bool(cancel_flag())
    return bool(cancel_flag)


def _run_ffmpeg(args, on_frame=None, cancel_flag=None):
    """Run ffmpeg with -progress so frame counts stream back. Returns (rc, stderr);
    rc is None when cancelled (the process is killed)."""
    ff = _ffmpeg()
    if not ff:
        return 1, "ffmpeg not found on PATH"
    cmd = [ff, "-y", "-hide_banner", "-loglevel", "error", "-nostats", "-progress", "pipe:1", *args]
    p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, stdin=subprocess.DEVNULL,
                         text=True, encoding="utf-8", errors="replace", creationflags=_flags())
    err = []
    t = threading.Thread(target=lambda: err.append(p.stderr.read()), daemon=True)
    t.start()
    killed = False
    for line in p.stdout:
        if _cancelled(cancel_flag):
            p.kill()
            killed = True
            break
        if line.startswith("frame=") and on_frame:
            try:
                on_frame(int(line.split("=", 1)[1]))
            except ValueError:
                pass
    p.wait()
    t.join(timeout=5)
    return (None if killed else p.returncode), "".join(err)


def _input_args(item, fps, still_frames=None):
    """ffmpeg input args for a review media item, and its frame count (or None)."""
    kind = item.get("kind")
    if kind == "sequence":
        pattern = os.path.join(item["dir"], f"{item['prefix']}%0{item['pad']}d{item['ext']}")
        n = item.get("count") or (item["last"] - item["first"] + 1)
        return ["-framerate", f"{float(fps or 24):g}", "-start_number", str(item["first"]),
                "-i", pattern], n
    if kind == "movie":
        return ["-i", item["path"]], None
    n = still_frames or max(1, int(round(float(fps or 24))))
    return ["-loop", "1", "-framerate", f"{float(fps or 24):g}", "-i", item["path"]], n


def _source_ext(item):
    return (item.get("ext") or os.path.splitext(item.get("path", ""))[1]).lower()


def _vf(item, colour, burnin_info, fps, pix_fmt, use_zscale=True, even=True):
    parts = []
    if colour == "linear_to_srgb" and use_zscale and _source_ext(item) in LINEAR_EXT:
        parts.append(TO_SRGB)
    if burnin_info is not None:
        parts.append(burnin_filter(burnin_info, fps))
    if even:
        parts.append("scale=trunc(iw/2)*2:trunc(ih/2)*2")
    if pix_fmt:
        parts.append(f"format={pix_fmt}")
    return ",".join(parts)


def _encode(item, out_path, *, fps, codec_args, pix_fmt, colour, burnin_info,
            out_opts=(), frames=None, still_frames=None, on_frame=None, cancel_flag=None, even=True):
    """One ffmpeg encode with the EXR->sRGB retry-without-zscale fallback."""
    inp, n = _input_args(item, fps, still_frames)
    frames = frames or (n if item.get("kind") == "image" else None)
    tries = [True, False] if (colour == "linear_to_srgb" and _source_ext(item) in LINEAR_EXT) else [True]
    last = ""
    for z in tries:
        vf = _vf(item, colour, burnin_info, fps, pix_fmt, use_zscale=z, even=even)
        args = [*inp]
        if vf:
            args += ["-vf", vf]
        if frames:
            args += ["-frames:v", str(frames)]
        args += ["-an", *codec_args, *out_opts, out_path]
        rc, err = _run_ffmpeg(args, on_frame, cancel_flag)
        if rc is None:
            return None, "cancelled"
        if rc == 0:
            return True, ""
        last = (err or "").strip()
        if "zscale" not in last.lower():
            break
    return False, last[-600:]


def make_review_movie(media_item, out_path, info, fps=24.0, on_frame=None, cancel_flag=None):
    """Sequence / movie / still -> H.264 mp4 with burn-ins (EXR through zscale to sRGB).
    Returns out_path; raises RuntimeError with ffmpeg's message on failure."""
    if not _ffmpeg():
        raise RuntimeError("ffmpeg not found on PATH")
    info = dict(info or {})
    if media_item.get("kind") == "sequence":
        info.setdefault("start_frame", media_item.get("first", 1))
        info.setdefault("end_frame", media_item.get("last"))
    os.makedirs(os.path.dirname(os.path.abspath(out_path)) or ".", exist_ok=True)
    ok, err = _encode(media_item, out_path, fps=fps,
                      codec_args=["-c:v", "libx264", "-crf", "18", "-movflags", "+faststart"],
                      pix_fmt="yuv420p", colour="linear_to_srgb", burnin_info=info,
                      on_frame=on_frame, cancel_flag=cancel_flag)
    if ok is None:
        raise RuntimeError("cancelled")
    if not ok or not os.path.exists(out_path):
        raise RuntimeError("review movie encode failed: " + err)
    return out_path


# ---- presets ---------------------------------------------------------------------

def presets_path(project_path):
    return os.path.join(project_path, ".pipeline", "delivery_presets.json")


def _valid_preset(p):
    return isinstance(p, dict) and p.get("name") and p.get("format") and p.get("kind") in ("movie", "sequence")


def load_presets(project_path=None):
    """The project's preset list (file written with the defaults the first time).
    Missing keys are filled from the defaults; a broken file falls back to them."""
    defaults = copy.deepcopy(DEFAULT_PRESETS)
    if not project_path:
        return defaults
    path = presets_path(project_path)
    if not os.path.isfile(path):
        try:
            save_presets(project_path, defaults)
        except OSError:
            pass
        return defaults
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        items = data.get("presets", data) if isinstance(data, dict) else data
        out = []
        for p in items:
            if not _valid_preset(p):
                continue
            q = {"codec_args": [], "pix_fmt": "", "colour": "none", "burnins": False,
                 "template": "{project}_{shot}_{task}_{version}" +
                             (".{frame}" if p.get("kind") == "sequence" else "") + ".{ext}"}
            q.update(p)
            out.append(q)
        return out or defaults
    except (OSError, ValueError, TypeError):
        return defaults


def save_presets(project_path, presets):
    path = presets_path(project_path)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump({"presets": list(presets)}, f, indent=2)
    os.replace(tmp, path)


def save_preset(project_path, preset):
    """Add or replace (by name) one preset in the project's file."""
    presets = [p for p in load_presets(project_path) if p.get("name") != preset.get("name")]
    presets.append(dict(preset))
    save_presets(project_path, presets)


def get_preset(name, project_path=None):
    return next((p for p in load_presets(project_path) if p.get("name") == name), None)


# ---- naming ------------------------------------------------------------------------

def _clean(v):
    return re.sub(r"[^\w.\-]+", "_", str(v)).strip("_") or "x"


class _Keep(dict):
    def __missing__(self, key):
        return "{" + key + "}"


def render_name(template, tokens, frame=None, pad=4, movie=False):
    """Fill a naming template. frame=None + movie=False leaves "{frame}" for later;
    movie=True drops {frame} (and the separator in front of it)."""
    vals = {k: _clean(v) for k, v in tokens.items() if v not in (None, "")}
    t = template.replace("\\", "/")
    if movie:
        t = re.sub(r"[._\-]?\{frame\}", "", t)
    elif frame is not None:
        vals["frame"] = f"{int(frame):0{pad}d}"
    name = t.format_map(_Keep(vals))
    parts = [p for p in name.split("/") if p not in ("", ".", "..")]
    return "/".join(parts)


def example_name(template, preset=None, project="Proj"):
    """A sample file name for the UI's live preview."""
    movie = (preset or {}).get("kind") == "movie"
    tokens = {"project": project, "shot": "SH010", "task": "Comp", "version": "v003",
              "ext": (preset or {}).get("format", "exr"), "date": datetime.now().strftime("%Y%m%d")}
    return render_name(template, tokens, frame=None if movie else 1001, movie=movie)


# ---- version picking -----------------------------------------------------------------

def _done_time(project_path, task):
    """When the task became Done: last 'Done' comment in its review thread, else the
    registry's status_changed_by. None when it isn't Done."""
    if task.get("status") != "Done":
        return None
    from . import reviews
    times = [e.get("time", "") for e in reviews.history(project_path, task["id"])["entries"]
             if e.get("type") == "comment" and e.get("status") == "Done"]
    by = task.get("status_changed_by") or {}
    if by.get("status") == "Done" and by.get("time"):
        times.append(by["time"])
    return max(times) if times else None


def pick_revision(project_path, task, version="approved"):
    """(submit_entry or None, approved: bool, note). "approved" = newest version submitted
    before the task became Done; falls back to the latest with a note saying so."""
    from . import reviews
    revs = reviews.revisions(project_path, task["id"])
    if not revs:
        return None, False, "no submitted version"
    if version != "approved":
        return revs[0], False, ""
    done = _done_time(project_path, task)
    if task.get("status") != "Done":
        return revs[0], False, "task not Done - sending latest"
    if not done:
        return revs[0], False, "approval time unknown - sending latest"
    ok = [r for r in revs if r.get("time", "") <= done]
    if not ok:
        return revs[0], False, "no version before approval - sending latest"
    return ok[0], True, ""


def _pick_media(entry, preset):
    """Best media item of a version for this preset: sequences first, then movies,
    then stills; for a sequence preset prefer a sequence with the same extension."""
    media = [m for m in entry.get("media", []) if m.get("path")]
    want = "." + preset.get("format", "").lower()

    def rank(m):
        k = m.get("kind")
        return (k == "sequence", _source_ext(m) == want, k == "movie", m.get("count", 0))
    media.sort(key=rank, reverse=True)
    return media[0] if media else None


# ---- plan ------------------------------------------------------------------------------

def plan_delivery(project_path, task_ids, preset, out_dir, version="approved", template=None):
    """Work out what will be delivered, without writing anything.

    Returns a list of jobs:
      {"task_id", "shot", "task", "category", "status", "rev", "version", "author",
       "approved", "warnings": [...], "skip": reason or "", "source": media item,
       "action": "copy" | "encode", "kind": "movie" | "sequence",
       "output": movie path or the first frame, "outputs": [paths],
       "copies": [(src, dst)] (copy action), "frames": "1001-1010" or "",
       "pattern"/"start_number"/"pad" (sequence encodes), "info" (burn-ins), "fps",
       "preset", "out_dir"}"""
    from .registry import TaskRegistry
    project_path = os.path.normpath(project_path)
    out_dir = os.path.normpath(out_dir)
    pinfo = project_info(project_path)
    fps = pinfo["fps"]
    template = template or preset.get("template") or "{project}_{shot}_{task}_{version}.{frame}.{ext}"
    tasks = {t["id"]: t for t in TaskRegistry(project_path).tasks}
    today = datetime.now()
    movie = preset.get("kind") == "movie"
    jobs, seen = [], {}
    for tid in task_ids:
        task = tasks.get(tid)
        job = {"task_id": tid, "shot": (task or {}).get("name", "?"), "task": (task or {}).get("type", ""),
               "category": (task or {}).get("category", ""), "status": (task or {}).get("status", ""),
               "rev": None, "version": "", "author": "", "approved": False, "warnings": [],
               "skip": "", "source": None, "action": "", "kind": preset.get("kind"),
               "output": "", "outputs": [], "copies": [], "frames": "", "fps": fps,
               "preset": dict(preset), "out_dir": out_dir, "template": template}
        jobs.append(job)
        if task is None:
            job["skip"] = "task not found"
            continue
        entry, approved, note = pick_revision(project_path, task, version)
        if note and entry:
            job["warnings"].append(note)
        if not entry:
            job["skip"] = note or "no submitted version"
            continue
        item = _pick_media(entry, preset)
        if not item:
            job["skip"] = "version has no media"
            continue
        vlabel = f"v{int(entry.get('rev', 0)):03d}"
        job.update({"rev": entry.get("rev"), "version": vlabel, "author": entry.get("author", ""),
                    "approved": approved, "source": item, "submitted": entry.get("time", "")})
        tokens = {"project": pinfo["name"], "shot": task.get("name", ""), "task": task.get("type", ""),
                  "version": vlabel, "ext": preset.get("format", ""), "date": today.strftime("%Y%m%d")}
        src_ext = _source_ext(item)
        kind = item.get("kind")
        if kind == "sequence":
            first, last = item["first"], item["last"]
            if item.get("count") and item["count"] != last - first + 1:
                job["warnings"].append(f"sequence has gaps ({item['count']} of {last - first + 1} frames)")
        else:
            first = task.get("frame_start") if isinstance(task.get("frame_start"), int) else 1
            last = None
        job["info"] = {"project": pinfo["name"], "shot": task.get("name", ""), "task": task.get("type", ""),
                       "version": vlabel, "artist": entry.get("author", ""),
                       "date": today.strftime("%Y-%m-%d"), "start_frame": first,
                       "end_frame": last}
        if movie:
            if kind == "movie" and src_ext == "." + preset.get("format", "").lower() \
                    and not preset.get("burnins") and not preset.get("codec_args"):
                job["action"] = "copy"
            else:
                job["action"] = "encode"
            rel = render_name(template, tokens, movie=True)
            out = os.path.normpath(os.path.join(out_dir, rel))
            job["output"], job["outputs"] = out, [out]
            if job["action"] == "copy":
                job["copies"] = [(item["path"], out)]
            job["frames"] = f"{first}-{last}" if last is not None else ""
        else:
            pad = max(int(item.get("pad") or 4), 4)
            rel_t = render_name(template, tokens, frame=None)
            if "{frame}" not in rel_t:   # a sequence must be numbered
                stem, ext = os.path.splitext(rel_t)
                rel_t = f"{stem}.{{frame}}{ext}"
            same = src_ext == "." + preset.get("format", "").lower()
            linear_fix = preset.get("colour") == "linear_to_srgb" and src_ext in LINEAR_EXT
            if kind == "sequence" and same and not linear_fix and not preset.get("burnins"):
                job["action"] = "copy"
                for fr in range(first, last + 1):
                    src = os.path.join(item["dir"], f"{item['prefix']}{fr:0{item['pad']}d}{item['ext']}")
                    if not os.path.isfile(src):
                        continue
                    dst = os.path.normpath(os.path.join(out_dir, rel_t.replace("{frame}", f"{fr:0{pad}d}")))
                    job["copies"].append((src, dst))
                    job["outputs"].append(dst)
            elif kind == "image" and same and not linear_fix and not preset.get("burnins"):
                job["action"] = "copy"
                dst = os.path.normpath(os.path.join(out_dir, rel_t.replace("{frame}", f"{first:0{pad}d}")))
                job["copies"] = [(item["path"], dst)]
                job["outputs"] = [dst]
                last = first
            else:
                job["action"] = "encode"
                if kind == "image":
                    last = first
                if last is not None:
                    job["outputs"] = [os.path.normpath(os.path.join(out_dir, rel_t.replace("{frame}", f"{fr:0{pad}d}")))
                                      for fr in range(first, last + 1)]
                pat = rel_t.replace("%", "%%").replace("{frame}", f"%0{pad}d")
                job["pattern"] = os.path.normpath(os.path.join(out_dir, pat))
                job["start_number"] = first
                job["pad"] = pad
            job["frames"] = f"{first}-{last}" if last is not None else f"{first}-"
            job["output"] = job["outputs"][0] if job["outputs"] else job.get("pattern", "")
        for o in job["outputs"]:
            key = os.path.normcase(o)
            if key in seen:
                job["warnings"].append(f"output name clashes with {seen[key]} - add {{task}}/{{version}} to the template")
                break
            seen[key] = f"{job['shot']} {job['task']}"
        if os.path.exists(job["output"] or ""):
            job["warnings"].append("output exists and will be overwritten")
    return jobs


# ---- run ---------------------------------------------------------------------------------

def _copy_md5(src, dst, chunk=4 << 20):
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    h = hashlib.md5()
    tmp = dst + ".part"
    with open(src, "rb") as fi, open(tmp, "wb") as fo:
        while True:
            b = fi.read(chunk)
            if not b:
                break
            h.update(b)
            fo.write(b)
    shutil.copystat(src, tmp)
    os.replace(tmp, dst)
    return h.hexdigest()


def md5_file(path, chunk=4 << 20):
    h = hashlib.md5()
    with open(path, "rb") as f:
        while True:
            b = f.read(chunk)
            if not b:
                break
            h.update(b)
    return h.hexdigest()


def _job_units(job):
    if job.get("skip"):
        return 0
    if job["action"] == "copy":
        return max(1, len(job["copies"]))
    if job["kind"] == "sequence" and job["outputs"]:
        return len(job["outputs"])
    src = job.get("source") or {}
    if src.get("kind") == "sequence":
        return src.get("count") or (src["last"] - src["first"] + 1)
    return 1


def run_delivery(jobs, progress_cb=None, cancel_flag=None):
    """Execute planned jobs. progress_cb(done_units, total_units, message);
    cancel_flag: threading.Event, a callable returning True, or a truthy value.

    Writes delivery_manifest_<stamp>.csv and .json into each job's out_dir and returns
    {"delivered", "failed", "skipped", "cancelled", "files", "manifest_csv",
     "manifest_json", "jobs": [per-job result]}."""
    total = sum(_job_units(j) for j in jobs) or 1
    done = [0]
    results, files = [], []
    cancelled = False

    def report(msg, extra=0):
        if progress_cb:
            try:
                progress_cb(min(done[0] + extra, total), total, msg)
            except Exception:
                pass

    for job in jobs:
        res = {"shot": job["shot"], "task": job["task"], "version": job["version"],
               "approved": job["approved"], "frames": job["frames"], "status": "",
               "error": "", "warnings": list(job.get("warnings", [])), "outputs": []}
        results.append(res)
        if job.get("skip"):
            res["status"] = "skipped"
            res["error"] = job["skip"]
            continue
        if cancelled or _cancelled(cancel_flag):
            cancelled = True
            res["status"] = "cancelled"
            continue
        label = f"{job['shot']} {job['task']} {job['version']}"
        units = _job_units(job)
        try:
            if job["action"] == "copy":
                for i, (src, dst) in enumerate(job["copies"]):
                    if _cancelled(cancel_flag):
                        cancelled = True
                        break
                    report(f"Copying {label}  {os.path.basename(dst)}")
                    digest = _copy_md5(src, dst)
                    files.append({"shot": job["shot"], "task": job["task"], "version": job["version"],
                                  "frame": _frame_of(dst, job), "source": src, "output": dst,
                                  "md5": digest, "action": "copy"})
                    res["outputs"].append(dst)
                    done[0] += 1
                res["status"] = "cancelled" if cancelled else "ok"
            else:
                start_units = done[0]
                report(f"Encoding {label}")
                ok, err = _run_job_encode(job, lambda n: report(f"Encoding {label}  frame {n}",
                                                                min(n, units)), cancel_flag)
                done[0] = start_units + units
                if ok is None:
                    cancelled = True
                    res["status"] = "cancelled"
                    _remove_partial(job)
                elif not ok:
                    res["status"] = "failed"
                    res["error"] = err
                else:
                    outs = job["outputs"] if job["kind"] == "movie" else _existing_frames(job)
                    for o in outs:
                        if os.path.isfile(o):
                            files.append({"shot": job["shot"], "task": job["task"], "version": job["version"],
                                          "frame": _frame_of(o, job), "source": job["source"]["path"],
                                          "output": o, "md5": md5_file(o), "action": "encode"})
                            res["outputs"].append(o)
                    res["status"] = "ok" if res["outputs"] else "failed"
                    if not res["outputs"]:
                        res["error"] = "ffmpeg produced no output"
        except Exception as e:   # one bad shot must not stop the delivery
            res["status"] = "failed"
            res["error"] = str(e)
        report(f"{label}: {res['status']}")

    summary = {"delivered": sum(r["status"] == "ok" for r in results),
               "failed": sum(r["status"] == "failed" for r in results),
               "skipped": sum(r["status"] == "skipped" for r in results),
               "cancelled": cancelled, "files": len(files), "jobs": results,
               "manifest_csv": "", "manifest_json": ""}
    out_dirs = sorted({j["out_dir"] for j in jobs if j.get("out_dir")})
    if out_dirs and (files or results):
        csv_p, json_p = _write_manifest(out_dirs[0], jobs, results, files, summary)
        summary["manifest_csv"], summary["manifest_json"] = csv_p, json_p
    done[0] = total
    report("Cancelled" if cancelled else "Delivery finished")
    return summary


def _frame_of(path, job):
    if job["kind"] == "movie":
        return ""
    m = re.search(r"(\d+)\.[^.\\/]+$", path)
    return int(m.group(1)) if m else ""


def _existing_frames(job):
    if job["outputs"]:
        return [o for o in job["outputs"] if os.path.isfile(o)]
    d = os.path.dirname(job["pattern"])
    stem = os.path.basename(job["pattern"]).split("%0")[0].replace("%%", "%")
    return sorted(os.path.join(d, f) for f in os.listdir(d) if f.startswith(stem)) if os.path.isdir(d) else []


def _remove_partial(job):
    for o in (job["outputs"] if job["kind"] == "movie" else _existing_frames(job)):
        try:
            os.remove(o)
        except OSError:
            pass


def _run_job_encode(job, on_frame, cancel_flag):
    p = job["preset"]
    item = job["source"]
    burn = job["info"] if p.get("burnins") else None
    if job["kind"] == "movie":
        out = job["output"]
        os.makedirs(os.path.dirname(out), exist_ok=True)
        return _encode(item, out, fps=job["fps"], codec_args=list(p.get("codec_args") or []),
                       pix_fmt=p.get("pix_fmt", ""), colour=p.get("colour", "none"),
                       burnin_info=burn, on_frame=on_frame, cancel_flag=cancel_flag)
    os.makedirs(os.path.dirname(job["pattern"]), exist_ok=True)
    frames = 1 if item.get("kind") == "image" else None
    return _encode(item, job["pattern"], fps=job["fps"], codec_args=list(p.get("codec_args") or []),
                   pix_fmt=p.get("pix_fmt", ""), colour=p.get("colour", "none"), burnin_info=burn,
                   out_opts=["-start_number", str(job["start_number"])], frames=frames,
                   on_frame=on_frame, cancel_flag=cancel_flag, even=False)


def _write_manifest(out_dir, jobs, results, files, summary):
    os.makedirs(out_dir, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    csv_p = os.path.join(out_dir, f"delivery_manifest_{stamp}.csv")
    json_p = os.path.join(out_dir, f"delivery_manifest_{stamp}.json")
    with open(csv_p, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["shot", "task", "version", "approved", "frames", "frame", "output", "md5", "action"])
        by_task = {(j["shot"], j["task"]): j for j in jobs}
        for r in files:
            j = by_task.get((r["shot"], r["task"]), {})
            w.writerow([r["shot"], r["task"], r["version"], "yes" if j.get("approved") else "no",
                        j.get("frames", ""), r["frame"], os.path.relpath(r["output"], out_dir),
                        r["md5"], r["action"]])
        for res in results:
            if res["status"] != "ok":
                w.writerow([res["shot"], res["task"], res["version"], "", res["frames"], "",
                            "", "", f"{res['status']}: {res['error']}".strip(": ")])
    preset = jobs[0]["preset"] if jobs else {}
    data = {"created": datetime.now().isoformat(timespec="seconds"), "out_dir": out_dir,
            "preset": preset, "template": jobs[0].get("template", "") if jobs else "",
            "summary": {k: summary[k] for k in ("delivered", "failed", "skipped", "cancelled", "files")},
            "jobs": [{**res, "task_id": j["task_id"], "rev": j["rev"], "author": j["author"],
                      "source": (j.get("source") or {}).get("path", "")}
                     for j, res in zip(jobs, results)],
            "files": [{**r, "output": os.path.relpath(r["output"], out_dir)} for r in files]}
    with open(json_p, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2)
    return csv_p, json_p
