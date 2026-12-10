import os
import json
import subprocess
import shutil
import sys
import platform
from .utils import build_work_filename, get_latest_version
from . import paths

def open_file_cross_platform(filepath):
    """
    Opens a file using the system's default application.
    """
    if platform.system() == "Windows":
        os.startfile(filepath)
    elif platform.system() == "Darwin":  # macOS
        subprocess.Popen(["open", filepath])
    else:  # Linux
        subprocess.Popen(["xdg-open", filepath])


def _pid_alive(pid):
    """Cross-platform check whether a process id is currently running."""
    try:
        pid = int(pid)
    except (TypeError, ValueError):
        return False
    if pid <= 0:
        return False
    if platform.system() == "Windows":
        try:
            import ctypes
            PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
            STILL_ACTIVE = 259
            kernel32 = ctypes.windll.kernel32
            handle = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
            if not handle:
                return False
            try:
                code = ctypes.c_ulong()
                ok = kernel32.GetExitCodeProcess(handle, ctypes.byref(code))
                return bool(ok) and code.value == STILL_ACTIVE
            finally:
                kernel32.CloseHandle(handle)
        except Exception:
            return False
    else:
        try:
            os.kill(pid, 0)
            return True
        except (OSError, ProcessLookupError):
            return False


def get_live_maya_session():
    """Return the heartbeat dict for a running MuffinPipeline-enabled Maya, or None.
    The Maya plugin rewrites maya_session.json every ~1s with its pid + timestamp,
    so the dashboard can route a task into the existing Maya instead of launching
    a new one. The staleness window also guards against PID recycling from an old
    session whose heartbeat file was left behind by a crash."""
    session_file = paths.system_file("maya_session.json")
    if not os.path.exists(session_file):
        return None
    try:
        import json
        import time
        with open(session_file, "r") as f:
            data = json.load(f)
        pid = data.get("pid")
        ts = data.get("ts", 0)
        if not pid or (time.time() - ts) > 60:
            return None
        return data if _pid_alive(pid) else None
    except Exception:
        return None

def get_live_nuke_session():
    """Heartbeat of a running MuffinPipeline-enabled Nuke (nuke_session.json), or None."""
    session_file = paths.system_file("nuke_session.json")
    if not os.path.exists(session_file):
        return None
    try:
        import json
        import time
        with open(session_file, "r") as f:
            data = json.load(f)
        pid, ts = data.get("pid"), data.get("ts", 0)
        if not pid or (time.time() - ts) > 60:
            return None
        return data if _pid_alive(pid) else None
    except Exception:
        return None


def _write_new_nuke_script(path, task_obj, registry_path):
    """Minimal .nk for a new task: the task's frame range and the project's fps."""
    import json
    fps = 24
    try:
        proj = os.path.normpath(os.path.dirname(registry_path))
        with open(os.path.join(os.path.dirname(proj), "project_index.json"), "r") as f:
            entry = next((p for p in json.load(f) if os.path.normpath(p.get("path", "")) == proj), {})
        fps = entry.get("fps") or 24
    except Exception:
        pass
    first, last = task_obj.get("frame_start"), task_obj.get("frame_end")
    lines = ["Root {", " inputs 0", f' name "{path.replace(os.sep, "/")}"']
    if first is not None and last is not None:
        lines += [f" first_frame {int(first)}", f" last_frame {int(last)}", " lock_range true"]
    lines += [f" fps {fps}", "}", ""]
    with open(path, "w") as f:
        f.write("\n".join(lines))


def _dcc_args(dcc_name):
    """Extra launch flags from settings.json "dcc_args" (e.g. Nuke: --nukex / --nc / --indie)."""
    try:
        import json
        import shlex
        with open(paths.system_file("settings.json"), "r") as f:
            raw = (json.load(f).get("dcc_args") or {}).get(dcc_name, "")
        return shlex.split(raw, posix=False) if raw else []
    except Exception:
        return []


def get_live_houdini_session():
    """Return the heartbeat dict for a running MuffinPipeline-enabled Houdini, or None.
    The Houdini integration rewrites houdini_session.json every ~1s (off the UI event
    loop) with its pid + timestamp + command_file, so the dashboard can route a task
    into the live Houdini instead of launching a new instance. Mirrors
    get_live_maya_session()."""
    session_file = paths.system_file("houdini_session.json")
    if not os.path.exists(session_file):
        return None
    try:
        import json
        import time
        with open(session_file, "r") as f:
            data = json.load(f)
        pid = data.get("pid")
        ts = data.get("ts", 0)
        if not pid or (time.time() - ts) > 60:
            return None
        return data if _pid_alive(pid) else None
    except Exception:
        return None


