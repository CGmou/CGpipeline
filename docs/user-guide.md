# User guide

For artists and reviewers (supervisors, leads). Setup is in
[Getting started](getting-started.md).

- [The hub](#the-hub)
- [Working on a task](#working-on-a-task)
- [Publishing](#publishing)
- [Submitting for review](#submitting-for-review)
- [Reviewing](#reviewing)
- [Playlists](#playlists)
- [Notifications](#notifications)
- [Statuses](#statuses)

---

## The hub

The left sidebar is the whole app:

| Entry | What it is |
|---|---|
| **Current project card** | The open project, with its thumbnail. Click it to switch projects, or choose *All projects…* |
| **My Tasks** | Your tasks as cards, split into Assets and Shots |
| **Project Sheet** | Every task in the project as a table, with status, priority, artist and frame range |
| **Review** | One window with two tabs: **To review** (tasks Waiting For Approval across your projects, with the count shown) and **Playlists** (shots back to back) |
| **Studio Status** | Activity, workload and disk use (supervisors, leads, PMs, coordinators) |
| **Settings** | Appearance (dark / light) for everyone; studio settings for admins |

Top right: the **sun/moon** button switches dark and light mode, and the **bell** opens
notifications (with an unread count).

![Project sheet in light mode](images/project-sheet-light.png)

## Working on a task

Each card shows the shot or asset, the task type, your latest version, and a status pill.

- **Continue** opens your newest work file in the DCC it was made in. A task with no file
  yet asks which DCC to start in and creates v001 for you.
- **Status ▾** changes the status. Artists can set Todo, Work In Progress and Waiting For
  Approval; reviewers and managers can set any status.
- **…** (or right-click the card): **Reveal in Explorer** opens the asset or shot folder, with
  every department folder inside. **Reveal Task Folder** goes straight to one task's work
  folder. Also edits the task (managers), and more.

Cards waiting for your review get a blue edge. Artists only see the Assets or Shots section
they actually have tasks in.

If the project pins software versions and the DCC on your machine doesn't match (say the
project uses Houdini 22.0.508 and you have 21.0), you'll see a warning listing the
differences before the DCC opens. If the project blocks other versions, only an admin can
launch anyway. To fix it, point **Settings › DCC Paths** at the right version.

## Publishing

Publish from the MuffinPipeline panel inside your DCC (see
[DCC integrations](dcc-integrations.md)). Before anything is written, **publish checks**
run on your scene:

![Publish checks](images/publish-checks.png)

- **Errors** block the publish. Examples: the timeline doesn't match the shot's frame
  range, textures or file paths don't exist, nodes have errors, the scene was never saved.
- **Warnings** can be ignored with *Publish anyway*. Examples:
  - unfrozen transforms or construction history on a model
  - files outside the project folder (other machines or the farm may not see them)
  - unknown nodes from missing plug-ins
  - duplicate names
  - no shot camera
- **Fix** repairs it for you (set timeline, freeze, delete history, apply scale, delete
  unknown nodes). **Select** selects the problem nodes. **Re-check** runs the checks again
  after you fix things by hand.

After the publish, the panel saves your work file, sets the status you picked, takes a
thumbnail, and can open *Submit for Review*.

Every published file also keeps a **numbered copy** (v001, v002…). Scenes that loaded the
published file always get the newest version; scenes that loaded a numbered copy stay on it
until updated. The **Scene Inventory** button in your DCC shows what's outdated.

## Submitting for review

From the DCC panel's **Submit for Review**:

1. Pick what to show: the newest render (suggested first), a fresh playblast or flipbook, or
   any file.
2. Write a note.
3. Press **Submit**. Nothing is sent until you do.

Each submit becomes the next **version** (v001, v002…) in the task's review history. The
task goes to *Waiting For Approval*, and the reviewers are notified. Single frames stay
single frames; playblasts are turned into an MP4.

## Reviewing

![Review window](images/review.png)

Open it from the sidebar's **Review** (everything Waiting For Approval), from a task card,
or from a notification. The window is always dark, so colours are judged against a dark
surround.

| Area | |
|---|---|
| **Top bar** | Shot, task, status, artist; **Retake** and **Approve** |
| **Versions** | Every submitted version of the task. Double-click one to view it. Right-click it for *Set as A* / *Set as B* |
| **Viewer** | Zoom with the mouse wheel and pan by dragging. **Fit** / **1:1**, exposure (EV) and channel (RGB, R, G, B, A) |
| **Timeline** | Red dots mark frames that have drawings |
| **History** | Every version and note: who wrote it, when, and on which version |

**Compare A/B:** set a B version (right-click › *Set as B*), then press **W** to toggle the
wipe. Drag the line to move it.

**Draw:** turn on **Draw** (or press **D**), pick a colour, and draw on the frame. Drawings
are shared: other reviewers and the artist see them when they open the task. They are
attached to your next note as images.

**Notes:** reviewers can note any task; an artist can only note their own. Pick *→ Retake*
or *→ Done* to change the status with the note. **Approve** and **Retake** in the top bar do
the same and move on to the next task in the list.

**Review list filters:** Waiting For Approval (default), All with versions, Retake, Done.

Shortcuts: **Space** play/pause · **←/→** step · **W** A/B wipe · **D** draw · **F5** refresh.

## Playlists

![Playlist](images/playlist.png)

A playlist plays several shots as **one timeline**, so you can check continuity: cuts, screen
direction, lighting or colour jumps, timing.

- **New** creates a playlist and asks which shots to add. Only tasks with a submitted version
  are offered; filter by name or task type.
- Drag shots in the left list to **reorder** them. Double-click a shot to jump to it.
- The scrubber shows a band per shot with its name.
- **Department / Version** (right panel) choose what plays for the shot under the playhead.
  For example, SH010 *Lighting v004* versus *CFX v002*, or pin an older version instead of
  *Latest*.
- **Draw** and **Post note** work just like the review window. The note goes into that shot's
  task history with the frame number. Reviewers can also send a shot to Retake or Done from
  here.
- **Open in Review** opens the shot's full review window.

Shortcuts: **Space** play · **←/→** step · **↑/↓** previous/next shot · **D** draw · **F** fit.

Playlists are saved in the project, so everyone sees the same ones. **Send to Resolve**
builds a DaVinci Resolve timeline from the playlist for the final edit (see
[Production tools](production-tools.md#davinci-resolve)).

## Notifications

The bell shows unread notifications; new ones also pop up in the system tray.

- Reviewers hear when work is submitted for approval or a new version arrives.
- Artists hear when their task is approved, sent back for a retake, or gets a note.

Each row shows who, what happened (in colour), which shot or task, the note, and when.
Double-click a row to open it in review.

## Statuses

| Status | Meaning |
|---|---|
| Todo | Not started |
| Work In Progress | Set automatically the first time the artist opens the task |
| Waiting For Approval | Submitted; in the Review list |
| Retake | Sent back with notes |
| Done | Approved |
| Omit | Cut or not needed |
