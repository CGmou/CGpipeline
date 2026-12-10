APP_VERSION = "0.0.2"   # shown in the window title and on the sign-in screen

"""Shared MuffinPipeline constants.

Task status vocabulary is aligned with Kitsu's default statuses so the pipeline
and Kitsu read the same and stay in sync.
"""

# Canonical task statuses (Kitsu-aligned). "Retake" and "Omit" are pipeline extras.
TASK_STATUSES = [
    "Todo",
    "Work In Progress",
    "Waiting For Approval",
    "Retake",
    "Done",
    "Omit",
]

DEFAULT_STATUS = "Todo"

# Short display forms (Kitsu-style) for compact status chips on task cards.
STATUS_SHORT = {
    "Todo": "TODO",
    "Work In Progress": "WIP",
    "Waiting For Approval": "WFA",
    "Retake": "RTK",
    "Done": "DONE",
    "Omit": "OMIT",
}


def short_status(name):
    """Compact label for a status, falling back to the full name when unmapped."""
    return STATUS_SHORT.get(name, name)


# Display colours per status (used by cards / sheets).
STATUS_COLORS = {
    "Done": "#28A745",
    "Waiting For Approval": "#0078D4",
    "Work In Progress": "#FFC107",
    "Retake": "#E0702A",
    "Todo": "#888888",
    "Omit": "#666666",
}

# Renderers a project can declare it uses (chosen in Create/Modify Project).
# Grouped by the DCC they belong to so the picker can show headers.
RENDERER_GROUPS = [
    ("Houdini", ["Karma", "Mantra"]),
    ("Maya", ["Maya Software", "Maya Hardware 2.0"]),
    ("Blender", ["Cycles", "EEVEE"]),
    ("Multi-DCC", ["Arnold", "RenderMan", "Redshift", "V-Ray", "Octane"]),
]

RENDERERS = [r for _, group in RENDERER_GROUPS for r in group]


# ---- Roles & teams ---------------------------------------------------------------
# What each role may do. Project creation / user management stay admin-only.
ROLES = ["admin", "supervisor", "lead", "project manager", "project coordinator", "artist"]

# Approve / Retake, get "Waiting For Approval" notifications, write review notes on
# anyone's task. (Everyone else may only write notes on tasks assigned to them.)
REVIEWER_ROLES = ("admin", "supervisor", "lead")

# See every task in a project, create tasks, edit tasks, change any task's status.
MANAGER_ROLES = ("admin", "supervisor", "lead", "project manager", "project coordinator")

ROLE_HELP = {
    "admin": "Everything: projects, users, tasks, reviews.",
    "supervisor": "Reviews (approve / retake) and manages all tasks.",
    "lead": "Reviews (approve / retake) and manages all tasks.",
    "project manager": "Manages all tasks and statuses; does not approve reviews.",
    "project coordinator": "Manages all tasks and statuses; does not approve reviews.",
    "artist": "Works on assigned tasks; submits for review; comments on own tasks.",
}

# Asset-style tasks are one frame: modeling, texturing, rigging, lookdev, grooming.
SINGLE_FRAME_TASK_TYPES = ("Model", "Modeling", "Texture", "Texturing", "Rig", "Rigging",
                           "Lookdev", "Groom", "Grooming", "Sculpt", "Concept")
SINGLE_FRAME = 1001


def is_single_frame_type(task_type):
    return (task_type or "").strip().lower() in {t.lower() for t in SINGLE_FRAME_TASK_TYPES}


# Statuses an artist may set on their own task (approving is for reviewers).
ARTIST_STATUSES = ("Todo", "Work In Progress", "Waiting For Approval")

# Default teams (users can belong to several). Admins can add more in User Management.
DEFAULT_TEAMS = ["Modeling", "Lookdev", "Rigging", "Animation", "CFX", "FX",
                 "Layout", "Lighting", "Comp", "Production"]


def can_review(role):
    return (role or "") in REVIEWER_ROLES


def can_manage(role):
    return (role or "") in MANAGER_ROLES


def can_comment(role, username, task):
    """Review notes: reviewers on any task; anyone else only on a task assigned to them."""
    return can_review(role) or (bool(username) and (task or {}).get("assigned_to") == username)


def allowed_statuses(role, username, task):
    """Statuses this user may set on this task (empty = may not change it)."""
    if can_manage(role):
        return list(TASK_STATUSES)
    if (task or {}).get("assigned_to") == username:
        return list(ARTIST_STATUSES)
    return []


# Old MuffinPipeline status names -> new Kitsu-aligned names (migrated on registry load).
LEGACY_STATUS_MIGRATION = {
    "Ready": "Todo",
    "In Progress": "Work In Progress",
    "Pending Review": "Waiting For Approval",
    "Approved": "Done",
}
