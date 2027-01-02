#!/usr/bin/env python3
"""Apply merged dotfiles: what the user merged or approved on GitHub goes live here, nothing else does.

A systemd user timer runs this outside every agent sandbox. It keeps its own code, state
and git data in ~/.ssh/apply-merged, which agents can neither read nor write, and never
runs git inside a checkout an agent can write (its .git/config could run code).

~ links to files under dotfiles-live/home, a folder with one complete version. The versions it
replaced are in dotfiles-live/versions. One pass:
  1. Fetch the default branch.
  2. Walk the new commits in order. A commit that touches a guarded file counts only if
     GitHub says the owner merged its pull request, or approved the exact commit that
     was merged. Stop at the first that does not.
  3. Build a new version: the last approved commit combined with the local edits. On a
     conflict the merged version wins and the edit is saved in ~/.ssh/apply-merged/backup.
  4. Switch: swap dotfiles-live/home and the new version in one step. Before it the old version
     is live, after it the new one, so a pass that was killed has nothing to undo. No link may
     change or lead somewhere else: an open Claude Code session remembers where the links to
     its settings led, and renames them after its next command if that is not so any more,
     however long ago it changed. That is why dotfiles-live/home is not a link itself.
  5. Work out from the live version what else must be true (links in ~, this script's own
     copy, systemd) and make it so. Repeating this is always safe.

Commands: run (default), install, status, accept SHA. Standard library only.
"""

import argparse
import ctypes
import fcntl
import fnmatch
import hashlib
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field, replace
from datetime import datetime
from pathlib import Path, PurePosixPath
from typing import Any

PACKAGE = "home"
SELF = f"{PACKAGE}/.config/systemd/apply-merged.py"
UNITS = ".config/systemd/"
# Everything under home/ goes live, and most of it can run code or steer an agent. So all
# of it is guarded except plain data files. A config that can name a program to run (bat's
# pager, for one) is not plain data.
UNGUARDED = (
    f"{PACKAGE}/.claude/themes/*.json",
    f"{PACKAGE}/.config/btop/*",
    f"{PACKAGE}/.config/glow/*",
    f"{PACKAGE}/.config/tailspin/*",
)
# Where this job keeps its own files. No dotfile may be at, above or below one of these.
RESERVED = (".ssh/apply-merged", ".local/share/dotfiles-live", ".local/state/apply-merged")
KEEP_VERSIONS = 20
KEEP_NOTES = 20
BEFORE = "before-switch"  # A live folder this job did not build.
MARK = ".dotfiles-version"  # The file with its own name in every version. Nothing else may have this name.
ASIDE = ".before-dotfiles"
GAP_WAIT = 60  # Seconds one pass waits for a moment without a sandboxed command.
MAX_POSTPONED = 30 * 60  # Seconds after which the next pass puts an update live without such a moment.
ASK_AGAIN = 10 * 60  # Seconds before GitHub is asked again about a commit that was not approved.
NO_PULL = "no merged pull request produced this commit"
_PAGE = 100  # Reviews per answer, the most GitHub gives.
_SHA = re.compile(r"[0-9a-f]{40}")


class ApplyError(Exception):
    """A pass could not finish; the message is fit for the status file."""


class BlockedError(Exception):
    """A folder on the way to a path in ~ is a link or a file."""

    def __init__(self, rel: str, *, is_link: bool) -> None:
        super().__init__(f"~/{rel} is not a real folder")
        self.rel = rel
        self.is_link = is_link


@dataclass(frozen=True)
class Config:
    """Where things live.

    Attributes:
        home: The home folder to link into.
        url: Clone URL of the dotfiles repo.
        repo: ``owner/name`` on GitHub.
        owner: The login whose merges and approvals count.
        branch: The default branch.
    """

    home: Path = field(default_factory=Path.home)
    url: str = "https://github.com/ds7n/dotfiles.git"
    repo: str = "ds7n/dotfiles"
    owner: str = "ds7n"
    branch: str = "main"

    @property
    def base(self) -> Path:
        """The job's own folder, closed to agents."""
        return self.home / RESERVED[0]

    @property
    def live(self) -> Path:
        """The folder with every version. Agents can read it, not write it."""
        return self.home / RESERVED[1]

    @property
    def root(self) -> Path:
        """The live version. A real folder, so that no link ever leads somewhere else."""
        return self.live / PACKAGE

    @property
    def versions(self) -> Path:
        """Every version that was replaced, one folder each."""
        return self.live / "versions"

    @property
    def status(self) -> Path:
        """The report agents and the user read."""
        return self.home / RESERVED[2] / "status.json"


@dataclass(frozen=True)
class Entry:
    """One file: its git mode and content, and for a file on disk who may read it."""

    mode: str
    data: bytes
    perm: int | None = field(default=None, compare=False)

    @property
    def mark(self) -> str:
        """Identifies everything about the file: mode, readers and content."""
        return hashlib.sha256(f"{self.mode} {self.perm}\0".encode() + self.data).hexdigest()

    @property
    def is_placeholder(self) -> bool:
        """Whether this is the empty read-only file agent sandboxes leave at protected names."""
        return not self.data and self.perm is not None and not self.perm & 0o200


@dataclass
class Outcome:
    """What one pass did."""

    applied: str
    waiting: str | None = None
    why: str | None = None
    notes: list[str] = field(default_factory=list)
    recent: list[str] = field(default_factory=list)


Approver = Callable[[Config, str], tuple[bool, str]]
Files = dict[str, Entry]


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


def tree(cfg: Config, sha: str) -> dict[str, Entry]:
    """Return the package's files at a commit, by path inside the package."""
    files: dict[str, Entry] = {}
    for line in _git(cfg, "ls-tree", "-r", "-z", sha, f"{PACKAGE}/").split(b"\0"):
        if not line:
            continue
        meta, path = line.split(b"\t", 1)
        mode, kind, blob = meta.decode().split()
        if kind != "blob":
            raise ApplyError(f"{os.fsdecode(path)} is a {kind}, not a file")
        files[os.fsdecode(path).removeprefix(f"{PACKAGE}/")] = Entry(mode, _git(cfg, "cat-file", "blob", blob))
    return {rel: entry for rel, entry in files.items() if not _is_mark(rel)}


