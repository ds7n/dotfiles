#!/usr/bin/env python3
"""Apply merged dotfiles: what the user merged on GitHub goes live here, nothing else does.

A systemd user timer runs this outside every agent sandbox. It keeps its own code, state
and git data in ~/.ssh/apply-merged, which agents can neither read nor write, and never
runs git inside a checkout an agent can write (its .git/config could run code).

One pass:
  1. Fetch the default branch.
  2. Walk the new commits in order. A commit that touches a guarded file counts only if
     GitHub says the owner merged its pull request. Stop at the first that does not.
  3. Bring the live tree (~/.local/share/dotfiles-live) to the last approved commit.
     Local edits there are kept, merged three ways; on a conflict the merged version wins
     and the local copy is saved in ~/.ssh/apply-merged/backup. What a pass changes is
     recorded until it finishes; the next pass first undoes one that stopped part way.
  4. Link the live files into ~ and write a status file agents can read.

Commands: run (default), install, status, accept SHA. Standard library only.
"""

import argparse
import base64
import difflib
import fcntl
import fnmatch
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unicodedata
import urllib.error
import urllib.request
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field, replace
from datetime import datetime
from pathlib import Path, PurePosixPath
from typing import Any

PACKAGE = "home"
SELF = f"{PACKAGE}/.config/systemd/apply-merged.py"
TIMER = f"{PACKAGE}/.config/systemd/user/apply-merged.timer"
UNITS = f"{PACKAGE}/.config/systemd/"
# Everything under home/ goes live, and most of it can run code or steer an agent. So all
# of it is guarded except plain data files. A config that can name a program to run (bat's
# pager, for one) is not plain data.
UNGUARDED = (
    f"{PACKAGE}/.claude/themes/*.json",
    f"{PACKAGE}/.config/btop/*",
    f"{PACKAGE}/.config/glow/*",
    f"{PACKAGE}/.config/tailspin/*",
)
SKIP_LOCAL = ("*/.cc-writes/*", "*/settings.local.json", "*/__pycache__/*")
_SHA = re.compile(r"[0-9a-f]{40}")


class ApplyError(Exception):
    """A pass could not finish; the message is fit for the status file."""


@dataclass(frozen=True)
class Config:
    """Where things live.

    Attributes:
        home: The home folder to link into.
        url: Clone URL of the dotfiles repo.
        repo: ``owner/name`` on GitHub.
        owner: The login whose merges count as approval.
        branch: The default branch.
    """

    home: Path = field(default_factory=Path.home)
    url: str = "https://github.com/ds7n/dotfiles.git"
    repo: str = "ds7n/dotfiles"
    owner: str = "ds7n"
    branch: str = "main"

    @property
    def base(self) -> Path:
        return self.home / ".ssh/apply-merged"

    def backup(self) -> Path:
        """A new backup folder. In ``base``, since a link planted in one could redirect a save."""
        return self.base / "backup" / datetime.now().strftime("%Y%m%d-%H%M%S-%f")

    @property
    def live(self) -> Path:
        return self.home / ".local/share/dotfiles-live"

    @property
    def status(self) -> Path:
        return self.home / ".local/state/apply-merged/status.json"


@dataclass(frozen=True)
class Entry:
    """One file: its git mode and content, and for a file on disk who may read it."""

    mode: str
    data: bytes
    perm: int | None = field(default=None, compare=False)


@dataclass
class Outcome:
    """What one pass did."""

    applied: str
    waiting: str | None = None
    why: str | None = None
    notes: list[str] = field(default_factory=list)


Approver = Callable[[Config, str], tuple[bool, str]]


# --- git, isolated from every config an agent could write ---


def _git(cfg: Config, *args: str, ok: tuple[int, ...] = (0,)) -> bytes:
    env = {
        "PATH": "/usr/local/bin:/usr/bin:/bin",
        "HOME": str(cfg.base),
        "GIT_CONFIG_GLOBAL": "/dev/null",
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_TERMINAL_PROMPT": "0",
    }
    done = subprocess.run(["git", "--git-dir", str(cfg.base / "dotfiles.git"), *args], check=False, capture_output=True, env=env, cwd="/")
    if done.returncode not in ok:
        raise ApplyError(f"git {args[0]} failed: {done.stderr.decode(errors='replace').strip()[:300]}")
    return done.stdout


def fetch(cfg: Config) -> str:
    """Fetch the default branch and return its commit. A rewritten history is refused."""
    if not (cfg.base / "dotfiles.git").is_dir():
        _git(cfg, "init", "--quiet", "--bare")
    ref = f"refs/heads/{cfg.branch}"
    _git(cfg, "fetch", "--quiet", "--no-tags", cfg.url, f"{ref}:{ref}")
    return _git(cfg, "rev-parse", ref).decode().strip()


def is_ancestor(cfg: Config, sha: str, of: str) -> bool:
    """Whether ``sha`` is a known commit on the history of ``of``."""
    try:
        _git(cfg, "merge-base", "--is-ancestor", sha, of)
    except ApplyError:
        return False
    return True