def resolve_executable_path(dcc_name, path):
    """
    On macOS, if the path is a .app bundle, resolve to the internal executable.
    On Windows, if path is a directory, look for common executables.
    """
    if not path: return path
    
    system = platform.system()
    if system == "Darwin" and path.endswith(".app"):
        if dcc_name == "Blender":
            return os.path.join(path, "Contents", "MacOS", "Blender")
        elif dcc_name == "Maya":
            return os.path.join(path, "Contents", "MacOS", "Maya")
        elif dcc_name == "Houdini":
            return os.path.join(path, "Contents", "MacOS", "houdini")
    
    elif system == "Windows" and os.path.isdir(path):
        # If user selected a folder, try to find the executable inside
        if dcc_name == "Blender":
            exe = os.path.join(path, "blender.exe")
            if os.path.exists(exe): return exe
        elif dcc_name == "Maya":
            exe = os.path.join(path, "bin", "maya.exe")
            if os.path.exists(exe): return exe
        elif dcc_name == "Houdini":
            exe = os.path.join(path, "bin", "houdini.exe")
            if os.path.exists(exe): return exe
        elif dcc_name == "Nuke":
            import glob as _glob
            exes = sorted(_glob.glob(os.path.join(path, "Nuke*.exe")))
            if exes: return exes[-1]
        elif dcc_name == "Painter":
            exe = os.path.join(path, "Adobe Substance 3D Painter.exe")
            if os.path.exists(exe): return exe
            
    return path