# --- approval ---


def is_guarded(path: str) -> bool:
    """Whether a changed path needs the owner's merge or approval. Files outside the package never go live."""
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
        raise ApplyError(f"could not ask GitHub who merged or approved: {error}") from error


def is_approved_by_owner(cfg: Config, number: int, head: str) -> bool:
    """Whether the owner's newest decision on a pull request approves exactly the commit ``head``.

    A plain review comment decides nothing. Nobody else's approval counts: the agents'
    account has write access, so GitHub lets it approve too.
    """
    decisions: list[dict[str, Any]] = []
    page = 1
    while True:
        found = _api(cfg, f"/pulls/{number}/reviews?per_page={_PAGE}&page={page}")
        decisions += [item for item in found if (item.get("user") or {}).get("login") == cfg.owner and item.get("state") != "COMMENTED"]
        if len(found) < _PAGE:
            break
        page += 1
    newest = max(decisions, key=lambda item: int(item["id"]), default={})
    return bool(head) and newest.get("state") == "APPROVED" and newest.get("commit_id") == head


def is_owners_choice(cfg: Config, sha: str) -> tuple[bool, str]:
    """Ask GitHub whether the owner merged or approved the pull request that produced a commit."""
    for pull in _api(cfg, f"/commits/{sha}/pulls"):
        if pull.get("merge_commit_sha") != sha or not pull.get("merged_at"):
            continue
        number = int(pull["number"])
        # Asked first: the usual case, and GitHub allows few questions without a login.
        if is_approved_by_owner(cfg, number, (pull.get("head") or {}).get("sha") or ""):
            return True, f"PR #{number} was approved by {cfg.owner}"
        who = (_api(cfg, f"/pulls/{number}").get("merged_by") or {}).get("login")
        return who == cfg.owner, f"PR #{number} was merged by {who}, and {cfg.owner} did not approve its last commit"
    return False, NO_PULL


def _asking_seldom(state: dict[str, Any], approve: Approver) -> Approver:
    """Remember a no for a while: without a login GitHub answers only 60 questions an hour.

    Not that a commit has no pull request: right after a merge GitHub may not know it yet.
    """

    def ask(cfg: Config, sha: str) -> tuple[bool, str]:
        last = state.get("refused") or {}
        if last.get("sha") == sha and 0 <= time.time() - last["at"] < ASK_AGAIN:
            return False, last["why"]
        good, why = approve(cfg, sha)
        if not good and why != NO_PULL:
            state["refused"] = {"sha": sha, "at": time.time(), "why": why}
        elif last.get("sha") == sha:  # Not the no to a later commit, behind an approved one that has to wait.
            state.pop("refused", None)
        return good, why

    return ask


def last_approved(cfg: Config, applied: str, tip: str, approve: Approver, accepted: set[str]) -> Outcome:
    """Walk the commits after ``applied`` and stop at the first one that is not approved."""
    out = Outcome(applied)
    if applied not in _git(cfg, "rev-list", "--first-parent", tip).decode().split():
        raise ApplyError(f"{applied[:12]} is not on the main line of {cfg.branch}, so going on could undo approved changes")
    for sha in _git(cfg, "rev-list", "--reverse", "--first-parent", f"{applied}..{tip}").decode().split():
        changed = _git(cfg, "diff-tree", "-r", "-z", "--no-renames", "--name-only", f"{sha}^", sha)
        if any(is_guarded(path) for path in os.fsdecode(changed).split("\0") if path) and sha not in accepted:
            good, why = approve(cfg, sha)
            if not good:
                out.waiting, out.why = sha, why
                return out
        out.applied = sha
    return out


# --- files ---


def _read(name: Path | str, folder: int | None = None) -> Entry | None:
    """Read a file or a link itself, never what a link leads to. None for anything else."""
    try:
        fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=folder)
    except FileNotFoundError:
        return None
    except OSError:
        info = os.stat(name, dir_fd=folder, follow_symlinks=False)
        if stat.S_ISLNK(info.st_mode):
            return Entry("120000", os.fsencode(os.readlink(name, dir_fd=folder)))
        if stat.S_ISREG(info.st_mode):
            raise
        return None
    info = os.fstat(fd)
    if not stat.S_ISREG(info.st_mode):
        os.close(fd)
        return None
    with os.fdopen(fd, "rb") as handle:
        perm = info.st_mode & 0o755  # Only the owner ever gets to write.
        return Entry("100755" if perm & 0o100 else "100644", handle.read(), perm)


def _is_mark(rel: str) -> bool:
    return PurePosixPath(rel).parts[0] == MARK


def _files(root: Path) -> Files:
    """Read a whole version, without its marker. A link to a folder counts as one entry."""

    def stop(error: OSError) -> None:
        raise error  # A folder that cannot be read must not count as deleted.

    found = {}
    for folder, dirs, names in os.walk(root, onerror=stop):
        for name in [*names, *(d for d in dirs if Path(folder, d).is_symlink())]:
            path = Path(folder, name)
            entry = _read(path)
            if entry is not None:
                found[str(path.relative_to(root))] = entry
    return {rel: entry for rel, entry in sorted(found.items()) if not _is_mark(rel)}


def _create(path: Path, entry: Entry) -> None:
    """Create a file or link that does not exist yet."""
    if entry.mode == "120000":
        path.symlink_to(os.fsdecode(entry.data))
        return
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, "wb") as handle:
        handle.write(entry.data)
        os.fchmod(fd, entry.perm if entry.perm is not None else 0o755 if entry.mode == "100755" else 0o644)


