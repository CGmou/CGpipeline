"""Where MuffinPipeline keeps its per-user state, and the one-time migration
from the old CGPipeline folder.

Everything the pipeline writes outside a project lives in

    ~/Documents/muffinpipeline_system/

— settings.json, users.json, and the session/command files the DCC integrations
talk through. This used to be `cgpipeline_system`, so the first call after the
rename copies the old folder across: a COPY, not a move, so an older build of
the tool (or a machine still running one) keeps working off the original.

Import system_root() rather than rebuilding the path by hand — the DCC-side
modules are the exception, since they run inside Maya/Houdini/Blender where this
package isn't importable and carry their own copy of the same logic.
"""

import os
import shutil

FOLDER = "muffinpipeline_system"
LEGACY_FOLDER = "cgpipeline_system"


def system_root(create: bool = True) -> str:
    """Absolute path of the state folder, migrating the old one if needed."""
    documents = os.path.join(os.path.expanduser("~"), "Documents")
    root = os.path.join(documents, FOLDER)
    if not os.path.isdir(root):
        legacy = os.path.join(documents, LEGACY_FOLDER)
        if os.path.isdir(legacy):
            try:
                shutil.copytree(legacy, root)
            except OSError as exc:
                print("[muffinpipeline] could not migrate %s: %s" % (legacy, exc))
    if create and not os.path.isdir(root):
        os.makedirs(root, exist_ok=True)
    return root


def system_file(*parts: str) -> str:
    """A file inside the state folder, e.g. system_file("settings.json")."""
    return os.path.join(system_root(), *parts)
