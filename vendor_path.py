"""Use the Python packages bundled in vendor/ so a fresh `git clone` / `git pull` runs with
no `pip install`.

    import vendor_path; vendor_path.activate()     # first thing, before importing PySide6

vendor/<platform>-py<major><minor>/ holds PySide6 (Essentials, trimmed to what the hub
uses), numpy, OpenCV (headless), OpenImageIO and gazu with their dependencies, installed with
`pip install --target`. It is put at the FRONT of sys.path and registered as a site
directory, so its .pth files run (pywin32, which gazu needs on Windows).

Only the matching interpreter uses it — numpy is built per Python version — otherwise
nothing changes and the packages installed with pip are used. Never activates inside a
DCC (Maya / Houdini / Blender / Nuke ship their own Qt and Python packages).
Set MUFFIN_NO_VENDOR=1 to always use the pip-installed packages instead.

Rebuild the folder with:  python vendor_path.py --rebuild
"""

import os
import platform
import site
import sys

ROOT = os.path.dirname(os.path.abspath(__file__))
PACKAGES = ["PySide6-Essentials==6.11.0", "shiboken6==6.11.0", "numpy==2.4.6",
            "opencv-python-headless==4.13.0.92", "gazu==1.1.6",
            "OpenImageIO==3.1.14.0"]
_DCC_MODULES = ("maya", "hou", "nuke", "bpy")


def tag():
    """e.g. 'win64-py312' for 64-bit Windows CPython 3.12."""
    system = {"Windows": "win", "Darwin": "mac", "Linux": "linux"}.get(platform.system(), "other")
    bits = "64" if sys.maxsize > 2 ** 32 else "32"
    return f"{system}{bits}-py{sys.version_info.major}{sys.version_info.minor}"


def folder():
    return os.path.join(ROOT, "vendor", tag())


def _in_dcc():
    return any(m in sys.modules for m in _DCC_MODULES) or os.environ.get("CGP_IN_DCC_PROCESS")


def activate():
    """Returns the vendor folder it activated, or None (not bundled for this Python /
    disabled / inside a DCC)."""
    path = folder()
    if os.environ.get("MUFFIN_NO_VENDOR") or _in_dcc() or not os.path.isdir(path):
        return None
    if path in sys.path[:3]:
        return path
    before = list(sys.path)
    site.addsitedir(path)                   # adds it and runs its .pth files (pywin32)
    added = [p for p in sys.path if p not in before]
    for p in reversed(added):               # vendor wins over site-packages
        sys.path.remove(p)
        sys.path.insert(0, p)
    return path


def _rebuild():
    """Reinstall vendor/<tag> from PACKAGES and trim PySide6 to what the hub uses."""
    import shutil
    import subprocess
    path = folder()
    if os.path.isdir(path):
        shutil.rmtree(path)
    subprocess.check_call([sys.executable, "-m", "pip", "install", "--no-compile", "--only-binary=:all:",
                           "--target", path] + PACKAGES)
    _trim_pyside(os.path.join(path, "PySide6"))
    print(f"vendor ready: {path}")


def _trim_pyside(qt):
    """Drop Qt parts the hub never loads (QML/Quick, designer tools, OpenGL, translations…)."""
    import glob
    import shutil
    keep = {"QtCore", "QtGui", "QtWidgets", "QtSvg", "QtSvgWidgets", "QtNetwork", "QtXml", "QtTest",
            "QtPrintSupport"}
    for f in glob.glob(os.path.join(qt, "*.exe")) + glob.glob(os.path.join(qt, "*.lib")):
        os.remove(f)
    for f in glob.glob(os.path.join(qt, "Qt*.pyd")):
        if os.path.splitext(os.path.basename(f))[0] not in keep:
            os.remove(f)
    for f in glob.glob(os.path.join(qt, "*.pyi")):
        b = os.path.splitext(os.path.basename(f))[0]
        if b != "__feature__" and not os.path.exists(os.path.join(qt, b + ".pyd")):
            os.remove(f)
    for pat in ("Qt6Quick*.dll", "Qt6Qml*.dll", "Qt6Designer*.dll", "Qt6Help.dll", "Qt6Sql.dll", "Qt6UiTools.dll",
                "Qt6OpenGL*.dll", "Qt6Labs*.dll", "pyside6qml.abi3.dll", "opengl32sw.dll"):
        for f in glob.glob(os.path.join(qt, pat)):
            os.remove(f)
    for d in ("qml", "translations", "include", "typesystems", "glue", "doc", "metatypes", "lib", "scripts",
              "resources", os.path.join("plugins", "qmltooling"), os.path.join("plugins", "sqldrivers"),
              os.path.join("plugins", "designer"), os.path.join("plugins", "qmllint"), os.path.join("plugins", "qmlls")):
        shutil.rmtree(os.path.join(qt, d), ignore_errors=True)


if __name__ == "__main__":
    if "--rebuild" in sys.argv:
        _rebuild()
    else:
        print(tag(), "->", activate() or "not bundled / not active; using pip-installed packages")
