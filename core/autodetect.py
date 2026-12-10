"""Best-effort auto-detection of DCC executables from the standard install
locations, so the DCC Paths dialog can fill every field in one click instead of
browsing for each on every new machine.

Ported from Muffin's muffin/gui/autodetect.py and kept deliberately close to it:
the two tools are installed on the same workstations, so a fix to the search
rules should read the same in both.

Each detector returns a list of (version, path) newest-version-first, so the
caller can ask which one to use when several are installed. Everything is
best-effort — found paths are filled in for the user to review, never assumed
correct.
"""

import glob
import os
import platform
import re

_PF = os.environ.get("ProgramFiles", r"C:\Program Files")


def _ver_key(text):
    return tuple(int(n) for n in re.findall(r"\d+", text)) or (0,)


def _newest_first(pairs):
    return sorted(pairs, key=lambda p: _ver_key(p[0]), reverse=True)


def detect_blender():
    out = []
    if platform.system() == "Windows":
        pattern = os.path.join(_PF, "Blender Foundation", "Blender *", "blender.exe")
        for exe in glob.glob(pattern):
            version = os.path.basename(os.path.dirname(exe)).replace("Blender ", "")
            out.append((version, exe))
    elif platform.system() == "Darwin":
        app = "/Applications/Blender.app/Contents/MacOS/Blender"
        if os.path.isfile(app):
            out.append(("installed", app))
    return _newest_first(out)


def detect_maya():
    out = []
    if platform.system() == "Windows":
        for root in glob.glob(os.path.join(_PF, "Autodesk", "Maya*")):
            m = re.search(r"Maya(\d{4})", os.path.basename(root))
            exe = os.path.join(root, "bin", "maya.exe")
            if m and os.path.isfile(exe):
                out.append((m.group(1), exe))
    elif platform.system() == "Darwin":
        for root in glob.glob("/Applications/Autodesk/maya*"):
            exe = os.path.join(root, "Maya.app", "Contents", "MacOS", "Maya")
            if os.path.isfile(exe):
                out.append((os.path.basename(root), exe))
    return _newest_first(out)


def detect_houdini():
    """The interactive Houdini launcher — this is a pipeline, not a render farm,
    so it wants houdini.exe, not husk."""
    out = []
    if platform.system() == "Windows":
        for root in glob.glob(os.path.join(_PF, "Side Effects Software", "Houdini *")):
            version = os.path.basename(root).replace("Houdini ", "")
            # Skip the Launcher / Engine / Server folders that sit beside the
            # versioned installs: only a real bin/houdini.exe counts.
            exe = os.path.join(root, "bin", "houdini.exe")
            if re.match(r"^\d", version) and os.path.isfile(exe):
                out.append((version, exe))
    elif platform.system() == "Darwin":
        for root in glob.glob("/Applications/Houdini/Houdini*"):
            exe = os.path.join(root, "Frameworks", "Houdini.framework",
                               "Versions", "Current", "Resources", "bin", "houdini")
            if os.path.isfile(exe):
                out.append((os.path.basename(root), exe))
    return _newest_first(out)


def detect_nuke():
    """Nuke installs (C:/Program Files/Nuke17.0v1/Nuke17.0.exe …), newest first."""
    out = []
    if platform.system() == "Windows":
        for root in glob.glob(os.path.join(_PF, "Nuke*")):
            m = re.match(r"Nuke(\d+\.\d+v\d+)$", os.path.basename(root))
            exes = glob.glob(os.path.join(root, "Nuke*.exe"))
            exes = [e for e in exes if re.match(r"Nuke\d+\.\d+\.exe$", os.path.basename(e))]
            if m and exes:
                out.append((m.group(1), exes[0]))
    elif platform.system() == "Darwin":
        for app in glob.glob("/Applications/Nuke*/Nuke*.app/Contents/MacOS/Nuke*"):
            out.append((os.path.basename(os.path.dirname(os.path.dirname(os.path.dirname(app)))), app))
    return _newest_first(out)


def file_version(path):
    """Windows file version of an .exe ("12.2.1"), or None."""
    if platform.system() != "Windows" or not os.path.isfile(path):
        return None
    try:
        import ctypes
        from ctypes import wintypes
        ver = ctypes.windll.version
        size = ver.GetFileVersionInfoSizeW(path, None)
        if not size:
            return None
        buf = ctypes.create_string_buffer(size)
        if not ver.GetFileVersionInfoW(path, 0, size, buf):
            return None
        ptr, ln = ctypes.c_void_p(), wintypes.UINT()
        if not ver.VerQueryValueW(buf, "\\", ctypes.byref(ptr), ctypes.byref(ln)):
            return None

        class VSFixed(ctypes.Structure):
            _fields_ = [(n, wintypes.DWORD) for n in ("sig", "struc", "fvms", "fvls", "pvms", "pvls", "mask",
                                                      "flags", "os", "type", "subtype", "dms", "dls")]
        fx = ctypes.cast(ptr, ctypes.POINTER(VSFixed)).contents
        parts = [fx.pvms >> 16, fx.pvms & 0xFFFF, fx.pvls >> 16]
        return ".".join(str(p) for p in parts)
    except Exception:
        return None