def _write(cfg: Config, rel: str, entry: Entry) -> Path:
    """Replace a file in the job's own folder in one step."""
    path, temp = cfg.base / rel, cfg.base / ".temp"
    path.parent.mkdir(parents=True, exist_ok=True)
    temp.unlink(missing_ok=True)
    _create(temp, entry)
    temp.replace(path)
    return path


def _flush(*folders: Path) -> None:
    """Write out the disks these folders are on, and no other (a dead network disk would hang)."""
    libc = ctypes.CDLL(None, use_errno=True)
    for folder in folders:
        fd = os.open(folder, os.O_RDONLY | os.O_DIRECTORY)
        try:
            if libc.syncfs(fd):
                raise OSError(ctypes.get_errno(), "could not write out the disk", str(folder))
        finally:
            os.close(fd)


def _rename(folder: int, first: str, to: int, second: str, *, swap: bool = False) -> None:
    """Rename between open folders, never over another file; or swap the two in one step."""
    libc = ctypes.CDLL(None, use_errno=True)
    if libc.renameat2(folder, os.fsencode(first), to, os.fsencode(second), 2 if swap else 1):
        code = ctypes.get_errno()
        raise OSError(code, os.strerror(code), first)


def _identity(name: str, folder: int) -> tuple[int, str | None]:
    """Tell a file from every other one, and from itself before it was changed."""
    entry = _read(name, folder)
    return os.stat(name, dir_fd=folder, follow_symlinks=False).st_ino, entry.mark if entry else None


def _put_back(folder: int, to: int, name: str, placed: tuple[int, str | None]) -> str | None:
    """Swap a file back into ``folder``. If others are saved there meanwhile, the newest one stays.

    Args:
        folder: Where the file came from.
        to: Where it is now.
        name: Its name in both.
        placed: The identity of what was put in its place.

    Returns:
        The mark of what is in ``to`` afterwards.
    """
    newest = _identity(name, to)
    while True:
        _rename(folder, name, to, name, swap=True)
        out = _identity(name, to)
        if out == placed:  # Nothing was saved since the last swap, so the newest one is back.
            return out[1]
        placed, newest = newest, out


@contextmanager
def _parent(home: Path, rel: str, *, create: bool = False) -> Iterator[tuple[int, str]]:
    """Open the folder of a path in ~, and give it with the last name of the path.

    Agents can write most of ~, so nothing there is reached by its full path: every folder on
    the way is opened in turn and must be a real one.
    """
    *folders, name = PurePosixPath(rel).parts
    fd = os.open(home, os.O_RDONLY | os.O_DIRECTORY)
    try:
        for depth, part in enumerate(folders, 1):
            if create:
                try:
                    os.mkdir(part, dir_fd=fd)
                except FileExistsError:
                    pass
            try:
                inner = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd)
            except NotADirectoryError:
                info = os.stat(part, dir_fd=fd, follow_symlinks=False)
                raise BlockedError("/".join(folders[:depth]), is_link=stat.S_ISLNK(info.st_mode)) from None
            os.close(fd)
            fd = inner
        yield fd, name
    finally:
        os.close(fd)


def _kind(name: str, folder: int) -> int | None:
    """Return the file type of a name in an open folder, or None if there is nothing."""
    try:
        return stat.S_IFMT(os.stat(name, dir_fd=folder, follow_symlinks=False).st_mode)
    except FileNotFoundError:
        return None


# --- combining a merge with local edits ---


def _as_private_as(entry: Entry, local: Entry | None) -> Entry:
    """Give a new version of a file no more readers than the copy it replaces has."""
    if entry.mode == "120000" or local is None or local.perm is None:
        return entry
    wide = 0o755 if entry.mode == "100755" else 0o644
    readers = sum(wide & (0o7 << shift) for shift in (3, 0) if local.perm & (0o4 << shift))
    return replace(entry, perm=wide & 0o700 | readers)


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
    return Entry(new.mode if local.mode == base.mode else local.mode, merged)


@dataclass
class Combined:
    """A version to build, the local edits that did not make it, and what to tell the user."""

    files: Files = field(default_factory=dict)
    lost: Files = field(default_factory=dict)
    notes: list[str] = field(default_factory=list)


def combine(cfg: Config, old: Files, new: Files, local: Files) -> Combined:
    """Work out the next version from two commits and what is live now. Changes nothing."""
    out = Combined()
    for rel in sorted(old.keys() | new.keys() | local.keys()):
        base, target, mine = old.get(rel), new.get(rel), local.get(rel)
        want = target
        if base == target or mine == target:
            want = mine  # Unchanged upstream: whatever you did to it stays, deleting it included.
        elif mine is None and base is not None:
            out.notes.append(f"{rel}: you had deleted it; restored because a merge changed it")
        elif mine is not None and mine != base:
            want = _merge(cfg, base, target, mine, rel) if base and target else None
            if want is not None:
                out.notes.append(f"{rel}: merged with your local edits")
            else:
                want = target
                out.lost[rel] = mine
        if want is not None:
            out.files[rel] = want if want is mine else _as_private_as(want, mine)
    # A name can't be both a file and a folder. Only one side of such a pair is in the commit.
    for rel in list(out.files):
        for above in map(str, PurePosixPath(rel).parents[:-1]):
            if above in out.files and rel in out.files:
                loser = rel if above in new else above
                out.lost[loser] = out.files.pop(loser)
    return out


# --- one pass ---


def _load_state(cfg: Config, *, installing: bool = False) -> dict[str, Any]:
    try:
        state: dict[str, Any] = json.loads((cfg.base / "state.json").read_text())
    except FileNotFoundError:
        raise ApplyError("not installed: run the install command first") from None
    except ValueError as error:
        raise ApplyError(f"state.json is damaged: {error}") from None
    if not _SHA.fullmatch(str(state.get("applied"))):
        raise ApplyError("state.json has no valid applied commit")
    if not state.get("installed") and not installing:
        raise ApplyError("the install did not finish: run the install command again")
    return state


def _save_state(cfg: Config, state: dict[str, Any]) -> None:
    _write(cfg, "state.json", Entry("100600", (json.dumps(state, indent=2) + "\n").encode(), 0o600))


