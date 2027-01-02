"""Tests for the never-allowed terms of home/.claude/skills/privacy-audit.

PLACES lists every place a git repo can hold text. Each gets a repo of its own in which the
term is in that one place only, so a place the search skips fails its test.
"""

from __future__ import annotations

import os
import re
import subprocess
import tempfile
import unittest
from collections.abc import Callable
from pathlib import Path

SKILL = Path(__file__).resolve().parent.parent / "home/.claude/skills/privacy-audit"
TERM = "secret-lab.example"
STORED, TREE, REFS = "stored in git", "working tree", "branch and tag names"


class Repo:
    """A throwaway repo with one harmless commit."""

    def __init__(self, folder: Path, *init: str) -> None:
        self.path = folder
        folder.mkdir()
        self.env = {
            "PATH": os.environ["PATH"],
            "HOME": str(folder.parent),
            "GIT_CONFIG_GLOBAL": "/dev/null",
            "GIT_CONFIG_NOSYSTEM": "1",
            "PRIVACY_TERMS_FILE": str(folder.parent / "terms"),
        }
        self.terms(TERM)
        self.git("init", "-q", "-b", "main", *init)
        self.git("config", "user.name", "tester")
        self.git("config", "user.email", "tester@users.noreply.github.com")
        self.commit("first")

    def terms(self, text: str) -> None:
        Path(self.env["PRIVACY_TERMS_FILE"]).write_text(text)

    def git(self, *args: str, data: bytes | None = None) -> str:
        unsigned = ["git", "-c", "commit.gpgsign=false", "-c", "tag.gpgsign=false"]
        done = subprocess.run([*unsigned, *args], cwd=self.path, env=self.env, input=data, capture_output=True, check=True)
        return done.stdout.decode().strip()

    def commit(self, message: str, *options: str) -> None:
        self.git("add", "-A")
        self.git("commit", "-q", "--allow-empty", "--cleanup=verbatim", "-m", message, *options)

    def write(self, name: str, data: bytes | str = "harmless\n") -> None:
        path = self.path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data.encode() if isinstance(data, str) else data)

    def committed_then_removed(self, name: str) -> None:
        self.commit("add")
        self.git("rm", "-rq", name)
        self.commit("remove")

    def run(self, program: str = "find_terms.py", *args: str, cwd: str = ".") -> tuple[int, str]:
        done = subprocess.run([SKILL / program, *args], cwd=self.path / cwd, env=self.env, capture_output=True, text=True, check=False)
        return done.returncode, done.stdout + done.stderr

    def altered(self, name: str, old: str, new: str) -> str:
        """Store a copy of a commit or tag with its text changed, and return its id.

        For what no option sets for certain: an agent's git forces its own committer.
        """
        kind = self.git("cat-file", "-t", name)
        text = re.sub(old, lambda _: new, self.git("cat-file", kind, name) + "\n", count=1, flags=re.M)
        assert new in text
        return self.git("hash-object", "-t", kind, "-w", "--stdin", data=text.encode())

    def blob(self, data: bytes) -> str:
        return self.git("hash-object", "-w", "--stdin", data=data)


def untracked(repo: Repo) -> None:
    repo.write("f", f"a\nurl=https://x.{TERM}/\n")


def untracked_binary(repo: Repo) -> None:
    repo.write("f", b"\xff\xfe" + TERM.encode() + b"\0rest")


def untracked_link(repo: Repo) -> None:
    (repo.path / "link").symlink_to(f"/opt/{TERM}/config")


def untracked_name(repo: Repo) -> None:
    repo.write(f"{TERM}.conf")


def ignored_but_tracked(repo: Repo) -> None:
    repo.write(".gitignore", "f\n")
    repo.write("f", TERM)
    repo.git("add", "-f", "f")


def staged_only(repo: Repo) -> None:
    repo.write("f", TERM)
    repo.git("add", "f")
    repo.write("f")


def old_file(repo: Repo) -> None:
    repo.write("f", TERM)
    repo.committed_then_removed("f")


def old_binary(repo: Repo) -> None:
    untracked_binary(repo)
    repo.committed_then_removed("f")


def old_link(repo: Repo) -> None:
    untracked_link(repo)
    repo.committed_then_removed("link")


def old_name(repo: Repo) -> None:
    untracked_name(repo)
    repo.committed_then_removed(f"{TERM}.conf")


def old_folder(repo: Repo) -> None:
    repo.write(f"a/{TERM}/b/f")
    repo.committed_then_removed("a")


