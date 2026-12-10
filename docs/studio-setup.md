# Studio setup (NAS / shared drive)

MuffinPipeline has **no database server**. Every PC runs the hub and reads and writes the same
**studio folder** on your NAS. This guide sets that up so everyone sees the same users,
projects and reviews, and nobody can wreck it by accident.

## What lives where

| Data | Location | Shared by every PC? |
|---|---|---|
| **Users** (accounts, roles, teams, assigned projects) | `<studio folder>\.muffin_studio\users.json` | ✓ |
| **Studio settings** (team list) | `<studio folder>\.muffin_studio\studio.json` | ✓ |
| **Project list** | `<studio folder>\project_index.json` | ✓ |
| **Projects:** tasks, reviews, playlists, publishes, activity | `<studio folder>\<project>\…` (`registry.json`, `.pipeline\`) | ✓ |
| Machine settings: DCC paths, "keep me signed in", last project, dark/light | `Documents\muffinpipeline_system\settings.json` | ✗ (on purpose) |

The **studio folder** is the hub's *Project Root* (Settings › Project Root).

## 1. Create the studio folder on the NAS

Make one share, for example `\\nas\projects` (or mount it as a drive letter, say `P:\`, the
same letter on every PC). Map it the same way on every workstation.

## 2. The first PC (admin)

Run the hub. The first-run setup screen asks where projects and accounts live. Choose **Create
a new studio**, pick the NAS folder, and set the **admin username and password**.

- The studio starts with just that admin account (no default passwords).
- The `.muffin_studio` folder is created **hidden**.
- Create the projects and users as usual. They're shared.

An existing install that already has local users can instead use **Settings › Project Root**:
its users are **copied** into `\.muffin_studio\users.json` the first time, and the local file
is kept as a backup.

## 3. Every other PC

Run the hub and choose **Join my studio** on the setup screen. Pick the same NAS folder: the
hub confirms it found the studio (and how many accounts), then shows sign-in.

To skip that step:
- **App on the NAS:** run the app from the NAS too, and put a `studio_root.txt` next to
  `main.py` containing the path (one line, e.g. `\\nas\projects`). Every PC that runs that copy
  is set up automatically. See `studio_root.txt.example`.
- **Each PC has its own clone:** set the environment variable
  `MUFFIN_PROJECT_ROOT=\\nas\projects` on the workstations, through Group Policy or your
  deployment tool.

Once a PC has a studio folder, only **admins** can change it (Settings is admin-only).

**If the NAS can't be reached:** the sign-in card says so, and sign-in waits, with **Retry**.
It deliberately doesn't fall back to old local users, so a removed account can't still sign
in.

## 4. Protect it

The hub's roles only limit what people can do *inside the hub*. Anyone who can open the share
in Explorer can edit or delete files, so the real protection is on the NAS:

| | Artists | Admins |
|---|---|---|
| `\\nas\projects` (top) | Read | Full |
| `\.muffin_studio\`, `project_index.json` | Read + write files (the hub saves passwords and assignments there), **no delete, no change permissions** | Full |
| Project folders | Read + write + create | Full |

On Windows Server or SMB shares, grant **Modify without Delete**; on Synology or QNAP, use the
advanced permissions ("Delete" unticked).

Turn on **snapshots** (hourly or daily) for the share. This matters most: an accidental
delete or a bad edit is then a one-minute restore. Back the share up off-site as well.

## 5. Things to know

- **Passwords are plain text** in `users.json`. Treat the share as studio-internal, never
  expose it to the internet, and use NAS permissions so only staff can read it.
- **Simultaneous edits are safe.** Changes to users, teams and task lists lock the file, re-read
  it, and write it in one step. Two admins editing users on two PCs at once keep both changes.
- **Growing beyond this:** for real logins and permissions enforced by a server, use **Kitsu**
  (self-hosted with Docker on the NAS or a small server). MuffinPipeline already signs in with
  and syncs to Kitsu, and then acts as its client.
