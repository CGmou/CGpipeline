# Bundled Python packages

This folder holds the hub's Python dependencies, so a fresh `git clone` or `git pull` runs with
**no `pip install`**. `main.py` calls `vendor_path.activate()`, which puts the matching folder
first on `sys.path`.

| Folder | For |
|---|---|
| `win64-py312/` | 64-bit Windows, CPython 3.12 |

On any other OS or Python version the folder is ignored, and the packages from
`pip install -r requirements.txt` are used instead. The packages are never loaded inside Maya,
Houdini, Blender or Nuke, which ship their own. Set `MUFFIN_NO_VENDOR=1` to always use the
pip-installed packages.

## Contents and licenses

Each package keeps its own license file in its `*.dist-info` folder.

| Package | Version | License |
|---|---|---|
| PySide6-Essentials, shiboken6 (Qt for Python) | 6.11.0 | LGPL-3.0 (or GPL-2.0/3.0) |
| numpy | 2.4.6 | BSD-3-Clause (and 0BSD, MIT, Zlib for bundled parts) |
| opencv-python-headless | 4.13.0.92 | Apache-2.0 (the bundled FFmpeg video plug-in is LGPL) |
| OpenImageIO | 3.1.14.0 | Apache-2.0 |
| gazu | 1.1.6 | LGPL-3.0 |
| requests | 2.34.2 | Apache-2.0 |
| urllib3 | 2.8.0 | MIT |
| certifi | 2026.11.20 | MPL-2.0 |
| idna | 3.21 | BSD-3-Clause |
| charset-normalizer | 3.5.3 | MIT |
| python-socketio / python-engineio | 5.19.0 / 4.15.2 | MIT |
| simple-websocket, wsproto, h11 | 1.1.0 / 1.3.2 / 0.16.0 | MIT |
| websocket-client | 1.9.2 | Apache-2.0 |
| bidict | 0.24.1 | MPL-2.0 |
| typing_extensions | 4.16.0 | PSF-2.0 |
| pywin32 | 312 | PSF |

The LGPL libraries (Qt for Python, gazu) are kept as separate, unmodified files, so you can
replace them with your own builds.

## Trimmed

To keep the repo smaller, PySide6 is trimmed to the Qt parts the hub uses: Core, Gui,
Widgets, Svg, Network, Xml, Test and PrintSupport. QML/Quick, the designer tools, OpenGL,
translations and the developer files are removed. Everything else is installed as published
on PyPI.

## Rebuild or update

Change the versions in `PACKAGES` at the top of `vendor_path.py`, then run with the matching
Python:

```powershell
python vendor_path.py --rebuild
```

This reinstalls the folder from PyPI and trims PySide6 again.
