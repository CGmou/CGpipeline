"""Render-farm submission: Thinkbox Deadline first, a one-job-at-a-time local queue as
the fallback, and finished renders coming back into Review as a new version.

    job_info, plugin_info = farm.build_job(project, task, "Houdini", scene, (1001, 1100),
                                           chunk_size=10, priority=50, pool="", group="",
                                           output_dir=farm.default_output_dir(task, scene))
    result = farm.submit(job_info, plugin_info)          # Deadline, or a dry run without it
    result = farm.LocalQueue(project["path"]).submit(job_info, plugin_info)   # this machine
    farm.poll_jobs(project["path"])                       # status + auto review on completion

Deadline is optional: without deadlinecommand every Deadline submission is a dry run that
writes the job/plugin info files and returns the exact command it would have run.

The DCC version is pinned from the project's "software" dict ({"Houdini": "22.0.508",
"Maya": "2026", "MtoA": "5.5.5.2", ...}) — Deadline's Version= field, and the exact
install for the local queue.

Everything the pipeline needs to know about a job later (task id, output folder, ...)
travels inside the job info as ExtraInfoKeyValueN=CGP_*=... entries, so the job file
alone is enough to queue it locally and the values are visible in Deadline Monitor.

Submissions are recorded in <project>/.pipeline/farm_jobs.json; job files and local
render logs live in <project>/.pipeline/farm/<record id>/.

Pure stdlib, no Qt: importable in the hub and inside Maya / Houdini / Blender / Nuke
(with the repo root on sys.path). Run as `python -m core.farm run-local <project>` it is
the detached local-queue worker.
"""

import glob
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import uuid
from datetime import datetime

try:   # relative: works as core.farm (hub, Maya, Houdini, Blender) and muffin_core.farm (Nuke)
    from . import reviews, review, notifications, autodetect, paths
except ImportError:   # pragma: no cover - run as a loose script
    from core import reviews, review, notifications, autodetect, paths


DCCS = ("Houdini", "Maya", "Nuke", "Blender")

# Deadline plug-in per DCC. A Houdini USD file is rendered with husk through the
# CommandLine plug-in (Deadline's Houdini plug-in wants a .hip and a ROP).
DEADLINE_PLUGINS = {"Houdini": "Houdini", "Maya": "MayaBatch", "Nuke": "Nuke", "Blender": "Blender"}

# renderer choices per DCC, first = default
RENDERERS = {
    "Houdini": ["karma", "karma-xpu"],
    "Maya": ["arnold", "renderman"],
    "Nuke": ["write"],
    "Blender": ["cycles", "eevee", "scene"],
}
_KARMA_DELEGATE = {"karma": "BRAY_HdKarma", "karma-xpu": "BRAY_HdKarmaXPU"}
_BLENDER_ENGINE = {"cycles": "CYCLES", "eevee": "BLENDER_EEVEE"}
USD_EXT = (".usd", ".usda", ".usdc", ".usdz")

ST_QUEUED, ST_DRY, ST_SUBMITTED = "queued", "dry-run", "submitted"
ST_RENDERING, ST_COMPLETED, ST_FAILED = "rendering", "completed", "failed"
FINAL = (ST_COMPLETED, ST_FAILED, "suspended", "deleted")

_LOCAL_LOCK = os.path.join(tempfile.gettempdir(), "muffinpipeline_farm_local.lock")
_NO_WINDOW = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0


# ==================================================================== Deadline lookup

def find_deadline():
    """Path of deadlinecommand, or None. Looks at DEADLINE_PATH (the Deadline bin folder,
    set by the Deadline client installer), the standard Program Files install, then PATH."""
    names = ["deadlinecommand.exe", "deadlinecommand"] if os.name == "nt" else ["deadlinecommand"]
    dirs = []
    if os.environ.get("DEADLINE_PATH"):
        dirs.append(os.environ["DEADLINE_PATH"])
    if os.name == "nt":
        pf = os.environ.get("ProgramFiles", r"C:\Program Files")
        dirs += sorted(glob.glob(os.path.join(pf, "Thinkbox", "Deadline*", "bin")), reverse=True)
    else:
        dirs += ["/opt/Thinkbox/Deadline10/bin",
                 "/Applications/Thinkbox/Deadline10/Resources"]
    for d in dirs:
        for n in names + (["deadlinecommand.bat", "deadlinecommand.cmd"] if os.name == "nt" else []):
            p = os.path.join(d, n)
            if os.path.isfile(p):
                return p
    return shutil.which("deadlinecommand")


# ==================================================================== project / task helpers