def tree(cfg: Config, sha: str) -> dict[str, Entry]:
    """Return the package's files at a commit, by path inside the package."""
    files: dict[str, Entry] = {}
    for line in _git(cfg, "ls-tree", "-r", "-z", sha, f"{PACKAGE}/").split(b"\0"):
        if not line:
            continue
        meta, path = line.split(b"\t", 1)
        mode, kind, blob = meta.decode().split()
        if kind != "blob":
            raise ApplyError(f"{path.decode()} is a {kind}, not a file")
        files[path.decode().removeprefix(f"{PACKAGE}/")] = Entry(mode, _git(cfg, "cat-file", "blob", blob))
    return files


# --- approval ---


def is_guarded(path: str) -> bool:
    """Whether a changed path needs the owner's merge. Files outside the package never go live."""
    return path.startswith(f"{PACKAGE}/") and not any(fnmatch.fnmatchcase(path, glob) for glob in UNGUARDED)


def _api(cfg: Config, path: str) -> Any:
    request = urllib.request.Request(
        f"https://api.github.com/repos/{cfg.repo}{path}",
        headers={"User-Agent": "apply-merged", "Accept": "application/vnd.github+json"},
    )
    try:
        with urllib.request.urlopen(request, timeout=20) as response:
            return json.load(response)
    except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as error:
        raise ApplyError(f"could not ask GitHub who merged: {error}") from error


def merged_by_owner(cfg: Config, sha: str) -> tuple[bool, str]:
    """Ask GitHub whether the owner merged the pull request that produced a commit."""
    for pull in _api(cfg, f"/commits/{sha}/pulls"):
        if pull.get("merge_commit_sha") != sha or not pull.get("merged_at"):
            continue
        detail = _api(cfg, f"/pulls/{int(pull['number'])}")
        who = (detail.get("merged_by") or {}).get("login")
        return who == cfg.owner, f"PR #{int(pull['number'])} was merged by {who}, not {cfg.owner}"
    return False, "no merged pull request produced this commit"


def last_approved(cfg: Config, applied: str, tip: str, approve: Approver, accepted: set[str]) -> Outcome:
    """Walk the commits after ``applied`` and stop at the first one that is not approved."""
    out = Outcome(applied)
    if applied not in _git(cfg, "rev-list", "--first-parent", tip).decode().split():
        raise ApplyError(f"{applied[:12]} is not on the main line of {cfg.branch}, so going on could undo approved changes")
    for sha in _git(cfg, "rev-list", "--reverse", "--first-parent", f"{applied}..{tip}").decode().split():
        changed = _git(cfg, "diff-tree", "-r", "-z", "--no-renames", "--name-only", f"{sha}^", sha).decode().split("\0")
        if any(is_guarded(path) for path in changed if path) and sha not in accepted:
            good, why = approve(cfg, sha)
            if not good:
                out.waiting, out.why = sha, why
                return out
        out.applied = sha
    return out


# --- the live tree ---


def _read(path: Path) -> Entry | None:
    if path.is_symlink():
        return Entry("120000", os.readlink(path).encode())
    if not path.is_file():
        return None
    perm = path.stat().st_mode & 0o755  # Only the owner ever gets to write.
    return Entry("100755" if perm & 0o100 else "100644", path.read_bytes(), perm)


def _as_private_as(entry: Entry, *copies: Entry | None) -> Entry:
    """Give a version of a file no more readers than any of these copies, or its own record, has."""
    perms = [copy.perm for copy in (entry, *copies) if copy is not None and copy.perm is not None]
    if entry.mode == "120000" or not perms:
        return entry
    wide = 0o755 if entry.mode == "100755" else 0o644
    readers = sum(wide & (0o7 << shift) for shift in (3, 0) if all(perm & (0o4 << shift) for perm in perms))
    return replace(entry, perm=wide & 0o700 | readers)


