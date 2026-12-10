# Architecture

For developers working on MuffinPipeline.

## Code layout

```
main.py                     hub window: sign-in, sidebar shell, navigation, per-user mode
vendor_path.py              puts the bundled packages (vendor/<platform>-py<ver>/) first on sys.path
vendor/                     Python packages for the hub (Windows + Python 3.12); see vendor/README.md
run_windows.bat             starts main.py
install_*.py                one-time DCC installers (Maya, Houdini, Nuke, Blender)
requirements.txt
resources/                  app icon, Inter font (OFL), stylesheet icons
core/                       no-UI logic; most modules are importable inside DCCs
  paths.py                  per-machine state folder (Documents/muffinpipeline_system)
  auth.py                   users, roles, settings (users.json, settings.json)
  hub.py                    project index (project_index.json in the project root)
  registry.py               a project's task list (registry.json): add/update/delete tasks, merge-on-save
  constants.py              statuses, roles (can_review, can_manage, can_comment), task types, renderers
  folder_template.py        Assets/ and Shots/ folder layouts
  launcher.py               open a DCC on a task (env vars, new-file templates, live-session reuse)
  autodetect.py             find DCC installs and plug-in versions (MtoA, RenderMan, HtoA…)
  versioncheck.py           compare a launch with the project's pinned software
  review.py / reviews.py    media discovery; per-task review history, drawings, Kitsu push, movie encode
  playlists.py              review playlists
  notifications.py          status-change events (snapshot diff) + file lock helper
  validate.py               pre-publish checks for Maya / Houdini / Blender / Nuke
  assets.py                 publish ledger, numbered copies, scene inventory, usage index
  publish_hooks.py          after-publish: version + usage + activity log
  activity.py               activity log, disk usage, workload
  editorial.py              EDL / OTIO parsing and shot import
  delivery.py               delivery presets, burn-ins, manifests
  farm.py                   Deadline submission, local render queue, job tracking
  kitsu.py / kitsu_sync.py  Kitsu (gazu) import, upload, sync
  dcc/
    maya/ houdini/ blender/ nuke/   the panels inside each DCC
    review_submit_qt.py     shared "Submit for Review" dialog (PySide6 / PySide2)
    validate_qt.py          shared publish-check report
    inventory_qt.py         shared Scene Inventory
ui/                         hub UI (PySide6)
  theme.py                  Graphite theme: palette, one global stylesheet, light-mode colour translation
  shell.py                  sidebar + top bar + content stack
  project_hub.py dashboard.py task_card.py project_sheet.py workspace_view.py …
  review_player.py          review window (decoders, caches, viewer, A/B, drawing)
  playlist_player.py        playlist window (reuses the review player's pieces)
  notifications_ui.py studio_status.py asset_library.py editorial_dialog.py
  delivery_dialog.py farm_dialog.py user_management_dialog.py settings_dialog.py …
```

## Data on disk

Everything is plain files. There's no server: machines share state through the project
drive.

**Per machine:** `Documents/muffinpipeline_system/`

| File | |
|---|---|
| `settings.json` | Project root (studio folder), DCC paths, Kitsu login, last user, per-user dark/light, last project per user |
| `users.json` | Accounts used only while no studio folder is set; copied to the studio folder the first time one is chosen |
| `notifications_read_*.json` | Read/unread state per user |

**Project root (the studio folder, shared by every PC):**

| File | |
|---|---|
| `project_index.json` | The projects: id, name, path, fps, colour, renderers, software, version policy, Kitsu link |
| `.muffin_studio/users.json` | Accounts, roles, teams, assigned projects (plain text; hidden folder) |
| `.muffin_studio/studio.json` | Studio-wide settings (team list) |

`AuthManager` (`core/auth.py`) picks the shared users when the project root is reachable.
Every change to a user locks the file, re-reads it and writes it in one step, so two admins
on two PCs don't overwrite each other. The project root can be preset for new PCs with
`MUFFIN_PROJECT_ROOT` or a `studio_root.txt` next to `main.py`.

**Per project:** `<project>/`