def project_from_path(project_path):
    """A project dict ({"name", "path", "software", "fps", ...}) for a project folder: the
    hub's project_index.json entry merged with registry.json (which mirrors "software").
    What a DCC panel uses, since it only knows the registry path."""
    project_path = os.path.normpath(project_path)
    proj = {}
    try:
        with open(os.path.join(os.path.dirname(project_path), "project_index.json"), "r") as f:
            for p in json.load(f):
                if os.path.normpath(p.get("path", "")) == project_path:
                    proj.update(p)
                    break
    except (OSError, ValueError):
        pass
    try:
        with open(os.path.join(project_path, "registry.json"), "r") as f:
            reg = json.load(f)
        if not proj.get("name") and reg.get("project_name") not in (None, "", "New Project"):
            proj["name"] = reg["project_name"]
        if reg.get("software") and not proj.get("software"):
            proj["software"] = reg["software"]
    except (OSError, ValueError):
        pass
    proj.setdefault("name", os.path.basename(project_path))
    proj["path"] = project_path
    return proj


def context_from_env():
    """(project, task) for the task the hub launched this DCC on (CGP_REGISTRY_PATH +
    CGP_TASK_ID), or (None, None)."""
    reg = os.environ.get("CGP_REGISTRY_PATH", "").strip()
    tid = os.environ.get("CGP_TASK_ID", "").strip()
    if not reg or not tid:
        return None, None
    project_path = os.path.dirname(os.path.normpath(reg))
    return project_from_path(project_path), reviews.load_task(project_path, tid)


def pinned_version(project, dcc):
    """The project's pinned version string for a DCC ("22.0.508"), or ""."""
    return str(((project or {}).get("software") or {}).get(dcc, "") or "").strip()


def deadline_version(dcc, version):
    """Deadline's Version= value: Houdini 22.0.508 -> 22.0, Maya 2026 -> 2026,
    Nuke 17.0v1 -> 17.0, Blender 5.3.0 -> 5.3."""
    v = str(version or "").strip()
    if not v:
        return ""
    if dcc == "Maya":
        m = re.search(r"\d{4}", v)
        return m.group(0) if m else v
    m = re.match(r"(\d+)(?:\.(\d+))?", v)
    if not m:
        return v
    return m.group(1) + "." + (m.group(2) or "0")


def version_from_name(path):
    """3 from '..._v003.hipnc' / 'Lighting_v003', else None."""
    m = re.search(r"[_.\-]v(\d{2,4})(?!.*[_.\-]v\d)", os.path.basename(path or ""), re.I)
    return int(m.group(1)) if m else None


def _task_label(task):
    return (task.get("type") or "task").replace(" ", "_")


def default_output_dir(task, scene_file=None):
    """<task path>/Render/<task type>_v###. The version follows the scene file's version
    when it has one and that folder is still empty; otherwise the next free number."""
    root = os.path.join(task.get("path") or "", "Render")
    label = _task_label(task)

    def taken(n):
        d = os.path.join(root, f"{label}_v{n:03d}")
        return os.path.isdir(d) and any(os.scandir(d))

    n = version_from_name(scene_file)
    if not n or taken(n):
        used = [version_from_name(d) or 0 for d in glob.glob(os.path.join(root, f"{label}_v*"))]
        n = max(used + [0]) + 1
        while taken(n):
            n += 1
    return os.path.normpath(os.path.join(root, f"{label}_v{n:03d}"))


def frame_range_of(task, fallback=(1001, 1100)):
    s, e = task.get("frame_start"), task.get("frame_end")
    try:
        return int(s), int(e)
    except (TypeError, ValueError):
        return fallback


def _frames(frame_range):
    """(start, end, 'start-end') from (1001, 1100) / '1001-1100' / 1001."""
    if isinstance(frame_range, str):
        m = re.match(r"\s*(-?\d+)\s*(?:-\s*(-?\d+))?", frame_range)
        if not m:
            raise ValueError(f"Bad frame range: {frame_range!r}")
        s = int(m.group(1))
        e = int(m.group(2)) if m.group(2) is not None else s
    elif isinstance(frame_range, (list, tuple)):
        s, e = int(frame_range[0]), int(frame_range[-1])
    else:
        s = e = int(frame_range)
    if e < s:
        s, e = e, s
    return s, e, (f"{s}-{e}" if e != s else str(s))


def nuke_write_nodes(script_path):
    """[(name, file)] of the Write nodes in a .nk (plain-text scan, no Nuke needed)."""
    out = []
    try:
        with open(script_path, "r", errors="ignore") as f:
            text = f.read()
    except OSError:
        return out
    for block in re.finditer(r"^\s*Write\s*\{(.*?)^\s*\}", text, re.S | re.M):
        body = block.group(1)
        name = re.search(r"^\s*name\s+(\S+)", body, re.M)
        fil = re.search(r"^\s*file\s+(\"[^\"]*\"|\S+)", body, re.M)
        if name:
            out.append((name.group(1), fil.group(1).strip('"') if fil else ""))
    return out


# ==================================================================== executables

def _settings():
    try:
        with open(paths.system_file("settings.json"), "r") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


_DETECT = {"Houdini": autodetect.detect_houdini, "Maya": autodetect.detect_maya,
           "Nuke": autodetect.detect_nuke, "Blender": autodetect.detect_blender}
