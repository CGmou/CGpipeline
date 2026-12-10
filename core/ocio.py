"""The project's OCIO config, handed to every DCC through the OCIO environment variable.

A project can name one OCIO config (project["ocio_config"], set in the project dialog):
a .ocio file (best on the NAS, so every machine uses the same one) or one of OCIO's built-in
configs (ocio://…). When the hub launches a DCC it sets OCIO to it, which Maya, Houdini,
Blender, Nuke and Substance Painter all read, so every app shows and writes colour the same
way. Empty = each DCC keeps its own default.

`$PROJECT` in the value means the project folder, e.g. `$PROJECT/config/aces/config.ocio`.
Pure stdlib.
"""

import glob
import os

PF = os.environ.get("ProgramFiles", r"C:\Program Files")

# OCIO 2.2+ ships these inside the library itself (no file needed). All the DCCs the
# pipeline supports are on OCIO 2.2 or newer.
BUILTINS = [
    ("ocio://studio-config-latest", "OCIO built-in: ACES studio config (latest)"),
    ("ocio://cg-config-latest", "OCIO built-in: ACES CG config (latest)"),
]


def resolve(value, project_path=""):
    """The value to put in $OCIO, with $PROJECT expanded; None when not set."""
    value = (value or "").strip()
    if not value:
        return None
    if project_path:
        value = value.replace("$PROJECT", project_path.replace("\\", "/")).replace("${PROJECT}", project_path.replace("\\", "/"))
    return value if value.startswith("ocio://") else os.path.normpath(os.path.expandvars(value))


def check(value, project_path=""):
    """(ok, message). A built-in URI is accepted; a file must exist."""
    path = resolve(value, project_path)
    if path is None:
        return True, "No OCIO config set: each DCC uses its own default."
    if path.startswith("ocio://"):
        return True, f"OCIO built-in config {path}"
    if not os.path.isfile(path):
        return False, f"OCIO config not found: {path}"
    return True, path


def detect_configs():
    """[(path_or_uri, label)] — OCIO configs found on this PC, plus the built-in ones."""
    home = os.path.expanduser("~")
    found = []

    def add(pattern, label):
        for p in sorted(glob.glob(pattern, recursive=True)):
            if p not in [f[0] for f in found]:
                found.append((os.path.normpath(p), f"{label}: {os.path.basename(os.path.dirname(p)) if os.path.basename(p) == 'config.ocio' else os.path.basename(p)}"))

    add(os.path.join(home, "Documents", "houdini*", "ocio", "*.ocio"), "Houdini prefs")
    add(os.path.join(PF, "Side Effects Software", "Houdini *", "packages", "ocio", "*.ocio"), "Houdini")
    add(os.path.join(PF, "Autodesk", "Maya*", "resources", "OCIO-configs", "**", "*.ocio"), "Maya")
    add(os.path.join(PF, "Nuke*", "plugins", "OCIOConfigs", "configs", "*", "config.ocio"), "Nuke")
    add(os.path.join(PF, "Adobe", "Adobe Substance 3D Painter*", "resources", "ocio", "**", "*.ocio"), "Painter")
    env = os.environ.get("OCIO", "")
    if env and os.path.isfile(env):
        found.insert(0, (os.path.normpath(env), "This PC's $OCIO"))
    return BUILTINS + found


# ---- compatibility: a DCC can only read configs up to its OCIO library version -------------

def _ver_tuple(v):
    try:
        return tuple(int(x) for x in str(v).split(".")[:2])
    except ValueError:
        return (0, 0)


def config_version(value, project_path=""):
    """The config's ocio_profile_version ("2.4"), or None (built-in URI / unreadable)."""
    path = resolve(value, project_path)
    if not path or path.startswith("ocio://") or not os.path.isfile(path):
        return None
    try:
        with open(path, "r", encoding="utf-8", errors="ignore") as f:
            for _ in range(40):
                line = f.readline()
                if line.strip().startswith("ocio_profile_version"):
                    return line.split(":", 1)[1].strip().strip("'\"")
    except OSError:
        pass
    return None


def dcc_ocio_version(dcc, exe_path):
    """OCIO library version a DCC install uses ("2.4"), from its OpenColorIO DLL; None = unknown."""
    import re
    if not exe_path:
        return None
    d = os.path.dirname(exe_path)
    for folder in (d, os.path.dirname(d)):
        dlls = [g for pat in ("*OpenColorIO*_2_*.dll", os.path.join("*", "*OpenColorIO*_2_*.dll"))   # + one level down
                for g in glob.glob(os.path.join(folder, pat))]
        for dll in dlls:
            m = re.search(r"_(\d+)_(\d+)\.dll$", dll, re.I)
            if m:
                return f"{m.group(1)}.{m.group(2)}"
    if dcc == "Houdini":   # SideFX's own OCIO build carries no version in its name
        m = re.search(r"Houdini[ _]?(\d+)\.(\d+)", exe_path)
        if m:
            major = int(m.group(1))
            return "2.5" if major >= 22 else "2.4" if major >= 21 else "2.3"
    return None


def incompatible(value, project_path, dcc_exes):
    """[(dcc, library_version, config_version)] for the DCCs that can't read the config.
    dcc_exes = {"Maya": exe, …} (the DCC Paths setting)."""
    cfg = config_version(value, project_path)
    if not cfg:
        return []
    out = []
    for dcc, exe in (dcc_exes or {}).items():
        lib = dcc_ocio_version(dcc, exe)
        if lib and _ver_tuple(lib) < _ver_tuple(cfg):
            out.append((dcc, lib, cfg))
    return out


def copy_into_project(value, project_path):
    """Copy a config file into <project>/config/ocio/ so every machine reads the same one
    from the NAS. Returns the "$PROJECT/…" value to store."""
    import shutil
    src = resolve(value, project_path)
    if not src or src.startswith("ocio://") or not os.path.isfile(src):
        return value
    dest_dir = os.path.join(project_path, "config", "ocio")
    os.makedirs(dest_dir, exist_ok=True)
    name = os.path.basename(src)
    if name == "config.ocio":   # Painter / Nuke style: name it after its folder
        name = os.path.basename(os.path.dirname(src)) + ".ocio"
    shutil.copy2(src, os.path.join(dest_dir, name))
    return "$PROJECT/config/ocio/" + name