def _systemctl(*args: str) -> None:
    done = subprocess.run(["systemctl", "--user", *args], check=False, capture_output=True, text=True)
    if done.returncode:
        raise ApplyError(f"systemctl {args[0]} failed: {done.stderr.strip()[:200]}")


def _is_sandbox_running(proc: Path = Path("/proc")) -> bool:
    """Whether any program runs in a bubblewrap sandbox, as the commands of agents do."""
    for entry in proc.iterdir():
        if not entry.name.isdigit():
            continue
        try:
            if (entry / "comm").read_bytes().strip() == b"bwrap":
                return True
        except OSError:  # It ended just now.
            continue
    return False


def _wait_for_gap(seconds: float) -> bool:
    """Wait for a moment without a sandboxed command. Returns whether there was one."""
    quiet_since, until = None, time.monotonic() + seconds
    while True:
        # Twice, a full second apart, because a sandbox looks at the links shortly before it starts.
        now = time.monotonic()
        if _is_sandbox_running():
            quiet_since = None
        elif quiet_since is None:
            quiet_since = time.monotonic()
        elif now - quiet_since >= 1:
            return True
        left = until - time.monotonic()
        if left <= 0:
            return False
        time.sleep(min(1, left))


def _check_place(cfg: Config, *, create: bool = False) -> None:
    """Refuse a live folder that is reached through a link: agents can write above it."""
    try:
        with _parent(cfg.home, RESERVED[1], create=create) as (folder, name):
            if _kind(name, folder) not in ((stat.S_IFDIR, None) if create else (stat.S_IFDIR,)):
                raise BlockedError(RESERVED[1], is_link=True)
        if cfg.versions.is_symlink():
            raise BlockedError(f"{RESERVED[1]}/{cfg.versions.name}", is_link=True)
    except (BlockedError, FileNotFoundError) as error:
        raise ApplyError(f"the live folder is not where it should be: {error}") from None


def _is_reserved(rel: str) -> bool:
    return any(f"{rel}/".startswith(f"{own}/") or f"{own}/".startswith(f"{rel}/") for own in RESERVED)