_TOOL = {   # tool name -> file next to the DCC's main executable (Windows / other)
    "husk": ("husk.exe", "husk"), "hython": ("hython.exe", "hython"),
    "render": ("Render.exe", "Render"),
}


def find_executable(dcc, version="", tool=None):
    """The DCC executable (or a tool beside it: "husk", "hython", "render") for the pinned
    version. Order: the install whose version matches the pin, the DCC Paths setting
    (dcc_paths_win / dcc_paths_mac), the newest detected install. None if nothing found."""
    candidates = []
    try:
        found = _DETECT[dcc]()
    except Exception:
        found = []
    v = str(version or "").strip()
    if v:
        candidates += [p for ver, p in found if ver == v]
        candidates += [p for ver, p in found if ver.startswith(v) or v.startswith(ver)]
    key = "dcc_paths_win" if os.name == "nt" else "dcc_paths_mac"
    setting = (_settings().get(key) or {}).get(dcc, "")
    if setting:
        try:
            from .launcher import resolve_executable_path
            setting = resolve_executable_path(dcc, setting)
        except Exception:
            pass
        candidates.append(setting)
    candidates += [p for _ver, p in found]
    for exe in candidates:
        if not exe or not os.path.isfile(exe):
            continue
        if not tool:
            return exe
        name = _TOOL[tool][0 if os.name == "nt" else 1]
        p = os.path.join(os.path.dirname(exe), name)
        if os.path.isfile(p):
            return p
    return None


def _dcc_args(dcc):
    raw = (_settings().get("dcc_args") or {}).get(dcc, "")
    return raw.split() if raw else []


# ==================================================================== building a job

def _kv(info, prefix):
    """{key: value} from numbered 'Prefix0=key=value' entries."""
    out = {}
    for k, v in info.items():
        if re.fullmatch(prefix + r"\d+", k) and "=" in str(v):
            a, b = str(v).split("=", 1)
            out[a] = b
    return out


def job_meta(job_info):
    """The CGP_* values build_job stored in the job info (ExtraInfoKeyValueN)."""
    return _kv(job_info, "ExtraInfoKeyValue")


def job_env(job_info):
    return _kv(job_info, "EnvironmentKeyValue")