def second_name_of_same_file(repo: Repo) -> None:
    repo.write("a/f")
    repo.write(f"b/{TERM}")
    repo.committed_then_removed("b")


def only_in_merge(repo: Repo) -> None:
    repo.git("checkout", "-q", "-b", "side")
    repo.commit("side")
    repo.git("checkout", "-q", "main")
    repo.git("merge", "-q", "--no-ff", "--no-commit", "side")
    repo.write("f", TERM)
    repo.commit("merge")
    repo.git("rm", "-q", "f")
    repo.commit("remove")


def subject(repo: Repo) -> None:
    repo.commit(f"fix: cannot reach HOST9.{TERM.upper()} today")


def body(repo: Repo) -> None:
    repo.commit(f"subject\n\n\x01{TERM}")


def author(repo: Repo) -> None:
    repo.commit("harmless", f"--author=someone <me@{TERM}>")


def committer(repo: Repo) -> None:
    repo.git("branch", "odd", repo.altered("HEAD", "^committer .* <", f"committer {TERM} <"))


def extra_header(repo: Repo) -> None:
    repo.git("branch", "odd", repo.altered("HEAD", "\n\n", f"\nnote one\n {TERM}\n\n"))


def extra_header_name(repo: Repo) -> None:
    repo.git("branch", "odd", repo.altered("HEAD", "\n\n", f"\n{TERM} one\n\n"))


def tag_message(repo: Repo) -> None:
    repo.git("tag", "-a", "v1", "-m", f"built on {TERM}")


def merged_tag(repo: Repo, text: str = TERM) -> None:
    repo.git("tag", "-a", "merged", "-m", text)
    value = repo.git("cat-file", "tag", "merged").replace("\n", "\n ")
    repo.git("branch", "joined", repo.altered("HEAD", "\n\n", f"\nmergetag {value}\n\n"))
    repo.git("tag", "-d", "merged")


def tagger(repo: Repo) -> None:
    repo.git("tag", "-a", "v1", "-m", "x")
    repo.git("update-ref", "refs/tags/v1", repo.altered("v1", "^tagger .*>", f"tagger tester <me@{TERM}>"))


def tag_of_tag(repo: Repo) -> None:
    tag_message(repo)
    repo.git("tag", "-a", "v2", "-m", "outer", "v1")
    repo.git("tag", "-d", "v1")


def tagged_blob(repo: Repo) -> None:
    repo.git("tag", "artifact", repo.blob(TERM.encode()))


def tagged_tree(repo: Repo) -> None:
    entry = f"100644 blob {repo.blob(b'x')}\t{TERM}\n"
    repo.git("tag", "snapshot", repo.git("mktree", data=entry.encode()))


def note(repo: Repo) -> None:
    repo.git("notes", "add", "-m", TERM)


def stash(repo: Repo) -> None:
    repo.write("f")
    repo.commit("add")
    repo.write("f", TERM)
    repo.git("stash", "-q")


def detached_head(repo: Repo) -> None:
    repo.git("checkout", "-q", "--detach")
    repo.commit(TERM)


def replaced_commit(repo: Repo) -> None:
    repo.commit(TERM)
    repo.git("replace", "HEAD", "HEAD~1")


def branch(repo: Repo) -> None:
    repo.git("branch", f"fix/{TERM}")


def tag(repo: Repo) -> None:
    repo.git("tag", TERM)


def alias_branch(repo: Repo) -> None:
    repo.git("symbolic-ref", f"refs/heads/{TERM}", "refs/heads/main")


def alias_tag(repo: Repo) -> None:
    repo.git("symbolic-ref", f"refs/tags/{TERM}", "refs/heads/main")


def remote_branch(repo: Repo) -> None:
    repo.git("remote", "add", "team/fork", ".")
    repo.git("update-ref", f"refs/remotes/team/fork/fix/{TERM}", "HEAD")