class _Pass:
    """One pass over the live version. ``state`` is saved before each step that relies on it.

    A dry one is only for ``would_switch``: it moves and saves nothing of the user's.
    """

    def __init__(self, cfg: Config, state: dict[str, Any], *, dry: bool = False) -> None:
        self.cfg = cfg
        self.state = state
        self.dry = dry
        self.untaken: list[tuple[str, dict[str, Any], Files]] = []  # What a dry pass left in ~.
        self.expected: dict[str, str] | None = None  # The marks of the only edits to take out of ~, if not all.
        self.is_surprised = False  # Whether another edit was there, and left there.
        self.notes: list[str] = []
        self.is_recorded = False  # Whether the live version is a real folder that this job put there.
        self.version = self._current()
        known = self.state.setdefault("versions", {}).get(self.version, {})
        self.applied: str = known.get("sha", state["applied"])
        self.local = _files(cfg.root) if self.version else {}
        self.linked: set[str] = set()
        self.settle()

    def save(self) -> None:
        _save_state(self.cfg, self.state)

    def tell(self, note: str) -> None:
        """Note something that happened. It stays in the status file for a while."""
        self.notes.append(note)
        stamp = datetime.now().strftime("%Y-%m-%d %H:%M")
        self.state["recent"] = [*self.state.get("recent", []), f"{stamp} {note}"][-KEEP_NOTES:]

    def keep(self, rel: str, entry: Entry, why: str) -> None:
        """Save a copy of an edit that is not going live. The same copy is saved only once."""
        if self.dry:
            return
        # A folder for each name and content, so no save can meet another one on its way.
        mark = hashlib.sha256(os.fsencode(rel) + b"\0" + entry.mark.encode()).hexdigest()
        saved = _write(self.cfg, f"backup/{mark[:16]}/{rel}", entry)
        self.tell(f"{rel}: {why}; saved in {saved}")

    def _current(self) -> str | None:
        """Name the live version, finishing a switch that was killed half way."""
        root, spare = self.cfg.root, self.cfg.live / ".next"
        if spare.is_symlink():  # Both left by the job from when the live version was a link.
            spare.unlink()
        elif spare.is_dir():
            spare.rename(self.cfg.versions / self._free_before())
        if root.is_symlink():
            name = PurePosixPath(os.readlink(root)).name
            folder = self.cfg.versions / name
            if os.readlink(root) != f"versions/{name}" or folder.is_symlink() or not folder.is_dir():
                raise ApplyError(f"{root} does not lead to a version")
            return name
        if not root.is_dir():
            return None
        mark = _read(root / MARK)
        name = os.fsdecode(mark.data) if mark and mark.mode != "120000" else ""
        self._end_swap(name)
        versions = self.state.setdefault("versions", {})
        info = versions.get(name, {})
        is_built = "replaces" in info  # Not so for a folder that was only found or moved out of ~.
        if is_built and not os.path.lexists(self.cfg.versions / name):
            self.is_recorded = True
            return name
        # Not put there by this job. What is in it counts as edits, of the version it is a copy of if that is known.
        name = self._free_before()
        versions[name] = {"sha": info["sha"]} if is_built else {}
        return name

    def _free_before(self) -> str:
        """Name a folder this job did not build, without meeting one from an earlier time."""
        name, number = BEFORE, 1
        while os.path.lexists(self.cfg.versions / name):
            number += 1
            name = f"{BEFORE}-{number}"
        return name

    def _end_swap(self, live: str) -> None:
        """Give the version that the live one was swapped with its own name again, if that is still to do."""
        swap = self.state.pop("swap", None)
        if not swap or swap["new"] != live:  # Killed before the swap: then nothing has moved.
            return
        out = self.cfg.versions / live
        if out.is_symlink():  # The link from before the live version was a folder. What it led to is in its place.
            out.unlink()
        elif out.is_dir():
            out.rename(self.cfg.versions / swap["old"])

    def _take_out(self, left: dict[str, str | None], *, swap: bool) -> None:
        """Move names out of ~ into a folder that is kept like an old version.

        Nothing in ~ is deleted or replaced directly: a program may be saving there right now.
        Whatever was really there ends up in the folder, and ``late_changes`` looks at it, now
        and as long as the folder is kept.

        Args:
            left: The names, each with the mark of the live content it was based on.
            swap: Leave the link to the live file in its place.
        """
        version = f"{datetime.now():%Y%m%d-%H%M%S-%f}-taken"
        self.state["versions"][version] = {"taken": True, "base": self._replaced(), "left": left}
        self.save()
        for rel in left:
            out, link = self.cfg.versions / version / rel, str(self.cfg.root / rel)
            out.parent.mkdir(parents=True, exist_ok=True)
            to = os.open(out.parent, os.O_RDONLY | os.O_DIRECTORY)
            try:
                with _parent(self.cfg.home, rel) as (folder, name):
                    if swap:
                        out.symlink_to(link)
                        placed = _identity(name, to)
                    _rename(folder, name, to, name, swap=swap)
                    if swap and self._is_unexpected(rel, _read(name, to)):
                        # Saved again just before it was moved: back at once, so the edit keeps working.
                        older = _put_back(folder, to, name, placed)
                        if _kind(name, to) != stat.S_IFLNK:
                            left[rel] = older  # A newer save replaced it, so it is no edit to take in.
                            self.save()
            except (BlockedError, OSError) as error:
                self.notes.append(f"~/{rel}: could not be moved: {error}")
            finally:
                os.close(to)
            if out.is_symlink() and os.readlink(out) == link:
                out.unlink()

    def _is_unexpected(self, rel: str, edit: Entry | None) -> bool:
        """Whether a file in ~ is not as the trial saw it, so that it must stay there for now."""
        if self.expected is None or (edit is not None and self.expected.get(rel) == edit.mark):
            return False
        self.is_surprised = True
        return True

    def _replaced(self) -> str | None:
        """Name the version that the live one replaced, until a pass has looked at it since."""
        name: str | None = self.state["versions"].get(self.version, {}).get("replaces")
        return name

    def settle(self) -> None:
        """Note which outside changes the live version has. It carries that list itself, so it is right after a kill."""
        for version, rel, mark in self.state["versions"].get(self.version, {}).pop("took", []):
            if info := self.state["versions"].get(version):
                info["left"][rel] = mark
                info["done"] = sorted({*info.get("done", []), rel})

    def adopt_replaced_links(self) -> None:
        """Take in edits saved over a link in ~, and restore the link.

        Many editors save by replacing the file, which turns the link into a regular file.
        """
        left: dict[str, str | None] = {}
        found: Files = {}
        live = self.state["versions"].get(self.version, {})
        # Saved before the last switch, it is an edit of the version from before. Unknown after a kill: then all may be.
        early = set(live.get("merged", [])) & set(live.get("early", live.get("merged", [])))
        before = self.state["versions"].get(self._replaced(), {}).get("left", {})
        for rel, mine in self.local.items():
            if rel not in self.state["links"]:
                continue
            try:
                with _parent(self.cfg.home, rel) as (folder, name):
                    if _kind(name, folder) == stat.S_IFREG and (edit := _read(name, folder)):
                        if self._is_unexpected(rel, edit):
                            continue
                        found[rel] = edit
                        left[rel] = (rel in early and before.get(rel)) or mine.mark
            except (BlockedError, FileNotFoundError):
                continue
            except OSError as error:
                self.notes.append(f"{rel}: could not take in your edit: {error}")
        if left and self.dry:
            self.untaken.append(("~", {"taken": True, "base": self._replaced(), "left": left}, found))
        elif left:
            self._take_out(left, swap=True)

    def late_changes(self, old: Files) -> tuple[Files, list[tuple[str, str, str | None]]]:
        """Add what the user changed outside the live version: in one that was replaced, or in ~.

        Returns:
            The live files with those changes, and what was looked at: version, name and mark.
        """
        mine, took, places = dict(self.local), [], []
        for version, info in self.state["versions"].items():
            folder = self.cfg.versions / version
            if version == self.version or info.get("left") is None or not folder.is_dir():
                continue
            try:
                places.append((version, info, _files(folder)))
            except OSError as error:  # It is not the live one, so it must not stop updates.
                self.notes.append(f"versions/{version}: not looked at: {error}")
        for version, info, now in [*places, *self.untaken]:
            left, taken = info["left"], info.get("taken", False)
            if taken:
                ours = {rel: Entry("120000", os.fsencode(self.cfg.root / rel)) for rel in left}
                now = {rel: entry for rel, entry in now.items() if rel in left and entry != ours[rel] and not entry.is_placeholder}
            # Deleting counts only right after the switch. Later it is just cleaning up.
            for rel in sorted(now.keys() | (left.keys() if version == self._replaced() else set())):
                entry, live = now.get(rel), mine.get(rel)
                mark, live_mark = entry.mark if entry else None, live.mark if live else None
                if mark == left.get(rel):
                    continue
                took.append((version, rel, mark))
                if live_mark == left.get(rel):
                    if taken and live and live not in (entry, old.get(rel)) and rel not in info.get("done", []):
                        self.keep(rel, live, "edited both in ~ and in the live folder; the one in ~ is live, the other")
                    self.tell(f"{rel}: took in a change made {'in ~' if taken else 'during an update'}")
                    if entry:
                        mine[rel] = entry
                    else:
                        del mine[rel]
                elif entry and live and entry == live:
                    if entry.perm is not None and live.perm is not None:  # The same text, but maybe made private.
                        mine[rel] = replace(live, perm=live.perm & entry.perm)
                elif entry and live:
                    base = _read(self.cfg.versions / info["base"] / rel) if info.get("base") else None
                    # Edited since, it is no base any more: the merge would undo that edit.
                    both = _merge(self.cfg, base, live, entry, rel) if base and base.mark == left.get(rel) else None
                    if both:
                        mine[rel] = _as_private_as(both, entry)
                        self.tell(f"{rel}: merged with a change made during an update")
                    else:
                        self.keep(rel, entry, "a change made during an update conflicted")
                elif entry and not live:
                    self.keep(rel, entry, "a change made during an update conflicted")

        return mine, took

    def switch(self, files: Files, sha: str, merged: list[str], took: list[tuple[str, str, str | None]]) -> None:
        """Build a version and make it live. Everything before the last step can be repeated.

        Args:
            files: What the version holds.
            sha: The commit it is based on.
            merged: The files that commit changed.
            took: The outside changes it has, from ``late_changes``.
        """
        cfg = self.cfg
        name = f"{datetime.now():%Y%m%d-%H%M%S-%f}-{sha[:8]}"
        build = cfg.versions / ".new"
        if build.exists():
            shutil.rmtree(build)
        build.mkdir(parents=True)
        cfg.live.chmod(0o700)  # A new folder does not know which old one was private.
        for rel, entry in files.items():
            (build / rel).parent.mkdir(parents=True, exist_ok=True)
            _create(build / rel, entry)
        _create(build / MARK, Entry("100644", os.fsencode(name)))
        versions = self.state["versions"]
        now = {rel: entry.mark for rel, entry in self.local.items()}
        versions[name] = {"sha": sha, "replaces": self.version, "merged": merged, "took": took}
        if self.version:
            # What it replaced stays on record: if this switch is never reached, it is looked at again.
            versions[self.version] = {**versions.get(self.version, {}), "sha": self.applied, "left": now}
            self.state["swap"] = {"new": name, "old": self.version}
        self.save()
        build.rename(cfg.versions / name)
        _flush(cfg.live, cfg.base)  # After a power cut the switch must not be there without the files.
        live, kept = (os.open(folder, os.O_RDONLY | os.O_DIRECTORY) for folder in (cfg.live, cfg.versions))
        try:
            _rename(kept, name, live, cfg.root.name, swap=self.version is not None)
        finally:
            os.close(live)
            os.close(kept)
        self._end_swap(name)
        self.is_recorded = True
        versions[name]["early"] = [rel for rel in self.state["links"] if self._is_saved_over(rel)]
        self.version, self.applied, self.local = name, sha, files

    def link_home(self) -> None:
        """Make ~ link to every live file, and remove links to files that are gone."""
        linked = set(self.state["links"])
        wanted = {rel for rel in self.local if not _is_reserved(rel)}
        self.notes += [f"{rel}: not linked, because the update job keeps its own files there" for rel in self.local if rel not in wanted]
        # "links" were certainly made. "linking" may have been, if a pass is killed from here on.
        stale = (linked | set(self.state.get("linking", []))) - wanted
        self.state["linking"] = sorted(stale | wanted)
        self.save()
        for rel in stale & linked:
            try:
                with _parent(self.cfg.home, rel) as (folder, name):
                    if _kind(name, folder) == stat.S_IFREG:  # Saved over the link just as a merge removed the file.
                        self._set_aside(rel, folder, name)
            except (BlockedError, OSError):
                continue
        gone = {rel for rel in stale if self._is_linked(rel) is not False}  # The unsure ones wait for a later pass.
        ours = [rel for rel in sorted(gone) if self._is_linked(rel)]
        if ours:
            self._take_out(dict.fromkeys(ours), swap=False)
        stale = {rel for rel in gone if self._is_linked(rel) is not False}
        for rel in sorted(wanted):
            try:
                if self._link(rel, was_linked=rel in linked):
                    self.linked.add(rel)
            except FileExistsError:
                continue  # Something was saved there just now; the next pass deals with it.
            except (BlockedError, OSError) as error:
                self.notes.append(f"~/{rel}: not linked: {error}")
        self.state |= {"links": sorted(self.linked | linked & wanted), "linking": sorted(stale)}

    def gather(self, old: Files, new: Files) -> tuple[Combined, list[tuple[str, str, str | None]]]:
        """Combine the live files, every outside change and an update from ``old`` to ``new``."""
        # A machine from before links were recorded has them all.
        self.state.setdefault("links", sorted(rel for rel in old.keys() | self.local.keys() if not _is_reserved(rel)))
        self.adopt_replaced_links()
        mine, took = self.late_changes(old)
        return combine(self.cfg, old, new, mine), took

    def needs_switch(self, files: Files) -> bool:
        """Whether the live version is not exactly these files, in a folder this job put there."""
        live = {rel: entry.mark for rel, entry in self.local.items()}
        return not self.is_recorded or {rel: entry.mark for rel, entry in files.items()} != live

    def is_time(self) -> bool:
        """Wait for a gap between sandboxed commands. Returns whether an update may go live now.

        Without a gap it may not at first, but an agent that is always busy must not stop
        updates for good.
        """
        since = self.state.setdefault("postponed", time.time())
        self.save()  # First, so that a pass that is stopped while it waits counts too.
        waited = time.time() - since
        if not 0 <= waited < MAX_POSTPONED:
            return True
        return _wait_for_gap(min(GAP_WAIT, MAX_POSTPONED - waited)) or time.time() - since >= MAX_POSTPONED

    def _is_saved_over(self, rel: str) -> bool:
        """Whether a regular file is where a link was."""
        try:
            with _parent(self.cfg.home, rel) as (folder, name):
                return _kind(name, folder) == stat.S_IFREG
        except (BlockedError, OSError):
            return False

    def _is_linked(self, rel: str) -> bool | None:
        """Whether a path in ~ is the link this job makes. None if that can't be seen now."""
        try:
            with _parent(self.cfg.home, rel) as (folder, name):
                return _kind(name, folder) == stat.S_IFLNK and os.readlink(name, dir_fd=folder) == str(self.cfg.root / rel)
        except FileNotFoundError:
            return False
        except (BlockedError, OSError):
            return None

    def _link(self, rel: str, *, was_linked: bool) -> bool:
        """Make one link, only where there is nothing. Returns whether it is there now."""
        source = self.cfg.root / rel
        try:
            with _parent(self.cfg.home, rel, create=True) as (folder, name):
                kind = _kind(name, folder)
                if kind == stat.S_IFLNK:
                    text = os.readlink(name, dir_fd=folder)
                    if os.path.normpath(self.cfg.home / PurePosixPath(rel).parent / text) == str(source):
                        return True
                elif kind == stat.S_IFDIR:
                    if source.is_dir():
                        self.notes.append(f"~/{rel}: not linked, because a folder is there")
                        return False
                    try:
                        os.rmdir(name, dir_fd=folder)
                        kind = None
                    except OSError:
                        pass  # Not empty.
                elif kind == stat.S_IFREG and was_linked:
                    return False  # Saved over the link just now; the next pass takes it in.
                if kind is not None:
                    self._set_aside(rel, folder, name)
                os.symlink(source, name, dir_fd=folder)
                return True
        except BlockedError as error:
            if error.is_link:
                raise
            with _parent(self.cfg.home, error.rel) as (folder, name):
                self._set_aside(error.rel, folder, name)
            return self._link(rel, was_linked=was_linked)

    def _set_aside(self, rel: str, folder: int, name: str) -> None:
        """Rename something of the user's in place, to a free name."""
        free, number = f"{name}{ASIDE}", 1
        while _kind(free, folder) is not None:
            number += 1
            free = f"{name}{ASIDE}-{number}"
        self.tell(f"~/{rel}: was in the way; renamed to {free}")
        self.save()
        _rename(folder, name, folder, free)

    def update_self(self, new: Files) -> None:
        """Install the merged version of this script. Local edits to it do not count."""
        own, path = new.get(SELF.removeprefix(f"{PACKAGE}/")), self.cfg.base / "apply-merged.py"
        now = _read(path)
        if own is None or own == now:
            return
        if now is not None:
            _write(self.cfg, "apply-merged.prev.py", now)
        _write(self.cfg, "apply-merged.py", own)

    def prune(self) -> None:
        """Delete the oldest versions, and the oldest folders with what was moved out of ~."""
        # A stopped pass can leave a record without a folder.
        there = [name for name in self.state["versions"] if name == self.version or (self.cfg.versions / name).is_dir()]
        names = sorted(name for name in there if name != self.version and not name.startswith(BEFORE))
        taken = [name for name in names if self.state["versions"][name].get("taken")]
        whole = [name for name in names if name not in taken]
        gone = [*whole[: -(KEEP_VERSIONS - 1)], *taken[:-KEEP_VERSIONS]]
        known = self.state["versions"].items()
        self.state["versions"] = {name: info for name, info in known if name in there and name not in gone}
        self.save()  # First, or half a deleted version would look like the user's work.
        for name in gone:
            shutil.rmtree(self.cfg.versions / name, ignore_errors=True)

    def reload(self, systemctl: Callable[..., None]) -> None:
        """Tell systemd about changed units, again and again until it surely worked."""
        units = "".join(f"{rel}\0{self.local[rel].mark}\0" for rel in sorted(self.linked) if rel.startswith(UNITS))
        mark = hashlib.sha256(os.fsencode(units)).hexdigest()
        if self.state.get("reloaded") == mark:
            return
        self.state["reloaded"] = None  # From here on nobody knows what systemd has loaded.
        self.save()
        systemctl("daemon-reload")
        self.state["reloaded"] = mark
        self.save()


