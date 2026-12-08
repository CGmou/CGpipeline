"""Review playlists — Kitsu-style: several shots/tasks played back to back so the
sequence can be checked for continuity.

    <project>/.pipeline/playlists.json
    {"playlists": [
        {"id": "...", "name": "SQ010 dailies", "created_by": "sup", "created": "...",
         "updated": "...", "entries": [{"task_id": "...", "rev": null}, ...]}
    ]}

`rev: null` means "always the latest version" (what dailies normally want); a number
pins that version. Pure stdlib so it can be used headless and from the DCCs.
"""

import json
import os
import uuid
from datetime import datetime


def _path(project_path):
    return os.path.join(project_path, ".pipeline", "playlists.json")


def _now():
    return datetime.now().isoformat(timespec="seconds")


def load(project_path):
    try:
        with open(_path(project_path), "r", encoding="utf-8") as f:
            data = json.load(f)
        return data.get("playlists", []) if isinstance(data, dict) else []
    except (OSError, ValueError):
        return []


def _save(project_path, playlists):
    p = _path(project_path)
    os.makedirs(os.path.dirname(p), exist_ok=True)
    tmp = p + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump({"playlists": playlists}, f, indent=2)
    os.replace(tmp, p)


def get(project_path, playlist_id):
    return next((p for p in load(project_path) if p.get("id") == playlist_id), None)


def create(project_path, name, author="", entries=None):
    pls = load(project_path)
    pl = {"id": str(uuid.uuid4()), "name": name.strip() or "Playlist", "created_by": author,
          "created": _now(), "updated": _now(), "entries": list(entries or [])}
    pls.append(pl)
    _save(project_path, pls)
    return pl


def update(project_path, playlist_id, **fields):
    pls = load(project_path)
    for pl in pls:
        if pl.get("id") == playlist_id:
            pl.update(fields)
            pl["updated"] = _now()
            _save(project_path, pls)
            return pl
    return None


def delete(project_path, playlist_id):
    pls = load(project_path)
    keep = [p for p in pls if p.get("id") != playlist_id]
    if len(keep) != len(pls):
        _save(project_path, keep)
        return True
    return False


def set_entries(project_path, playlist_id, entries):
    return update(project_path, playlist_id, entries=[{"task_id": e["task_id"], "rev": e.get("rev")}
                                                      for e in entries])