def detect_painter():
    """Adobe Substance 3D Painter installs, newest first."""
    out = []
    if platform.system() == "Windows":
        for root in glob.glob(os.path.join(_PF, "Adobe", "Adobe Substance 3D Painter*")):
            exe = os.path.join(root, "Adobe Substance 3D Painter.exe")
            if os.path.isfile(exe):
                out.append((file_version(exe) or "installed", exe))
    elif platform.system() == "Darwin":
        for app in glob.glob("/Applications/Adobe Substance 3D Painter*/Adobe Substance 3D Painter.app"):
            out.append(("installed", os.path.join(app, "Contents", "MacOS", "Adobe Substance 3D Painter")))
    return _newest_first(out)


def detect_all():
    """{"Maya": [(version, path), …], …} — keys match the DCC Paths dialog."""
    return {
        "Maya": detect_maya(),
        "Blender": detect_blender(),
        "Houdini": detect_houdini(),
        "Nuke": detect_nuke(),
        "Painter": detect_painter(),
    }


# ---- render plug-ins / versions (for the project's "Software" list) -----------------

# MtoA only: each MtoA build ships one Arnold core, so the MtoA version pins both.
SOFTWARE_KEYS = ["Houdini", "Maya", "Blender", "Nuke", "Painter", "MtoA", "HtoA", "KtoA",
                 "RenderMan", "Redshift"]
RETIRED_KEYS = ("Arnold",)   # older projects may still carry these; not shown or checked


def _define(path, name):
    try:
        with open(path, "r", errors="ignore") as f:
            m = re.search(r"#define\s+%s\s+\"?([\w.]+)\"?" % re.escape(name), f.read())
        return m.group(1) if m else None
    except OSError:
        return None


def _header_version(path, names):
    parts = [_define(path, n) for n in names]
    return ".".join(parts) if all(parts) else None


def detect_mtoa():
    """[(mtoa_version, arnold_core_version, maya_year)] from the MtoA installs."""
    out = []
    for root in glob.glob(os.path.join(_PF, "Autodesk", "Arnold", "Maya*")):
        year = re.sub(r"\D", "", os.path.basename(root))
        mtoa = _header_version(os.path.join(root, "include", "mtoa", "utils", "Version.h"),
                               ["MTOA_ARCH_VERSION_NUM", "MTOA_MAJOR_VERSION_NUM",
                                "MTOA_MINOR_VERSION_NUM", "MTOA_FIX_VERSION"])
        core = _header_version(os.path.join(root, "include", "arnold", "ai_version.h"),
                               ["AI_VERSION_ARCH_NUM", "AI_VERSION_MAJOR_NUM",
                                "AI_VERSION_MINOR_NUM", "AI_VERSION_FIX"])
        if mtoa:
            out.append((mtoa, core, year))
    return sorted(out, key=lambda t: _ver_key(t[0]), reverse=True)


def _folder_versions(patterns, rx):
    found = set()
    for pat in patterns:
        for p in glob.glob(pat):
            m = re.search(rx, os.path.basename(p.rstrip("/").rstrip(os.sep)), re.I)
            if m:
                found.add(m.group(1).rstrip("."))
    return sorted(found, key=_ver_key, reverse=True)


def _houdini_package_paths():
    """Folders referenced by Houdini package files (where HtoA / Redshift usually hook in)."""
    home = os.path.expanduser("~")
    files = glob.glob(os.path.join(home, "Documents", "houdini*", "packages", "*.json")) + \
        glob.glob(os.path.join(home, "houdini*", "packages", "*.json"))
    out = []
    for f in files:
        try:
            out += re.findall(r"[A-Za-z]:[\/][^\"']+", open(f, errors="ignore").read())
        except OSError:
            pass
    return out


def detect_software():
    """{"Houdini": ["22.0.508", …], "MtoA": ["5.5.5.2"], …} newest first — what this PC has
    installed, to fill a project's Software list. Best effort: anything not found is left
    for the user to type."""
    home = os.path.expanduser("~")
    out = {k: [] for k in SOFTWARE_KEYS}
    out["Houdini"] = [v for v, _ in detect_houdini()]
    out["Maya"] = [v for v, _ in detect_maya()]
    out["Blender"] = [v for v, _ in detect_blender() if v != "installed"]
    out["Nuke"] = [v for v, _ in detect_nuke()]
    out["Painter"] = [v for v, _ in detect_painter() if v != "installed"]
    mtoa = detect_mtoa()
    out["MtoA"] = [m for m, _c, _y in mtoa]
    pkg = _houdini_package_paths()
    out["HtoA"] = _folder_versions([os.path.join(home, "htoa*"), r"C:\htoa*", os.path.join(_PF, "htoa*"),
                                    os.path.join(_PF, "Autodesk", "Arnold", "htoa*")] + pkg, r"htoa-?([\d.]+)")
    out["KtoA"] = _folder_versions([os.path.join(home, "ktoa*"), r"C:\ktoa*", os.path.join(_PF, "ktoa*"),
                                    os.path.join(_PF, "Autodesk", "Arnold", "ktoa*")], r"ktoa-?([\d.]+)")
    out["RenderMan"] = _folder_versions([os.path.join(_PF, "Pixar", "RenderManProServer-*")],
                                        r"RenderManProServer-([\d.]+)")
    out["Redshift"] = _folder_versions([r"C:\ProgramData\redshift\Plugins\Houdini\*",
                                        r"C:\ProgramData\redshift\*"] + pkg, r"redshift[^\d]*([\d.]+\d)")
    return {k: list(dict.fromkeys(v)) for k, v in out.items()}