def _write(path: Path, entry: Entry) -> None:
    """Replace a path atomically, never writing through a link that sits there."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(dir=path.parent, prefix=".apply-")
    temp = Path(name)
    try:
        with os.fdopen(fd, "wb") as handle:
            if entry.mode != "120000":
                handle.write(entry.data)
        if entry.mode == "120000":
            temp.unlink()
            temp.symlink_to(entry.data.decode())
        else:
            temp.chmod(entry.perm if entry.perm is not None else 0o755 if entry.mode == "100755" else 0o644)
        temp.replace(path)
    except BaseException:
        temp.unlink(missing_ok=True)
        raise


def _pack(entry: Entry | None) -> list[Any] | None:
    return None if entry is None else [entry.mode, base64.b64encode(entry.data).decode(), entry.perm]


def _unpack(saved: list[Any] | None) -> Entry | None:
    return None if saved is None else Entry(saved[0], base64.b64decode(saved[1]), saved[2])


def _is_unit(rel: str) -> bool:
    """Whether a path in the package is something systemd reads."""
    return rel.startswith(UNITS.removeprefix(f"{PACKAGE}/"))


@dataclass
class Journal:
    """What a pass changed in the live tree and moved in ~, kept until it is recorded.

    Attributes:
        path: The file it is kept in.
        applied: The commit the pass started from. A record from another one is stale.
        files: What each path held before the pass, and what the pass wrote there.
        moves: What was in the way, oldest first: ``live`` or ``~``, the path there, and
            where in the backup it went.
        reload: Unit files were undone, and systemd has not been told yet.
        notes: What must still be reported even if this pass fails: the next one cannot find
            it out again.
        report: Everything a pass that did all its work has to report.
    """

    path: Path
    applied: str
    files: dict[str, tuple[Entry | None, Entry | None]] = field(default_factory=dict)
    moves: list[tuple[str, str, str]] = field(default_factory=list)
    reload: bool = False
    notes: list[str] = field(default_factory=list)
    report: list[str] = field(default_factory=list)

    @classmethod
    def load(cls, cfg: Config, applied: str) -> "Journal":
        """Return what an unfinished pass from ``applied`` left, which may be nothing."""
        journal = cls(cfg.base / "journal.json", applied)
        try:
            saved = json.loads(journal.path.read_text())
        except FileNotFoundError:
            return journal
        if saved["applied"] == applied:
            journal.reload = saved["reload"]
            journal.moves = [(place, rel, to) for place, rel, to in saved["moves"]]
            journal.files = {rel: (_unpack(was), _unpack(wrote)) for rel, (was, wrote) in saved["files"].items()}
            journal.notes = saved["notes"]
        else:  # That pass was recorded, so all it did stands.
            journal.notes = saved["report"] or saved["notes"]
        return journal

    def add(self, rel: str, was: Entry | None, wrote: Entry | None) -> None:
        """Record one change. Call it before making the change."""
        self.files[rel] = (was, wrote)
        self._save()

    def added(self) -> set[str]:
        """Return the files that were not in the live tree before the pass."""
        return {rel for rel, (was, wrote) in self.files.items() if was is None and wrote is not None}

    def move(self, place: str, rel: Path, saved: Path) -> None:
        """Record one move into the backup. Call it before moving."""
        self.moves.append((place, str(rel), str(saved)))
        self._save()

    def note(self, text: str) -> None:
        """Keep a note until it is reported. Call it before the change that it describes."""
        if text not in self.notes:
            self.notes.append(text)
            self._save()

    def rolled_back(self) -> None:
        """Forget the changes, which are undone, but not that systemd must reload."""
        self.reload = self.reload or any(_is_unit(rel) for rel in self.files)
        self.files, self.moves = {}, []
        self._save()

    def _save(self) -> None:
        files = {path: [_pack(before), _pack(after)] for path, (before, after) in self.files.items()}
        _save_json(self.path, {"applied": self.applied, "reload": self.reload, "moves": self.moves, "notes": self.notes, "report": self.report, "files": files})

    def finishing(self, report: list[str]) -> None:
        """Keep the whole report. Call it before the pass is recorded."""
        self.report = report
        if report:
            self._save()

    def finished(self) -> None:
        """Forget the changes, but not what is still to be reported."""
        self.notes, self.report = self.report or self.notes, []
        self.files, self.moves, self.reload = {}, [], False
        if self.notes:
            self._save()
        else:
            self.path.unlink(missing_ok=True)


def _merge(cfg: Config, base: Entry, new: Entry, local: Entry, rel: str) -> Entry | None:
    """Three-way merge of one file; None if it conflicts or breaks a JSON file."""
    if "120000" in (base.mode, new.mode, local.mode):
        return None
    with tempfile.TemporaryDirectory(dir=cfg.base) as folder:
        paths = []
        for name, entry in (("local", local), ("base", base), ("new", new)):
            path = Path(folder, name)
            path.write_bytes(entry.data)
            paths.append(str(path))
        try:
            merged = _git(cfg, "merge-file", "-p", "--quiet", *paths)
        except ApplyError:
            return None
    if rel.endswith(".json"):
        try:
            json.loads(merged)
        except ValueError:
            return None
    # A mode changed here is kept; otherwise the new one applies.
    return Entry(local.mode if local.mode != base.mode else new.mode, merged)


def _is_placeholder(path: Path) -> bool:
    """Whether a path is the empty read-only file agent sandboxes leave at protected names."""
    if path.is_symlink() or not path.is_file():
        return False
    info = path.stat()
    return not info.st_size and not info.st_mode & 0o200


def _blocked(root: Path, rel: str) -> Path | None:
    """Return the topmost parent of ``rel`` under ``root`` that is not a real folder, if any."""
    for parent in reversed(PurePosixPath(rel).parents[:-1]):
        path = root / parent
        if path.is_symlink() or (path.exists() and not path.is_dir()):
            return path
    return None


def _check_live(cfg: Config, *, replacing: bool = False) -> None:
    """Refuse a live tree that is not where it should be, before anything is read or changed.

    A link in place of its folder, or of one above it, would aim every write and delete at
    whatever it leads to. The checks made per file only look below the package folder.

    Args:
        cfg: Paths.
        replacing: The live folder itself is about to be moved away, so only those above count.
    """
    inside = cfg.live if replacing else cfg.live / PACKAGE / "any"
    blocked = _blocked(cfg.home, str(inside.relative_to(cfg.home)))
    if blocked is not None:
        raise ApplyError(f"{blocked} is not a real folder, so nothing was changed; put the real folder back")


def _save_path(backup: Path, rel: Path | str) -> Path:
    """Return a free path for ``rel`` in a backup, never one behind a link saved earlier."""
    root, number = backup, 1
    while _blocked(root, str(rel)) or os.path.lexists(root / rel):
        number += 1
        root = backup.with_name(f"{backup.name}-{number}")
    (root / rel).parent.mkdir(parents=True, exist_ok=True)
    return root / rel


def adopt_edits(cfg: Config, journal: Journal) -> None:
    """Take in edits saved over a link in ~.

    Many editors save by replacing the file, which turns the link into a regular file. Its
    content moves to the live tree, where it counts as a local edit, and the link is restored.
    A file that an unfinished pass added is left alone: its link may never have been made, and
    then what is in ~ is another file of yours. Notes go to ``journal``.
    """
    added = journal.added()
    for rel in list(_live_files(cfg)):
        if rel in added:
            continue
        source, target = cfg.live / PACKAGE / rel, cfg.home / rel
        if _blocked(cfg.home, rel) or target.is_symlink() or not target.is_file() or _is_placeholder(target):
            continue
        entry = _read(target)
        if entry is None:
            continue
        journal.note(f"{rel}: kept your edit and restored its link")
        _write(source, entry)
        _write(target, Entry("120000", str(source).encode()))


def update_live(cfg: Config, old: dict[str, Entry], new: dict[str, Entry], backup: Path, journal: Journal | None = None, live: Path | None = None, note: Callable[[str], None] | None = None) -> list[str]:
    """Bring the live tree from ``old`` to ``new``, keeping local edits. Returns notes.

    Each change is recorded in ``journal``, if given, before it is made. ``live`` is another
    copy of the live tree to work on. ``note`` is told each note before the change it describes.
    """
    notes: list[str] = []

    def say(text: str) -> None:
        notes.append(text)
        if note is not None:
            note(text)

    root = (live or cfg.live) / PACKAGE
    # Removals first: a folder may be turning into a file, or a file into a folder.
    for rel in sorted(old.keys() | new.keys(), key=lambda rel: (rel in new, rel)):
        path = root / rel
        base, target = old.get(rel), new.get(rel)
        # Unchanged upstream: whatever you did to it stays, deleting it included.
        if base == target:
            continue
        # Never read, write or delete through a folder that is really a link to elsewhere.
        blocked = _blocked(root, rel)
        local = None if blocked else _read(path)
        if local == target:
            continue
        if blocked is None and local is None and base is not None and target is not None:
            say(f"{rel}: you had deleted it; restored because a merge changed it")
        edited = local is not None and local != base
        if edited and target is not None and base is not None and local is not None:
            merged = _merge(cfg, base, target, local, rel)
            if merged is not None:
                merged = _as_private_as(merged, local, target)
                if journal is not None:
                    journal.add(rel, local, merged)
                say(f"{rel}: merged with your local edits")
                _write(path, merged)
                continue
        if edited and local is not None:
            saved = _save_path(backup, f"live/{rel}")
            _write(saved, local)
            say(f"{rel}: your local edits conflicted; saved in {saved}")
        wrote = None if target is None else _as_private_as(target, local)
        if journal is not None:
            journal.add(rel, local, wrote)
        if wrote is None:
            if local is not None:
                path.unlink()
            for parent in path.parents:
                if parent == root or not parent.is_dir() or any(parent.iterdir()):
                    break
                parent.rmdir()
            continue
        # Only files of yours that the repo does not track can still be in the way.
        in_way = blocked or (path if path.is_dir() and not path.is_symlink() else None)
        if in_way is not None:
            saved = _save_path(backup, f"live/{in_way.relative_to(root)}")
            if journal is not None:
                journal.move("live", in_way.relative_to(root), saved)
            say(f"{in_way.relative_to(root)}: was in the way; moved to {saved}")
            shutil.move(in_way, saved)
        _write(path, wrote)
    return notes


def _remove_if_empty(path: Path) -> None:
    """Remove a folder that holds nothing but folders."""
    if path.is_symlink() or not path.is_dir() or any(_walk(path)):
        return
    for folder, _, _ in os.walk(path, topdown=False):
        os.rmdir(folder)


def put_back(journal: Journal, place: str, root: Path, note: Callable[[str], None], *, copy: bool = False) -> None:
    """Return what an unfinished pass moved out of the way to where it was.

    Args:
        journal: What the pass moved.
        place: Which moves: ``live`` or ``~``.
        root: The folder their paths are in.
        note: Told about each one that stays in the backup, because something else is there now.
        copy: Leave the saved one in the backup as well.
    """
    for where, rel, to in reversed(journal.moves):
        path, saved = root / rel, Path(to)
        # Not in the backup: the pass stopped before the move, or it is back already.
        if where != place or not os.path.lexists(saved):
            continue
        blocked = _blocked(root, rel) is not None
        if not blocked:
            _remove_if_empty(path)
        if blocked or os.path.lexists(path):
            note(f"{'~/' if place == '~' else ''}{rel}: something else is there now; what a stopped update moved away is in {saved}")
            continue
        path.parent.mkdir(parents=True, exist_ok=True)
        if not copy:
            shutil.move(saved, path)
        elif saved.is_dir() and not saved.is_symlink():
            shutil.copytree(saved, path, symlinks=True)
        else:
            shutil.copy2(saved, path, follow_symlinks=False)


def undo(cfg: Config, journal: Journal, backup: Path, live: Path, note: Callable[[str], None]) -> set[str]:
    """Undo in ``live`` what an unfinished pass changed, keeping edits made since.

    ``note`` is told each note before the change it describes.

    Returns:
        The files that are not in the tree without the pass. That includes one an interrupted
        undo already removed: its link in ~ may still be there.
    """
    root = live / PACKAGE
    added: dict[str, Entry] = {}
    was: dict[str, Entry] = {}
    wrote: dict[str, Entry] = {}
    for rel, (before, after) in journal.files.items():
        # Gone although the pass wrote it: you deleted it since, and it stays deleted.
        if after is not None and (_blocked(root, rel) or _read(root / rel) is None):
            continue
        if before is not None:
            was[rel] = before
        if after is not None:
            (added if before is None else wrote)[rel] = after
    # Backwards: new files go, what they had moved away returns, and then the tracked files,
    # so that a folder which held both comes back whole.
    update_live(cfg, added, {}, backup, live=live, note=note)
    put_back(journal, "live", root, note, copy=live != cfg.live)
    update_live(cfg, wrote, was, backup, live=live, note=note)
    return journal.added()


def roll_back(cfg: Config, journal: Journal, backup: Path) -> None:
    """Undo an unfinished pass in the live tree and in ~. Notes go to ``journal``.

    Without this, a change reverted upstream before the next pass would look unchanged, and
    what the unfinished pass wrote would stay as if it were a local edit.
    """
    if not journal.files and not journal.moves:
        return
    unlink_removed(cfg, undo(cfg, journal, backup, cfg.live, journal.note))
    put_back(journal, "~", cfg.home, journal.note)
    journal.rolled_back()


def undo_in_copy(cfg: Config, journal: Journal, files: dict[str, Entry], backup: Path | None = None) -> tuple[dict[str, Entry], set[str]]:
    """Undo an unfinished pass in a copy of a package folder, leaving the live tree alone.

    Args:
        cfg: Paths and repo.
        journal: What the unfinished pass changed.
        files: What the package folder holds.
        backup: Where conflicting edits are saved. Without it neither they nor the notes are
            kept: a preview.

    Returns:
        The files without the pass, and what ``undo`` returns.
    """
    with tempfile.TemporaryDirectory(dir=cfg.base) as folder:
        copy = Path(folder, "live")
        _write_package(copy, files)
        note = journal.note if backup else lambda _: None
        removed = undo(cfg, journal, backup or Path(folder, "backup"), copy, note)
        return _package_files(copy / PACKAGE), removed


# --- links from ~ ---


def _walk(root: Path) -> Iterator[str]:
    """Yield every file and link under a folder. A link to a folder counts as one entry."""
    for folder, dirs, names in os.walk(root):
        dirs.sort()
        for name in sorted([*names, *(d for d in dirs if Path(folder, d).is_symlink())]):
            yield str(Path(folder, name).relative_to(root))


def _live_files(cfg: Config) -> Iterator[str]:
    return (rel for rel in _walk(cfg.live / PACKAGE) if not PurePosixPath(rel).name.startswith(".apply-"))


def _set_aside(cfg: Config, path: Path, backup: Path, journal: Journal | None = None) -> str:
    saved = _save_path(backup, path.relative_to(cfg.home))
    if journal is not None:
        journal.move("~", path.relative_to(cfg.home), saved)
    shutil.move(path, saved)
    return f"~/{path.relative_to(cfg.home)}: moved to {saved}"


def _path_inside(link: Path, root: Path, *, to_end: bool = False) -> str | None:
    """Return the path below ``root`` that a link names, or None if it does not lead there.

    The way to ``root`` is followed on disk. From there on it is only text: a link inside
    ``root`` can neither hide that the way goes through it nor make another place count as it.
    A link that the way ends at is followed only with ``to_end``.
    """
    root = Path(os.path.realpath(root.parent)) / root.name
    here = Path(os.path.realpath(link.parent))
    todo = list(reversed(Path(os.readlink(link)).parts))
    followed = 0
    while todo:
        part = todo.pop()
        here = here.parent if part == ".." else here / part  # An absolute part replaces it.
        if here == root:
            return os.path.normpath(Path(*reversed(todo)))
        if (todo or to_end) and here.is_symlink():
            followed += 1
            if followed > 40:  # What Linux allows; it is a loop.
                return None
            todo += reversed(Path(os.readlink(here)).parts)
            here = here.parent
    return None


def link_home(cfg: Config, backup: Path, journal: Journal, checkout: Path | None = None) -> list[str]:
    """Link every live file into ~. Anything else in the way is moved to the backup folder.

    Args:
        cfg: Paths.
        backup: Where to move what is in the way.
        journal: Records each move before it is made.
        checkout: A checkout whose links are replaced without a backup (they are links to
            the same files this tree now serves).
    """
    notes = []
    for rel in _live_files(cfg):
        source, target = cfg.live / PACKAGE / rel, cfg.home / rel
        blocked = _blocked(cfg.home, rel)
        if blocked is not None:
            notes.append(_set_aside(cfg, blocked, backup, journal))
        if target.is_symlink():
            points_to = Path(os.path.normpath(target.parent / os.readlink(target)))
            if points_to == source:
                continue
            if checkout is None or _path_inside(target, checkout / PACKAGE) != rel:
                notes.append(_set_aside(cfg, target, backup, journal))
        elif target.is_dir() and not any(target.iterdir()):
            target.rmdir()
        elif target.is_dir() and source.is_dir():
            notes.append(f"~/{rel}: not linked, because a folder with files in it is there")
            continue
        elif target.exists():
            notes.append(_set_aside(cfg, target, backup, journal))
        _write(target, Entry("120000", str(source).encode()))
    return notes


def unlink_removed(cfg: Config, removed: set[str]) -> None:
    """Remove links in ~ to files that left the live tree, never through a linked folder."""
    for rel in removed:
        if _blocked(cfg.home, rel) is not None:
            continue
        source, target = cfg.live / PACKAGE / rel, cfg.home / rel
        if target.is_symlink() and os.readlink(target) == str(source) and not source.is_file():
            target.unlink()


def unlink_checkout(cfg: Config, checkout: Path, applied: str, backup: Path, journal: Journal) -> list[str]:
    """Remove links in ~ that still go through the checkout, for files that are not live.

    Such a link would let the checkout, which agents can write, keep deciding what runs. The
    candidates are every path the package ever had, and what the checkout holds now. Only a
    link straight to its own file in the checkout is deleted, with a note in ``journal``. Any
    other may be yours, so it is moved to the backup, or the linked folder it is behind is,
    which returns a note.
    """
    past = _git(cfg, "log", "-z", "--no-renames", "--name-only", "--format=", applied, "--", f"{PACKAGE}/").decode().split("\0")
    root = checkout / PACKAGE
    rels = {path.strip("\n").removeprefix(f"{PACKAGE}/") for path in past if path.strip("\n")}
    rels |= set(_walk(root))
    rels |= {str(parent) for rel in rels for parent in PurePosixPath(rel).parents[:-1]}
    notes = []
    for rel in sorted(rels):
        target = cfg.home / rel
        if not target.is_symlink() or os.readlink(target) == str(cfg.live / PACKAGE / rel):
            continue
        if _path_inside(target, root, to_end=True) is None:
            continue
        linked = _blocked(cfg.home, rel)
        if linked is not None or _path_inside(target, root) != rel:
            notes.append(_set_aside(cfg, linked or target, backup, journal))
            continue
        journal.note(f"~/{rel}: removed its link to the checkout, because it is not a live file")
        target.unlink()
    return notes


# --- state ---


def _load_state(cfg: Config, *, installing: bool = False) -> dict[str, Any]:
    try:
        state: dict[str, Any] = json.loads((cfg.base / "state.json").read_text())
    except FileNotFoundError:
        raise ApplyError("not installed: run the install command first") from None
    if not _SHA.fullmatch(str(state.get("applied"))):
        raise ApplyError("state.json has no valid applied commit")
    if not state.get("installed") and not installing:
        raise ApplyError("the install did not finish: run the install command again")
    return state


def _save_json(path: Path, data: dict[str, Any]) -> None:
    _write(path, Entry("100644", (json.dumps(data, indent=2) + "\n").encode()))


def _systemctl(*args: str) -> None:
    done = subprocess.run(["systemctl", "--user", *args], check=False, capture_output=True, text=True)
    if done.returncode:
        raise ApplyError(f"systemctl {args[0]} failed: {done.stderr.strip()[:200]}")


def run_pass(cfg: Config, approve: Approver = merged_by_owner, *, checkout: Path | None = None, reload: Callable[..., None] = _systemctl) -> Outcome:
    """Do one pass and record it.

    What it returns stays in the journal until ``reported``, so that a stop in between, or a
    failure after an undo, loses no note.

    Args:
        cfg: Paths and repo.
        approve: Decides whether a guarded commit was approved.
        checkout: Set during install only. See ``link_home``.
        reload: Called with ``daemon-reload`` when unit files changed.
    """
    state = _load_state(cfg, installing=checkout is not None)
    _check_live(cfg)
    applied = state["applied"]
    out = last_approved(cfg, applied, fetch(cfg), approve, set(state.get("accepted", [])))
    old, new = tree(cfg, applied), tree(cfg, out.applied)
    backup = cfg.backup()
    journal = Journal.load(cfg, applied)
    if checkout is None:  # During install, a file in ~ was never one of our links.
        adopt_edits(cfg, journal)
    roll_back(cfg, journal, backup)
    notes = update_live(cfg, old, new, backup, journal)
    unlink_removed(cfg, old.keys() - new.keys())
    notes += link_home(cfg, backup, journal, checkout)
    if checkout is not None:
        notes += unlink_checkout(cfg, checkout, out.applied, backup, journal)
    out.notes += journal.notes + notes
    own = new.get(SELF.removeprefix(f"{PACKAGE}/"))
    if own is not None:
        _write(cfg.base / "apply-merged.py", own)
    if journal.reload or any(_is_unit(rel) and old.get(rel) != new.get(rel) for rel in old.keys() | new.keys()):
        reload("daemon-reload")
    journal.finishing(out.notes)
    # Last, so a pass that failed part way is repeated in full.
    _save_json(cfg.base / "state.json", {**state, "applied": out.applied})
    journal.finished()
    return out


def reported(cfg: Config) -> None:
    """Forget the notes of the last pass, once they are where you can read them.

    Call it under the same lock as the pass, or it could delete the journal of the next one.
    """
    (cfg.base / "journal.json").unlink(missing_ok=True)


def write_status(cfg: Config, *, out: Outcome | None = None, error: str | None = None) -> None:
    """Write the status file agents read. It is a report only: nothing trusts it."""
    status: dict[str, Any] = {"checked": datetime.now().astimezone().isoformat(timespec="seconds"), "ok": error is None}
    if error is not None:
        status["error"] = error
    if out is not None:
        status |= {"applied": out.applied, "waiting": out.waiting, "why": out.why, "notes": out.notes}
        if out.waiting:
            status["ok"] = False
    blocked = _blocked(cfg.home, str(cfg.status.relative_to(cfg.home)))
    if blocked is not None:  # A link here could aim the report at a protected folder.
        print(f"apply-merged: no status written, because {blocked} is not a real folder", file=sys.stderr)
        return
    _save_json(cfg.status, status)


# --- install ---


def checkout_head(checkout: Path, branch: str) -> str | None:
    """Read a checkout's branch commit from its files, without running git in it."""
    git_dir = checkout / ".git"
    loose = git_dir / "refs/heads" / branch
    if loose.is_file():
        found = loose.read_text().strip()
        return found if _SHA.fullmatch(found) else None
    packed = git_dir / "packed-refs"
    for line in packed.read_text().splitlines() if packed.is_file() else []:
        if line.endswith(f" refs/heads/{branch}") and _SHA.fullmatch(line[:40]):
            return line[:40]
    return None