PLACES: list[tuple[Callable[[Repo], None], str, str]] = [
    (untracked, TREE, f"f: url=https://x.{TERM}/"),
    (untracked_binary, TREE, f"f: ??{TERM}?rest"),
    (untracked_link, TREE, f"link link: /opt/{TERM}/config"),
    (untracked_name, TREE, f"file name: {TERM}.conf"),
    (ignored_but_tracked, TREE, f"f: {TERM}"),
    (staged_only, STORED, f" f: {TERM}"),
    (old_file, STORED, f" f: {TERM}"),
    (old_binary, STORED, f" f: ??{TERM}?rest"),
    (old_link, STORED, f" link: /opt/{TERM}/config"),
    (old_name, STORED, f"file name: {TERM}.conf"),
    (old_folder, STORED, f"file name: a/{TERM}/\n"),
    (second_name_of_same_file, STORED, f"file name: b/{TERM}\n"),
    (only_in_merge, STORED, f" f: {TERM}"),
    (subject, STORED, f": fix: cannot reach HOST9.{TERM.upper()} today"),
    (body, STORED, f": ?{TERM}"),
    (author, STORED, f"<me@{TERM}>"),
    (committer, STORED, f": {TERM} <"),
    (extra_header, STORED, f": {TERM}"),
    (extra_header_name, STORED, f": {TERM} one"),
    (tag_message, STORED, f": built on {TERM}"),
    (merged_tag, STORED, f": {TERM}"),
    (tagger, STORED, f"tester <me@{TERM}>"),
    (tag_of_tag, STORED, f": built on {TERM}"),
    (tagged_blob, STORED, f": {TERM}"),
    (tagged_tree, STORED, f"file name: {TERM}\n"),
    (note, STORED, f": {TERM}"),
    (stash, STORED, f" f: {TERM}"),
    (detached_head, STORED, f": {TERM}"),
    (replaced_commit, STORED, f": {TERM}"),
    (branch, REFS, f"refs/heads/fix/{TERM}: fix/{TERM}"),
    (tag, REFS, f"refs/tags/{TERM}: {TERM}"),
    (alias_branch, REFS, f"refs/heads/{TERM}: {TERM}"),
    (alias_tag, REFS, f"refs/tags/{TERM}: {TERM}"),
    (remote_branch, REFS, f": fix/{TERM}"),
]