def run_pass(cfg: Config, approve: Approver = is_owners_choice, *, installing: bool = False, reload: Callable[..., None] = _systemctl) -> Outcome:
    """Do one pass.

    Args:
        cfg: Paths and repo.
        approve: Decides whether a guarded commit was approved.
        installing: Set by ``install`` only: there may be no live version yet.
        reload: Called with ``daemon-reload`` when unit files changed.
    """
    _check_place(cfg)
    work = _Pass(cfg, _load_state(cfg, installing=installing))
    if work.version is None and not installing:
        raise ApplyError(f"{cfg.root} is gone: run the install command to set it up again")
    refused = work.state.get("refused")
    out = last_approved(cfg, work.applied, fetch(cfg), _asking_seldom(work.state, approve), set(work.state.get("accepted", [])))
    if work.state.get("refused") != refused:
        work.save()  # The passes below read the state again.
    old = tree(cfg, work.applied) if work.version else {}
    new = old if work.version and out.applied == work.applied else tree(cfg, out.applied)
    postponed, may_switch = None, installing
    while True:
        trial = _Pass(cfg, _load_state(cfg, installing=installing), dry=True)
        if not may_switch and trial.needs_switch(trial.gather(old, new)[0].files):
            if new == old:  # Only local edits, which have to work soon whatever is running.
                _wait_for_gap(GAP_WAIT)
            elif not work.is_time():
                postponed, out.applied, new = out.applied, work.applied, old
            may_switch = True
        # The user may have edited something since: while this waited, or before that while it fetched.
        work = _Pass(cfg, _load_state(cfg, installing=installing))
        if not may_switch:  # An edit the trial did not see stays in ~, where it works, until there may be a switch.
            work.expected = {rel: entry.mark for _, _, found in trial.untaken for rel, entry in found.items()}
        result, took = work.gather(old, new)
        if may_switch or not (work.is_surprised or work.needs_switch(result.files)):
            break  # Otherwise something was edited after the trial, so it has to be decided again.
    if postponed:
        work.notes.append(f"{postponed[:12]}: goes live once no sandboxed command is running, or after about {MAX_POSTPONED // 60} minutes")
    else:
        work.state.pop("postponed", None)
    for note in result.notes:
        work.tell(note)
    for rel, entry in result.lost.items():
        work.keep(rel, entry, "your local version conflicted with a merge")
    if work.needs_switch(result.files):
        work.switch(result.files, out.applied, sorted(rel for rel in old.keys() | new.keys() if old.get(rel) != new.get(rel)), took)
    else:
        work.state["versions"].setdefault(work.version, {}).update(sha=out.applied, replaces=None, took=took)
    work.state["applied"] = out.applied
    work.settle()
    work.link_home()
    work.update_self(new)
    work.prune()
    work.reload(reload)
    return replace(out, notes=work.notes, recent=work.state.get("recent", []))


