#!/usr/bin/env python3
"""Find never-allowed terms in everything a git repo holds, or in the given text files.

Usage:
    find_terms.py            search the repo around the current folder
    find_terms.py FILE ...   search these files instead, such as downloaded PR text

Terms come from $PRIVACY_TERMS_FILE, default ~/.config/privacy-audit/terms: one per line, # for
comments. They match in any case and inside longer words.

In a repo there is one rule instead of one search per kind of data: read every object git can
reach (file contents and link targets, file names, commits, tags), then the working tree, then
the names of branches and tags. Nothing is decompressed or decoded, so a term inside an archive,
or in UTF-16 text, is not found. Ignored files, and repos inside this one, are not searched.

Exit status: 0 nothing found, 1 found, 2 the search is incomplete. Never modifies anything.
"""
from __future__ import annotations

import os
import re
import stat
import subprocess
import sys
import tempfile
import unicodedata
from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path

REPORT = "privacy-audit-report.md"  # An untracked report quotes what it found.
MAX_SHOWN = 100  # Hits printed per section.
MAX_LINE = 200  # Characters printed around a hit.
ID_HEADERS = {b"tree", b"parent", b"object", b"type"}  # Written by git, not by a person.
GIT_HEADERS = {b"author", b"committer", b"encoding", b"gpgsig", b"gpgsig-sha256", b"mergetag", b"tag", b"tagger"}
STORED_ONLY = {"GIT_NO_REPLACE_OBJECTS": "1", "GIT_NO_LAZY_FETCH": "1"}


class IncompleteError(Exception):
    """Something could not be read, so finding nothing would mean nothing."""


