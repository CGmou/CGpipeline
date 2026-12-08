# DCC integrations

MuffinPipeline runs inside **Maya, Houdini, Blender and Nuke**. Every DCC gets a panel with
the same core actions:

| | Maya | Houdini | Blender | Nuke |
|---|:-:|:-:|:-:|:-:|
| Save / Version up in the task folder | ✓ | ✓ | ✓ | ✓ |
| Project colour, fps and frame range applied at open | ✓ | ✓ | ✓ | ✓ |
| Update task status | ✓ | ✓ | ✓ | ✓ |
| Publish (asset publishes, shot caches) | ✓ | ✓ | ✓ | ✓ (versioned script) |
| Publish checks with Fix buttons | ✓ | ✓ | ✓ (popup) | ✓ |
| Submit render / playblast for review | ✓ | ✓ | ✓ | ✓ |
| Scene Inventory (versions, update) | ✓ | ✓ | – | ✓ |
| Submit to render farm | ✓ | ✓ | – | – |
| Assembly: shot caches + lookdev | ✓ | ✓ | ✓ | – |
| Snapshot task thumbnail | ✓ | ✓ | ✓ | ✓ |

Tested with Maya 2026, Houdini 22.0, Blender 5.3 and Nuke 17.0.

## How a DCC knows the task

When the hub opens a DCC it sets environment variables. The panels read these, so there's
nothing to pick inside the DCC.

| Variable | |
|---|---|
| `CGP_TASK_ID` | The task's id in the project's task list |
| `CGP_REGISTRY_PATH` | `<project>/registry.json` |
| `CGP_USER` | Who opened it (used as the author of publishes and notes) |
| `CGP_IN_DCC` | Set when launched from the hub |

A DCC that's already open receives the next task from the hub instead of a second copy
starting (Maya, Houdini and Nuke check for a live session).

## Installers (open from the Start menu too)

Opening a DCC from the hub always loads the pipeline. The installers make it load when a DCC
is opened any other way. Run them once per workstation; each touches only its own marked
block or file and can be run again safely.

| DCC | Command | What it changes | Undo |
|---|---|---|---|
| Maya | `python install_maya.py` | A marked bootstrap block in Maya's `userSetup.py` | Delete the block between the markers |
| Houdini | `python install_houdini.py` | `muffinpipeline.json` in each `houdini<ver>/packages` folder | Delete that file |
| Nuke | `python install_nuke.py` | A marked block in `~/.nuke/init.py` that adds `core/dcc/nuke` | `python install_nuke.py --uninstall` |
| Blender | `python install_blender.py --blender "<blender.exe>"` | A loader add-on `muffinpipeline_loader.py`, enabled in preferences | `python install_blender.py --uninstall --version 5.3` |

The installed pieces point back at this repo, so updating the repo updates every DCC on its
next start.

## Maya

The **MuffinPipeline** shelf opens a docked panel with three tabs:

- **Publish**
  - Pick objects, or tick *Whole Scene*.
  - Pick a format (`.abc`, `.usd`, `.fbx`, `.ma`) and the frame range (timeline, custom or
    still), then press **PUBLISH**. *PUBLISH TO KITSU* also posts status, thumbnail and note.
  - **Asset publishes** go to `<asset>/Publish/`.
  - **Shot caches** go to `<shot>/<dept>/cache/`, one file per object, e.g.
    `sh010_woody_anim_f1001_f1100.abc`.
  - Below the button: *SUBMIT FOR REVIEW…*, *SCENE INVENTORY…* and *SUBMIT TO FARM…*.
- **Assembly:** scan the shot's caches, match each to an asset's lookdev, and apply them in
  one go.
- **Render:** render the task locally (frame range or single frame, camera, resolution,
  render layer, format, threads) into the task's Render folder, ready to submit for review.

The checks before publishing are: frame range against the shot, missing textures (UDIM
aware), textures or references outside the project, unknown nodes, and — for model tasks —
unfrozen transforms, construction history, namespaces and duplicate names, plus a shot
camera on shots.

## Houdini

Shelf **MuffinPipeline** plus a Python Panel. The header row has *Open Dashboard*, *Save*,
*Version Up*, **Inventory** and **Farm…**; the tabs are **Publish**, **Assembly** and
**Render**.

The checks are: playbar against the shot range (the Fix sets the playbar and the global
range), missing file references, files outside the project, and published nodes that have
errors.

## Blender

**View3D › Sidebar › MuffinPipeline** panel:
- open the dashboard, save, version up
- the publish list (*Add Selected*)
- **Publish**, then the **Review** box (render, playblast or file, a note, *SUBMIT FOR REVIEW*)
- thumbnail
- assembly tools

Publish checks appear as a popup. Errors stop the publish; each fixable item has a **Fix**
button. The checks are: frame range, missing images (packed images and UDIM tiles are
handled), images outside the project, unapplied rotation or scale on model publishes, and
an active camera on shots.

## Nuke

**MuffinPipeline** menu:
- *Save* (Ctrl+Alt+S) and *Version Up*
- *Create Write (MUFFIN_OUT)* and *Render MUFFIN_OUT*
- *Snapshot Thumbnail*
- *Submit for Review…* and *Publish…*
- *Show Panel*, *Open Dashboard*

Publish copies the script into `<task>/Publish/<shot>_<task>_v###.nk`. The panel also has
**SCENE INVENTORY…** for published caches and cameras read by the script.

The checks are: script saved, frame range, missing Read files, nodes with errors, and Read or
Write paths outside the project.

> Nuke ships its own Python module called `core`, so inside Nuke the pipeline package is
> loaded under the name `muffin_core`. Shared modules therefore use relative imports (see
> [Architecture](architecture.md#conventions)).

## Render farm from a DCC

**SUBMIT TO FARM…** (Maya) and **Farm…** (Houdini) open the farm dialog for the open scene:
- frame range (from the task), chunk size, priority, pool and group
- renderer, plus the ROP, Write node or camera
- output folder, and the target

The targets are:
- **Deadline:** needs `deadlinecommand`; the job pins the project's DCC version.
- **Deadline (dry run):** writes the job files only.
- **This machine (local queue):** renders in the background with husk, hython, `Render.exe`
  or `blender -b`, one job at a time.

When a job finishes and its frames exist, the render is submitted to Review automatically as
the next version. Job status: hub › **Production › Farm Jobs**. See
[Production tools](production-tools.md#render-farm).