def build_job(project, task, dcc, scene_file, frame_range, chunk_size=10, priority=50,
              pool="", group="", output_dir="", renderer=None, extra=None):
    """(job_info, plugin_info) dicts for a Deadline submission.

    dcc: Houdini | Maya | Nuke | Blender. renderer: one of RENDERERS[dcc] (default first).
    extra (all optional):
        rop          Houdini: ROP path for a .hip (default /out/karma1); a USD file renders with husk
        write_node   Nuke: Write node to execute (default: first Write in the script)
        camera       Maya / husk camera
        image_ext    output extension (default exr)
        comment      Deadline comment (default "<task type> render from <scene>")
        user         submitter (default reviews.current_user())
        machine_limit, department, ...  any other Deadline job key, passed through
    """
    if dcc not in DCCS:
        raise ValueError(f"Unsupported DCC for farm rendering: {dcc}")
    extra = dict(extra or {})
    project = project or {}
    task = task or {}
    renderer = (renderer or RENDERERS[dcc][0]).lower()
    start, end, frames = _frames(frame_range)
    scene_file = os.path.normpath(scene_file) if scene_file else ""
    output_dir = os.path.normpath(output_dir or default_output_dir(task, scene_file))
    ext = extra.pop("image_ext", "exr").lstrip(".")
    shot = task.get("name") or "shot"
    ttype = task.get("type") or "Task"
    ver = version_from_name(output_dir) or version_from_name(scene_file) or 1
    vlabel = f"v{ver:03d}"
    base = f"{shot}_{_task_label(task)}_{vlabel}".replace(" ", "_")
    pattern = f"{base}.####.{ext}"
    user = extra.pop("user", "") or reviews.current_user() or task.get("assigned_to", "") or ""
    pname = project.get("name") or os.path.basename(project.get("path", "")) or "Project"
    pin = pinned_version(project, dcc)
    is_usd = dcc == "Houdini" and scene_file.lower().endswith(USD_EXT)

    if dcc == "Nuke":   # Nuke writes where its Write node says; follow it when we can read it
        writes = nuke_write_nodes(scene_file)
        wanted = extra.get("write_node") or (writes[0][0] if writes else "Write1")
        extra["write_node"] = wanted
        wfile = next((f for n, f in writes if n == wanted), "")
        # an absolute, TCL-free Write path is where the frames will land: track that folder
        if wfile and "[" not in wfile and os.path.isabs(wfile.replace("/", os.sep)):
            pattern = os.path.basename(re.sub(r"%0(\d)d", lambda m: "#" * int(m.group(1)), wfile))
            output_dir = os.path.normpath(os.path.dirname(wfile))

    job = {
        "Plugin": "CommandLine" if is_usd else DEADLINE_PLUGINS[dcc],
        "Name": f"{pname} | {shot} {ttype} {vlabel}",
        "BatchName": pname,
        "Comment": extra.pop("comment", "") or f"{ttype} render from {os.path.basename(scene_file)}",
        "UserName": user,
        "Department": extra.pop("department", "") or ttype,
        "Frames": frames,
        "ChunkSize": str(1 if is_usd else max(1, int(chunk_size or 1))),
        "Priority": str(max(0, min(100, int(priority)))),
        "OutputDirectory0": output_dir,
        "OutputFilename0": pattern,
    }
    if pool:
        job["Pool"] = pool
    if group:
        job["Group"] = group

    env = {
        "CGP_PROJECT": pname,
        "CGP_PROJECT_PATH": os.path.normpath(project.get("path", "")) if project.get("path") else "",
        "CGP_TASK_ID": task.get("id", ""),
        "CGP_TASK_PATH": task.get("path", ""),
        "CGP_ENTITY_NAME": shot,
        "CGP_TASK_TYPE": ttype,
        "CGP_USER": user,
        "CGP_FARM": "1",
    }
    for k, v in sorted((project.get("software") or {}).items()):
        if v:
            env["CGP_SW_" + re.sub(r"\W", "_", k).upper()] = str(v)
    for i, (k, v) in enumerate(env.items()):
        job[f"EnvironmentKeyValue{i}"] = f"{k}={v}"

    meta = {
        "CGP_PROJECT_PATH": env["CGP_PROJECT_PATH"], "CGP_TASK_ID": env["CGP_TASK_ID"],
        "CGP_DCC": dcc, "CGP_RENDERER": renderer, "CGP_SCENE": scene_file,
        "CGP_OUTPUT_DIR": output_dir, "CGP_OUTPUT_PATTERN": pattern,
        "CGP_VERSION": pin, "CGP_SUBMITTED_BY": user, "CGP_REVIEW_VERSION": vlabel,
    }
    for key in ("rop", "write_node", "camera"):
        if extra.get(key):
            meta["CGP_" + key.upper()] = str(extra[key])
    for i, (k, v) in enumerate(meta.items()):
        job[f"ExtraInfoKeyValue{i}"] = f"{k}={v}"
    job["ExtraInfo0"], job["ExtraInfo1"], job["ExtraInfo2"] = pname, shot, ttype
    job["ExtraInfo3"] = ", ".join(f"{k} {v}" for k, v in (project.get("software") or {}).items() if v)

    # any remaining Deadline job keys the caller passed (MachineLimit, LimitGroups, ...)
    for k, v in list(extra.items()):
        if k[:1].isupper():
            job[k] = str(v)

    dv = deadline_version(dcc, pin)
    if dcc == "Houdini" and is_usd:
        husk = find_executable("Houdini", pin, "husk") or (
            os.path.join(os.environ.get("ProgramFiles", r"C:\Program Files"), "Side Effects Software",
                         f"Houdini {pin}", "bin", "husk.exe") if pin else "husk")
        args = ["-f", "<STARTFRAME>", "-n", "1", "-R", _KARMA_DELEGATE.get(renderer, "BRAY_HdKarma")]
        if renderer == "karma-xpu":
            args.append("--gpu")
        if extra.get("camera"):
            args += ["-c", extra["camera"]]
        args += ["-o", f'"{os.path.join(output_dir, base)}.$F4.{ext}"',
                 "--no-mplay", "--make-output-path", "--verbose", "2a", f'"{scene_file}"']
        plugin = {"Executable": husk, "Arguments": " ".join(args),
                  "StartupDirectory": os.path.dirname(scene_file), "SingleFramesOnly": "True"}
    elif dcc == "Houdini":
        plugin = {"SceneFile": scene_file, "OutputDriver": extra.get("rop") or "/out/karma1",
                  "Version": dv, "Build": "64bit", "IgnoreInputs": "False"}
    elif dcc == "Maya":
        plugin = {"SceneFile": scene_file, "Version": dv, "Build": "64bit",
                  "Renderer": renderer, "ProjectPath": os.path.dirname(scene_file),
                  "OutputFilePath": output_dir, "OutputFilePrefix": base,
                  "StrictErrorChecking": "False", "UsingRenderLayers": "0", "UseLegacyRenderLayers": "0"}
        if extra.get("camera"):
            plugin["Camera"] = extra["camera"]
        if renderer == "arnold":
            plugin["ArnoldVerbose"] = "2"
            mtoa = pinned_version(project, "MtoA")
            if mtoa:
                job["ExtraInfo4"] = f"MtoA {mtoa}"
    elif dcc == "Nuke":
        plugin = {"SceneFile": scene_file, "Version": dv, "WriteNode": extra["write_node"],
                  "BatchMode": "True", "Threads": "0", "NukeX": "False", "ContinueOnError": "False"}
    else:  # Blender
        plugin = {"SceneFile": scene_file, "OutputFile": os.path.join(output_dir, base + ".####"),
                  "Threads": "0", "Build": "64bit"}
        if dv:
            plugin["Version"] = dv
    return job, plugin


# ==================================================================== job files + Deadline

