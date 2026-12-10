# DCC integrations

MuffinPipeline runs inside **Maya, Houdini, Blender, Nuke and Substance 3D Painter**. Every
DCC gets a panel or menu with the same core actions:

| | Maya | Houdini | Blender | Nuke | Painter |
|---|:-:|:-:|:-:|:-:|:-:|
| Save / Version up in the task folder | ✓ | ✓ | ✓ | ✓ | ✓ |
| Project OCIO config at launch | ✓ | ✓ | ✓ | ✓ | ✓ |
| Project fps and frame range applied at open | ✓ | ✓ | ✓ | ✓ | – |
| Update task status | ✓ | ✓ | ✓ | ✓ | (via review) |
| Publish (asset publishes, shot caches) | ✓ | ✓ | ✓ | ✓ (versioned script) | ✓ (textures) |
| Publish checks with Fix buttons | ✓ | ✓ | ✓ (popup) | ✓ | – |
| Submit render / playblast for review | ✓ | ✓ | ✓ | ✓ | ✓ (snapshot) |
| Load a published asset (Solaris reference / OBJ) | – | ✓ | – | – | (model at start) |
| Scene Inventory (versions, update) | ✓ | ✓ | – | ✓ | – |
| Submit to render farm | ✓ | ✓ | – | – | – |
| Assembly: shot caches + lookdev | ✓ | ✓ | ✓ | – | – |
| Snapshot task thumbnail | ✓ | ✓ | ✓ | ✓ | – |

Tested with Maya 2026, Houdini 22.0, Blender 5.3, Nuke 17.0 and Substance 3D Painter 12.2.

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
| Painter | `python install_painter.py` | `muffinpipeline_loader.py` in `Documents\Adobe\Adobe Substance 3D Painter\python\startup` | `python install_painter.py --uninstall` |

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

**Load Asset…** (top of the **Assembly** tab) brings any published asset into the scene, for example a model published from
Blender for lookdev in Solaris:

- Pick the asset (grouped by category), then the published file (`.usd`, `.abc`, `.fbx`,
  `.obj`, `.bgeo`).
- **Version:** *Latest (live)* follows new publishes. A fixed *v003* stays put, and the Scene
  Inventory flags it once something newer is published.
- **Solaris:** lands at **`/assets/<asset>`** in `/stage`. The node is named after the asset
  (`Crate`, not `Crate_ref`).
  - USD comes in through an **Asset Reference** LOP, with *Primitive Kind* left on
    **Automatic** (the kind comes from the published file).
  - Alembic, FBX and OBJ come in through a **SOP Import**, which keeps every object.
  - The new node is wired after the selected LOP, or after the current display node.
- **OBJ:** a geometry node in `/obj` reading the file.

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

## Substance 3D Painter

Set **Settings › DCC Paths › Painter** (*Detect* finds it), then open a texture task from the
hub. Painter starts with a **MuffinPipeline** menu.

- **New task:** the project is created from the asset's **latest published model** (FBX / USD /
  OBJ in `Assets/<cat>/<asset>/Publish`, preferring `…_mdl…` files), at 2K with OpenGL normals,
  and saved as `<asset>_txt_wip_v001.spp` in the task folder. With no published model yet,
  you're told to publish it first, or to use File › New; *Save* then names it v001.
- **Save** (Ctrl+Alt+S) and **Version Up** (Ctrl+Alt+Shift+S) keep `.spp` files versioned in the
  task folder. *Continue* in the hub opens the newest.
- **Export Textures (Publish)…**
  - Choose a preset (PBR Metallic Roughness, Arnold, your own shelf presets…), the format, bit
    depth and size.
  - Textures go to `Assets/<cat>/<asset>/Publish/Textures`, every texture set at once.
  - Each publish is versioned like the other DCCs' (numbered copies and ledger) and appears in
    Studio Status.
- **Submit for Review…** offers a snapshot of the Painter window, or any file (e.g. a render).
- **Colour:** if the project names an OCIO config, new Painter projects are set up in that OCIO
  config automatically.

Painter is started with this repo's `core/dcc/painter` on `SUBSTANCE_PAINTER_PLUGINS_PATH`, so
nothing needs installing for hub launches.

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
the next version. Jobs are recorded in `<project>/.pipeline/farm_jobs.json`. See
[Production tools](production-tools.md#render-farm).
