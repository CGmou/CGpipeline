"""Editorial import — turn the cut (an EDL, or OTIO / FCP XML when opentimelineio is
installed) into SHOT tasks with frame ranges, handles and cut order.

    cuts = parse_timeline("reel1_v012.edl", fps=24)       # list of cut dicts
    plan = plan_import(project_path, cuts, start_frame=1001, handles=8)
    # ... show the plan (new / update / unchanged per shot) ...
    summary = apply_import(project_path, plan, user="sup")

Every task of an imported shot gets
    frame_start = start_frame, frame_end = start_frame + duration - 1,
    handles, cut_order, cut_in, cut_out, cut_duration, edl_source
(handles are NOT baked into frame_start / frame_end; cut_in / cut_out are the same
range as frame_start / frame_end, cut_rec_in / cut_rec_out are the record timecodes).

Pure stdlib (opentimelineio is optional and import-guarded); no Qt, so it runs headless.
"""

import os
import re

from .registry import TaskRegistry

DEFAULT_TASK_TYPES = ["Layout", "Animation", "Lighting", "Comp"]

# Most downstream first — used to pick which task represents a shot in a playlist.
DOWNSTREAM_ORDER = ["Comp", "Lighting", "FX", "CFX", "Animation", "Layout",
                    "Blocking", "Assembly", "Setdress"]

SHOT_CATEGORY = "Shots"

try:   # optional: OTIO / FCP XML / FCPXML support
    import opentimelineio as otio   # type: ignore
except Exception:   # noqa: BLE001 - any import failure means "not available"
    otio = None


def otio_available():
    return otio is not None


class EditorialError(Exception):
    """A timeline that could not be read (bad file, unsupported format, ...)."""


# ---- timecode -----------------------------------------------------------------

def _nominal(fps):
    return int(round(float(fps)))


def _drop_count(fps):
    """Frames dropped per minute for drop-frame timecode (0 when the rate has none)."""
    f = float(fps)
    if abs(f - 29.97) < 0.02 or abs(f - 30) < 0.001:
        return 2
    if abs(f - 59.94) < 0.02 or abs(f - 60) < 0.001:
        return 4
    return 0


