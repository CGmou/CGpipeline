<p align="center"><img src="docs/images/icon.png" width="128" alt="MuffinPipeline icon"></p>

<h1 align="center">MuffinPipeline</h1>

<p align="center"><b>A task-centric VFX / CG pipeline hub for small studios — with its own review player.</b></p>

MuffinPipeline gives every artist a dashboard of their tasks as cards. One click opens the
right file in the right DCC (Maya, Houdini, Blender, Nuke or Substance 3D Painter) with the project's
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
- **DCC panels** in Maya, Houdini, Blender, Nuke and Substance 3D Painter: save, version up, publish, submit a render or playblast for review, and update the task status.
- **One colour config for the project:** the project's OCIO config is set as `$OCIO` for every DCC it opens, with a check that each DCC's OCIO version can read it.
- **Checks before publishing.** A wrong frame range, missing textures, nodes with errors or unfrozen transforms are reported, often with a one-click **Fix** button. Errors block the publish.
- **Load Asset** (Houdini): bring any published asset into your scene, e.g. a model from Blender for lookdev. In Solaris it comes in as an **Asset Reference** at `/assets/<asset>`, on the latest version or pinned to one.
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
- **Quick assign:** *Assign to* on a task card, or for several tasks at once in the Project Sheet. The artist is notified, and the project appears on their Projects page automatically.
- **First-run setup:** a new PC asks once whether to join the studio folder, create a new studio (with its own admin password, no defaults), or run on this PC only.
- **Folders on demand:** a new project is an empty folder; asset, shot and department folders appear with their first task, so there are no empty Props or Shots trees.
- **Asset versions:** every publish keeps a numbered copy, and the DCC's Scene Inventory shows what's outdated.
- **DaVinci Resolve:** *Send to Resolve* turns a playlist into a Resolve timeline (same order, same versions) for the final edit and delivery.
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
| Packages | **Bundled for Windows + Python 3.12** in [`vendor/`](vendor/README.md): PySide6, numpy, OpenCV, OpenImageIO and gazu. No `pip install` needed. Other setups: `pip install -r requirements.txt` |
| Optional | `opentimelineio` for OTIO/XML edits · **ffmpeg** on PATH for review movies, burn-ins and delivery |
| DCCs (tested) | Maya 2026 · Houdini 22.0 · Blender 5.3 · Nuke 17.0 · Substance 3D Painter 12.2 |

## Quick start

```powershell
git clone https://github.com/CGmou/CGpipeline.git
cd CGpipeline
python main.py
```

On Windows with Python 3.12 that's all: the packages come with the repo (`vendor/`), so
`git pull` keeps them up to date as well. On another OS or Python version, run
`pip install -r requirements.txt` first.

Day to day, double-click **`MuffinPipeline.pyw`** (or pin a shortcut to it). It starts the
hub with no console window, and any output goes to
`Documents\muffinpipeline_system\hub.log`.

1. **First run:** the setup screen asks where projects and accounts live. *Create a new studio*
   on a shared folder (or *Use on this PC only*) and choose the admin password; other PCs pick
   *Join my studio* and the same folder.
2. **Settings › DCC Paths:** use *Detect* to fill in your installed Maya, Houdini, Blender, Nuke and Painter.
3. **New project:** set the fps, colour management (OCIO config), renderers and software versions.
4. **Add users** and assign them to projects in **Users & Teams**.

To make the DCCs load the pipeline even when opened from the Start menu, run the installers once:

```powershell
python install_maya.py
python install_houdini.py
python install_nuke.py
python install_blender.py --blender "C:/path/to/blender.exe"
python install_painter.py
```

The full walkthrough is in **[docs/getting-started.md](docs/getting-started.md)**.

## Documentation

| Guide | For |
|---|---|
| [Getting started](docs/getting-started.md) | Installing, first-run setup, DCC paths, first project |
| [Studio setup (NAS)](docs/studio-setup.md) | Sharing users and projects across PCs, NAS permissions, snapshots |
| [User guide](docs/user-guide.md) | Artists and reviewers: tasks, publishing, review, playlists, notifications |
| [DCC integrations](docs/dcc-integrations.md) | What the Maya, Houdini, Blender, Nuke and Painter panels do, and the installers |
| [Production tools](docs/production-tools.md) | Roles, assigning, software versions, asset versions, DaVinci Resolve, farm, Studio Status, Kitsu |
| [Architecture](docs/architecture.md) | Developers: code layout, files on disk, conventions, testing |

---

## Project status

MuffinPipeline is **early (v0.0.2)** and built for a small studio. Please read the limits before
relying on it:

- **Accounts are not secure.** Users and passwords are kept in plain JSON in the shared studio
  folder ([studio setup](docs/studio-setup.md)), and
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
