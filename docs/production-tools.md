# Production tools

For admins, supervisors, leads, project managers and coordinators.

- [Roles and permissions](#roles-and-permissions)
- [Assigning tasks](#assigning-tasks)
- [Software versions per project](#software-versions-per-project)
- [Colour: the project's OCIO config](#colour-the-projects-ocio-config)
- [Asset versions and the Scene Inventory](#asset-versions-and-the-scene-inventory)
- [DaVinci Resolve](#davinci-resolve)
- [Render farm](#render-farm)
- [Studio Status](#studio-status)
- [Kitsu sync](#kitsu-sync)

---

## Roles and permissions

| | admin | supervisor / lead | PM / coordinator | artist |
|---|:-:|:-:|:-:|:-:|
| Users, projects, studio settings (root, DCC paths, Kitsu) | ✓ | | | |
| Approve / Retake, note any task, review notifications | ✓ | ✓ | | |
| Create, edit and assign tasks, any status | ✓ | ✓ | ✓ | |
| Studio Status | ✓ | ✓ | ✓ | |
| Work on assigned tasks, submit for review, note own tasks | ✓ | ✓ | ✓ | ✓ |
| Launch with other software versions on a *blocked* project | ✓ | | | |

Non-admins only see projects assigned to them in **Users & Teams**, plus any project where
they have been assigned a task. Logging out closes
everything the previous user had open.

## Assigning tasks

There's no need to open *Edit tasks* just to hand work out:

- **On a task card:** **…** › **Assign to** › pick the artist (grouped by team), or
  *Unassigned*. A card with several tasks (say Lighting and Comp) offers **All tasks** or each
  task on its own.
- **In the Project Sheet:** select one or more tasks (Ctrl / Shift click), right-click ›
  **Assign to**.

The artist gets a notification ("… assigned you SH010 · Lighting"), and the project appears on
their **Projects** page if it wasn't there already. The same happens when a task is created or
edited with an assignee. Unassigning never removes project access: do that in **Users & Teams**.

## Software versions per project

Set in the project dialog (**…** on a project card › Modify, or when creating one). The list
covers Houdini, Maya, Blender, Nuke, Painter, MtoA, HtoA, KtoA, RenderMan and Redshift.
*Detect from this PC* fills in what's installed:
- MtoA versions are read from the MtoA install headers. Each MtoA build ships one Arnold
  core, so the MtoA version pins Arnold too (there's no separate Arnold field).
- RenderMan is read from its install folder.
- A portable Blender's version comes from its DCC path.

The versions show on the project card, so everyone can check them at a glance.

![Project hub](images/project-hub-light.png)

Before the hub opens a DCC it compares the executable, and the plug-ins installed for it,
with the list:

- `22.0` accepts `22.0.508`; `5.5.5.2` needs exactly that build.
- MtoA is checked for the Maya version being launched.
- **Warn** (default): the artist sees the differences and can launch anyway.
- **Block** (tick *Block launching a DCC with other versions*): only admins can override.

## Colour: the project's OCIO config

In the project dialog, **OCIO config** picks the colour config for the whole project. Every
DCC the hub launches for it gets the `OCIO` environment variable set to that config, so Maya,
Houdini, Blender, Nuke and Painter all show and write colour the same way.

- **Choosing a config:** the list offers the configs found on this PC (Houdini's, Maya's,
  Nuke's, Painter's, your own) or *Browse…*.
  - Leave it empty to let each DCC use its own default.
  - **Copy the config into the project folder** (on by default) puts it at
    `<project>/config/ocio/`, so every machine reads the same file from the NAS.
  - Values can use `$PROJECT`, meaning the project folder.
- **Check the version.** A DCC can only read configs up to its own OCIO library version:

  | DCC | OCIO library |
  |---|---|
  | Maya 2026 | 2.4 |
  | Nuke 17 | 2.4 |
  | Houdini 22 | 2.5 |
  | Blender 5.3 | 2.5 |
  | Painter 12.2 | 2.5 |

  The dialog says which DCCs can't read the chosen config, and the hub warns again before
  launching one of them. Houdini 22's ACES 2.0 configs are OCIO 2.5, so Maya and Nuke can't read
  them. For one ACES 2.0 config that works everywhere, use **Painter's `aces_2.0`**, the
  standard *cg-config ACES 2.0* made for OCIO 2.4.
- **What each DCC does:**
  - Maya's colour-management prefs are pointed at the config.
  - Nuke switches to OCIO with that config.
  - Houdini, Blender and Painter (new projects) read `$OCIO` directly.
- **Built-in configs (`ocio://…`)** aren't recommended across DCCs: each OCIO version resolves
  "latest" to a different config.

## Asset versions and the Scene Inventory

Publishing still writes the same published file the pipeline always used, so existing
scenes and loaders keep working. Every publish now also:

- keeps a **numbered copy**: `<Publish>/.versions/<name>_v003.abc`
- adds a row to the folder's ledger, `<Publish>/publishes.json` (version, user, time, task,
  source scene, md5)
- records which published files the task's scene loads

A scene that loaded the **published file** always gets the newest version. A scene that
loaded a **numbered copy** is pinned, and shows up as *outdated* in the DCC's **Scene
Inventory** until someone updates it (one by one, or *Update all outdated*).

## DaVinci Resolve

Send a playlist to Resolve for the final edit and delivery. In **Review › Playlists**, press
**Send to Resolve**:

- **Timeline name:** defaults to the playlist name and today's date.
- **Where:** *the project open in Resolve*, or a named Resolve project (created if needed).

The hub imports each shot (image sequences as one clip) into a Media Pool bin,
`MuffinPipeline / <timeline>`, named `SH010_Lighting_v004`. It then builds the timeline in the
playlist's order with the versions playing there, and switches Resolve to the Edit page.
Render and deliver from Resolve as usual.

Needed:
- **DaVinci Resolve Studio** running on the same PC.
- In Resolve, **Preferences › System › General › External scripting using = Local**.

## Render farm

Submit from a DCC panel (see [DCC integrations](dcc-integrations.md#render-farm-from-a-dcc)):

- **Deadline:** uses the Houdini, MayaBatch, Nuke and Blender plugins, and pins the DCC version
  from the project's software list.
- **This machine:** a local queue that renders one job at a time, in the background.
- **Back to review:** when a job completes and its frames are in the output folder, they're
  submitted as the task's next review version (only once).

Jobs are recorded in `<project>/.pipeline/farm_jobs.json`.

> Deadline submission has only been tested in **dry-run** mode (job files written, nothing
> sent).

## Studio Status

![Studio Status](images/studio-status.png)

Sidebar › **Studio Status** (supervisors, leads, PMs, coordinators):

- **Activity:** who published, submitted, commented, changed a status, created, assigned or
  deleted a task, or opened a DCC, and when.
- **Workload:** each artist's tasks by status, and their WIP and Retake tasks.
- **Disk usage:** per project, top folders, and the largest assets or shots, scanned in the
  background.

## Kitsu sync

**Settings › Kitsu Production Tracker…** (admins):
- connect to your Kitsu server
- **Sync All Projects from Kitsu**: projects, shots, assets, tasks, assignments, users and
  thumbnails
- upload a local project to Kitsu (**…** on a project card)

Once a project is linked:
- **Status changes, review submits and notes** are sent to Kitsu.
- **Sign in with Kitsu** maps the Kitsu role to a pipeline role.
- **Deleting a Kitsu-linked project** in the hub also deletes it on Kitsu, after a warning
  and typing the project name.

---

*Not in the hub's menus:* edit import (EDL/OTIO), client delivery with burn-ins, the asset
library window and the farm-jobs list are still in the code (`core/editorial.py`,
`core/delivery.py`, `ui/asset_library.py`, `ui/farm_dialog.py`) for studios that want to wire
them back in.