def _package_files(root: Path) -> dict[str, Entry]:
    """Read what a package folder holds now, committed or not."""
    files = {}
    for rel in _walk(root):
        path = root / rel
        if _is_placeholder(path) or any(fnmatch.fnmatchcase(f"/{rel}", glob) for glob in SKIP_LOCAL):
            continue
        entry = _read(path)
        if entry is not None:
            files[rel] = entry
    return files


def _write_package(tree_root: Path, files: dict[str, Entry]) -> None:
    """Write a package folder holding exactly these files."""
    (tree_root / PACKAGE).mkdir(parents=True)
    for rel, entry in files.items():
        _write(tree_root / PACKAGE / rel, entry)


def _printable(text: str) -> str:
    """Escape control and invisible characters, so a file cannot disguise what it holds."""
    return "".join(c if c in "\n\t" or unicodedata.category(c)[0] != "C" else c.encode("unicode_escape").decode() for c in text)


def describe_edits(known: dict[str, Entry], local: dict[str, Entry]) -> str:
    """Return a diff of every local file that differs from the commit, deleted ones included."""
    parts = []
    for rel in sorted(known.keys() | local.keys()):
        old, new = known.get(rel), local.get(rel)
        if old == new:
            continue
        if new is None:
            parts.append(f"\n=== {rel} (deleted, stays deleted)\n")
            continue
        label = "changed" if old else "not in the repo"
        parts.append(f"\n=== {rel} ({label}, mode {new.mode})\n")
        before = old.data.decode(errors="backslashreplace").splitlines() if old else []
        after = new.data.decode(errors="backslashreplace").splitlines()
        parts += [f"{line}\n" for line in list(difflib.unified_diff(before, after, lineterm=""))[2:]]
    return _printable("".join(parts))


