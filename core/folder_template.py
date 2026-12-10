import os

# Folders are made when they're needed, not up front: a project starts with just its root,
# and each task creates only its own folder (Assets/<Type>/<Name>/Model/_wip, Shots/<Shot>/Anim,
# ...). A project with only characters never gets empty Props / Sets / Shots folders. Output
# folders (Render, cache, Textures/2k, FinalOutput, ...) are created by the tools that write them.


def create_asset_structure(base_path):
    """The asset folder plus its Publish folder (the DCC publishers look for an existing one)."""
    os.makedirs(os.path.join(base_path, "Publish"), exist_ok=True)


def create_shot_structure(base_path):
    """Just the shot folder: each task adds its own department folder."""
    os.makedirs(base_path, exist_ok=True)


def create_project_base(project_path):
    """Just the project folder: category folders appear with their first task."""
    os.makedirs(project_path, exist_ok=True)
