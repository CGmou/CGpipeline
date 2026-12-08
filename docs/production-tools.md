# Production tools

For admins, supervisors, leads, project managers and coordinators.

- [Roles and permissions](#roles-and-permissions)
- [Software versions per project](#software-versions-per-project)
- [Import an edit](#import-an-edit)
- [Asset versions and the Asset Library](#asset-versions-and-the-asset-library)
- [Client delivery](#client-delivery)
- [Render farm](#render-farm)
- [Studio Status](#studio-status)
- [Kitsu sync](#kitsu-sync)

---

## Roles and permissions

| | admin | supervisor / lead | PM / coordinator | artist |
|---|:-:|:-:|:-:|:-:|
| Users, projects, studio settings (root, DCC paths, Kitsu) | ✓ | | | |
| Approve / Retake, note any task, review notifications | ✓ | ✓ | | |
| Create and edit tasks, any status | ✓ | ✓ | ✓ | |
| Import Edit, Delivery, Studio Status | ✓ | ✓ | ✓ | |
| Work on assigned tasks, submit for review, note own tasks | ✓ | ✓ | ✓ | ✓ |
| Launch with other software versions on a *blocked* project | ✓ | | | |

Non-admins only see projects assigned to them in **Users & Teams**. Logging out closes
everything the previous user had open.

## Software versions per project

Set in the project dialog (**…** on a project card › Modify, or when creating one). The
list covers Houdini, Maya, Blender, Nuke, MtoA, Arnold, HtoA, KtoA, RenderMan and Redshift.
*Detect from this PC* fills in what's installed.
- MtoA and Arnold core versions are read from the MtoA install headers.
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

The list is also copied into the project's `registry.json` (`software`, `version_policy`) so
DCC tools and farm jobs can read it.

## Import an edit

**Production › Import Edit (EDL / OTIO)…**

1. Choose the edit.
   - **CMX3600 EDL** is supported, including drop-frame timecode, dissolves, LOC markers and
     audio events (which are skipped).
   - `.otio`, FCP XML and `.fcpxml` need `pip install opentimelineio`.
2. Set the fps (defaults to the project's), the start frame (1001), handles, and which task
   types to create (Layout, Animation, Lighting, Comp…).
3. Shot names come from the clip name (`* FROM CLIP NAME`), then LOC markers, then the reel.
   A regex can pull the shot code out instead, e.g. `(?P<shot>SH\d{3})`.
4. The **preview** marks each shot as *new*, *update* (frame range or order changed, with
   the changes listed) or *unchanged*. Nothing is written until you press **Import**.
5. Optional: **Create a playlist in cut order**. It picks each shot's most finished task that
   has a version, in the order Comp > Lighting > FX > CFX > Animation > Layout.

Every task of an imported shot stores `cut_order`, `cut_in`, `cut_out`, `cut_duration`,
`handles` and `edl_source`. Re-importing a new cut only touches the shots that changed.

## Asset versions and the Asset Library

Publishing still writes the same published file the pipeline always used, so existing
scenes and loaders keep working. Every publish now also:

- keeps a **numbered copy**: `<Publish>/.versions/<name>/<name>_v003.abc`
- adds a row to the folder's ledger, `<Publish>/publishes.json` (version, user, time, task,
  source scene, md5); republishing an identical file doesn't create a new version
- records which published files the task's scene loads, in
  `<project>/.pipeline/asset_usage.json`

A scene that loaded the **published file** always gets the newest version. A scene that
loaded a **numbered copy** is pinned, and shows up as *outdated* in the DCC's **Scene
Inventory** until someone updates it (one by one, or *Update all outdated*).

**Production › Asset Library** lists every published asset file with its version history and
**which shot tasks use it**. Check it before changing a model.

![Asset library](images/asset-library.png)

## Client delivery

**Production › Delivery…**

- Tick the tasks to send. *Only Done tasks* is on by default.
- **Approved version** sends the last version submitted before the task was set to Done;
  **Latest** sends the newest. Tasks that aren't Done are flagged.
- **Presets:** EXR sequence (renamed) · ProRes 422 HQ `.mov` · H.264 review `.mp4` with
  burn-ins · PNG stills.
  - Presets are stored per project in `<project>/.pipeline/delivery_presets.json`.
  - *Save to preset* keeps your changes.
- **Naming template:** tokens `{project} {shot} {task} {version} {frame} {ext} {date}`.
  Use `/` for sub-folders, and check the live example under the field.
- **Output:** defaults to `<project>/Delivery/<YYYYMMDD>`.

The delivery runs in the background with progress and Cancel. It writes
`delivery_manifest_<time>.csv` and `.json` (shot, task, version, frames, output, md5) next to
the files. EXR sources are converted linear → sRGB for movie presets.

**Burn-ins** (also used for review movies) show:
- top: project · shot · task, and version · artist
- bottom: date, and the frame counter

## Render farm

Submit from a DCC panel (see [DCC integrations](dcc-integrations.md#render-farm-from-a-dcc)).
Track jobs in **Production › Farm Jobs**; *Refresh* asks Deadline or the local queue for
status.

- **Deadline:** uses the Houdini, MayaBatch, Nuke and Blender plugins.
  - A Houdini USD render runs husk through the CommandLine plugin.
  - The job pins the DCC version from the project's software list (`Version=22.0`, `2026`…).
  - The job carries `CGP_PROJECT`, `CGP_TASK_ID` and `CGP_USER`, plus `CGP_SW_*` for each
    pinned version.
- **Local queue:** renders on this machine in a detached worker, one job at a time, with a
  log per job.
- **Back to review:** when a job completes and its frames are in the output folder, they're
  submitted as the task's next review version (only once). The task goes to Waiting For
  Approval.

Jobs are recorded in `<project>/.pipeline/farm_jobs.json`.

> Deadline submission has only been tested in **dry-run** mode (job files written, nothing
> sent). Check the plugin settings (e.g. the MayaBatch renderer name) against your Deadline
> version before relying on it.

## Studio Status

![Studio Status](images/studio-status.png)

Sidebar › **Studio Status** (supervisors, leads, PMs, coordinators):

- **Activity:** who published, submitted, commented, changed a status, created or deleted a
  task, or opened a DCC, and when, with the machine name.
  - Filter by kind or by user.
  - It also reads past review history, so it's useful from day one.
- **Workload:** each artist's tasks by status, and their WIP and Retake tasks.
- **Disk usage:** per project, top folders, and the largest assets or shots. The scan runs in
  the background; use *Rescan* to measure again.

Events are appended to `<project>/.pipeline/activity.jsonl`. Several machines can write to it
at once.

## Kitsu sync

**Settings › Kitsu Production Tracker…** (admins):
- connect to your Kitsu server
- **Sync All Projects from Kitsu**: projects, shots, assets, tasks, assignments, users and
  thumbnails
- upload a local project to Kitsu (**…** on a project card)

Once a project is linked:
- **Status changes, review submits and notes** are sent to Kitsu, as comments with the
  status, the note, drawn frames as attachments, and the submitted media as a preview
  (encoded with ffmpeg).
- **Sign in with Kitsu** maps the Kitsu role to a pipeline role.
- **Deleting a Kitsu-linked project** in the hub also deletes it on Kitsu, after a warning
  and typing the project name. If Kitsu refuses (usually only Kitsu admins may delete
  projects), you're asked whether to delete only the local copy.