def ask_user(question: str) -> bool:
    """Show what is about to go live and ask. Without a terminal the answer is no."""
    print(question)
    return sys.stdin.isatty() and input("Make this live? [y/N] ").strip().lower() in ("y", "yes")


def install(
    cfg: Config,
    checkout: Path,
    approve: Approver = merged_by_owner,
    systemctl: Callable[..., None] = _systemctl,
    confirm: Callable[[str], bool] = ask_user,
) -> Outcome:
    """Set up the job: copy what is live now, then do a first pass over it.

    An agent can write the checkout, so its commit and its local edits go live only once
    ``confirm`` has been shown them. The live tree is then replaced by exactly what was shown;
    one that was already there is moved to the backup folder. An install that failed part way
    can be run again: it carries on from the live tree without the changes of the unfinished
    pass, and shows and asks again before it touches anything.
    """
    state_file = cfg.base / "state.json"
    if state_file.exists() and _load_state(cfg, installing=True).get("installed"):
        raise ApplyError(f"already installed in {cfg.base}")
    if not (checkout / PACKAGE).is_dir():
        raise ApplyError(f"{checkout} is not a dotfiles checkout")
    # A first install moves away whatever is there; a retry carries on from it.
    _check_live(cfg, replacing=not state_file.exists())
    cfg.base.mkdir(parents=True, exist_ok=True)
    cfg.base.chmod(0o700)
    removed: set[str] = set()
    journal: Journal | None = None
    if state_file.exists():
        base, source = str(_load_state(cfg, installing=True)["applied"]), cfg.live
        journal = Journal.load(cfg, base)
    else:
        tip, head, source = fetch(cfg), checkout_head(checkout, cfg.branch), checkout
        if head is None or not is_ancestor(cfg, head, tip):
            raise ApplyError(f"the {cfg.branch} branch of {checkout} is not on GitHub's {cfg.branch}; update it first")
        base = head
        reported(cfg)  # Whatever an earlier installation left does not count.
        first = last_approved(cfg, base, tip, approve, set())
        if not {SELF.removeprefix(f"{PACKAGE}/"), TIMER.removeprefix(f"{PACKAGE}/")} <= tree(cfg, first.applied).keys():
            raise ApplyError(f"the apply job itself is not on an approved commit yet ({first.why or 'merge its pull request first'})")
    local = _package_files(source / PACKAGE)
    found = local
    if journal is not None:
        # What an install that stopped part way wrote is not an edit of yours.
        local, _ = undo_in_copy(cfg, journal, found)
    subject = _printable(_git(cfg, "log", "-1", "--format=%s", base).decode(errors="replace").strip())
    edits = describe_edits(tree(cfg, base), local) or "\nNo local edits.\n"
    if not confirm(f"{edits}\nStarting point: {base[:12]} ({subject}), with the local edits above."):
        raise ApplyError("not confirmed, so nothing was changed")
    if journal is not None:  # Again, from the same files, now saving the edits that conflict.
        _, removed = undo_in_copy(cfg, journal, found, cfg.backup())
    # Built where agents cannot write, so nothing can be slipped in before it goes live.
    with tempfile.TemporaryDirectory(dir=cfg.base) as folder:
        staged = Path(folder, "live")
        _write_package(staged, local)
        if cfg.live.is_symlink() or cfg.live.exists():
            _set_aside(cfg, cfg.live, cfg.backup())
        cfg.live.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(staged, cfg.live)
    if journal is not None:
        unlink_removed(cfg, removed)
        put_back(journal, "~", cfg.home, journal.note)
        journal.finished()  # This install reloads systemd whatever changed.
    _save_json(state_file, {"applied": base, "accepted": [], "installed": False})
    out = run_pass(cfg, approve, checkout=checkout, reload=systemctl)
    systemctl("daemon-reload")
    systemctl("enable", "--now", "apply-merged.timer")
    _save_json(state_file, {**_load_state(cfg, installing=True), "installed": True})
    return out