def launch_dcc(dcc_name, exe_path, task_obj, registry_path, user=""):
    """
    Launches a DCC with injected environment variables for the MuffinPipeline pipeline.
    `user` (the logged-in hub user) becomes CGP_USER, so review submissions made in the
    DCC are credited to the right person.
    """
    exe_path = resolve_executable_path(dcc_name, exe_path)
    
    if not exe_path or not os.path.exists(exe_path):
        return False, f"DCC executable not found at: {exe_path}"

    # Prepare Environment
    env = os.environ.copy()
    # Never inherit a stale new-file target. If the dashboard was launched from a Maya
    # that was opened for a *new* task, CGP_NEW_FILE_TARGET would otherwise ride along
    # and make the bootstrap overwrite the file we're opening for "Continue Work".
    # Only the new-task branch below sets it fresh.
    env.pop("CGP_NEW_FILE_TARGET", None)
    env["CGP_TASK_ID"] = str(task_obj.get("id", "")).strip()
    env["CGP_TASK_PATH"] = str(task_obj.get("path", "")).strip()
    env["CGP_ENTITY_NAME"] = str(task_obj.get("name", "")).strip()
    env["CGP_TASK_TYPE"] = str(task_obj.get("type", "")).strip()
    env["CGP_SUB_CAT"] = str(task_obj.get("sub_category", "")).strip()
    env["CGP_REGISTRY_PATH"] = str(registry_path).strip()
    env["CGP_CATEGORY"] = str(task_obj.get("category", "")).strip()
    env["CGP_IN_DCC_LAUNCH"] = "1" # Mark that we are launching from the hub
    if user:
        env["CGP_USER"] = str(user)

    # The project's OCIO config for every DCC (core/ocio.py). Leaves the user's own $OCIO
    # alone when the project doesn't name one.
    try:
        import json as _json   # (launch_dcc imports json locally further down)
        from . import ocio as _ocio
        with open(registry_path, "r") as f:
            _reg = _json.load(f)
        _ocio_path = _ocio.resolve(_reg.get("ocio_config"), os.path.dirname(registry_path))
        if _ocio_path:
            env["OCIO"] = _ocio_path
            env["CGP_OCIO"] = _ocio_path
    except Exception as e:
        print(f"MuffinPipeline: OCIO config not applied: {e}")

    # App Path
    app_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    app_main = os.path.join(app_root, "main.py")
    env["CGP_APP_MAIN"] = str(app_main).strip()

    try:
        task_folder = str(task_obj.get("path", "")).strip()
        _, latest_file = get_latest_version(task_folder)

        # On Windows, shell=False is generally safer for .exe files with spaces in paths
        # when using a list of arguments.
        use_shell = False 

        # 1. Handle Blender Logic
        if dcc_name == "Blender":
            target_file = None
            if latest_file:
                target_file = os.path.join(task_folder, latest_file)
            else:
                template_path = os.path.join(app_root, "start_new_template", "blender_start_template.blend")
                v001_name = build_work_filename(
                    task_obj.get("name", "entity"),
                    task_obj.get("sub_category", ""),
                    task_obj.get("type", ""),
                    1,
                    ".blend"
                )
                v001_full_path = os.path.join(task_folder, v001_name)
                os.makedirs(task_folder, exist_ok=True)
                
                if os.path.exists(template_path):
                    shutil.copy2(template_path, v001_full_path)
                    target_file = v001_full_path
                else:
                    target_file = v001_full_path

            # SAME-SESSION LOGIC: Check if we were launched from a DCC session
            is_from_dcc = os.environ.get("CGP_IN_DCC") == "Blender"
            
            if is_from_dcc:
                import json
                command_file = os.environ.get("CGP_COMMAND_FILE")
                if not command_file:
                    command_file = paths.system_file("blender_command.json")
                
                cmd_data = {
                    "action": "open_task",
                    "filepath": target_file,
                    "task_id": str(task_obj.get("id", "")),
                    "entity_name": str(task_obj.get("name", "")),
                    "task_type": str(task_obj.get("type", "")),
                    "registry_path": str(registry_path)
                }
                
                try:
                    with open(command_file, 'w') as f:
                        json.dump(cmd_data, f)
                    return True, None
                except Exception as e:
                    print(f"MuffinPipeline Error: Failed to write command file: {e}")

            # LAUNCH NEW BLENDER
            cmd = [exe_path]
            if target_file:
                cmd.append(target_file)
            # Load the add-on straight from the repo (any Blender version, nothing to
            # install) — like the Maya/Houdini branches inject their script paths.
            bootstrap = os.path.join(app_root, "core", "dcc", "blender", "bootstrap.py")
            if os.path.exists(bootstrap):
                cmd += ["--python", bootstrap]
            subprocess.Popen(cmd, env=env, shell=use_shell)
            return True, None

        # 2. Handle Maya
        if dcc_name == "Maya":
            # Push our dcc/maya folder onto MAYA_SCRIPT_PATH so Maya picks up userSetup.py.
            maya_scripts = os.path.dirname(os.path.abspath(__file__))
            maya_scripts = os.path.join(maya_scripts, "dcc", "maya")
            path_sep = ";" if platform.system() == "Windows" else ":"
            env["MAYA_SCRIPT_PATH"] = maya_scripts + path_sep + env.get("MAYA_SCRIPT_PATH", "")
            env["PYTHONPATH"] = maya_scripts + path_sep + env.get("PYTHONPATH", "")

            if latest_file:
                target_file = os.path.join(task_folder, latest_file)
            else:
                v001_name = build_work_filename(
                    task_obj.get("name", "entity"),
                    task_obj.get("sub_category", ""),
                    task_obj.get("type", ""),
                    1,
                    ".ma"
                )
                target_file = os.path.normpath(os.path.join(task_folder, v001_name))
                os.makedirs(task_folder, exist_ok=True)
                # Don't pre-create an empty .ma — Maya can't open a zero-byte file.
                # The bootstrap script saves a new empty scene to this path instead.
                env["CGP_NEW_FILE_TARGET"] = target_file

            # SAME-SESSION: if a MuffinPipeline-enabled Maya is already running, route the
            # task into it via the command file instead of launching a new instance.
            #
            # Check the live heartbeat ALWAYS — not just in the standalone case. The
            # running Maya advertises exactly where it's listening (command_file), so we
            # trust that over any env var, which avoids stale/mismatched CGP_COMMAND_FILE
            # plumbing when the dashboard was launched from inside Maya.
            is_from_dcc = os.environ.get("CGP_IN_DCC") == "Maya"
            session = get_live_maya_session()
            if session or is_from_dcc:
                import json
                command_file = None
                if session:
                    command_file = session.get("command_file")  # authoritative: where the live Maya polls
                if not command_file:
                    command_file = os.environ.get("CGP_COMMAND_FILE")
                if not command_file:
                    command_file = paths.system_file("maya_command.json")
                cmd_data = {
                    "action": "open_task",
                    "filepath": target_file,
                    "task_id": str(task_obj.get("id", "")),
                    "entity_name": str(task_obj.get("name", "")),
                    "task_type": str(task_obj.get("type", "")),
                    "category": str(task_obj.get("category", "")),
                    "registry_path": str(registry_path),
                }
                try:
                    os.makedirs(os.path.dirname(command_file), exist_ok=True)
                    with open(command_file, "w") as f:
                        json.dump(cmd_data, f)
                    return True, None
                except Exception as e:
                    print(f"MuffinPipeline Error: Failed to write Maya command file: {e}")

            # LAUNCH NEW MAYA
            cmd = [exe_path]
            if latest_file:
                cmd.append(target_file)
            subprocess.Popen(cmd, env=env, shell=use_shell)
            return True, None

        # 3. Handle Houdini
        if dcc_name == "Houdini":
            # Put our package folder on HOUDINI_PATH so Houdini finds scripts/123.py +
            # 456.py, python_panels/muffinpipeline.pypanel and toolbar/muffinpipeline.shelf; "&"
            # keeps Houdini's default search path. PYTHONPATH lets those startup scripts
            # import muffinpipeline_houdini.
            houdini_scripts = os.path.join(
                os.path.dirname(os.path.abspath(__file__)), "dcc", "houdini")
            path_sep = ";" if platform.system() == "Windows" else ":"
            existing_hpath = env.get("HOUDINI_PATH", "").strip()
            if existing_hpath:
                env["HOUDINI_PATH"] = houdini_scripts + path_sep + existing_hpath
                if "&" not in existing_hpath:
                    env["HOUDINI_PATH"] += path_sep + "&"
            else:
                env["HOUDINI_PATH"] = houdini_scripts + path_sep + "&"
            env["PYTHONPATH"] = houdini_scripts + path_sep + env.get("PYTHONPATH", "")

            if latest_file:
                target_file = os.path.join(task_folder, latest_file)
            else:
                # New tasks default to .hipnc — it opens under any license tier, whereas a
                # .hip can't be opened by a non-commercial Houdini.
                v001_name = build_work_filename(
                    task_obj.get("name", "entity"),
                    task_obj.get("sub_category", ""),
                    task_obj.get("type", ""),
                    1,
                    ".hipnc"
                )
                target_file = os.path.normpath(os.path.join(task_folder, v001_name))
                os.makedirs(task_folder, exist_ok=True)
                # Don't pre-create an empty .hipnc — Houdini can't open a zero-byte file.
                # The bootstrap saves a new empty scene to this path instead.
                env["CGP_NEW_FILE_TARGET"] = target_file

            # SAME-SESSION: route the task into a live MuffinPipeline Houdini via its command
            # file instead of launching a new instance. Trust the live heartbeat's
            # command_file over any env var (see the Maya branch for rationale).
            is_from_dcc = os.environ.get("CGP_IN_DCC") == "Houdini"
            session = get_live_houdini_session()
            if session or is_from_dcc:
                import json
                command_file = session.get("command_file") if session else None
                if not command_file:
                    command_file = os.environ.get("CGP_COMMAND_FILE")
                if not command_file:
                    command_file = paths.system_file("houdini_command.json")
                cmd_data = {
                    "action": "open_task",
                    "filepath": target_file,
                    "task_id": str(task_obj.get("id", "")),
                    "entity_name": str(task_obj.get("name", "")),
                    "task_type": str(task_obj.get("type", "")),
                    "category": str(task_obj.get("category", "")),
                    "registry_path": str(registry_path),
                }
                try:
                    os.makedirs(os.path.dirname(command_file), exist_ok=True)
                    with open(command_file, "w") as f:
                        json.dump(cmd_data, f)
                    return True, None
                except Exception as e:
                    print(f"MuffinPipeline Error: Failed to write Houdini command file: {e}")

            # LAUNCH NEW HOUDINI
            cmd = [exe_path]
            if latest_file:
                cmd.append(target_file)
            subprocess.Popen(cmd, env=env, shell=use_shell)
            return True, None

        # 4. Handle Nuke
        if dcc_name == "Nuke":
            # menu.py / muffinpipeline_nuke.py live in core/dcc/nuke — put THAT folder on
            # NUKE_PATH (never core/dcc: its nuke/ folder would shadow Foundry's module).
            nuke_dir = os.path.join(os.path.dirname(os.path.abspath(__file__)), "dcc", "nuke")
            path_sep = ";" if platform.system() == "Windows" else ":"
            env["NUKE_PATH"] = nuke_dir + (path_sep + env["NUKE_PATH"] if env.get("NUKE_PATH") else "")
            if latest_file:
                target_file = os.path.join(task_folder, latest_file)
            else:
                v001_name = build_work_filename(task_obj.get("name", "entity"), task_obj.get("sub_category", ""),
                                                task_obj.get("type", ""), 1, ".nk")
                target_file = os.path.normpath(os.path.join(task_folder, v001_name))
                os.makedirs(task_folder, exist_ok=True)
                # Write the v001 script now and open Nuke ON it. (Saving from inside Nuke at
                # startup races Nuke's own "new empty script" at the end of its startup.)
                _write_new_nuke_script(target_file, task_obj, registry_path)
                env["CGP_NEW_NUKE_SCRIPT"] = target_file   # integration: apply OCIO + save on first load
                latest_file = os.path.basename(target_file)

            live = get_live_nuke_session()
            if live:   # same session: open the task in the running Nuke
                import json
                cmd_data = {"action": "open_task", "filepath": target_file,
                            "task_id": env["CGP_TASK_ID"], "entity": env["CGP_ENTITY_NAME"],
                            "task_path": env["CGP_TASK_PATH"], "task_type": env["CGP_TASK_TYPE"],
                            "category": env["CGP_CATEGORY"], "sub_cat": env["CGP_SUB_CAT"],
                            "registry_path": env["CGP_REGISTRY_PATH"]}
                try:
                    with open(live.get("command_file") or paths.system_file("nuke_command.json"), "w") as f:
                        json.dump(cmd_data, f)
                    return True, None
                except Exception as e:
                    print(f"MuffinPipeline Error: Failed to write Nuke command file: {e}")

            cmd = [exe_path] + _dcc_args("Nuke")
            if latest_file:
                cmd.append(target_file)
            subprocess.Popen(cmd, env=env, shell=use_shell)
            return True, None

        # 5. Substance Painter: the plugin comes from core/dcc/painter via
        #    SUBSTANCE_PAINTER_PLUGINS_PATH (no install needed when launched from the hub).
        if dcc_name == "Painter":
            plug_root = os.path.join(os.path.dirname(os.path.abspath(__file__)), "dcc", "painter")
            path_sep = ";" if platform.system() == "Windows" else ":"
            env["SUBSTANCE_PAINTER_PLUGINS_PATH"] = plug_root + (
                path_sep + env["SUBSTANCE_PAINTER_PLUGINS_PATH"] if env.get("SUBSTANCE_PAINTER_PLUGINS_PATH") else "")
            spp = latest_file if latest_file and latest_file.lower().endswith(".spp") else None
            cmd = [exe_path]
            if spp:
                cmd.append(os.path.join(task_folder, spp))
            else:
                # New texture task: the plugin creates the project from the asset's latest
                # published model and saves it as v001 in the task folder.
                from .assets import find_model_publish
                v001 = build_work_filename(task_obj.get("name", "entity"), task_obj.get("sub_category", ""),
                                           task_obj.get("type", ""), 1, ".spp")
                os.makedirs(task_folder, exist_ok=True)
                env["CGP_NEW_PAINTER_PROJECT"] = os.path.normpath(os.path.join(task_folder, v001))
                mesh = find_model_publish(os.path.dirname(registry_path), task_obj)
                env["CGP_PAINTER_MESH"] = mesh or ""
            subprocess.Popen(cmd, env=env, shell=use_shell)
            return True, None

        # 6. Handle Generic/Other DCCs
        else:
            if latest_file:
                full_latest_path = os.path.join(task_folder, latest_file)
                if exe_path:
                     subprocess.Popen([exe_path, full_latest_path], env=env, shell=use_shell)
                else:
                     open_file_cross_platform(full_latest_path)
            else:
                ext = ".hipnc" if dcc_name == "Houdini" else ".txt"
                v001_name = build_work_filename(
                    task_obj.get("name", "entity"),
                    task_obj.get("sub_category", ""),
                    task_obj.get("type", ""),
                    1,
                    ext
                )
                v001_full_path = os.path.normpath(os.path.join(task_folder, v001_name))
                os.makedirs(task_folder, exist_ok=True)

                with open(v001_full_path, "w") as f: pass

                if exe_path:
                    subprocess.Popen([exe_path, v001_full_path], env=env, shell=use_shell)
                else:
                    open_file_cross_platform(v001_full_path)

            return True, None

    except Exception as e:
        return False, str(e)