| Path | |
|---|---|
| `registry.json` | Tasks: id, name, category, type, status, artist, frame range, cut info… |
| `Assets/<cat>/<asset>/…`, `Shots/<shot>/…` | Work files, renders, publishes, caches |
| `<Publish>/publishes.json`, `<Publish>/.versions/` | Publish ledger and numbered copies |
| `<entity>/Review/` | Copies of reviewed media, burned-in drawing notes |
| `.pipeline/reviews/<task>.json` | Review history: submits (versions) and comments |
| `.pipeline/reviews/<task>_drawings.json` | Shared drawings, per user and frame |
| `.pipeline/notifications.json` | Status-change events |
| `.pipeline/playlists.json` | Playlists |
| `.pipeline/activity.jsonl` | Activity log (one JSON line per event) |
| `.pipeline/asset_usage.json` | Which task uses which published files |
| `.pipeline/delivery_presets.json` | Delivery presets |
| `.pipeline/farm_jobs.json`, `.pipeline/farm/` | Farm submissions and job files |

**Concurrency:**
- Writes use a small lock file (`<file>.lock`), then write a temp file and replace the
  original in one step, so readers never see half a file.
- `TaskRegistry.save()` re-reads `registry.json` and does a three-way merge against what it
  loaded. Fields this session changed win; everything else, including tasks added elsewhere,
  is kept from disk. The hub can hold a task list for a long time without overwriting status
  changes made from a DCC.
- The activity log appends atomically, using `FILE_APPEND_DATA` on Windows.

## Conventions

- **The theme.** `theme.apply(app)` sets one global stylesheet.
  - Widgets choose variants by property: `theme.button(text, "primary" | "secondary" |
    "quiet" | "approve" | "retake" | "danger" | "chip")` and `theme.label(text, "title" |
    "subtitle" | "muted" | "section" | "mono")`.
  - Don't add per-widget dark stylesheets.
- **Light mode.** Every colour in the code is written as the **dark** value. In light mode,
  `theme.remap()` translates colours as they're used: `QWidget.setStyleSheet` and rich-text
  `QLabel.setText` are hooked, and painted colours should go through `theme.qc()`.
  - Never feed `widget.styleSheet()` back into `setStyleSheet` (it would be translated twice).
  - Rich text passed to the `QLabel(...)` constructor isn't translated; use `setText`.
  - The review and playlist windows, and thumbnails, stay dark: build them inside
    `theme.dark_scope()` and set the `muffinDark` property.
- **Code that runs inside DCCs** (everything in `core/` that a panel imports) must be
  standard-library only at import time. Import DCC modules lazily, inside functions.
  - Use **relative imports** (`from . import reviews`). Nuke owns a module named `core`, so
    there the package is loaded as `muffin_core`.
  - Never put `core/dcc` itself on `sys.path`: `core/dcc/maya` would hide Maya's own `maya`
    package. Append the **repo root** instead.
- **Never break the artist's action.** Activity logging, versioning, Kitsu pushes and checks
  that crash catch the error and continue. A crashing check becomes a warning, not a blocked
  publish.
- **Bundled packages:** the hub's packages live in `vendor/win64-py312/`, installed with
  `pip install --target` and PySide6 trimmed. Change versions in `vendor_path.PACKAGES` and
  run `python vendor_path.py --rebuild`. `vendor_path.activate()` never runs inside a DCC.
  `.gitattributes` keeps git from changing line endings in `vendor/`.
- **Files:** some modules are UTF-8 with a BOM. Keep encodings and line endings as they are
  when editing.

## Running and testing

```powershell
python main.py                                  # the hub
python -m ui.review_player <file-or-folder>     # the review player on its own
```

There isn't an automated test suite in the repo yet. Features were tested with headless
scripts using:
- a throw-away state folder (monkeypatch `core.paths.system_file`)
- a temp project root (`HubManager(tmp).set_project_root(root)`)
- `QApplication` with `theme.apply(app)`, and `widget.grab()` for screenshots

DCC-side code was tested in `hython`, `mayapy` and `blender -b --factory-startup`.
Contributions that add a `tests/` folder in the same style are welcome.