def write_status(cfg: Config, *, out: Outcome | None = None, error: str | None = None) -> None:
    """Write the status file agents read. It is a report only: nothing trusts it."""
    status: dict[str, Any] = {"checked": datetime.now().astimezone().isoformat(timespec="seconds"), "ok": error is None}
    if error is not None:
        status["error"] = error
    if out is not None:
        status |= {"applied": out.applied, "waiting": out.waiting, "why": out.why, "notes": out.notes, "recent": out.recent}
        if out.waiting:
            status["ok"] = False
    try:
        with _parent(cfg.home, str(cfg.status.relative_to(cfg.home)), create=True) as (folder, name):
            temp = f"{name}.new"  # The folder is this job's own.
            if _kind(temp, folder) is not None:
                os.unlink(temp, dir_fd=folder)
            fd = os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o644, dir_fd=folder)
            with os.fdopen(fd, "w") as handle:
                handle.write(json.dumps(status, indent=2) + "\n")
            os.replace(temp, name, src_dir_fd=folder, dst_dir_fd=folder)
    except (BlockedError, OSError) as problem:  # A link here could aim the report at a protected folder.
        print(f"apply-merged: no status written: {problem}", file=sys.stderr)


# --- install ---


def ask_user(question: str) -> bool:
    """Ask before anything goes live. Without a terminal the answer is no."""
    print(question)
    return sys.stdin.isatty() and input("Make this live? [y/N] ").strip().lower() in ("y", "yes")