def accept(cfg: Config, sha: str) -> None:
    """Record the user's approval of one commit GitHub does not show as merged by them."""
    if not _SHA.fullmatch(sha):
        raise ApplyError("give the full 40-character commit id")
    state = _load_state(cfg)
    _save_json(cfg.base / "state.json", {**state, "accepted": sorted({*state.get("accepted", []), sha})})


# --- command line ---


def _describe(out: Outcome) -> str:
    green, yellow, off = ("\033[32m", "\033[33m", "\033[0m") if sys.stdout.isatty() else ("", "", "")
    lines = [f"{green}live at {out.applied[:12]}{off}"]
    if out.waiting:
        lines.append(f"{yellow}not applied: {out.waiting[:12]}: {out.why}{off}")
    return "\n".join([*lines, *(f"  {note}" for note in out.notes)])


def _run(cfg: Config, args: argparse.Namespace) -> int:
    """Do one command and report it. Call it with the lock held.

    Reporting needs the lock too: it clears the journal, which by then could be that of
    another pass, and it must not replace the status of a later one.
    """
    try:
        if args.command == "accept":
            accept(cfg, args.sha)
            print("accepted; the next pass applies it")
            return 0
        out = install(cfg, args.checkout.resolve()) if args.command == "install" else run_pass(cfg)
    except (ApplyError, OSError) as error:
        print(f"apply-merged: {error}", file=sys.stderr)
        write_status(cfg, error=str(error))
        return 1
    write_status(cfg, out=out)
    print(_describe(out))
    reported(cfg)
    return 0


def main() -> int:
    """Command-line entry point."""
    parser = argparse.ArgumentParser(description="Apply dotfiles the owner merged on GitHub to this machine.")
    commands = parser.add_subparsers(dest="command")
    commands.add_parser("run", help="do one pass (what the timer runs)")
    setup = commands.add_parser("install", help="set the job up on this machine, once")
    setup.add_argument("-c", "--checkout", type=Path, default=Path.home() / "proj/dotfiles", help="the checkout ~ links into now")
    commands.add_parser("status", help="print the last status")
    approve = commands.add_parser("accept", help="approve one commit by hand")
    approve.add_argument("sha")
    args = parser.parse_args()
    cfg = Config()
    if args.command == "status":
        print(cfg.status.read_text() if cfg.status.is_file() else "no pass has run yet")
        return 0
    try:
        cfg.base.mkdir(parents=True, exist_ok=True, mode=0o700)
        with (cfg.base / "lock").open("w") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            return _run(cfg, args)
    except OSError as error:  # No lock, or no status file.
        print(f"apply-merged: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