def tc_to_frames(tc, fps, drop=None):
    """'01:00:10:12' -> frame count. ';' (or '.') before the frames field, or drop=True,
    means SMPTE drop-frame (only meaningful at 29.97 / 59.94; ignored at other rates)."""
    tc = tc.strip()
    m = re.match(r"^(\d+)[:;.](\d+)[:;.](\d+)([:;.,])(\d+)$", tc)
    if not m:
        raise EditorialError("Bad timecode: %r" % tc)
    h, mi, s, sep, fr = int(m.group(1)), int(m.group(2)), int(m.group(3)), m.group(4), int(m.group(5))
    if drop is None:
        drop = sep in ";.,"
    nom = _nominal(fps)
    frames = ((h * 60 + mi) * 60 + s) * nom + fr
    d = _drop_count(fps) if drop else 0
    if d:
        total_minutes = h * 60 + mi
        frames -= d * (total_minutes - total_minutes // 10)
    return frames


def frames_to_tc(frames, fps, drop=False):
    nom = _nominal(fps)
    d = _drop_count(fps) if drop else 0
    frames = max(0, int(frames))
    if d:
        per10 = nom * 600 - d * 9          # frames in 10 minutes
        per1 = nom * 60 - d                # frames in a dropped minute
        tens, rem = divmod(frames, per10)
        if rem > d:
            frames += d * 9 * tens + d * ((rem - d) // per1)
        else:
            frames += d * 9 * tens
    fr = frames % nom
    s = (frames // nom) % 60
    mi = (frames // (nom * 60)) % 60
    h = frames // (nom * 3600)
    return "%02d:%02d:%02d%s%02d" % (h, mi, s, ";" if d else ":", fr)


# ---- CMX3600 EDL --------------------------------------------------------------

_TC = r"\d{1,2}[:;.]\d{2}[:;.]\d{2}[:;.,]\d{2}"
_EVENT_RE = re.compile(
    r"^\s*(?P<event>\d+)\s+(?P<reel>\S+)\s+(?P<track>\S+)\s+(?P<trans>C|D|W\d*|K[BO]?|KEY\S*)\s*"
    r"(?P<tdur>\d+)?\s+(?P<si>" + _TC + r")\s+(?P<so>" + _TC + r")\s+(?P<ri>" + _TC + r")\s+(?P<ro>" + _TC + r")\s*$",
    re.IGNORECASE)
_MEDIA_EXT = re.compile(r"\.(mov|mp4|mxf|avi|r3d|braw|ari|dpx|exr|tif|tiff|jpg|jpeg|png|dnx\w*)$", re.IGNORECASE)


def _is_video_track(track):
    t = track.upper()
    if t in ("B", "AV", "VA"):          # "B" = both audio and video
        return True
    return "V" in t                    # V, V2, A/V, AA/V ... ; A, A2, AA, NONE -> audio-only


def parse_edl(path, fps):
    """Parse a CMX3600 EDL into a list of cut dicts (record order), video events only.

    Each cut: event, reel, clip_name, loc_name, track, transition, transition_frames,
    src_in, src_out, rec_in, rec_out (frames at `fps`), src_in_tc ... rec_out_tc,
    duration (record frames, plus the tail a dissolve borrows from the outgoing shot),
    dissolve_out, drop_frame, cut_order (1-based, by record in).
    """
    try:
        with open(path, "r", encoding="utf-8-sig", errors="replace") as f:
            lines = f.read().splitlines()
    except OSError as e:
        raise EditorialError("Could not read %s: %s" % (path, e))

    fcm_drop = False
    title = ""
    raw = []             # every event line, in file order
    last = None          # event line the following comments belong to
    group = []           # lines of the current event (a dissolve has two)
    for line in lines:
        s = line.strip()
        if not s:
            continue
        up = s.upper()
        if up.startswith("TITLE:"):
            title = s[6:].strip()
            continue
        if up.startswith("FCM:"):
            fcm_drop = "NON" not in up and "DROP" in up
            continue
        m = _EVENT_RE.match(s)
        if m:
            g = m.groupdict()
            drop = fcm_drop or any(";" in g[k] for k in ("si", "so", "ri", "ro"))
            ev = {
                "event": int(g["event"]), "reel": g["reel"], "track": g["track"].upper(),
                "transition": g["trans"].upper(), "transition_frames": int(g["tdur"] or 0),
                "drop_frame": drop, "clip_name": "", "loc_name": "", "to_clip_name": "",
                "src_in_tc": g["si"], "src_out_tc": g["so"], "rec_in_tc": g["ri"], "rec_out_tc": g["ro"],
            }
            for k, tk in (("src_in", "si"), ("src_out", "so"), ("rec_in", "ri"), ("rec_out", "ro")):
                ev[k] = tc_to_frames(g[tk], fps, drop=drop)
            if group and group[0]["event"] == ev["event"]:
                group.append(ev)
            else:
                group = [ev]
            raw.append(ev)
            last = ev
            continue
        if last is None or not s.startswith("*"):
            continue     # M2 speed lines, SPLIT, etc. are ignored
        body = s.lstrip("*").strip()
        ub = body.upper()
        if ub.startswith("FROM CLIP NAME:"):
            # On a two-line transition event FROM names the outgoing (first) line.
            group[0]["clip_name"] = body.split(":", 1)[1].strip()
        elif ub.startswith("TO CLIP NAME:"):
            val = body.split(":", 1)[1].strip()
            if len(group) > 1:
                group[-1]["clip_name"] = val
            else:
                last["to_clip_name"] = val
        elif ub.startswith("LOC:"):
            # * LOC: 01:00:02:10 RED     SH010 some note
            parts = body.split(":", 1)[1].split()
            if len(parts) >= 3 and not last["loc_name"]:
                last["loc_name"] = " ".join(parts[2:]).strip()
            elif len(parts) == 2 and not last["loc_name"]:
                last["loc_name"] = parts[1]

    # "TO CLIP NAME" on a dissolve's first line names the incoming (second) line.
    for i, ev in enumerate(raw):
        if ev["to_clip_name"] and i + 1 < len(raw) and raw[i + 1]["event"] == ev["event"] \
                and not raw[i + 1]["clip_name"]:
            raw[i + 1]["clip_name"] = ev["to_clip_name"]

    cuts = []
    for ev in raw:
        if not _is_video_track(ev["track"]):
            continue                                   # audio-only
        if ev["reel"].upper() in ("BL", "BLACK", "BLK"):
            continue                                   # black / slug
        if ev["rec_out"] <= ev["rec_in"]:
            # Zero-length outgoing half of a dissolve/wipe: the previous shot's tail plays
            # under the transition, so it needs those frames too.
            nxt = next((e for e in raw if e["event"] == ev["event"] and e is not ev
                        and e["transition_frames"]), None)
            prev = cuts[-1] if cuts else None
            if nxt and prev and prev["reel"] == ev["reel"]:
                extra = nxt["transition_frames"]
                prev["dissolve_out"] += extra
                prev["duration"] += extra
                prev["src_out"] += extra
            continue
        ev["clip_name"] = ev["clip_name"] or ev["loc_name"] or ev["reel"]
        ev["duration"] = ev["rec_out"] - ev["rec_in"]
        ev["dissolve_out"] = 0
        ev["edl_title"] = title
        ev.pop("to_clip_name", None)
        cuts.append(ev)

    cuts.sort(key=lambda c: (c["rec_in"], c["event"]))
    for i, c in enumerate(cuts, 1):
        c["cut_order"] = i
    return cuts


# ---- OTIO / FCP XML -------------------------------------------------------------

def _parse_otio(path, fps):
    if otio is None:
        raise EditorialError(
            "Reading %s files needs the 'opentimelineio' Python package, which is not installed. "
            "Install it (pip install opentimelineio) or export the cut as a CMX3600 EDL."
            % os.path.splitext(path)[1])
    try:
        tl = otio.adapters.read_from_file(path)
    except Exception as e:   # noqa: BLE001 - adapter errors vary
        raise EditorialError("opentimelineio could not read %s: %s" % (path, e))
    if not isinstance(tl, otio.schema.Timeline):
        tls = [t for t in getattr(tl, "each_child", lambda **k: [])(descended_from_type=otio.schema.Timeline)]
        if not tls:
            raise EditorialError("No timeline found in %s" % path)
        tl = tls[0]
    rate = float(fps)
    cuts = []
    tracks = [t for t in tl.tracks if t.kind == otio.schema.TrackKind.Video]
    if not tracks:
        raise EditorialError("No video track in %s" % path)
    for clip in tracks[0].find_clips():     # V1 is the cut; overlays are ignored
        try:
            rng = clip.range_in_parent()
            src = clip.source_range or clip.trimmed_range()
        except Exception:   # noqa: BLE001
            continue
        rec_in = int(round(rng.start_time.rescaled_to(rate).value))
        dur = int(round(rng.duration.rescaled_to(rate).value))
        if dur <= 0:
            continue
        src_in = int(round(src.start_time.rescaled_to(rate).value))
        reel = ""
        try:
            reel = (clip.metadata.get("cmx_3600", {}) or {}).get("reel", "") or ""
        except Exception:   # noqa: BLE001
            pass
        loc = ""
        try:
            if clip.markers:
                loc = clip.markers[0].name or ""
        except Exception:   # noqa: BLE001
            pass
        cuts.append({
            "event": len(cuts) + 1, "reel": reel or clip.name, "clip_name": clip.name or loc or reel,
            "loc_name": loc, "track": "V", "transition": "C", "transition_frames": 0,
            "drop_frame": False, "src_in": src_in, "src_out": src_in + dur,
            "rec_in": rec_in, "rec_out": rec_in + dur, "duration": dur, "dissolve_out": 0,
            "src_in_tc": frames_to_tc(src_in, rate), "src_out_tc": frames_to_tc(src_in + dur, rate),
            "rec_in_tc": frames_to_tc(rec_in, rate), "rec_out_tc": frames_to_tc(rec_in + dur, rate),
            "edl_title": tl.name or "",
        })
    cuts.sort(key=lambda c: c["rec_in"])
    for i, c in enumerate(cuts, 1):
        c["cut_order"] = i
    return cuts


def parse_timeline(path, fps):
    """Dispatch on extension: .edl is parsed here; .otio / .otioz / .xml / .fcpxml go
    through opentimelineio when it is installed (EditorialError otherwise)."""
    ext = os.path.splitext(path)[1].lower()
    if ext == ".edl":
        return parse_edl(path, fps)
    if ext in (".otio", ".otioz", ".otiod", ".xml", ".fcpxml", ".aaf"):
        return _parse_otio(path, fps)
    raise EditorialError("Unsupported editorial file type: %s (use .edl, .otio, .xml or .fcpxml)" % ext)


def supported_filter():
    """File-dialog filter string for what can be read right now."""
    if otio is not None:
        return ("Edits (*.edl *.otio *.otioz *.xml *.fcpxml);;CMX3600 EDL (*.edl);;"
                "OpenTimelineIO (*.otio *.otioz);;FCP XML (*.xml *.fcpxml);;All files (*)")
    return "CMX3600 EDL (*.edl);;All files (*)"


# ---- shot names -----------------------------------------------------------------

_SHOT_PATTERN = re.compile(r"(?i)(?<![A-Za-z0-9])((?:sq|seq)\d+[_\-]?)?(?:sh|shot)\d+[A-Za-z]?(?![0-9])")
_RESERVED = {"CON", "PRN", "AUX", "NUL", *("COM%d" % i for i in range(1, 10)), *("LPT%d" % i for i in range(1, 10))}


def sanitize_name(name):
    """Make `name` a safe folder / task name: letters, digits, '_' and '-' only."""
    n = _MEDIA_EXT.sub("", (name or "").strip())
    n = re.sub(r"[^A-Za-z0-9_\-]+", "_", n)
    n = re.sub(r"_+", "_", n).strip("_-")
    if n.upper() in _RESERVED:
        n = n + "_"
    return n[:64]


def _looks_like_code(text):
    """One token with at least one digit, e.g. A001_C002, SH010, sq010_sh0020."""
    t = _MEDIA_EXT.sub("", (text or "").strip())
    return bool(t) and len(t) <= 48 and " " not in t and bool(re.search(r"\d", t)) \
        and bool(re.match(r"^[A-Za-z0-9][A-Za-z0-9_\-.]*$", t))


def shot_name(cut, regex=None):
    """The shot code for a cut.

    With `regex`: searched in clip name, LOC marker, then reel; the named group 'shot'
    (or group 1, or the whole match) is used. Without: an SHxxx / sqxxx_shxxxx code
    found in clip / LOC / reel, else the clip name (then LOC, reel) when it is a single
    code-like token (A001_C002 ...), else the sanitised clip name. Always sanitised.
    """
    fields = [cut.get("clip_name", ""), cut.get("loc_name", ""), cut.get("reel", "")]
    if regex:
        rx = re.compile(regex) if isinstance(regex, str) else regex
        for f in fields:
            m = rx.search(f or "")
            if m:
                if "shot" in rx.groupindex and m.group("shot"):
                    val = m.group("shot")
                elif rx.groups and m.group(1):
                    val = m.group(1)
                else:
                    val = m.group(0)
                if sanitize_name(val):
                    return sanitize_name(val)
    for f in fields:
        m = _SHOT_PATTERN.search(f or "")
        if m:
            return sanitize_name(m.group(0))
    for f in fields:
        if _looks_like_code(f):
            return sanitize_name(f)
    for f in fields:
        if sanitize_name(f):
            return sanitize_name(f)
    return "EV%03d" % int(cut.get("event", 0))


# ---- plan / apply ---------------------------------------------------------------

def _shot_tasks(reg):
    """{lower-case shot name: [task, ...]} for the project's shot tasks."""
    out = {}
    for t in reg.tasks:
        if t.get("category") == SHOT_CATEGORY:
            out.setdefault((t.get("name") or "").lower(), []).append(t)
    return out


def _group_cuts(cuts, regex):
    """One entry per shot; a shot used more than once in the cut keeps its first cut
    order and spans the union of the source frames it uses (same reel)."""
    shots, order = {}, []
    for c in sorted(cuts, key=lambda c: c.get("cut_order", 0)):
        name = shot_name(c, regex)
        key = name.lower()
        if key not in shots:
            shots[key] = {"shot": name, "cuts": [c]}
            order.append(key)
        else:
            shots[key]["cuts"].append(c)
    out = []
    for i, key in enumerate(order, 1):
        g = shots[key]
        cs = g["cuts"]
        first = cs[0]
        if len(cs) == 1:
            dur = first["duration"]
        else:
            same_reel = all(c["reel"] == first["reel"] for c in cs)
            dur = (max(c["src_out"] for c in cs) - min(c["src_in"] for c in cs)) if same_reel \
                else sum(c["duration"] for c in cs)
        out.append({"shot": g["shot"], "cut_order": i, "duration": max(1, int(dur)),
                    "rec_in_tc": first["rec_in_tc"], "rec_out_tc": cs[-1]["rec_out_tc"],
                    "clip_name": first.get("clip_name", ""), "reel": first.get("reel", ""),
                    "events": [c["event"] for c in cs], "uses": len(cs)})
    return out


def plan_import(project_path, cuts, start_frame=1001, handles=8, task_types=None,
                shot_regex=None, edl_source=""):
    """Preview what an import would do, without writing anything.

    Returns one dict per shot in cut order: shot, cut_order, duration, frame_start,
    frame_end, handles, rec_in_tc, rec_out_tc, action ("new" / "update" / "unchanged"),
    changes (human-readable list), existing_types, missing_types, plus the settings
    apply_import needs. Set row["include"] = False to skip a row.
    """
    task_types = list(DEFAULT_TASK_TYPES if task_types is None else task_types)
    reg = TaskRegistry(project_path)
    existing = _shot_tasks(reg)
    plan = []
    for s in _group_cuts(cuts, shot_regex):
        fs = int(start_frame)
        fe = fs + s["duration"] - 1
        tasks = existing.get(s["shot"].lower(), [])
        have = {t.get("type") for t in tasks}
        missing = [tt for tt in task_types if tt not in have]
        changes = []
        if not tasks:
            action = "new"
        else:
            if tasks[0].get("name") != s["shot"]:
                s["shot"] = tasks[0].get("name")   # keep the existing spelling
            want = {"frame_start": fs, "frame_end": fe, "handles": int(handles),
                    "cut_order": s["cut_order"], "cut_duration": s["duration"]}
            for field, val in want.items():
                olds = sorted({str(t.get(field)) for t in tasks if t.get(field) != val})
                if olds:
                    changes.append("%s %s -> %s" % (field, "/".join(olds), val))
            if missing:
                changes.append("add " + ", ".join(missing))
            action = "update" if changes else "unchanged"
        s.update({"frame_start": fs, "frame_end": fe, "handles": int(handles), "action": action,
                  "changes": changes, "existing_types": sorted(t for t in have if t),
                  "missing_types": missing, "task_types": task_types,
                  "start_frame": fs, "edl_source": edl_source, "include": True})
        plan.append(s)
    return plan


def apply_import(project_path, plan, user=""):
    """Create missing shot tasks and write frame range / cut data onto every task of each
    planned shot (rows whose action is "unchanged" or include is False are skipped).
    Returns a summary dict."""
    reg = TaskRegistry(project_path)
    if user:
        reg.current_user = user
    summary = {"shots_new": 0, "shots_updated": 0, "shots_unchanged": 0, "shots_skipped": 0,
               "tasks_created": 0, "tasks_updated": 0, "created_task_ids": [], "errors": []}
    from datetime import datetime
    today = datetime.now().strftime("%Y-%m-%d")
    for row in plan:
        if not row.get("include", True):
            summary["shots_skipped"] += 1
            continue
        if row.get("action") == "unchanged":
            summary["shots_unchanged"] += 1
            continue
        name = row["shot"]
        fs = int(row.get("start_frame", row.get("frame_start", 1001)))
        dur = int(row["duration"])
        fe = fs + dur - 1
        for tt in row.get("task_types", []):
            if any(t.get("category") == SHOT_CATEGORY and (t.get("name") or "").lower() == name.lower()
                   and t.get("type") == tt for t in reg.tasks):
                continue
            try:
                task = reg.add_task(name, SHOT_CATEGORY, "", tt)
            except Exception as e:   # noqa: BLE001 - folder creation etc.
                summary["errors"].append("%s %s: %s" % (name, tt, e))
                continue
            if task:
                summary["tasks_created"] += 1
                summary["created_task_ids"].append(task["id"])
        fields = {"frame_start": fs, "frame_end": fe, "handles": int(row.get("handles", 0)),
                  "cut_order": int(row["cut_order"]), "cut_in": fs, "cut_out": fe,
                  "cut_duration": dur, "cut_rec_in": row.get("rec_in_tc", ""),
                  "cut_rec_out": row.get("rec_out_tc", ""), "edl_source": row.get("edl_source", "")}
        new_ids = set(summary["created_task_ids"])
        for t in reg.tasks:
            if t.get("category") == SHOT_CATEGORY and (t.get("name") or "").lower() == name.lower():
                was_new = t["id"] in new_ids
                t.update(fields)
                t["updated_at"] = today
                if not was_new:
                    summary["tasks_updated"] += 1
        summary["shots_new" if row.get("action") == "new" else "shots_updated"] += 1
    reg.save()
    return summary


# ---- playlists ------------------------------------------------------------------

def _downstream_rank(task_type):
    try:
        return DOWNSTREAM_ORDER.index(task_type)
    except ValueError:
        return len(DOWNSTREAM_ORDER)


def cut_ordered_entries(project_path, task_type=None):
    """Playlist entries [{"task_id", "rev": None}] — one per imported shot, in cut order.
    Uses `task_type` for a shot when it has one; otherwise its most downstream task that
    has a review version (Comp > Lighting > FX > CFX > Animation > Layout), falling back
    to its most downstream task."""
    from . import reviews
    reg = TaskRegistry(project_path)
    shots = {}
    for t in reg.tasks:
        if t.get("category") == SHOT_CATEGORY and t.get("cut_order") is not None:
            shots.setdefault((t.get("name") or "").lower(), []).append(t)
    ordered = sorted(shots.values(), key=lambda ts: min(int(t.get("cut_order") or 0) for t in ts))
    entries = []
    for ts in ordered:
        pick = None
        if task_type:
            pick = next((t for t in ts if t.get("type") == task_type), None)
        if pick is None:
            by_rank = sorted(ts, key=lambda t: _downstream_rank(t.get("type")))
            pick = next((t for t in by_rank if reviews.latest_revision(project_path, t["id"])), None) \
                or by_rank[0]
        entries.append({"task_id": pick["id"], "rev": None})
    return entries