def write_job_files(job_info, plugin_info, folder):
    """Write job_info.job / plugin_info.job (Deadline key=value files). Returns both paths."""
    os.makedirs(folder, exist_ok=True)
    out = []
    for name, info in (("job_info.job", job_info), ("plugin_info.job", plugin_info)):
        p = os.path.join(folder, name)
        with open(p, "w", encoding="utf-8", newline="\n") as f:
            for k, v in info.items():
                if not str(k).startswith("_"):
                    f.write(f"{k}={'' if v is None else v}\n")
        out.append(p)
    return out[0], out[1]


def read_job_file(path):
    info = {}
    with open(path, "r", encoding="utf-8-sig") as f:
        for line in f:
            if "=" in line:
                k, v = line.rstrip("\r\n").split("=", 1)
                info[k] = v
    return info


def parse_job_id(output):
    m = re.search(r"^\s*JobID\s*=\s*(\S+)", output or "", re.M)
    return m.group(1) if m else None


def parse_job_status(output):
    """Deadline 'GetJob' output -> one of our status words (or the raw lowercased status)."""
    m = re.search(r"^\s*(?:Status|JobStatus)\s*=\s*(\S+)", output or "", re.M)
    if not m:
        return None
    s = m.group(1).lower()
    return {"active": ST_RENDERING, "rendering": ST_RENDERING, "queued": ST_SUBMITTED,
            "pending": ST_SUBMITTED, "completed": ST_COMPLETED, "failed": ST_FAILED}.get(s, s)


def command_line(cmd):
    """A list command as one shell-pasteable line."""
    return subprocess.list2cmdline(cmd) if os.name == "nt" else " ".join(
        f'"{c}"' if " " in c else c for c in cmd)


def submit(job_info, plugin_info, dry_run=None, folder=None, aux_files=(), record=True, timeout=120):
    """Submit to Deadline: deadlinecommand <job_info> <plugin_info> [aux files ...].

    dry_run=None -> dry run only when Deadline isn't installed. A dry run writes the files
    and returns the command it would have run. The submission is recorded in the project's
    farm_jobs.json (unless record=False). Returns
    {"ok", "dry_run", "job_id", "command", "command_line", "output", "job_file",
     "plugin_file", "record"}."""
    meta = job_meta(job_info)
    project_path = meta.get("CGP_PROJECT_PATH", "")
    rid = uuid.uuid4().hex[:8]
    if folder is None:
        base = os.path.join(project_path, ".pipeline", "farm") if project_path else tempfile.gettempdir()
        folder = os.path.join(base, rid)
    job_file, plugin_file = write_job_files(job_info, plugin_info, folder)
    exe = find_deadline()
    if dry_run is None:
        dry_run = exe is None
    cmd = [exe or "deadlinecommand", job_file, plugin_file] + [str(a) for a in aux_files if a]
    res = {"ok": True, "dry_run": bool(dry_run), "job_id": None, "command": cmd,
           "command_line": command_line(cmd), "output": "", "job_file": job_file,
           "plugin_file": plugin_file, "record": None}
    if not dry_run:
        try:
            p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout,
                               creationflags=_NO_WINDOW)
            res["output"] = (p.stdout or "") + (p.stderr or "")
            res["job_id"] = parse_job_id(res["output"])
            res["ok"] = p.returncode == 0 and bool(res["job_id"]) and "Result=Fail" not in res["output"]
        except (OSError, subprocess.SubprocessError) as e:
            res["ok"], res["output"] = False, str(e)
    if record and project_path and res["ok"]:
        res["record"] = record_job(project_path, _record_from(
            job_info, rid, "deadline", ST_DRY if dry_run else ST_SUBMITTED,
            job_id=res["job_id"], dry_run=bool(dry_run), command=res["command_line"],
            job_file=job_file, plugin_file=plugin_file, folder=folder))
    return res


# ==================================================================== job tracking

def jobs_file(project_path):
    return os.path.join(project_path, ".pipeline", "farm_jobs.json")


def _load_jobs(project_path):
    try:
        with open(jobs_file(project_path), "r", encoding="utf-8") as f:
            data = json.load(f)
        return data.get("jobs", []) if isinstance(data, dict) else list(data)
    except (OSError, ValueError):
        return []


def _save_jobs(project_path, jobs):
    path = jobs_file(project_path)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump({"jobs": jobs}, f, indent=2)
    os.replace(tmp, path)


def _lock(project_path):
    return notifications._FileLock(jobs_file(project_path))


def load_jobs(project_path):
    """All recorded submissions, newest first."""
    return sorted(_load_jobs(project_path), key=lambda j: j.get("time", ""), reverse=True)


def record_job(project_path, rec):
    with _lock(project_path):
        jobs = _load_jobs(project_path)
        jobs.append(rec)
        _save_jobs(project_path, jobs)
    return rec


