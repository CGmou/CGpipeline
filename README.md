<p align="center"><img src="docs/images/icon.png" width="128" alt="MuffinPipeline icon"></p>

<h1 align="center">MuffinPipeline</h1>

<p align="center"><b>A task-centric VFX / CG pipeline hub for small studios — with its own review player.</b></p>

MuffinPipeline gives every artist a dashboard of their tasks as cards. One click opens the
right file in the right DCC (Maya, Houdini, Blender or Nuke) with the project's
colour, frame range and renderer already set. Publishing, submitting for review,
approving and delivering happen from the same place. There's no RV, xStudio or ShotGrid
to buy, and Kitsu sync is optional.

![Project hub](docs/images/project-hub.png)

| | |
|---|---|
| ![My Tasks](docs/images/my-tasks.png) | ![Playlist review](docs/images/playlist.png) |
| **My Tasks:** one card per task, with status, version and Continue | **Playlists:** play several shots back to back, draw and leave notes |
| ![Review](docs/images/review.png) | ![Studio Status](docs/images/studio-status.png) |
| **Review:** the built-in player with version history, A/B wipe and drawing | **Studio Status:** activity feed, workload and disk use |

---

## Features

**For artists**
- **Task cards, not folder trees.** *Continue* opens your latest work file, and *Start* creates v001 in the correct folder.
- **DCC panels** in Maya, Houdini, Blender and Nuke: save, version up, publish, submit a render or playblast for review, and update the task status.
- **Checks before publishing.** A wrong frame range, missing textures, nodes with errors or unfrozen transforms are reported, often with a one-click **Fix** button. Errors block the publish.
- **Scene Inventory** shows which published assets and caches your scene loads, which version each is on, and which are outdated. You can update them in one click.

**For supervisors and leads**
- **Built-in review player.** It plays EXR (linear → sRGB with exposure), PNG/JPG/TIF/DPX sequences, MOV/MP4 and stills. It also has:
  - the task's full history of versions and notes
  - an A/B wipe (press **W**)
  - drawing on frames, with drawings shared between users
  - Approve and Retake buttons
- **Review list:** every task Waiting For Approval across your projects.
- **Playlists:** several shots played as one timeline, for checking continuity. For each shot you choose which department (Lighting, CFX, FX, Comp…) and which version to play. You can draw and post notes per shot.
- **Notifications:** in-app and in the system tray, when work is submitted, approved or sent back.

**For production (coordinators, PMs, admins)**
- **Roles and teams:** admin, supervisor, lead, project manager, project coordinator and artist, plus teams such as Lighting or CFX.
- **Project software versions:** each project lists its versions (e.g. Houdini 22.0.508, MtoA 5.5.5.2, RenderMan 27.3). The hub **warns about, or blocks**, opening a DCC with different versions.
- **Import an edit:** EDL import (OTIO/FCP XML optional) creates or updates shots with frame ranges, handles and cut order.
- **Asset versions:** every publish keeps a numbered copy, and the Asset Library shows history and **which shots use each asset**.
- **Client delivery:** presets for EXR (renamed), ProRes 422 HQ, H.264 with burn-ins and PNG. Files are named from a template and listed in a checksum manifest.
- **Render farm:** submit to Thinkbox Deadline with the project's versions pinned, or to a local queue on this machine. Finished renders come back as review versions automatically.
- **Studio Status:** activity log, workload per artist, and disk use per project and shot.
- **Kitsu (CGWire) sync:** sign in with Kitsu, import projects and tasks, and send statuses, notes and previews back to Kitsu.

**Look and feel**
- A dark theme with a **light mode**, chosen per user (Settings › Appearance, or the sun/moon button).
- The review windows always stay dark.

---

## Requirements

| | |
|---|---|
| OS | Windows 10/11 (main target). macOS paths exist but are less tested. |
| Python | 3.10+ (developed on 3.12) |
| Required | `PySide6`, `numpy`, `opencv-python` |
| Optional | `OpenImageIO` or `OpenEXR` for EXR review · `gazu` for Kitsu · `opentimelineio` for OTIO/XML edits · **ffmpeg** on PATH for review movies, burn-ins and delivery |
| DCCs (tested) | Maya 2026 · Houdini 22.0 · Blender 5.3 · Nuke 17.0 |

## Quick start

```powershell
git clone https://github.com/CGmou/CGpipeline.git
cd CGpipeline
pip install -r requirements.txt
python main.py
```

1. **Sign in** as `admin` with the password `123`. **Change it right away** in Users & Teams.
2. **Settings › Project Root:** pick the shared folder that holds your projects. It can be a network drive.
3. **Settings › DCC Paths:** use *Detect* to fill in your installed Maya, Houdini, Blender and Nuke.
4. **New project:** set the fps, colour management, renderers and software versions.
5. **Add users** and assign them to projects in **Users & Teams**.

To make the DCCs load the pipeline even when opened from the Start menu, run the installers once:

```powershell
python install_maya.py
python install_houdini.py
python install_nuke.py
python install_blender.py --blender "C:/path/to/blender.exe"
```

The full walkthrough is in **[docs/getting-started.md](docs/getting-started.md)**.

## Documentation

| Guide | For |
|---|---|
| [Getting started](docs/getting-started.md) | Installing, first login, project root, DCC paths, first project |
| [User guide](docs/user-guide.md) | Artists and reviewers: tasks, publishing, review, playlists, notifications |
| [DCC integrations](docs/dcc-integrations.md) | What the Maya, Houdini, Blender and Nuke panels do, and the installers |
| [Production tools](docs/production-tools.md) | Roles, software versions, edit import, delivery, farm, assets, Studio Status, Kitsu |
| [Architecture](docs/architecture.md) | Developers: code layout, files on disk, conventions, testing |

---

## Project status

MuffinPipeline is **early (v0.0.1)** and built for a small studio. Please read the limits before
relying on it:

- **Accounts are not secure.** Users and passwords are kept in plain JSON on each machine, and
  "keep me signed in" stores the password in plain text. That's fine on a trusted studio LAN,
  but **not for anything exposed to the internet**.
- **Shared data is plain files.** Task lists, review history and logs are JSON files on the
  project drive. Writes are locked and merged, but this is not a database server.
- **Some parts are untested against real systems.**
  - **Deadline:** submission is built from Deadline's documentation, but has only been tested in dry-run mode.
  - **OTIO/FCP XML import:** needs `opentimelineio` installed, and hasn't been tested.
- **Platform:** Windows is the main target.

Bug reports and pull requests are welcome.

## License

Copyright 2026 **Wee Ke Xian**.

MuffinPipeline is licensed under the **[Apache License 2.0](LICENSE)**. You may use, modify and
distribute it, including commercially and in your own studio pipeline, as long as you:
- keep the copyright and [NOTICE](NOTICE)
- include the license
- state the changes you made to the files

The software comes with no warranty.

The app icon (`resources/muffin.ico` / `muffin.png`) is original artwork made for this project
and is covered by the same license.

Bundled third-party files:
- [Inter](https://rsms.me/inter/) font in `resources/fonts`, under the SIL Open Font License 1.1 (`resources/fonts/Inter-LICENSE.txt`).