def install(
    cfg: Config,
    approve: Approver = is_owners_choice,
    systemctl: Callable[..., None] = _systemctl,
    confirm: Callable[[str], bool] = ask_user,
) -> Outcome:
    """Set the job up on a machine without it, or set it up again if the live version is gone.

    Everything on the default branch so far is trusted once the user confirms it. Dotfiles
    already in ~ are renamed, not deleted. An install that was stopped can be run again.
    """
    cfg.base.mkdir(parents=True, exist_ok=True)
    cfg.base.chmod(0o700)
    _check_place(cfg, create=True)
    state = _load_state(cfg, installing=True) if (cfg.base / "state.json").exists() else None
    if state and state.get("installed") and cfg.root.exists():
        raise ApplyError(f"already installed in {cfg.base}")
    if state is None or not cfg.root.exists():
        tip = fetch(cfg)
        if SELF.removeprefix(f"{PACKAGE}/") not in tree(cfg, tip):
            raise ApplyError(f"the {cfg.branch} branch does not have the apply job")
        subject = _git(cfg, "log", "-1", "--format=%s", tip).decode(errors="replace").strip()
        if not confirm(f"This makes everything on {cfg.repo} {cfg.branch} live, up to {tip[:12]} ({subject!a})."):
            raise ApplyError("not confirmed, so nothing was changed")
        if os.path.lexists(cfg.live):  # Nobody has checked what is in it.
            number = 1
            while os.path.lexists(cfg.live.with_name(f"{cfg.live.name}{ASIDE}-{number}")):
                number += 1
            cfg.live.rename(cfg.live.with_name(f"{cfg.live.name}{ASIDE}-{number}"))
        kept: dict[str, Any] = {key: state[key] for key in ("accepted", "links", "linking", "recent") if key in state} if state else {}
        _save_state(cfg, {**kept, "applied": tip, "installed": False})
    cfg.live.mkdir(mode=0o700, parents=True, exist_ok=True)
    out = run_pass(cfg, approve, installing=True, reload=systemctl)
    systemctl("enable", "--now", "apply-merged.timer")
    _save_state(cfg, {**_load_state(cfg, installing=True), "installed": True})
    return out


def accept(cfg: Config, sha: str) -> None:
    """Record the user's approval of one commit GitHub does not show as merged or approved by them."""
    if not _SHA.fullmatch(sha):
        raise ApplyError("give the full 40-character commit id")
    state = _load_state(cfg)
    _save_state(cfg, {**state, "accepted": sorted({*state.get("accepted", []), sha})})


# --- command line ---


def _describe(out: Outcome) -> str:
    green, yellow, off = ("\033[32m", "\033[33m", "\033[0m") if sys.stdout.isatty() else ("", "", "")
    lines = [f"{green}live at {out.applied[:12]}{off}"]
    if out.waiting:
        lines.append(f"{yellow}not applied: {out.waiting[:12]}: {out.why}{off}")
    # A file name need not be text.
    return "\n".join([*lines, *(f"  {note.encode(errors='backslashreplace').decode()}" for note in out.notes)])


def main() -> int:
    """Command-line entry point."""
    parser = argparse.ArgumentParser(description="Apply dotfiles the owner merged or approved on GitHub to this machine.")
    commands = parser.add_subparsers(dest="command")
    commands.add_parser("run", help="do one pass (what the timer runs)")
    commands.add_parser("install", help="set the job up on this machine, once")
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
            if args.command == "accept":
                accept(cfg, args.sha)
                print("accepted; the next pass applies it")
                return 0
            out = install(cfg) if args.command == "install" else run_pass(cfg)
            write_status(cfg, out=out)
    except Exception as error:  # noqa: BLE001 - whatever stops a pass must reach the status file
        message = str(error) if isinstance(error, ApplyError | OSError) else f"{type(error).__name__}: {error}"
        print(f"apply-merged: {ascii(message)[1:-1]}", file=sys.stderr)
        write_status(cfg, error=message)
        return 1
    print(_describe(out))
    return 0


if __name__ == "__main__":
    sys.exit(main())