def update_job(project_path, rid, **fields):
    """Read-modify-write one record by its id. Returns the updated record or None."""
    with _lock(project_path):
        jobs = _load_jobs(project_path)
        hit = None
        for j in jobs:
            if j.get("id") == rid:
                j.update(fields)
                hit = j
        if hit:
            _save_jobs(project_path, jobs)
    return hit


def _record_from(job_info, rid, target, status, **more):
    meta = job_meta(job_info)
    rec = {
        "id": rid, "target": target, "job_id": None, "status": status, "dry_run": False,
        "name": job_info.get("Name", ""), "task_id": meta.get("CGP_TASK_ID", ""),
        "dcc": meta.get("CGP_DCC", ""), "renderer": meta.get("CGP_RENDERER", ""),
        "version": meta.get("CGP_VERSION", ""), "scene": meta.get("CGP_SCENE", ""),
        "frames": job_info.get("Frames", ""), "chunk_size": job_info.get("ChunkSize", ""),
        "priority": job_info.get("Priority", ""),
        "output_dir": meta.get("CGP_OUTPUT_DIR", ""), "output_pattern": meta.get("CGP_OUTPUT_PATTERN", ""),
        "submitted_by": meta.get("CGP_SUBMITTED_BY", "") or job_info.get("UserName", ""),
        "time": datetime.now().isoformat(timespec="seconds"),
        "review_rev": None, "message": "",
    }
    rec.update(more)
    return rec


def _output_items(rec):
    d = rec.get("output_dir") or ""
    if not os.path.isdir(d):
        return []
    items = [i for i in review.items_from_paths([d], group=True) if i["kind"] in ("sequence", "movie")]
    if not items:   # a single-frame render is one image
        items = review.items_from_paths([d], group=True)
    items.sort(key=lambda i: i.get("count", 1), reverse=True)
    return items[:1] if items and items[0]["kind"] == "sequence" else items


def _deadline_status(exe, job_id):
    try:
        p = subprocess.run([exe, "GetJob", job_id, "false"], capture_output=True, text=True,
                           timeout=60, creationflags=_NO_WINDOW)
        return parse_job_status((p.stdout or "") + (p.stderr or ""))
    except (OSError, subprocess.SubprocessError):
        return None


def poll_jobs(project_path, submit_reviews=True):
    """Refresh every unfinished job's status and send finished renders to Review.

    Deadline jobs: deadlinecommand GetJob <id> (skipped when Deadline isn't installed or
    the job was a dry run). Local jobs: the worker writes their status; a job left
    'rendering' by a dead worker becomes 'failed'. A completed job whose output frames
    exist is submitted once with reviews.submit(kind="render") — the record keeps the
    review version (review_rev) so later polls don't add it again. Returns load_jobs()."""
    project_path = os.path.normpath(project_path)
    exe = find_deadline()
    for rec in _load_jobs(project_path):
        rid, status = rec.get("id"), rec.get("status")
        if rec.get("target") == "deadline" and exe and rec.get("job_id") and not rec.get("dry_run") \
                and status not in FINAL:
            new = _deadline_status(exe, rec["job_id"])
            if new and new != status:
                rec = update_job(project_path, rid, status=new, checked=_now()) or rec
        elif rec.get("target") == "local" and status == ST_RENDERING:
            if not _pid_alive(rec.get("pid")) and not _pid_alive(rec.get("worker_pid")):
                rec = update_job(project_path, rid, status=ST_FAILED,
                                 message="render process ended without reporting (worker closed?)") or rec
        if submit_reviews and rec.get("status") == ST_COMPLETED and not rec.get("review_rev") \
                and rec.get("task_id"):
            _send_to_review(project_path, rec)
    return load_jobs(project_path)


def _send_to_review(project_path, rec):
    items = _output_items(rec)
    if not items:
        if rec.get("message") != "completed, no frames found in the output folder yet":
            update_job(project_path, rec["id"], message="completed, no frames found in the output folder yet")
        return None
    # one review per job, even with two app instances polling at once
    with notifications._FileLock(os.path.join(project_path, ".pipeline", "farm_review")):
        fresh = next((j for j in _load_jobs(project_path) if j.get("id") == rec["id"]), rec)
        if fresh.get("review_rev"):
            return None
        label = rec.get("job_id") or rec["id"]
        try:
            entry = reviews.submit(project_path, rec["task_id"], items,
                                   author=rec.get("submitted_by", ""), kind="render",
                                   note=f"Farm render {label}", source="Farm")
        except Exception as e:
            update_job(project_path, rec["id"], message=f"review submit failed: {e}")
            return None
        update_job(project_path, rec["id"], review_rev=entry["rev"], reviewed_at=_now(),
                   message=f"in Review as {reviews.vlabel(entry['rev'])}")
        return entry


def _now():
    return datetime.now().isoformat(timespec="seconds")


def _pid_alive(pid):
    if not pid:
        return False
    try:
        from .launcher import _pid_alive as alive
    except Exception:
        try:
            os.kill(int(pid), 0)
            return True
        except (OSError, ValueError, TypeError):
            return False
    return alive(pid)


# ==================================================================== local queue