@dataclass
class Search:
    """The terms, and what was found so far."""

    terms: list[str]
    hits: dict[str, list[str]] = field(default_factory=dict)
    unread: list[str] = field(default_factory=list)

    def look(self, section: str, where: str, data: bytes) -> None:
        """Record every line of ``data`` that holds a term."""
        text = _fold(data)
        if not any(term in text for term in self.terms):
            return
        for raw in data.split(b"\n"):
            line = _fold(raw)
            found = [line.index(term) for term in self.terms if term in line]
            if found:
                start = max(0, min(found) - MAX_LINE // 2)
                shown = _printable(raw.decode("utf-8", "surrogateescape")[start:start + MAX_LINE])
                self.hits.setdefault(section, []).append(f"{_printable(where)}: {shown}")

    def git(self, *args: str) -> bytes:
        """Run git and return its output. A warning means that git skipped something."""
        # Show what is stored: no replaced commits, and no downloads of missing objects.
        done = subprocess.run(["git", *args], capture_output=True, env=os.environ | STORED_ONLY, check=False)
        said = done.stderr.decode("utf-8", "replace").strip()
        if done.returncode:
            raise IncompleteError(f"git {args[0]} failed: {said}")
        self.unread += [f"everything; git said: {line}" for line in said.splitlines()]
        return done.stdout

    def report(self) -> int:
        """Print the findings and return the exit status."""
        for section, hits in self.hits.items():
            lines = list(dict.fromkeys(hits))
            print(f"\n## NEVER-ALLOWED terms, {section}")
            print("\n".join(lines[:MAX_SHOWN]))
            if len(lines) > MAX_SHOWN:
                print(f"  ... and {len(lines) - MAX_SHOWN} more")
        for name in self.unread:
            print(f"WARNING: could not read {_printable(name)}")
        if self.unread:
            return 2
        return 1 if self.hits else 0


def _fold(data: bytes) -> str:
    return _caseless(data.decode("utf-8", "surrogateescape"))


def _caseless(text: str) -> str:
    """Make texts that differ only in case, or in how accents are stored, the same."""
    if text.isascii():
        return text.lower()
    return unicodedata.normalize("NFC", unicodedata.normalize("NFD", text).casefold())


def _printable(text: str) -> str:
    return "".join(c if c.isprintable() else "?" for c in text)


def read_terms(path: Path) -> list[str]:
    """Read the terms file. Returns nothing when it is missing."""
    try:
        text = path.read_bytes().decode("utf-8-sig", "surrogateescape")
    except FileNotFoundError:
        return []
    except OSError as error:
        raise IncompleteError(f"cannot read {path}: {error.strerror}") from error
    lines = (line.strip() for line in text.splitlines())
    return sorted({_caseless(line) for line in lines if line and not line.startswith("#")})


def objects(search: Search) -> Iterator[tuple[str, str, str, bytes]]:
    """Yield the id, kind, path and contents of every object reachable from a ref or the index."""
    listed = search.git("rev-list", "--objects", "--all", "--indexed-objects")
    paths: dict[bytes, str] = {}
    for line in listed.split(b"\n")[:-1]:
        sha, _, found_at = line.partition(b" ")
        paths.setdefault(sha, os.fsdecode(found_at))
    with tempfile.TemporaryFile() as wanted:
        wanted.write(b"".join(sha + b"\n" for sha in paths))
        wanted.seek(0)
        env = os.environ | STORED_ONLY
        with subprocess.Popen(["git", "cat-file", "--batch"], stdin=wanted, stdout=subprocess.PIPE, env=env) as reader:
            assert reader.stdout is not None
            for sha, path in paths.items():
                head = reader.stdout.readline().split()
                if len(head) != 3 or head[0] != sha:
                    raise IncompleteError(f"git cannot read object {sha.decode()}")
                size = int(head[2])
                data = reader.stdout.read(size + 1)
                if len(data) != size + 1:
                    raise IncompleteError(f"git stopped while reading object {sha.decode()}")
                yield sha.decode(), head[1].decode(), path, data[:-1]


def tree_entries(data: bytes, id_size: int) -> Iterator[tuple[bytes, str]]:
    """Yield the name and id of each entry in a tree object: ``mode name NUL id``, repeated."""
    start = 0
    while start < len(data):
        end = data.index(b"\0", start)
        yield data[start:end].partition(b" ")[2], data[end + 1:end + 1 + id_size].hex()
        start = end + 1 + id_size


def stored_paths(trees: dict[str, list[tuple[bytes, str]]]) -> Iterator[tuple[bytes, bytes]]:
    """Yield the folder and full path of every file and folder, under every name it ever had."""
    inner = {sha for entries in trees.values() for _, sha in entries}
    # Start at the folders that are in no other one. Any other is reached below those, by a longer path.
    todo = [(b"", sha) for sha in trees.keys() - inner]
    seen = set(todo)
    while todo:
        folder, tree = todo.pop()
        for name, sha in trees[tree]:
            path = folder + name + (b"/" if sha in trees else b"")
            yield folder, path
            if sha in trees and (path, sha) not in seen:
                seen.add((path, sha))
                todo.append((path, sha))


def written_text(data: bytes) -> bytes:
    """Return what people wrote in a commit or tag: not the header names and ids of git."""
    head, _, message = data.partition(b"\n\n")
    kept, encoding = [], ""
    for header in head.replace(b"\n ", b"\0").split(b"\n"):  # A longer value goes on after "newline space".
        key, _, value = header.replace(b"\0", b"\n").partition(b" ")
        if key == b"encoding":
            encoding = value.decode("ascii", "replace")
        if key == b"mergetag":  # A copy of the tag that was merged.
            value = written_text(value)
        if key not in ID_HEADERS:
            kept.append(value if key in GIT_HEADERS else key + b" " + value)
    text = b"\n".join([*kept, message])
    try:
        return text.decode(encoding).encode() if encoding else text
    except (LookupError, UnicodeDecodeError):
        return text


def search_objects(search: Search) -> None:
    """Search everything git has stored."""
    section = "stored in git"
    id_size = 32 if search.git("rev-parse", "--show-object-format").strip() == b"sha256" else 20
    trees: dict[str, list[tuple[bytes, str]]] = {}
    for sha, kind, path, data in objects(search):
        if kind == "blob":
            search.look(section, f"blob {sha[:10]} {path}", data)
        elif kind == "tree":
            trees[sha] = list(tree_entries(data, id_size))
        else:
            search.look(section, f"{kind} {sha[:10]}", written_text(data))
    for folder, path_name in stored_paths(trees):
        # Git names the file of a note after the commit it is for, split over folders.
        if len(path_name.replace(b"/", b"")) == 2 * id_size and re.fullmatch(rb"[0-9a-f/]+", path_name):
            continue
        if not any(term in _fold(folder) for term in search.terms):  # Else the folder was listed.
            search.look(section, "file name", path_name)


def search_working_tree(search: Search) -> None:
    """Search tracked and untracked files that are not ignored, without following links."""
    section = "working tree"
    tracked = set(search.git("ls-files", "-z", "--cached").split(b"\0"))
    others = set(search.git("ls-files", "-z", "--others", "--exclude-standard").split(b"\0"))
    for raw in sorted((tracked | others) - {b""}):
        name = os.fsdecode(raw)
        search.look(section, "file name", raw)
        if raw not in tracked and Path(name).name == REPORT:
            continue
        try:
            mode = os.lstat(raw).st_mode
            if stat.S_ISLNK(mode):
                search.look(section, f"link {name}", os.readlink(raw))
            elif stat.S_ISREG(mode):
                search.look(section, name, Path(name).read_bytes())
        except (FileNotFoundError, NotADirectoryError):
            continue  # Deleted, but still in the index, which is searched with the objects.
        except OSError:
            search.unread.append(name)


def search_ref_names(search: Search) -> None:
    """Search branch and tag names, without the parts git or the name of a remote adds."""
    remotes = sorted(search.git("remote").decode("utf-8", "surrogateescape").splitlines(), key=len, reverse=True)
    for line in search.git("for-each-ref", "--format=%(refname) %(symref)").splitlines():
        ref, _, symref = os.fsdecode(line).partition(" ")
        _, space, name = [*ref.split("/", 2), "", ""][:3]
        if space == "replace" or ref == "refs/notes/commits":  # Named by git.
            continue
        if space == "remotes":
            remote = next((r for r in remotes if name.startswith(f"{r}/")), name.partition("/")[0])
            name = name[len(remote) + 1:]
            if symref and name == "HEAD":  # Made by git: it points at the default branch.
                continue
        search.look("branch and tag names", ref, os.fsencode(name))


def main() -> int:
    """Run the search the arguments ask for."""
    path = Path(os.environ.get("PRIVACY_TERMS_FILE") or Path.home() / ".config/privacy-audit/terms")
    try:
        search = Search(read_terms(path))
        if not search.terms:
            print(f"WARNING: no never-allowed terms: {path} is missing or empty")
            return 2 if os.environ.get("PRIVACY_TERMS_FILE") else 0  # Asked for, so it should be there.
        # Only the number: a report may end up in a file that others can read.
        print(f"Never-allowed terms searched: {len(search.terms)}")
        if sys.argv[1:]:
            for name in sys.argv[1:]:
                try:
                    search.look("given files", name, Path(name).read_bytes())
                except OSError:
                    search.unread.append(name)
            return search.report()
        if search.git("rev-parse", "--is-bare-repository").strip() == b"false":
            os.chdir(os.fsdecode(search.git("rev-parse", "--show-toplevel").rstrip(b"\n")))
            search_working_tree(search)
        search_objects(search)
        search_ref_names(search)
        if search.git("rev-parse", "--is-shallow-repository").strip() == b"true":
            search.unread.append("the older history: this is a shallow clone")
        return search.report()
    except IncompleteError as error:
        print(f"WARNING: search for never-allowed terms stopped: {error}")
        return 2


if __name__ == "__main__":
    sys.exit(main())
