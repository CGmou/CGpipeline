# Getting started

This guide takes you from a fresh clone to an artist opening their first task.

## 1. Install

```powershell
git clone https://github.com/CGmou/CGpipeline.git
cd CGpipeline
```

**On Windows with Python 3.12, there's nothing to install.** The repo carries its Python
packages in [`vendor/`](../vendor/README.md): PySide6, numpy, OpenCV, OpenImageIO for EXR
review, and gazu for Kitsu. `main.py` uses them automatically, and `git pull` updates them
along with the code.

On another OS or Python version, install them with pip instead:

```powershell
pip install -r requirements.txt
```

Optional extras (not bundled):

| Install | Enables |
|---|---|
| `pip install opentimelineio` | Importing `.otio` and FCP XML edits (EDL works without it) |
| [ffmpeg](https://ffmpeg.org/) on `PATH` | Review movies from playblasts, burn-ins, ProRes/H.264 delivery, Kitsu previews |

Start the hub:

```powershell
python main.py
```

On Windows, double-click **`MuffinPipeline.pyw`**: it starts the hub with **no console
window**. Pin a shortcut to it on the taskbar or Start menu. `run_windows.bat` does the same,
with a brief console flash. Without a console, output and errors go to
`Documents\muffinpipeline_system\hub.log`, together with how long each start took.

Only one copy of the hub runs per machine; starting it again brings the open window to the
front.

**Keep me signed in** signs you in automatically on the next start, until you **log out**.
Logging out ends it, so the next start shows the sign-in screen with your username filled in.

## 2. First run: set up this PC

The first time the hub runs on a PC, it asks where projects and accounts should live:

- **Join my studio:** your studio already uses Muffin. Pick its shared projects folder on the
  NAS. The hub checks that a studio is there, then shows the normal sign-in.
- **Create a new studio:** the first PC in the studio. Pick a shared folder every PC can reach,
  then choose the **admin username and password**. You're signed in straight away. Add
  everyone else in **Settings › Users**.
- **Use on this PC only:** no NAS. The same as creating a studio, in a local folder
  (`Documents\MuffinProjects` by default). You can point at a NAS folder later.

A new studio has only that one admin account: there are no default passwords. PCs preset
with `studio_root.txt` or `MUFFIN_PROJECT_ROOT` skip this screen
([Studio setup](studio-setup.md)). Passwords are stored in plain text; see the README for the
security limits.

If your studio uses Kitsu, choose **Sign in with Kitsu** instead. The Kitsu role decides the
pipeline role.

## 3. Studio settings (admins)

Open the sidebar's **Settings** menu. Only admins see these three items; every user sees
**Appearance** (dark or light).

1. **Project Root…:** the **studio folder**, which holds all projects and the shared users
   (`.muffin_studio\users.json`). Put it on the NAS and point every PC at the same folder. Other
   PCs pick it on the first-run setup screen. **[Studio setup](studio-setup.md)**
   covers NAS permissions, snapshots, and presetting it for every PC.
2. **DCC Paths…:** the Maya, Houdini, Blender and Nuke executables on this machine. *Detect*
   fills in standard installs. A portable Blender, for example, you browse for yourself.
   Nuke also takes a licence flag (`--nukex`, `--nc` or `--indie`).
3. **Kitsu Production Tracker…:** the server address and account for syncing.

## 4. Create a project

On **Projects**, click **New project**:

![Project settings](images/project-settings.png)

- **FPS** and **Color Management** (ACES 1.3, ACES 2.0, Legacy sRGB…): passed to every DCC the
  hub opens.
- **Renderers:** what the project renders with (Karma, Arnold, RenderMan…).
- **Software:** the versions the project uses.
  - *Detect from this PC* fills in what's installed: Houdini, Maya, Nuke, MtoA, RenderMan…
  - Clear any field the project doesn't use.
  - Tick **Block launching a DCC with other versions** to make it a hard rule. Admins can still override it.
- **Thumbnail:** shown on the project card and in the sidebar.

A new project starts as an empty folder. Folders appear as you add work: the first character
task creates `Assets/Char/<name>/<department>`, the first shot task `Shots/<shot>/<department>`.
A project with only characters never gets empty Props, Sets or Shots folders.

The project folder is created under the Project Root, with `Assets/`, `Shots/` and a
`registry.json` that holds the project's task list.

## 5. Users, teams and access

In **Users & Teams** (admins only):

- Give each person a **role**:

  | Role | Can |
  |---|---|
  | admin | everything, including users, projects and studio settings |
  | supervisor, lead | review: approve, send back for a retake, note any task |
  | project manager, project coordinator | create and edit tasks, import edits, deliver |
  | artist | work on assigned tasks, submit for review, note their own tasks |

- Add them to **teams** (Lighting, Animation, CFX…). Teams are a label for grouping and
  sorting.
- **Assign projects.** Everyone except admins sees only the projects assigned to them.

Click the **User**, **Role** or **Teams** header to sort the list; click again to reverse it.

## 6. Add tasks

Open the project. Supervisors, leads, PMs and coordinators get **New task** on My Tasks.
Pick:
- the shot or asset
- the task type (Model, Rig, Layout, Animation, CFX, FX, Lighting, Comp…)
- the artist and the frame range

Model, Texture, Rig and Lookdev tasks are single-frame (1001) automatically.

To hand work out later, use **Assign to** on a task card, or select several tasks in the
Project Sheet and right-click (see [Production tools](production-tools.md#assigning-tasks)).

## 7. Set up the DCCs on each machine

Opening a DCC from the hub always loads the pipeline. To also load it when artists open a
DCC from the Start menu, run these once on each workstation:

```powershell
python install_maya.py      # adds a marked block to Maya's userSetup.py
python install_houdini.py   # writes a Houdini package (muffinpipeline.json)
python install_nuke.py      # adds a marked block to ~/.nuke/init.py
python install_blender.py --blender "C:/path/to/blender.exe"   # installs a loader add-on
python install_painter.py   # adds a loader to Painter's python/startup folder
```

Each installer only edits its own marked block or file, can be run again safely, and has an
uninstall option. See [DCC integrations](dcc-integrations.md).

## Next

- Artists and reviewers: **[User guide](user-guide.md)**
- Production: **[Production tools](production-tools.md)**