_HYTHON_SCRIPT = (
    "import sys, hou\n"
    "hou.hipFile.load(sys.argv[1], suppress_save_prompt=True, ignore_load_warnings=True)\n"
    "rop = hou.node(sys.argv[2])\n"
    "if rop is None: raise SystemExit('ROP not found: ' + sys.argv[2])\n"
    "out = sys.argv[5] if len(sys.argv) > 5 else ''\n"
    "for name in ('outputimage', 'picture', 'vm_picture', 'RS_outputFileNamePrefix'):\n"
    "    p = rop.parm(name)\n"
    "    if out and p is not None:\n"
    "        p.deleteAllKeyframes(); p.set(out); break\n"
    "rop.render(frame_range=(int(sys.argv[3]), int(sys.argv[4]), 1), verbose=True, output_progress=True)\n"
)


def local_command(job_info, plugin_info=None):
    """The command line that renders this job on this machine (list of args)."""
    m = job_meta(job_info)
    dcc, renderer, scene = m.get("CGP_DCC"), m.get("CGP_RENDERER", ""), m.get("CGP_SCENE", "")
    pin = m.get("CGP_VERSION", "")
    s, e, _ = _frames(job_info.get("Frames", "1"))
    out_dir = m.get("CGP_OUTPUT_DIR", "")
    pattern = m.get("CGP_OUTPUT_PATTERN", "out.####.exr")
    stem = pattern.split(".#")[0].split("#")[0].rstrip(".")
    ext = pattern.rsplit(".", 1)[-1] if "." in pattern else "exr"
    if dcc == "Houdini" and scene.lower().endswith(USD_EXT):
        cmd = [find_executable("Houdini", pin, "husk") or "husk", "-f", str(s), "-n", str(e - s + 1),
               "-R", _KARMA_DELEGATE.get(renderer, "BRAY_HdKarma")]
        if renderer == "karma-xpu":
            cmd.append("--gpu")
        if m.get("CGP_CAMERA"):
            cmd += ["-c", m["CGP_CAMERA"]]
        return cmd + ["-o", os.path.join(out_dir, f"{stem}.$F4.{ext}"), "--no-mplay",
                      "--make-output-path", "--verbose", "2a", scene]
    if dcc == "Houdini":
        return [find_executable("Houdini", pin, "hython") or "hython", "-c", _HYTHON_SCRIPT, scene,
                m.get("CGP_ROP") or "/out/karma1", str(s), str(e),
                os.path.join(out_dir, f"{stem}.$F4.{ext}").replace("\\", "/")]
    if dcc == "Maya":
        cmd = [find_executable("Maya", pin, "render") or "Render", "-r", renderer or "arnold",
               "-s", str(s), "-e", str(e), "-rd", out_dir, "-im", stem]
        if m.get("CGP_CAMERA"):
            cmd += ["-cam", m["CGP_CAMERA"]]
        return cmd + [scene]
    if dcc == "Nuke":
        return [find_executable("Nuke", pin) or "Nuke"] + _dcc_args("Nuke") + [
            "-x", "-F", f"{s}-{e}", "-X", m.get("CGP_WRITE_NODE") or "Write1", scene]
    if dcc == "Blender":
        cmd = [find_executable("Blender", pin) or "blender", "-b", scene]
        if renderer in _BLENDER_ENGINE:
            cmd += ["-E", _BLENDER_ENGINE[renderer]]
        return cmd + ["-o", os.path.join(out_dir, stem + ".####"), "-F",
                      "OPEN_EXR" if ext == "exr" else ext.upper(), "-s", str(s), "-e", str(e), "-a"]
    raise ValueError(f"No local renderer for {dcc}")


