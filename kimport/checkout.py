"""The git branch and commit that kimport comes from, for the title of the window.

The files of git are read directly: ``git`` may not be installed, and starting it from the
window would open a console on Windows. The installed plugin has no ``.git`` folder, so
``tools/install_plugin.py`` writes the text in ``INSTALLED_FROM``, beside the package.
"""

from __future__ import annotations

from pathlib import Path
from typing import Optional

INSTALLED_FROM = "installed_from.txt"
BRANCH = "ref: refs/heads/"


def title_note(root: Optional[Path] = None) -> str:
    """``" - branch NAME | COMMIT"``, or nothing on ``main`` and in a released version."""
    text = origin(root or Path(__file__).resolve().parents[1])
    return f" - {text}" if text else ""


def origin(root: Path) -> str:
    """Branch and commit of ``root``, the folder that holds the ``kimport`` package. The
    kind of branch (``feature/``) is left out. Only the commit if git is on no
    branch. Empty on ``main``, or if it is not known."""
    try:
        if (root / INSTALLED_FROM).is_file():
            return (root / INSTALLED_FROM).read_text(encoding="utf-8").strip()
        return _read_git(root / ".git")
    except (OSError, ValueError):
        return ""


def _read_git(git: Path) -> str:
    if git.is_file():                           # "git worktree": the real folder is elsewhere
        git = git.parent / git.read_text(encoding="utf-8").strip()[len("gitdir: "):]
    head = (git / "HEAD").read_text(encoding="utf-8").strip()
    if not head.startswith(BRANCH):
        return f"commit {head[:7]}"
    branch = head[len(BRANCH):]
    if branch == "main":
        return ""
    commit = _commit(git, head[len("ref: "):])
    name = branch.partition("/")[2] or branch
    return f"branch {name} | {commit[:7]}" if commit else f"branch {name}"


def _commit(git: Path, ref: str) -> str:
    """Commit of a branch: in a file of its own, or in the list of ``packed-refs``."""
    shared = git / "commondir"                  # a worktree shares its branches
    if shared.is_file():
        git = git / shared.read_text(encoding="utf-8").strip()
    if (git / ref).is_file():
        return (git / ref).read_text(encoding="utf-8").strip()
    if (git / "packed-refs").is_file():
        for line in (git / "packed-refs").read_text(encoding="utf-8").splitlines():
            commit, _, name = line.partition(" ")
            if name == ref:
                return commit
    return ""
