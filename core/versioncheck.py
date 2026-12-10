"""Check a DCC launch against the project's pinned software versions.

A project can list the versions it is made with (project["software"], set in the project
dialog and shown on the project card): Houdini 22.0.508, Maya 2026, MtoA 5.5.5.2 …
Before the hub opens a DCC, `check()` compares that list with the executable being
launched and the render plug-ins installed on this machine, so nobody quietly opens a
shot in Houdini 21 or with a different MtoA — the classic "it renders differently on my
machine" problem.

Policy (project["version_policy"]): "warn" (default) asks before launching; "block"
refuses unless the user is an admin. Pure stdlib.
"""

import os
import re

from core import autodetect

# which entries of the Software list matter for each DCC
RELEVANT = {
    "Maya": ["Maya", "MtoA", "RenderMan", "Redshift"],
    "Houdini": ["Houdini", "HtoA", "RenderMan", "Redshift"],
    "Nuke": ["Nuke"],
    "Blender": ["Blender"],
    "Painter": ["Painter"],
}


def exe_version(dcc, exe_path):
    """Version of a DCC from its install path (that's how they're laid out on disk)."""
    if dcc == "Painter":   # the install folder carries no version: read the .exe's
        return autodetect.file_version(exe_path)
    p = (exe_path or "").replace("\\", "/")
    pats = {
        "Houdini": r"Houdini[ _]?(\d+\.\d+\.\d+)",
        "Maya": r"Maya(\d{4})",
        "Nuke": r"Nuke(\d+\.\d+v\d+)",
        "Blender": r"[Bb]lender[ -_]?(\d+\.\d+(?:\.\d+)?)",
    }
    m = re.search(pats.get(dcc, r"(\d+\.\d+(?:\.\d+)?)"), p)
    return m.group(1) if m else None


def matches(wanted, found):
    """'22.0' accepts '22.0.508'; '5.5.5.2' needs exactly that build."""
    if not wanted:
        return True
    if not found:
        return False
    w, f = str(wanted).strip().lower(), str(found).strip().lower()
    return f == w or f.startswith(w + ".") or f.startswith(w + "v")


def check(dcc, exe_path, software, installed=None):
    """[(name, wanted, found_or_None)] for every pinned version that this launch would not
    honour. `installed` = autodetect.detect_software() (passed in by tests)."""
    software = software or {}
    keys = [k for k in RELEVANT.get(dcc, []) if software.get(k)]
    if not keys:
        return []
    real = installed is None
    installed = autodetect.detect_software() if real else installed
    out = []
    for k in keys:
        wanted = software[k]
        if k == dcc:
            found = exe_version(dcc, exe_path)
            if not matches(wanted, found):
                out.append((k, wanted, found))
            continue
        if k == "MtoA" and dcc == "Maya" and real:
            # the MtoA that loads is the one installed for THIS Maya year
            year = exe_version("Maya", exe_path)
            found = [m for m, _c, y in autodetect.detect_mtoa() if (not year or y == year) and m]
        else:
            found = installed.get(k, [])
        if not any(matches(wanted, f) for f in found):
            out.append((k, wanted, ", ".join(found) if found else None))
    return out


def describe(problems):
    lines = []
    for name, wanted, found in problems:
        lines.append(f"• {name}: project uses {wanted}, this launch has {found or 'none installed'}")
    return "\n".join(lines)
