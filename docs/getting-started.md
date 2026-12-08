# Getting started

This guide takes you from a fresh clone to an artist opening their first task.

## 1. Install

```powershell
git clone https://github.com/CGmou/CGpipeline.git
cd CGpipeline
pip install -r requirements.txt
```

Optional extras:

| Install | Enables |
|---|---|
| `pip install OpenImageIO` (or `OpenEXR`) | Fast, accurate EXR playback in the review player |
| `pip install gazu` | Kitsu (CGWire) sign-in and sync |
| `pip install opentimelineio` | Importing `.otio` and FCP XML edits (EDL works without it) |
| [ffmpeg](https://ffmpeg.org/) on `PATH` | Review movies from playblasts, burn-ins, ProRes/H.264 delivery, Kitsu previews |

Start the hub:

```powershell
python main.py
```

On Windows you can also double-click `run_windows.bat`. Only one copy of the hub runs per
machine; starting it again brings the open window to the front.

## 2. First sign-in

A new install creates two accounts:

| User | Password | Role |
|---|---|---|
| `admin` | `123` | admin |
| `artist` | `123` | artist |

**Change both passwords right away** (sidebar › **Users & Teams**), or delete the `artist`
account.

Accounts and per-machine settings live in `Documents/muffinpipeline_system/` on each
machine. Passwords are stored in plain text there; see the README for the security limits.

If your studio uses Kitsu, choose **Sign in with Kitsu** instead. The Kitsu role decides the
pipeline role.

## 3. Studio settings (admins)

Open the sidebar's **Settings** menu. Only admins see these three items; every user sees
**Appearance** (dark or light).

1. **Project Root…:** the folder that holds all projects (a `project_index.json` file
   lives there). Use a shared network drive so every machine sees the same projects.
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
  - *Detect from this PC* fills in what's installed: Houdini, Maya, Nuke, MtoA and Arnold, RenderMan…
  - Clear any field the project doesn't use.
  - Tick **Block launching a DCC with other versions** to make it a hard rule. Admins can still override it.
- **Thumbnail:** shown on the project card and in the sidebar.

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

Have an edit? **Production › Import Edit** creates all the shots from an EDL instead (see
[Production tools](production-tools.md#import-an-edit)).

## 7. Set up the DCCs on each machine

Opening a DCC from the hub always loads the pipeline. To also load it when artists open a
DCC from the Start menu, run these once on each workstation:

```powershell
python install_maya.py      # adds a marked block to Maya's userSetup.py
python install_houdini.py   # writes a Houdini package (muffinpipeline.json)
python install_nuke.py      # adds a marked block to ~/.nuke/init.py
python install_blender.py --blender "C:/path/to/blender.exe"   # installs a loader add-on
```

Each installer only edits its own marked block or file, can be run again safely, and has an
uninstall option. See [DCC integrations](dcc-integrations.md).

## Next

- Artists and reviewers: **[User guide](user-guide.md)**
- Production: **[Production tools](production-tools.md)**