class LocalQueue:
    """Renders farm jobs on this machine, one at a time, in a subprocess with a log file.

        q = LocalQueue(project_path)
        q.submit(job_info, plugin_info)   # records a 'queued' local job
        q.start()                         # detached worker renders the queue (hub can close)

    dry_run=True records the commands (self.commands) and never starts a process."""

    def __init__(self, project_path, dry_run=False):
        self.project_path = os.path.normpath(project_path)
        self.dry_run = dry_run
        self.commands = []

    def submit(self, job_info, plugin_info=None):
        rid = uuid.uuid4().hex[:8]
        folder = os.path.join(self.project_path, ".pipeline", "farm", rid)
        job_file, plugin_file = write_job_files(job_info, plugin_info or {}, folder)
        cmd = local_command(job_info, plugin_info)
        line = command_line(cmd)
        if self.dry_run:
            self.commands.append(cmd)
        return record_job(self.project_path, _record_from(
            job_info, rid, "local", ST_DRY if self.dry_run else ST_QUEUED,
            dry_run=self.dry_run, command=line, argv=cmd, job_file=job_file,
            plugin_file=plugin_file, folder=folder, log=os.path.join(folder, "render.log")))

    def pending(self):
        return [j for j in _load_jobs(self.project_path)
                if j.get("target") == "local" and j.get("status") == ST_QUEUED]

    # ---- worker ----
    def run_pending(self, wait=False):
        """Render queued local jobs one after another (blocking). Only one renderer runs
        per machine: with wait=False this returns at once if another worker is busy."""
        if self.dry_run:
            for j in self.pending():
                self.commands.append(j.get("argv") or j.get("command"))
            return len(self.pending())
        done = 0
        if not _acquire_local_lock(wait):
            return 0
        try:
            while True:
                todo = sorted(self.pending(), key=lambda j: j.get("time", ""))
                if not todo:
                    break
                self._run_one(todo[0])
                done += 1
        finally:
            _release_local_lock()
        if done:
            poll_jobs(self.project_path)
        return done

    def _run_one(self, rec):
        argv = rec.get("argv") or []
        log = rec.get("log") or os.path.join(self.project_path, ".pipeline", "farm", rec["id"], "render.log")
        os.makedirs(os.path.dirname(log), exist_ok=True)
        if rec.get("output_dir"):
            os.makedirs(rec["output_dir"], exist_ok=True)
        env = os.environ.copy()
        try:
            env.update(job_env(read_job_file(rec["job_file"])))
        except (OSError, KeyError):
            pass
        for var in ("PYTHONHOME", "PYTHONPATH"):   # never leak the hub's Python into a DCC
            env.pop(var, None)
        update_job(self.project_path, rec["id"], status=ST_RENDERING, started=_now(), worker_pid=os.getpid())
        code, msg = None, ""
        with open(log, "a", encoding="utf-8", errors="replace") as lf:
            lf.write(f"# {_now()}  {command_line(argv)}\n")
            lf.flush()
            try:
                p = subprocess.Popen(argv, stdout=lf, stderr=subprocess.STDOUT, env=env,
                                     cwd=os.path.dirname(rec.get("scene") or "") or None,
                                     creationflags=_NO_WINDOW)
                update_job(self.project_path, rec["id"], pid=p.pid)
                code = p.wait()
            except OSError as e:
                msg = str(e)
                lf.write(f"# failed to start: {e}\n")
            lf.write(f"# exit code {code}  {_now()}\n")
        ok = code == 0
        update_job(self.project_path, rec["id"], status=ST_COMPLETED if ok else ST_FAILED,
                   exit_code=code, finished=_now(),
                   message=msg or ("" if ok else f"exit code {code} - see render.log"))

    def start(self):
        """Run the queue in a detached worker process (survives the hub / DCC closing).
        Returns the Popen, or None in dry-run mode or when nothing is queued."""
        if self.dry_run or not self.pending():
            return None
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        env = os.environ.copy()
        for var in ("PYTHONHOME", "PYTHONPATH", "PYTHONNOUSERSITE", "PYTHONSTARTUP",
                    "PYTHONEXECUTABLE", "QT_PLUGIN_PATH", "QT_QPA_PLATFORM_PLUGIN_PATH"):
            env.pop(var, None)
        pkg = __package__ or "core"
        flags = _NO_WINDOW | (getattr(subprocess, "DETACHED_PROCESS", 0) if os.name == "nt" else 0)
        log = os.path.join(self.project_path, ".pipeline", "farm", "worker.log")
        os.makedirs(os.path.dirname(log), exist_ok=True)
        with open(log, "a") as lf:
            return subprocess.Popen([reviews._system_python(), "-m", f"{pkg}.farm", "run-local",
                                     self.project_path], cwd=root, env=env, stdout=lf,
                                    stderr=subprocess.STDOUT, creationflags=flags, close_fds=True)


def _acquire_local_lock(wait):
    while True:
        try:
            fd = os.open(_LOCAL_LOCK, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            os.write(fd, str(os.getpid()).encode())
            os.close(fd)
            return True
        except FileExistsError:
            try:
                with open(_LOCAL_LOCK, "r") as f:
                    owner = int(f.read().strip() or 0)
            except (OSError, ValueError):
                owner = 0
            if not _pid_alive(owner):
                try:
                    os.remove(_LOCAL_LOCK)
                except OSError:
                    pass
                continue
            if not wait:
                return False
            time.sleep(5)
        except OSError:
            return True


def _release_local_lock():
    try:
        with open(_LOCAL_LOCK, "r") as f:
            if int(f.read().strip() or 0) == os.getpid():
                f.close()
                os.remove(_LOCAL_LOCK)
    except (OSError, ValueError):
        pass


def local_worker_busy():
    try:
        with open(_LOCAL_LOCK, "r") as f:
            return _pid_alive(int(f.read().strip() or 0))
    except (OSError, ValueError):
        return False


if __name__ == "__main__":   # python -m core.farm run-local <project_path>
    if len(sys.argv) >= 3 and sys.argv[1] == "run-local":
        os.environ.setdefault("MUFFIN_FARM_WORKER", "1")
        n = LocalQueue(sys.argv[2]).run_pending(wait=True)
        print(f"{_now()}  local farm worker rendered {n} job(s)")
    else:
        print("usage: python -m core.farm run-local <project_path>")