class PrivacyScan(unittest.TestCase):
    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.dir = Path(folder.name)

    def repo(self, name: str = "repo", *init: str) -> Repo:
        return Repo(self.dir / name, *init)

    def section(self, output: str, title: str) -> str:
        return output.partition(f"\n## NEVER-ALLOWED terms, {title}\n")[2].partition("\n## ")[0]

    def test_every_place(self) -> None:
        for place, title, wanted in PLACES:
            with self.subTest(place.__name__):
                repo = self.repo(place.__name__)
                self.assertEqual(repo.run(), (0, "Never-allowed terms searched: 1\n"))
                place(repo)
                code, output = repo.run()
                self.assertEqual(code, 1, output)
                self.assertIn(wanted, self.section(output, title))

    def test_sha256_repo(self) -> None:
        repo = self.repo("sha256", "--object-format=sha256")
        old_name(repo)
        code, output = repo.run()
        self.assertEqual(code, 1)
        self.assertIn(f": {TERM}.conf", self.section(output, STORED))

    def test_term_with_a_slash_in_an_old_path(self) -> None:
        repo = self.repo()
        for folder in ("fine", "org/team", "z"):  # The same folder contents under several names.
            repo.write(f"{folder}/repo/f")
        repo.committed_then_removed("org")
        for term in ("team/repo", "team/repo/"):
            repo.terms(term)
            code, output = repo.run()
            self.assertEqual(code, 1)
            self.assertEqual(self.section(output, STORED), "file name: org/team/repo/\n")

    def test_commit_in_another_encoding(self) -> None:
        repo = self.repo()
        repo.terms("müller")
        (repo.path / "message").write_bytes("by Müller\n".encode("latin-1"))
        repo.git("-c", "i18n.commitEncoding=latin-1", "commit", "-q", "--allow-empty", "-F", "message")
        code, output = repo.run()
        self.assertEqual(code, 1)
        self.assertIn(": by Müller\n", self.section(output, STORED))

    def test_bare_repo_and_subfolder(self) -> None:
        repo = self.repo()
        old_file(repo)
        untracked_name(repo)
        (repo.path / "empty").mkdir()
        code, output = repo.run(cwd="empty")
        self.assertEqual(code, 1)
        self.assertIn(f" f: {TERM}", self.section(output, STORED))
        self.assertIn(f"{TERM}.conf", self.section(output, TREE))
        repo.git("clone", "-q", "--bare", ".", str(self.dir / "bare.git"))
        code, output = repo.run(cwd=str(self.dir / "bare.git"))
        self.assertEqual(code, 1)
        self.assertIn(f" f: {TERM}", self.section(output, STORED))

    def test_text_git_adds_is_not_matched(self) -> None:
        repo = self.repo()
        repo.git("remote", "add", "team/fork", ".")
        repo.git("update-ref", "refs/remotes/team/fork/topic", "HEAD")
        repo.git("symbolic-ref", "refs/remotes/team/fork/HEAD", "refs/remotes/team/fork/topic")
        repo.git("tag", "-a", "v1", "-m", "harmless")
        repo.git("notes", "add", "-m", "harmless")
        merged_tag(repo, "harmless")
        repo.write("f")
        repo.commit("second")
        ids = [repo.git("rev-parse", name) for name in ("HEAD", "HEAD~1", "HEAD^{tree}", "HEAD:f")]
        words = ["commit", "commits", "mergetag", "tagger", "author", "committer", "tag", "tree", "parent", "blob", "object", "type", "refs", "heads", "remotes", "fork", "HEAD", "100644"]
        repo.terms("\n".join([*words, *ids]))
        self.assertEqual(repo.run(), (0, f"Never-allowed terms searched: {len(words) + len(ids)}\n"))

    def test_near_misses_and_ignored_files(self) -> None:
        repo = self.repo()
        repo.write(".gitignore", "ignored\n")
        repo.write("ignored", TERM)
        repo.write("f", "secret-labXexample a comment\nsecret-lab\n.example\n")
        repo.commit("near")
        repo.terms(f"# a comment\n\n{TERM}\n")
        self.assertEqual(repo.run(), (0, "Never-allowed terms searched: 1\n"))

    def test_terms_file_format(self) -> None:
        repo = self.repo()
        repo.terms('\ufeff  Padded.Example \r\n#no\r\n\r\nodd[1]*term\nlab"a\\b\nMÜLLER')
        repo.write("f", 'a padded.example\nb odd[1]*term\nc lab"a\\b\nd Müller\n')
        code, output = repo.run()
        self.assertEqual(code, 1)
        self.assertIn("Never-allowed terms searched: 4\n", output)
        self.assertEqual(
            self.section(output, TREE).splitlines(),
            ["f: a padded.example", "f: b odd[1]*term", 'f: c lab"a\\b', "f: d Müller"],
        )

    def test_missing_or_empty_terms_file(self) -> None:
        repo = self.repo()
        repo.commit(TERM)
        for text in (None, "# only a comment\n"):
            path = Path(repo.env["PRIVACY_TERMS_FILE"])
            path.unlink() if text is None else path.write_text(text)
            self.assertEqual(repo.run(), (2, f"WARNING: no never-allowed terms: {path} is missing or empty\n"))
        del repo.env["PRIVACY_TERMS_FILE"]  # Without one of your own, the other searches still count.
        path = self.dir / ".config/privacy-audit/terms"
        self.assertEqual(repo.run(), (0, f"WARNING: no never-allowed terms: {path} is missing or empty\n"))
        path.parent.mkdir(parents=True)
        path.write_text(TERM)
        self.assertEqual(repo.run()[0], 1)

    def test_relative_terms_path(self) -> None:
        repo = self.repo()
        repo.write("sub/f", TERM)
        repo.env["PRIVACY_TERMS_FILE"] = "../../terms"
        for program in ("find_terms.py", "scan.sh"):
            code, output = repo.run(program, cwd="sub")
            self.assertEqual(code, 1, output)
            self.assertIn(f"sub/f: {TERM}", self.section(output, TREE))

    def test_same_letters_written_differently(self) -> None:
        for term, text in (("ΟΣ", "ΟΣΑ"), ("Straße", "STRASSE"), ("Jos\u00e9", "JOSE\u0301"), ("Jose\u0301", "jos\u00e9")):
            with self.subTest(term):
                repo = self.repo(f"r{len(list(self.dir.iterdir()))}")
                repo.terms(term)
                repo.write("f", text)
                self.assertEqual(repo.run()[0], 1)
        repo.terms("Jose")  # Another letter, not another way to write it.
        self.assertEqual(repo.run()[0], 0)

    def test_report_file(self) -> None:
        repo = self.repo()
        repo.write("privacy-audit-report.md", TERM)
        self.assertEqual(repo.run()[0], 0)
        repo.git("add", ".")  # Once it is tracked it would be published.
        code, output = repo.run()
        self.assertEqual(code, 1)
        self.assertIn(f"privacy-audit-report.md: {TERM}", self.section(output, TREE))

    def test_what_cannot_be_read_is_not_clean(self) -> None:
        repo = self.repo("broken")
        blob = repo.blob(b"gone")
        repo.git("tag", "artifact", blob)
        (repo.path / ".git/objects" / blob[:2] / blob[2:]).unlink()
        code, output = repo.run()
        self.assertEqual(code, 2)
        self.assertIn("WARNING: search for never-allowed terms stopped: git", output)
        code, output = repo.run("scan.sh")
        self.assertEqual(code, 2)
        self.assertIn("RESULT: incomplete", output)
        self.assertNotIn("RESULT: clean", output)

        repo = self.repo("broken-ref")
        (repo.path / ".git/refs/heads/odd").write_text("not an id\n")
        code, output = repo.run()
        self.assertEqual(code, 2)
        self.assertIn("WARNING: ", output)

        repo = self.repo("shallow-source")
        repo.commit("second")
        repo.git("clone", "-q", "--depth=1", f"file://{repo.path}", str(self.dir / "shallow"))
        code, output = repo.run(cwd=str(self.dir / "shallow"))
        self.assertEqual(code, 2)
        self.assertIn("WARNING: could not read the older history: this is a shallow clone", output)

    @unittest.skipIf(os.geteuid() == 0, "root can read every file")
    def test_unreadable_file(self) -> None:
        repo = self.repo()
        repo.write("f", TERM)
        (repo.path / "f").chmod(0)
        code, output = repo.run()
        self.assertEqual((code, output), (2, "Never-allowed terms searched: 1\nWARNING: could not read f\n"))

    @unittest.skipIf(os.geteuid() == 0, "root can read every folder")
    def test_unreadable_folder(self) -> None:
        for track in (False, True):
            with self.subTest(tracked=track):
                repo = self.repo(f"tracked-{track}")
                repo.write("locked/f")
                if track:
                    repo.commit("add")
                repo.write("locked/f", TERM)
                (repo.path / "locked").chmod(0)
                try:
                    code, output = repo.run()
                    self.assertEqual(code, 2)
                    self.assertIn("locked", output)
                    self.assertIn("RESULT: incomplete", repo.run("scan.sh")[1])
                finally:
                    (repo.path / "locked").chmod(0o700)

    def test_given_files(self) -> None:
        repo = self.repo()
        repo.write("text-1", f"fine\nsee {TERM}\n")
        repo.write("text-2", "fine\n")
        code, output = repo.run("find_terms.py", "text-1", "text-2")
        self.assertEqual(code, 1)
        self.assertEqual(self.section(output, "given files"), f"text-1: see {TERM}\n")
        self.assertEqual(repo.run("find_terms.py", "text-2")[0], 0)
        self.assertEqual(repo.run("find_terms.py", "text-3"), (2, "Never-allowed terms searched: 1\nWARNING: could not read text-3\n"))

    def test_long_line_shows_the_term(self) -> None:
        repo = self.repo()
        repo.write("f", "x" * 5000 + TERM + "y" * 5000)
        line = self.section(repo.run()[1], TREE).strip()
        self.assertIn(TERM, line)
        self.assertEqual(len(line), len("f: ") + 200)

    def test_scan_result(self) -> None:
        repo = self.repo()
        code, output = repo.run("scan.sh")
        self.assertEqual(code, 0, output)
        self.assertIn("RESULT: clean", output)
        self.assertNotIn(TERM, output)  # A clean report never names a term.
        repo.commit(f"see {TERM}")
        code, output = repo.run("scan.sh")
        self.assertEqual(code, 1)
        self.assertIn(f": see {TERM}", self.section(output, STORED))
        self.assertIn("RESULT: findings above", output)

    def test_scan_other_categories_cover_the_whole_repo(self) -> None:
        repo = self.repo()
        repo.write("f", "ip 10.1.2.3 privacy-audit-report.md\n")
        repo.write("privacy-audit-report.md", "ip 10.9.9.9\n")
        repo.git("add", "f")
        repo.git("commit", "-qm", "add")
        (repo.path / "empty").mkdir()
        output = repo.run("scan.sh", cwd="empty")[1]
        self.assertIn("## Private IP addresses, working tree\nf:1:ip 10.1.2.3 privacy-audit-report.md\n\n", output)
        self.assertIn(":f:1:ip 10.1.2.3", output.partition("## Private IP addresses, git HISTORY\n")[2])

    def test_documented_downloads_are_private(self) -> None:
        text = (SKILL / "SKILL.md").read_text()
        commands = [line for line in text.splitlines() if line.startswith("gh api") or "find_terms.py \"" in line]
        self.assertEqual(len(commands), 4)
        for line in commands:
            self.assertIn('"DIR', line)
            self.assertNotRegex(line, "/tmp|TMPDIR")
        self.assertIn("mktemp -d", text)


if __name__ == "__main__":
    unittest.main()
