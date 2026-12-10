"""Quick "Assign to ▸" menu: artists grouped by team, plus Unassigned. Used by task cards
and the project sheet so a manager can hand work out without opening Edit tasks."""

from PySide6.QtGui import QAction


def fill_assign_menu(menu, users, current, on_pick):
    """Add one action per user to `menu`, grouped under team headings.
    current: the username assigned now (ticked), or None when several tasks differ.
    on_pick(username_or_empty_string) is called with the choice."""
    by_team = {}
    for u in users:
        for team in (u.get("teams") or ["No team"]):
            by_team.setdefault(team, []).append(u)
    teams = sorted(t for t in by_team if t != "No team") + (["No team"] if "No team" in by_team else [])
    for i, team in enumerate(teams):
        if i:
            menu.addSeparator()
        head = menu.addAction(team.upper())
        head.setEnabled(False)
        for u in sorted(by_team[team], key=lambda x: x["username"].lower()):
            a = QAction(f"{u['username']}    ·  {u.get('role', '')}", menu)
            a.setCheckable(True)
            a.setChecked(u["username"] == current)
            a.triggered.connect(lambda _=False, n=u["username"]: on_pick(n))
            menu.addAction(a)
    menu.addSeparator()
    a = QAction("Unassigned", menu)
    a.setCheckable(True)
    a.setChecked(current == "")
    a.triggered.connect(lambda: on_pick(""))
    menu.addAction(a)
    return menu
