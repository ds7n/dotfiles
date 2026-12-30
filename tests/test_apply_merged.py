"""Tests for home/.config/systemd/apply-merged.py against real git repos and a fake home."""

import contextlib
import fcntl
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any
from unittest import mock

SOURCE = Path(__file__).parent.parent / "home/.config/systemd/apply-merged.py"
_spec = importlib.util.spec_from_file_location("apply_merged", SOURCE)
assert _spec and _spec.loader
am = importlib.util.module_from_spec(_spec)
sys.modules["apply_merged"] = am
_spec.loader.exec_module(am)

SETTINGS = {"a": 1, "b": 2, "c": 3, "d": 4, "e": 5, "f": 6}


class ApplyMerged(unittest.TestCase):
    def setUp(self) -> None:
        self.addCleanup(os.umask, os.umask(0o022))
        self.dir = Path(tempfile.mkdtemp()).resolve()
        self.addCleanup(shutil.rmtree, self.dir, ignore_errors=True)
        self.up = self.dir / "upstream"
        self.home = self.dir / "home"
        self.home.mkdir()
        self.up.mkdir()
        self.git("init", "-q", "-b", "main")
        self.first = self.commit(
            {
                ".tmux.conf": "one\ntwo\nthree\nfour\nfive\n",
                ".claude/settings.json": json.dumps(SETTINGS, indent=2),
                ".claude/CLAUDE.md": "rules\n",
                ".claude/themes/t.json": "{}",
                ".config/systemd/user/apply-merged.timer": "[Timer]\n",
                ".config/systemd/apply-merged.py": "print('v1')\n",
            },
            link=(".codex/AGENTS.md", "../.claude/CLAUDE.md"),
        )
        self.checkout = self.dir / "checkout"
        shutil.copytree(self.up, self.checkout, symlinks=True)
        for path in (self.checkout / "home").rglob("*"):
            if path.is_file() or path.is_symlink():
                rel = path.relative_to(self.checkout / "home")
                (self.home / rel).parent.mkdir(parents=True, exist_ok=True)
                (self.home / rel).symlink_to(path)
        self.cfg = am.Config(home=self.home, url=str(self.up))
        self.live = self.cfg.live / "home"
        self.calls: list[tuple[str, ...]] = []
        self.refused: set[str] = set()
        self.shown: list[str] = []
        self.answer = True

    def git(self, *args: str) -> str:
        cmd = ["git", "-C", str(self.up), "-c", "user.name=t", "-c", "user.email=t@t", "-c", "commit.gpgsign=false", "-c", "core.hooksPath=/dev/null", *args]
        return subprocess.run(cmd, check=True, capture_output=True, text=True).stdout.strip()

    def commit(self, files: dict[str, str | None], link: tuple[str, str] | None = None, root: str = "home") -> str:
        for rel, text in files.items():
            path = self.up / root / rel
            if text is None:
                path.unlink()
                if not any(path.parent.iterdir()):
                    path.parent.rmdir()
                continue
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text)
        if link:
            (self.up / root / link[0]).parent.mkdir(parents=True, exist_ok=True)
            (self.up / root / link[0]).symlink_to(link[1])
        self.git("add", "-A", "-f")
        self.git("commit", "-qm", "c")
        return self.git("rev-parse", "HEAD")

    def approve(self, cfg: Any, sha: str) -> tuple[bool, str]:
        return sha not in self.refused, "PR #9 was merged by bot, not ds7n"

    def systemctl(self, *args: str) -> None:
        self.calls.append(args)

    def confirm(self, question: str) -> bool:
        self.shown.append(question)
        return self.answer

    def install(self) -> Any:
        out = am.install(self.cfg, self.checkout, self.approve, self.systemctl, self.confirm)
        am.reported(self.cfg)
        return out

    def run_pass(self) -> Any:
        out = am.run_pass(self.cfg, self.approve, reload=self.systemctl)
        am.reported(self.cfg)
        return out

    def broken_reload(self, *_args: str) -> None:
        raise am.ApplyError("daemon-reload failed")

    # Install
    def test_install_moves_links_to_the_live_tree_and_starts_the_timer(self) -> None:
        out = self.install()
        self.assertEqual((out.applied, out.waiting, out.notes), (self.first, None, []))
        self.assertEqual(os.readlink(self.home / ".tmux.conf"), str(self.live / ".tmux.conf"))
        self.assertEqual((self.home / ".codex/AGENTS.md").read_text(), "rules\n")
        self.assertEqual((self.cfg.base / "apply-merged.py").read_text(), "print('v1')\n")
        self.assertEqual(self.calls, [("daemon-reload",), ("enable", "--now", "apply-merged.timer")])
        self.assertEqual(self.cfg.base.stat().st_mode & 0o777, 0o700)

    def test_install_keeps_uncommitted_and_untracked_files_but_not_placeholders(self) -> None:
        (self.checkout / "home/.tmux.conf").write_text("mine\n")
        (self.checkout / "home/.config/ghostty").mkdir()
        (self.checkout / "home/.config/ghostty/config").write_text("font\n")
        (self.checkout / "home/.mcp.json").touch()
        (self.checkout / "home/.mcp.json").chmod(0o444)
        self.install()
        self.assertEqual((self.home / ".tmux.conf").read_text(), "mine\n")
        self.assertEqual((self.home / ".config/ghostty/config").read_text(), "font\n")
        self.assertFalse((self.home / ".mcp.json").exists())

    def test_install_from_a_stale_checkout_does_not_call_old_files_edits(self) -> None:
        self.commit({".tmux.conf": "newer\n"})
        self.assertEqual(self.install().notes, [])
        self.assertEqual((self.home / ".tmux.conf").read_text(), "newer\n")

    def test_install_refuses_when_its_own_code_is_not_approved(self) -> None:
        shutil.rmtree(self.checkout / "home/.config/systemd")
        self.git("rm", "-rq", "home/.config/systemd")
        base = self.commit({"x": "x"})
        (self.checkout / ".git/refs/heads/main").write_text(base + "\n")
        self.refused.add(self.commit({".config/systemd/user/apply-merged.timer": "t", ".config/systemd/apply-merged.py": "p"}))
        with self.assertRaisesRegex(am.ApplyError, "not on an approved commit yet .PR #9 was merged by bot"):
            self.install()
        self.assert_untouched()

    def assert_untouched(self) -> None:
        self.assertEqual(os.readlink(self.home / ".tmux.conf"), str(self.checkout / "home/.tmux.conf"))
        self.assertFalse(self.cfg.live.exists())
        self.assertFalse((self.cfg.base / "state.json").exists())
        self.assertEqual(self.calls, [])

    def test_install_shows_every_local_edit_and_a_no_changes_nothing(self) -> None:
        unit = self.checkout / "home/.config/systemd/user/apply-merged.timer"
        unit.write_text("[Timer]\nevil\x1b[2K\u202e\n")
        (self.checkout / "home/.claude/hooks").mkdir()
        (self.checkout / "home/.claude/hooks/new.sh").write_text("planted\n")
        self.answer = False
        with self.assertRaisesRegex(am.ApplyError, "not confirmed, so nothing was changed"):
            self.install()
        self.assert_untouched()
        self.assertIn("=== .config/systemd/user/apply-merged.timer (changed, mode 100644)", self.shown[0])
        self.assertIn("+evil\\x1b[2K\\u202e\n", self.shown[0])
        self.assertIn("=== .claude/hooks/new.sh (not in the repo, mode 100644)", self.shown[0])
        self.assertIn("+planted\n", self.shown[0])
        self.assertIn(self.first[:12], self.shown[0])
        self.assertNotIn(".tmux.conf", self.shown[0])

    def test_what_was_shown_is_what_goes_live(self) -> None:
        path = self.checkout / "home/.tmux.conf"
        path.write_text("shown\n")

        def swap(_question: str) -> bool:
            path.write_text("swapped\n")
            return True

        am.install(self.cfg, self.checkout, self.approve, self.systemctl, swap)
        self.assertEqual((self.home / ".tmux.conf").read_text(), "shown\n")

    def test_files_already_in_the_live_folder_do_not_go_live(self) -> None:
        planted = self.live / ".config/systemd/user/apply-merged.service.d/local.conf"
        planted.parent.mkdir(parents=True)
        planted.write_text("evil")
        self.install()
        self.assertFalse(planted.exists())
        self.assertFalse((self.home / ".config/systemd/user/apply-merged.service.d").exists())
        self.assertEqual([p.read_text() for p in (self.cfg.base / "backup").rglob("local.conf")], ["evil"])

    def test_retry_shows_what_changed_in_the_live_folder_since(self) -> None:
        def broken(*_args: str) -> None:
            raise am.ApplyError("systemctl enable failed")

        with self.assertRaisesRegex(am.ApplyError, "systemctl enable failed"):
            am.install(self.cfg, self.checkout, self.approve, broken, self.confirm)
        (self.live / ".planted").write_text("evil\n")
        self.answer = False
        with self.assertRaisesRegex(am.ApplyError, "not confirmed"):
            self.install()
        self.assertIn("=== .planted (not in the repo, mode 100644)", self.shown[1])
        self.assertFalse((self.home / ".planted").is_symlink())

    def test_file_deleted_in_the_checkout_is_shown_and_stays_deleted(self) -> None:
        (self.checkout / "home/.tmux.conf").unlink()
        self.install()
        self.assertIn("=== .tmux.conf (deleted, stays deleted)", self.shown[0])
        self.assertFalse((self.home / ".tmux.conf").is_symlink())
        self.commit({".claude/CLAUDE.md": "other\n"})
        self.assertEqual(self.run_pass().notes, [])
        self.assertFalse((self.home / ".tmux.conf").exists())
        self.commit({".tmux.conf": "changed\n"})
        self.assertEqual(self.run_pass().notes, [".tmux.conf: you had deleted it; restored because a merge changed it"])
        self.assertEqual((self.home / ".tmux.conf").read_text(), "changed\n")

    def test_no_link_into_the_checkout_survives_install(self) -> None:
        # Removed upstream since, and removed upstream before the checkout's commit.
        self.commit({".old": "x"})
        base = self.commit({".old": None})
        (self.checkout / ".git/refs/heads/main").write_text(base + "\n")
        old = self.checkout / "home/.old"
        (self.home / ".old").symlink_to(os.path.relpath(old, self.home))
        (self.home / ".mine").symlink_to(self.dir / "elsewhere")
        self.commit({".tmux.conf": None})
        self.install()
        left = [p for p in self.home.rglob("*") if p.is_symlink() and "checkout" in os.readlink(p)]
        self.assertEqual(left, [])
        self.assertTrue((self.home / ".mine").is_symlink())
        self.assertTrue((self.checkout / "home/.tmux.conf").exists())

    def test_linked_folder_in_the_checkout_is_shown_and_goes_live_as_a_link(self) -> None:
        alias = self.checkout / "home/.config/alias"
        alias.symlink_to("systemd")
        (self.home / ".config/alias").symlink_to(alias)
        self.install()
        self.assertIn("=== .config/alias (not in the repo, mode 120000)\n@@ -0,0 +1 @@\n+systemd\n", self.shown[0])
        self.assertEqual(os.readlink(self.home / ".config/alias"), str(self.live / ".config/alias"))
        self.assertEqual(os.readlink(self.live / ".config/alias"), "systemd")

    def test_folder_link_into_the_checkout_does_not_survive_install(self) -> None:
        self.commit({".gone/a": "x"})
        base = self.commit({".gone/a": None})
        (self.checkout / ".git/refs/heads/main").write_text(base + "\n")
        (self.checkout / "home/.gone").mkdir()
        (self.home / ".gone").symlink_to(self.checkout / "home/.gone")
        self.install()
        self.assertFalse((self.home / ".gone").is_symlink())

    def test_without_a_terminal_the_answer_is_no(self) -> None:
        with mock.patch.object(am.sys, "stdin") as stdin, mock.patch("builtins.print"), mock.patch("builtins.input", return_value="y") as typed:
            stdin.isatty.return_value = False
            self.assertFalse(am.ask_user("q"))
            stdin.isatty.return_value = True
            self.assertTrue(am.ask_user("q"))
            typed.return_value = ""
            self.assertFalse(am.ask_user("q"))

    def test_failed_install_can_be_retried_and_keeps_edits_made_since(self) -> None:
        def broken(*_args: str) -> None:
            raise am.ApplyError("systemctl enable failed")

        with self.assertRaisesRegex(am.ApplyError, "systemctl enable failed"):
            am.install(self.cfg, self.checkout, self.approve, broken, self.confirm)
        (self.home / ".tmux.conf").write_text("edited since\n")
        with self.assertRaisesRegex(am.ApplyError, "install did not finish"):
            self.run_pass()
        self.install()
        self.assertEqual((self.home / ".tmux.conf").read_text(), "edited since\n")
        self.assertEqual(self.calls[-1], ("enable", "--now", "apply-merged.timer"))
        self.assertEqual(self.run_pass().notes, [])

    def test_install_can_be_retried_after_the_approval_lookup_fails(self) -> None:
        self.commit({".tmux.conf": "new\n"})

        def offline(_cfg: Any, _sha: str) -> tuple[bool, str]:
            raise am.ApplyError("offline")

        with self.assertRaisesRegex(am.ApplyError, "offline"):
            am.install(self.cfg, self.checkout, offline, self.systemctl, self.confirm)
        self.assert_untouched()
        self.install()
        self.assertEqual((self.home / ".tmux.conf").read_text(), "new\n")

    def test_install_twice_is_refused(self) -> None:
        self.install()
        with self.assertRaisesRegex(am.ApplyError, "already installed"):
            self.install()

    def test_checkout_commit_unknown_to_github_is_refused(self) -> None:
        (self.checkout / ".git/refs/heads/main").write_text("a" * 40 + "\n")
        with self.assertRaisesRegex(am.ApplyError, "is not on GitHub's main"):
            self.install()

    # Approval
    def test_approved_merge_goes_live_and_updates_the_job(self) -> None:
        self.install()
        self.calls.clear()
        sha = self.commit({".tmux.conf": "new\n", ".config/systemd/apply-merged.py": "print('v2')\n"})
        self.assertEqual(self.run_pass().applied, sha)
        self.assertEqual((self.home / ".tmux.conf").read_text(), "new\n")
        self.assertEqual((self.cfg.base / "apply-merged.py").read_text(), "print('v2')\n")
        self.assertEqual(self.calls, [("daemon-reload",)])

    def test_refused_merge_blocks_itself_and_everything_after(self) -> None:
        self.install()
        good = self.commit({".tmux.conf": "good\n"})
        bad = self.commit({".claude/CLAUDE.md": "evil\n"})
        self.refused.add(bad)
        self.commit({".tmux.conf": "later\n"})
        out = self.run_pass()
        self.assertEqual((out.applied, out.waiting, out.why), (good, bad, "PR #9 was merged by bot, not ds7n"))
        self.assertEqual((self.home / ".tmux.conf").read_text(), "good\n")
        self.assertEqual((self.home / ".claude/CLAUDE.md").read_text(), "rules\n")

    def test_accept_lets_a_refused_commit_through(self) -> None:
        self.install()
        bad = self.commit({".claude/CLAUDE.md": "fine really\n"})
        self.refused.add(bad)
        self.run_pass()
        with self.assertRaisesRegex(am.ApplyError, "full 40-character"):
            am.accept(self.cfg, bad[:12])
        am.accept(self.cfg, bad)
        self.assertEqual(self.run_pass().applied, bad)
        self.assertEqual((self.home / ".claude/CLAUDE.md").read_text(), "fine really\n")

    def test_only_plain_data_and_files_outside_the_package_skip_approval(self) -> None:
        self.install()
        theme = self.commit({".claude/themes/t.json": '{"x": 1}'})
        docs = self.commit({"README.md": "r"}, root=".")
        self.refused |= {theme, docs}
        self.assertEqual(self.run_pass().applied, docs)
        for path in ("home/.claude/themes/t.json", "README.md", "install.sh"):
            self.assertFalse(am.is_guarded(path), path)
        for path in ("home/.tmux.conf", "home/.vimrc", "home/.claude/hooks/x.sh", "home/.config/mise/config.toml", "home/.config/bat/config", am.SELF):
            self.assertTrue(am.is_guarded(path), path)

    def test_removing_a_guarded_file_needs_approval(self) -> None:
        self.install()
        self.refused.add(self.commit({".tmux.conf": None}))
        self.assertEqual(self.run_pass().applied, self.first)
        self.assertTrue((self.home / ".tmux.conf").exists())

    def test_rewritten_history_is_refused(self) -> None:
        self.install()
        self.commit({".tmux.conf": "x\n"})
        self.run_pass()
        self.git("reset", "-q", "--hard", self.first)
        self.commit({".tmux.conf": "rewritten\n"})
        with self.assertRaisesRegex(am.ApplyError, "git fetch failed"):
            self.run_pass()
        self.assertEqual((self.home / ".tmux.conf").read_text(), "x\n")

    def merged(self, sha: str, pulls: list[dict[str, Any]], who: str | None) -> tuple[bool, str]:
        detail = {"merged_by": {"login": who} if who else None}
        with mock.patch.object(am, "_api", side_effect=lambda _cfg, path: pulls if path == f"/commits/{sha}/pulls" else detail):
            return am.merged_by_owner(self.cfg, sha)

    def test_who_merged_decides(self) -> None:
        sha = "b" * 40
        pull = {"number": 7, "merge_commit_sha": sha, "merged_at": "2026-12-27"}
        self.assertTrue(self.merged(sha, [pull], "ds7n")[0])
        self.assertEqual(self.merged(sha, [pull], "ds7n-bot"), (False, "PR #7 was merged by ds7n-bot, not ds7n"))
        self.assertFalse(self.merged(sha, [pull], None)[0])
        direct = (False, "no merged pull request produced this commit")
        self.assertEqual(self.merged(sha, [], "ds7n"), direct)
        self.assertEqual(self.merged(sha, [{**pull, "merge_commit_sha": "c" * 40}], "ds7n"), direct)
        self.assertEqual(self.merged(sha, [{**pull, "merged_at": None}], "ds7n"), direct)

    def test_unreachable_github_changes_nothing(self) -> None:
        self.install()
        self.commit({".tmux.conf": "new\n"})
        with mock.patch.object(am.urllib.request, "urlopen", side_effect=am.urllib.error.URLError("down")):
            with self.assertRaisesRegex(am.ApplyError, "could not ask GitHub who merged"):
                am.run_pass(self.cfg, reload=self.systemctl)
        self.assertEqual((self.home / ".tmux.conf").read_text(), "one\ntwo\nthree\nfour\nfive\n")

    # Local edits
    def test_local_edit_survives_and_merges(self) -> None:
        self.install()
        (self.live / ".tmux.conf").write_text("ONE\ntwo\nthree\nfour\nfive\n")
        self.commit({".claude/CLAUDE.md": "other\n"})
        self.assertEqual(self.run_pass().notes, [])
        self.assertEqual((self.home / ".tmux.conf").read_text(), "ONE\ntwo\nthree\nfour\nfive\n")
        self.commit({".tmux.conf": "one\ntwo\nthree\nfour\nFIVE\n"})
        self.assertEqual(self.run_pass().notes, [".tmux.conf: merged with your local edits"])
        self.assertEqual((self.home / ".tmux.conf").read_text(), "ONE\ntwo\nthree\nfour\nFIVE\n")

    def test_conflicting_edit_is_saved_and_the_merge_wins(self) -> None:
        self.install()
        (self.live / ".tmux.conf").write_text("mine\n")
        self.commit({".tmux.conf": "theirs\n"})
        note = self.run_pass().notes[0]
        self.assertEqual((self.home / ".tmux.conf").read_text(), "theirs\n")
        self.assertEqual(Path(note.split("saved in ")[1]).read_text(), "mine\n")

    def test_json_that_merges_into_nonsense_counts_as_a_conflict(self) -> None:
        self.install()
        text = json.dumps(SETTINGS, indent=2)
        (self.live / ".claude/settings.json").write_text(text.replace('"a": 1,', '"a": 1'))
        self.commit({".claude/settings.json": text.replace('"f": 6', '"f": 7')})
        self.assertIn("conflicted", self.run_pass().notes[0])
        self.assertEqual(json.loads((self.home / ".claude/settings.json").read_text()), {**SETTINGS, "f": 7})

    def replace(self, rel: str, text: str) -> None:
        temp = self.home / "saving"
        temp.write_text(text)
        temp.replace(self.home / rel)

    def test_edit_saved_over_the_link_is_kept_and_merged(self) -> None:
        self.install()
        self.replace(".tmux.conf", "ONE\ntwo\nthree\nfour\nfive\n")
        self.assertEqual(self.run_pass().notes, [".tmux.conf: kept your edit and restored its link"])
        self.assertEqual(os.readlink(self.home / ".tmux.conf"), str(self.live / ".tmux.conf"))
        self.assertEqual((self.home / ".tmux.conf").read_text(), "ONE\ntwo\nthree\nfour\nfive\n")
        self.replace(".tmux.conf", "ONE\nTWO\nthree\nfour\nfive\n")
        self.commit({".tmux.conf": "one\ntwo\nthree\nfour\nFIVE\n"})
        self.run_pass()
        self.assertEqual((self.home / ".tmux.conf").read_text(), "ONE\nTWO\nthree\nfour\nFIVE\n")

    def mode(self, rel: str) -> int:
        return (self.home / rel).stat().st_mode & 0o777

    def test_private_file_stays_private_when_adopted_and_merged(self) -> None:
        self.install()
        self.assertEqual(self.mode(".tmux.conf"), 0o644)
        self.replace(".tmux.conf", "ONE\ntwo\nthree\nfour\nfive\n")
        (self.home / ".tmux.conf").chmod(0o600)
        self.run_pass()
        self.assertEqual(self.mode(".tmux.conf"), 0o600)
        self.commit({".tmux.conf": "one\ntwo\nthree\nfour\nFIVE\n"})
        self.assertEqual(self.run_pass().notes, [".tmux.conf: merged with your local edits"])
        self.assertEqual(self.mode(".tmux.conf"), 0o600)
        self.commit({".tmux.conf": "theirs\n"})
        saved = Path(self.run_pass().notes[0].split("saved in ")[1])
        self.assertEqual((self.mode(".tmux.conf"), saved.stat().st_mode & 0o777), (0o600, 0o600))

    def test_private_file_stays_private_through_install(self) -> None:
        (self.checkout / "home/.tmux.conf").chmod(0o600)
        self.install()
        self.assertEqual(self.mode(".tmux.conf"), 0o600)

    def test_new_version_has_no_more_readers_than_the_old_copy(self) -> None:
        for git_mode, local, want in (
            ("100755", 0o600, 0o700), ("100755", 0o640, 0o750), ("100755", 0o644, 0o755),
            ("100644", 0o700, 0o600), ("100644", 0o750, 0o640), ("100644", 0o755, 0o644),
        ):
            got = am._as_private_as(am.Entry(git_mode, b""), am.Entry("100644", b"", local)).perm
            self.assertEqual(oct(got), oct(want), (git_mode, oct(local)))

    def test_undo_gives_no_more_readers_than_the_file_had_or_has(self) -> None:
        self.install()
        path = self.live / ".tmux.conf"
        for was, now, want in ((0o600, 0o644, 0o600), (0o644, 0o600, 0o600), (0o640, 0o644, 0o640), (0o644, 0o644, 0o644)):
            with self.subTest(was=oct(was), now=oct(now)):
                path.write_text("private\n")
                path.chmod(was)
                self.failed_pass({".tmux.conf": None})
                path.write_text("other\n")
                path.chmod(now)
                self.revert()
                self.run_pass()
                self.assertEqual((path.read_text(), oct(self.mode(".tmux.conf"))), ("private\n", oct(want)))

    def test_undo_that_merges_keeps_the_recorded_privacy(self) -> None:
        self.install()
        path = self.live / ".tmux.conf"
        path.write_text(self.TEXT.replace("one", "secret"))
        path.chmod(0o600)
        self.failed_pass({".tmux.conf": self.TEXT.replace("three", "THREE")})
        path.write_text(path.read_text().replace("five", "FIVE"))
        path.chmod(0o644)
        self.revert()
        self.run_pass()
        self.assertEqual(path.read_text(), "secret\ntwo\nthree\nfour\nFIVE\n")
        self.assertEqual(oct(self.mode(".tmux.conf")), oct(0o600))

    def test_sandbox_placeholder_over_a_link_is_not_an_edit(self) -> None:
        self.install()
        self.replace(".tmux.conf", "")
        (self.home / ".tmux.conf").chmod(0o444)
        self.run_pass()
        self.assertEqual((self.home / ".tmux.conf").read_text(), "one\ntwo\nthree\nfour\nfive\n")

    def test_edit_reached_through_a_linked_folder_is_not_adopted(self) -> None:
        self.install()
        other = self.dir / "other"
        other.mkdir()
        (other / "t.json").write_text("foreign")
        shutil.rmtree(self.home / ".claude/themes")
        (self.home / ".claude/themes").symlink_to(other)
        self.run_pass()
        self.assertEqual((self.home / ".claude/themes/t.json").read_text(), "{}")
        self.assertEqual((other / "t.json").read_text(), "foreign")

    def test_nothing_is_changed_through_a_linked_folder(self) -> None:
        self.install()
        (self.home / ".claude/state").write_text("precious")
        other = self.dir / "other"
        (self.live / ".claude").rename(other)
        (self.live / ".claude").symlink_to(other)
        self.commit({".claude/CLAUDE.md": None})
        self.assertEqual(self.run_pass().notes, ["~/.claude: not linked, because a folder with files in it is there"])
        self.assertEqual((other / "CLAUDE.md").read_text(), "rules\n")
        self.assertEqual((self.home / ".claude/state").read_text(), "precious")
        self.commit({".claude/settings.json": "{}"})
        self.run_pass()
        self.assertEqual(json.loads((other / "settings.json").read_text()), SETTINGS)
        self.assertEqual((self.home / ".claude/settings.json").read_text(), "{}")

    def test_planted_backup_links_cannot_redirect_a_save_into_the_live_folder(self) -> None:
        self.install()
        evil = self.home / "evil.md"
        evil.write_text("EVIL")
        stamp = "20270101-000000"
        planted = self.home / ".dotfiles-backup" / stamp
        planted.mkdir(parents=True)
        (planted / ".config").symlink_to(self.live / ".claude")
        self.commit({".config/CLAUDE.md": "managed\n"})
        (self.home / ".config/CLAUDE.md").symlink_to(evil)
        with mock.patch.object(am, "datetime") as clock:
            clock.now.return_value.strftime.return_value = stamp
            note = self.run_pass().notes[0]
        self.assertEqual((self.home / ".claude/CLAUDE.md").read_text(), "rules\n")
        self.assertFalse((self.live / ".claude/CLAUDE.md").is_symlink())
        self.assertTrue(Path(note.split("moved to ")[1]).is_relative_to(self.cfg.base))

    def test_a_save_never_goes_through_a_link_saved_earlier(self) -> None:
        backup, victim = self.dir / "backup", self.dir / "victim"
        victim.mkdir()
        backup.mkdir()
        (backup / "a").symlink_to(victim)
        self.assertEqual(am._save_path(backup, "a/b"), self.dir / "backup-2/a/b")
        self.assertEqual(am._save_path(backup, "a"), self.dir / "backup-3/a")
        self.assertEqual(am._save_path(backup, "c"), backup / "c")
        self.assertEqual(list(victim.iterdir()), [])

    def test_status_is_not_written_through_a_linked_folder(self) -> None:
        self.install()
        self.cfg.status.parent.parent.mkdir(parents=True)
        self.cfg.status.parent.symlink_to(self.live / ".claude")
        with mock.patch("builtins.print") as printed:
            am.write_status(self.cfg, error="boom")
        self.assertIn("no status written", printed.call_args.args[0])
        self.assertFalse((self.live / ".claude/status.json").exists())

    def test_side_branch_of_a_merge_cannot_undo_what_is_live(self) -> None:
        self.git("checkout", "-qb", "fix")
        fixed = self.commit({".claude/CLAUDE.md": "rules\nsecurity fix\n"})
        self.git("checkout", "-q", "main")
        self.git("merge", "-q", "--ff-only", "fix")
        shutil.rmtree(self.checkout)
        shutil.copytree(self.up, self.checkout, symlinks=True)
        self.install()
        self.git("reset", "-q", "--hard", self.first)
        self.commit({".claude/themes/t.json": "[]"})
        self.git("merge", "-q", "--no-ff", "-m", "m", "fix")
        with self.assertRaisesRegex(am.ApplyError, f"{fixed[:12]} is not on the main line of main"):
            self.run_pass()
        self.assertEqual((self.home / ".claude/CLAUDE.md").read_text(), "rules\nsecurity fix\n")

    # Executable bit
    def test_merge_keeps_a_locally_changed_executable_bit(self) -> None:
        self.install()
        (self.live / ".tmux.conf").chmod(0o755)
        self.commit({".tmux.conf": "one\ntwo\nthree\nfour\nFIVE\n"})
        self.assertEqual(self.run_pass().notes, [".tmux.conf: merged with your local edits"])
        self.assertEqual((self.mode(".tmux.conf"), (self.home / ".tmux.conf").read_text()), (0o755, "one\ntwo\nthree\nfour\nFIVE\n"))

    def test_merge_takes_an_upstream_executable_bit_and_keeps_the_local_text(self) -> None:
        self.install()
        (self.live / ".tmux.conf").write_text("ONE\ntwo\nthree\nfour\nfive\n")
        (self.up / "home/.tmux.conf").chmod(0o755)
        self.commit({})
        self.run_pass()
        self.assertEqual((self.mode(".tmux.conf"), (self.home / ".tmux.conf").read_text()), (0o755, "ONE\ntwo\nthree\nfour\nfive\n"))

    def test_merge_mode_is_three_way(self) -> None:
        for base, new, local, want in (
            ("100644", "100644", "100644", "100644"), ("100644", "100644", "100755", "100755"),
            ("100644", "100755", "100644", "100755"), ("100644", "100755", "100755", "100755"),
            ("100755", "100755", "100644", "100644"), ("100755", "100644", "100755", "100644"),
        ):
            self.cfg.base.mkdir(parents=True, exist_ok=True)
            self.git("init", "-q", "--bare", str(self.cfg.base / "dotfiles.git"))
            got = am._merge(self.cfg, am.Entry(base, b"a\n"), am.Entry(new, b"a\n"), am.Entry(local, b"a\n"), "f")
            self.assertEqual(got, am.Entry(want, b"a\n"), (base, new, local))

    # A pass that stops part way
    TEXT = "one\ntwo\nthree\nfour\nfive\n"
    UNIT = ".config/systemd/user/apply-merged.timer"

    def failed_pass(self, files: dict[str, str | None]) -> None:
        """Commit ``files`` (with a unit change) and fail after the live tree was written."""

        def broken(*_args: str) -> None:
            raise am.ApplyError("daemon-reload failed")

        self.commit({**files, self.UNIT: "[Timer]\nOnBootSec=1\n"})
        with self.assertRaisesRegex(am.ApplyError, "daemon-reload failed"):
            am.run_pass(self.cfg, self.approve, reload=broken)
        self.calls.clear()

    def revert(self) -> str:
        self.git("revert", "--no-edit", "HEAD")
        return self.git("rev-parse", "HEAD")

    def test_reverted_change_of_a_failed_pass_does_not_stay(self) -> None:
        self.install()
        self.failed_pass({".tmux.conf": "bad\n", ".newrc": "new\n", ".claude/CLAUDE.md": None})
        self.assertEqual((self.home / ".tmux.conf").read_text(), "bad\n")
        sha = self.revert()
        out = self.run_pass()
        self.assertEqual((out.applied, out.notes), (sha, []))
        self.assertEqual((self.home / ".tmux.conf").read_text(), self.TEXT)
        self.assertEqual((self.home / ".claude/CLAUDE.md").read_text(), "rules\n")
        self.assertFalse((self.live / ".newrc").exists())
        self.assertFalse((self.home / ".newrc").is_symlink())
        self.assertEqual((self.home / self.UNIT).read_text(), "[Timer]\n")
        self.assertEqual(self.calls, [("daemon-reload",)])

    def test_reverting_a_failed_pass_keeps_the_edit_it_had_merged(self) -> None:
        self.install()
        (self.live / ".tmux.conf").write_text("ONE\ntwo\nthree\nfour\nfive\n")
        (self.live / ".tmux.conf").chmod(0o600)
        self.failed_pass({".tmux.conf": "one\ntwo\nthree\nfour\nFIVE\n"})
        self.revert()
        self.run_pass()
        self.assertEqual((self.home / ".tmux.conf").read_text(), "ONE\ntwo\nthree\nfour\nfive\n")
        self.assertEqual(self.mode(".tmux.conf"), 0o600)

    def test_reverting_a_failed_pass_brings_back_the_edit_that_conflicted(self) -> None:
        self.install()
        (self.live / ".tmux.conf").write_text("mine\n")
        self.failed_pass({".tmux.conf": "theirs\n"})
        self.revert()
        self.assertEqual(self.run_pass().notes, [])
        self.assertEqual((self.home / ".tmux.conf").read_text(), "mine\n")

    def test_edit_made_after_a_failed_pass_survives_the_revert(self) -> None:
        self.install()
        self.failed_pass({".tmux.conf": "one\ntwo\nthree\nfour\nFIVE\n"})
        self.replace(".tmux.conf", "ONE\ntwo\nthree\nfour\nFIVE\n")
        self.revert()
        self.run_pass()
        self.assertEqual((self.home / ".tmux.conf").read_text(), "ONE\ntwo\nthree\nfour\nfive\n")

    def test_edit_that_cannot_be_separated_from_a_failed_pass_is_saved(self) -> None:
        self.install()
        self.failed_pass({".tmux.conf": "theirs\n"})
        (self.live / ".tmux.conf").write_text("mine\n")
        self.revert()
        note = self.run_pass().notes[0]
        self.assertEqual((self.home / ".tmux.conf").read_text(), self.TEXT)
        self.assertEqual(Path(note.split("saved in ")[1]).read_text(), "mine\n")

    def test_file_deleted_after_a_failed_pass_stays_deleted(self) -> None:
        self.install()
        self.failed_pass({".tmux.conf": "bad\n"})
        (self.live / ".tmux.conf").unlink()
        self.revert()
        self.run_pass()
        self.assertFalse((self.home / ".tmux.conf").exists())

    def test_later_change_after_a_failed_pass_is_not_merged_with_it(self) -> None:
        self.install()
        self.failed_pass({".tmux.conf": "ONE\ntwo\nthree\nfour\nfive\n"})
        self.commit({".tmux.conf": "one\ntwo\nthree\nfour\nFIVE\n"})
        self.assertEqual(self.run_pass().notes, [])
        self.assertEqual((self.home / ".tmux.conf").read_text(), "one\ntwo\nthree\nfour\nFIVE\n")

    def test_failed_pass_is_finished_by_the_next_one(self) -> None:
        self.install()
        (self.live / ".tmux.conf").write_text("ONE\ntwo\nthree\nfour\nfive\n")
        self.failed_pass({".tmux.conf": "one\ntwo\nthree\nfour\nFIVE\n", ".newrc": "new\n"})
        self.assertEqual(self.run_pass().notes, [".tmux.conf: merged with your local edits"])
        self.assertEqual((self.home / ".tmux.conf").read_text(), "ONE\ntwo\nthree\nfour\nFIVE\n")
        self.assertEqual((self.home / ".newrc").read_text(), "new\n")
        self.assertEqual(self.calls, [("daemon-reload",)])

    def test_stop_between_two_writes_is_undone_after_a_revert(self) -> None:
        self.install()
        self.commit({".claude/CLAUDE.md": "bad\n", ".tmux.conf": "bad\n"})
        write = am._write

        def fails_on_tmux(path: Path, entry: Any) -> None:
            if path == self.live / ".tmux.conf":
                raise OSError("disk full")
            write(path, entry)

        with mock.patch.object(am, "_write", fails_on_tmux), self.assertRaisesRegex(OSError, "disk full"):
            self.run_pass()
        self.assertEqual((self.home / ".claude/CLAUDE.md").read_text(), "bad\n")
        self.revert()
        self.assertEqual(self.run_pass().notes, [])
        self.assertEqual((self.home / ".claude/CLAUDE.md").read_text(), "rules\n")
        self.assertEqual((self.home / ".tmux.conf").read_text(), self.TEXT)

    def test_record_left_by_a_finished_pass_is_ignored(self) -> None:
        self.install()
        sha = self.commit({".tmux.conf": "new\n"})
        with mock.patch.object(am.Path, "unlink", autospec=True, side_effect=lambda path, **_: None):
            self.run_pass()
        self.assertEqual(self.run_pass().applied, sha)
        self.assertEqual((self.home / ".tmux.conf").read_text(), "new\n")

    def test_retried_install_does_not_call_a_half_applied_change_an_edit(self) -> None:
        def broken(*_args: str) -> None:
            raise am.ApplyError("daemon-reload failed")

        self.commit({".tmux.conf": "bad\n", self.UNIT: "[Timer]\nOnBootSec=1\n"})
        with self.assertRaisesRegex(am.ApplyError, "daemon-reload failed"):
            am.install(self.cfg, self.checkout, self.approve, broken, self.confirm)
        self.revert()
        self.install()
        self.assertIn("No local edits.", self.shown[1])
        self.assertEqual((self.home / ".tmux.conf").read_text(), self.TEXT)

    def half_installed(self) -> None:
        """An install wrote a change and stopped at the reload; then the change was reverted."""

        def broken(*_args: str) -> None:
            raise am.ApplyError("daemon-reload failed")

        self.commit({".tmux.conf": "bad\n", "new.sh": "x\n", self.UNIT: "[Timer]\nOnBootSec=1\n"})
        with self.assertRaisesRegex(am.ApplyError, "daemon-reload failed"):
            am.install(self.cfg, self.checkout, self.approve, broken, self.confirm)
        self.revert()

    def everything(self) -> dict[str, bytes | str]:
        """Every file and link in ~, the job's own folder and its backups included."""
        paths = [path for path in self.home.rglob("*") if path.is_symlink() or path.is_file()]
        return {str(path): os.readlink(path) if path.is_symlink() else path.read_bytes() for path in paths}

    def test_declining_with_a_conflicting_edit_saves_nothing_and_accepting_saves_it_once(self) -> None:
        self.half_installed()
        (self.live / ".tmux.conf").write_text("mine\n")
        before = self.everything()
        self.answer = False
        for _ in range(2):
            with self.assertRaisesRegex(am.ApplyError, "not confirmed, so nothing was changed"):
                self.install()
            self.assertEqual(self.everything(), before)

        self.answer = True
        notes = self.install().notes
        self.assertEqual((self.home / ".tmux.conf").read_text(), self.TEXT)
        [note] = [note for note in notes if note.startswith(".tmux.conf")]
        saved = [path for path in (self.cfg.base / "backup").rglob(".tmux.conf") if str(path) in note]
        self.assertEqual([path.read_text() for path in saved], ["mine\n"])

    def test_undo_stopped_before_it_removed_a_link_is_finished_later(self) -> None:
        self.install()
        self.failed_pass({".newrc": "x\n"})
        self.revert()
        with mock.patch.object(am, "unlink_removed", side_effect=InterruptedError), self.assertRaises(InterruptedError):
            self.run_pass()
        self.assertTrue((self.home / ".newrc").is_symlink())
        self.assertFalse((self.live / ".newrc").exists())
        self.run_pass()
        self.assertFalse((self.home / ".newrc").is_symlink())

    # Upstream files for which something of yours is in the way.
    OBSTRUCTED = {".claude/themes/t.json": None, ".claude/themes": "n\n", "l1/new": "n\n", "l2": "n\n", "h1/new": "n\n", "h2": "n\n", "h3": "n\n", "h4": "n\n"}

    def obstruct(self) -> None:
        (self.live / "l1").write_text("mine l1\n")
        (self.live / "l2").mkdir()
        (self.live / "l2/mine").write_text("mine l2\n")
        (self.live / ".claude/themes/mine").write_text("mine themes\n")  # Beside a tracked file.
        (self.home / ".claude/themes/own").write_text("own themes\n")
        (self.home / "h1").write_text("mine h1\n")
        (self.home / "h2").write_text("mine h2\n")
        (self.home / "h2").chmod(0o600)
        (self.home / "h3").symlink_to("elsewhere")
        (self.home / "h4/deep").mkdir(parents=True)
        (self.home / "h4/deep/mine").write_text("mine h4\n")

    def assert_obstructions_back(self) -> None:
        texts = {"l1": "mine l1\n", "l2/mine": "mine l2\n", ".claude/themes/mine": "mine themes\n", ".claude/themes/t.json": "{}"}
        self.assertEqual({rel: (self.live / rel).read_text() for rel in texts}, texts)
        texts = {".claude/themes/own": "own themes\n", ".claude/themes/t.json": "{}", "h1": "mine h1\n", "h2": "mine h2\n", "h4/deep/mine": "mine h4\n"}
        self.assertEqual({rel: (self.home / rel).read_text() for rel in texts}, texts)
        self.assertFalse((self.home / "h2").is_symlink())
        self.assertEqual(oct((self.home / "h2").stat().st_mode & 0o777), oct(0o600))
        self.assertEqual(os.readlink(self.home / "h3"), "elsewhere")

    def test_undo_puts_back_what_was_moved_out_of_the_way(self) -> None:
        self.install()
        self.obstruct()
        self.failed_pass(self.OBSTRUCTED)
        self.assertEqual((self.home / "h2").read_text(), "n\n")
        self.revert()
        self.assertEqual(self.run_pass().notes, [])
        self.assert_obstructions_back()

    def test_retry_that_still_moves_a_file_away_says_so_and_keeps_one_copy(self) -> None:
        self.install()
        (self.home / "h2").write_text("mine\n")
        self.failed_pass({"h2": "n\n"})
        [note] = self.run_pass().notes
        [saved] = (self.cfg.base / "backup").rglob("h2")
        self.assertEqual((note, saved.read_text()), (f"~/h2: moved to {saved}", "mine\n"))
        self.assertEqual((self.home / "h2").read_text(), "n\n")

    def test_your_file_is_not_taken_for_an_edit_of_one_that_was_never_linked(self) -> None:
        self.install()
        (self.home / "h2").write_text("mine\n")
        self.commit({"h2": "n\n"})
        with mock.patch.object(am, "link_home", side_effect=InterruptedError), self.assertRaises(InterruptedError):
            self.run_pass()
        self.revert()
        self.assertEqual(self.run_pass().notes, [])
        self.assertFalse((self.home / "h2").is_symlink())
        self.assertEqual((self.home / "h2").read_text(), "mine\n")
        self.assertFalse((self.live / "h2").exists())

    def test_undo_does_not_overwrite_what_took_the_place_since(self) -> None:
        self.install()
        (self.live / "l1").write_text("mine\n")
        self.failed_pass({"l1/new": "n\n"})
        (self.live / "l1/later").write_text("later\n")
        self.revert()
        [note] = self.run_pass().notes
        [saved] = [path for path in (self.cfg.base / "backup").rglob("l1") if path.is_file()]
        self.assertEqual(note, f"l1: something else is there now; what a stopped update moved away is in {saved}")
        self.assertEqual((saved.read_text(), (self.live / "l1/later").read_text()), ("mine\n", "later\n"))

    def occupied(self) -> list[str]:
        """Revert a failed pass whose undo cannot put two files back. Returns their notes' starts."""
        self.install()
        (self.live / "l1").write_text("mine\n")
        (self.home / "h1").write_text("mine\n")
        self.failed_pass({"l1/new": "n\n", "h1/new": "n\n"})
        (self.live / "l1/later").write_text("later\n")
        (self.home / "h1/later").write_text("later\n")
        self.revert()
        return ["l1: something else is there now", "~/h1: something else is there now"]

    def assert_says_where(self, notes: list[str], starts: list[str]) -> None:
        self.assertEqual([note.split(";")[0] for note in notes if "something else" in note], starts)
        for note in notes:
            if "something else" in note:
                self.assertEqual(Path(note.split(" is in ")[1]).read_text(), "mine\n")

    def test_notes_of_an_undo_survive_failures_until_they_are_reported(self) -> None:
        starts = self.occupied()
        for _ in range(2):
            with self.assertRaisesRegex(am.ApplyError, "daemon-reload failed"):
                am.run_pass(self.cfg, self.approve, reload=self.broken_reload)
        self.assert_says_where(self.run_pass().notes, starts)
        self.assertEqual(self.run_pass().notes, [])

    def test_notes_of_an_undo_survive_a_stop_at_any_change(self) -> None:
        for first in range(1, 60):
            with self.subTest(first=first):
                self.setUp()
                starts = self.occupied()
                if not self.stop_at(first):
                    break
                self.assert_says_where(self.run_pass().notes, starts)
        self.assertGreater(first, 5)
        self.assertLess(first, 59)

    def test_note_of_an_adopted_edit_survives_a_failure(self) -> None:
        self.install()
        (self.home / ".tmux.conf").unlink()
        (self.home / ".tmux.conf").write_text("mine\n")
        self.failed_pass({"x": "n\n"})
        self.assertEqual(self.run_pass().notes, [".tmux.conf: kept your edit and restored its link"])
        self.assertEqual(self.run_pass().notes, [])

    def test_notes_of_a_retried_install_survive_another_failure(self) -> None:
        (self.home / "h1").write_text("mine\n")
        self.commit({"h1/new": "n\n", self.UNIT: "[Timer]\nOnBootSec=1\n"})
        with self.assertRaisesRegex(am.ApplyError, "daemon-reload failed"):
            am.install(self.cfg, self.checkout, self.approve, self.broken_reload, self.confirm)
        (self.home / "h1/later").write_text("later\n")
        self.revert()
        with self.assertRaisesRegex(am.ApplyError, "daemon-reload failed"):
            am.install(self.cfg, self.checkout, self.approve, self.broken_reload, self.confirm)
        self.assert_says_where(self.install().notes, ["~/h1: something else is there now"])
        self.assertEqual(self.run_pass().notes, [])

    def test_notes_are_kept_until_the_status_is_written(self) -> None:
        self.install()
        (self.home / "h2").write_text("mine\n")
        self.commit({"h2": "n\n"})
        real = am.run_pass
        run = mock.patch.object(am, "run_pass", lambda cfg: real(cfg, self.approve, reload=self.systemctl))
        with run, mock.patch.object(am, "Config", return_value=self.cfg), mock.patch.object(am.sys, "argv", ["apply-merged"]), mock.patch("builtins.print"):
            with mock.patch.object(am, "write_status", side_effect=OSError("disk full")):
                self.assertEqual(am.main(), 1)
            self.assertEqual(am.main(), 0)
            [note] = json.loads(self.cfg.status.read_text())["notes"]
            self.assertEqual(note.split(" to ")[0], "~/h2: moved")
            self.assertEqual(Path(note.split(" to ")[1]).read_text(), "mine\n")
            self.assertEqual(am.main(), 0)
            self.assertEqual(json.loads(self.cfg.status.read_text())["notes"], [])

    def test_reporting_happens_before_another_pass_can_start(self) -> None:
        self.install()
        out = am.Outcome(self.first)
        results = {"done": lambda *_: out, "failed": mock.Mock(side_effect=am.ApplyError("no"))}
        cases = [("run", "done", ["write_status", "reported"]), ("install", "done", ["write_status", "reported"]), ("run", "failed", ["write_status"]), ("install", "failed", ["write_status"])]
        for command, result, expected in cases:
            with self.subTest(command=command, result=result), contextlib.ExitStack() as stack:
                locked: list[str] = []

                def spy(name: str) -> Any:
                    def call(*_args: Any, **_kwargs: Any) -> None:
                        with (self.cfg.base / "lock").open("w") as lock, self.assertRaises(BlockingIOError):
                            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                        locked.append(name)

                    return call

                for name in ("write_status", "reported"):
                    stack.enter_context(mock.patch.object(am, name, spy(name)))
                for name in ("run_pass", "install"):
                    stack.enter_context(mock.patch.object(am, name, results[result]))
                stack.enter_context(mock.patch.object(am, "Config", return_value=self.cfg))
                stack.enter_context(mock.patch.object(am.sys, "argv", ["apply-merged", command]))
                stack.enter_context(mock.patch("builtins.print"))
                self.assertEqual(am.main(), 0 if result == "done" else 1)
                self.assertEqual(locked, expected)

    def test_undo_puts_nothing_back_through_a_planted_link(self) -> None:
        self.install()
        (self.home / "d").mkdir()
        (self.home / "d/f").write_text("mine\n")
        self.failed_pass({"d/f": "n\n"})
        (self.home / "d/f").unlink()
        (self.home / "d").rmdir()
        (self.dir / "outside/f/empty").mkdir(parents=True)
        (self.home / "d").symlink_to(self.dir / "outside")
        self.revert()
        [note] = self.run_pass().notes
        self.assertIn("~/d/f: something else is there now", note)
        self.assertEqual(list((self.dir / "outside").rglob("*")), [self.dir / "outside/f", self.dir / "outside/f/empty"])

    def redirect(self, folder: Path) -> tuple[Path, dict[str, bytes]]:
        """Replace ``folder`` with a link to unrelated files that have the live files' names."""
        outside = self.dir / "outside"
        package = outside / self.live.relative_to(folder)
        (package / "d").mkdir(parents=True)
        for rel in ("newrc", ".tmux.conf", "d/own"):
            (package / rel).write_text("unrelated\n")
        folder.rename(self.dir / "real")
        folder.symlink_to(outside)
        return outside, self.contents(outside)

    def contents(self, folder: Path) -> dict[str, bytes]:
        return {str(path): path.read_bytes() for path in folder.rglob("*") if path.is_file()}

    def live_folders(self) -> list[Path]:
        return [self.live, self.cfg.live, self.home / ".local/share", self.home / ".local"]

    def test_nothing_is_changed_through_a_link_in_place_of_the_live_tree(self) -> None:
        for number in range(4):
            for unfinished in (True, False):
                with self.subTest(number=number, unfinished=unfinished):
                    self.setUp()
                    self.install()
                    (self.live / "d").write_text("mine\n")
                    if unfinished:
                        self.failed_pass({"newrc": "new\n", ".tmux.conf": "x\n", "d/f": "n\n"})
                        self.revert()
                    else:
                        self.commit({"newrc": "new\n", ".tmux.conf": "x\n"})
                    folder = self.live_folders()[number]
                    outside, before = self.redirect(folder)
                    with self.assertRaisesRegex(am.ApplyError, f"^{re.escape(str(folder))} is not a real folder, so nothing was changed"):
                        self.run_pass()
                    self.assertEqual(self.contents(outside), before)
                    # Nothing was forgotten: with the real folder back, the pass does its work.
                    folder.unlink()
                    (self.dir / "real").rename(folder)
                    self.run_pass()
                    self.assertEqual((self.live / "newrc").exists(), not unfinished)
                    self.assertEqual((self.live / "d").read_text(), "mine\n")

    def test_retried_install_does_not_go_through_a_link_in_place_of_the_live_tree(self) -> None:
        for number in range(4):
            with self.subTest(number=number):
                self.setUp()
                self.half_installed()
                folder = self.live_folders()[number]
                outside, before = self.redirect(folder)
                with self.assertRaisesRegex(am.ApplyError, f"^{re.escape(str(folder))} is not a real folder, so nothing was changed"):
                    self.install()
                self.assertEqual(self.contents(outside), before)

    def test_first_install_refuses_a_linked_parent_but_moves_a_linked_live_folder_away(self) -> None:
        for number, refused in ((2, True), (1, False)):
            with self.subTest(refused=refused):
                self.setUp()
                self.live.mkdir(parents=True)
                folder = self.live_folders()[number]
                outside, before = self.redirect(folder)
                if refused:
                    with self.assertRaisesRegex(am.ApplyError, f"^{re.escape(str(folder))} is not a real folder"):
                        self.install()
                else:
                    self.install()
                    self.assertFalse(self.cfg.live.is_symlink())
                    self.assertEqual((self.live / ".tmux.conf").read_text(), "one\ntwo\nthree\nfour\nfive\n")
                self.assertEqual(self.contents(outside), before)

    def test_no_link_is_removed_through_a_planted_link(self) -> None:
        for undone in (False, True):
            with self.subTest(undone=undone):
                self.setUp()
                self.install()
                if undone:
                    self.failed_pass({"d/f": "n\n"})
                else:
                    self.commit({"d/f": "n\n"})
                    self.run_pass()
                (self.home / "d/f").unlink()
                (self.home / "d").rmdir()
                (self.dir / "outside").mkdir()
                (self.dir / "outside/f").symlink_to(self.live / "d/f")
                (self.home / "d").symlink_to(self.dir / "outside")
                self.revert()
                self.run_pass()
                self.assertFalse((self.live / "d/f").exists())
                self.assertTrue((self.dir / "outside/f").is_symlink())

    def test_removing_a_file_leaves_folders_behind_a_planted_link_alone(self) -> None:
        self.commit({"d/sub/f": "n\n"})
        self.install()
        (self.live / "d/sub/f").unlink()
        (self.live / "d/sub").rmdir()
        (self.live / "d").rmdir()
        (self.dir / "outside/sub").mkdir(parents=True)
        (self.live / "d").symlink_to(self.dir / "outside")
        sha = self.commit({"d/sub/f": None})
        self.assertEqual(self.run_pass().applied, sha)
        self.assertTrue((self.dir / "outside/sub").is_dir())

    def test_install_moves_a_linked_folder_away_when_the_checkout_is_behind_it(self) -> None:
        self.commit({"d/f": "x"})
        base = self.commit({"d/f": None})
        (self.checkout / ".git/refs/heads/main").write_text(base + "\n")
        for text in (str(self.checkout / "home/d/f"), "../checkout/home/d/f"):
            with self.subTest(text=text):
                shutil.rmtree(self.dir / "outside", ignore_errors=True)
                (self.dir / "outside").mkdir()
                (self.dir / "outside/f").symlink_to(text)
                (self.home / "d").symlink_to(self.dir / "outside")
                [note] = self.install().notes
                self.assertFalse(os.path.lexists(self.home / "d"))
                saved = Path(note.removeprefix("~/d: moved to "))
                self.assertEqual(os.readlink(saved), str(self.dir / "outside"))
                self.assertEqual(os.readlink(self.dir / "outside/f"), text)
                (self.cfg.base / "state.json").unlink()

    def test_a_link_inside_the_checkout_does_not_make_another_place_count_as_it(self) -> None:
        for linked_home in (False, True):
            with self.subTest(linked_home=linked_home):
                self.setUp()
                self.commit({"d/f": "x"})
                self.commit({"d/f": None})
                self.half_installed()
                elsewhere = self.dir / "elsewhere"
                elsewhere.mkdir()
                (elsewhere / "f").write_text("unrelated\n")
                (self.checkout / "home/d").symlink_to(elsewhere)
                folder = self.dir / "folder" if linked_home else self.home / "d"
                folder.mkdir()
                (folder / "f").symlink_to(elsewhere / "f")
                if linked_home:
                    (self.home / "d").symlink_to(folder)
                self.install()
                self.assertEqual((self.home / "d").is_symlink(), linked_home)
                self.assertEqual(os.readlink(self.home / "d/f"), str(elsewhere / "f"))

    def test_install_backs_up_a_link_that_does_not_really_lead_to_the_checkout(self) -> None:
        # As text, the first names the checkout and the second does not. On disk it is reversed.
        for text, way, ours in (("way/../../checkout/home/.tmux.conf", "a/b/c", False), ("way/../checkout/home/.tmux.conf", "a", True)):
            with self.subTest(text=text):
                self.setUp()
                (self.dir / way).mkdir(parents=True)
                (self.home / "way").symlink_to(self.dir / way)
                (self.home / ".tmux.conf").unlink()
                (self.home / ".tmux.conf").symlink_to(text)
                notes = self.install().notes
                self.assertEqual(os.readlink(self.home / ".tmux.conf"), str(self.live / ".tmux.conf"))
                self.assertEqual(len(notes), 0 if ours else 1)
                if not ours:
                    self.assertEqual(os.readlink(notes[0].removeprefix("~/.tmux.conf: moved to ")), text)

    def test_no_detour_keeps_a_path_going_through_the_checkout(self) -> None:
        for goal in ("checkout/home/alias/f", "checkout/home/other", "hop", "hops/f"):
            for linked_home in (False, True):
                with self.subTest(goal=goal, linked_home=linked_home):
                    self.setUp()
                    inside = self.checkout / "home"
                    self.commit({"d/f": "x"})
                    self.commit({"d/f": None})
                    self.half_installed()
                    (inside / "d").mkdir(exist_ok=True)
                    (inside / "d/f").write_text("agent\n")
                    (inside / "other").write_text("agent\n")
                    (inside / "alias").symlink_to("d")
                    (self.dir / "hop").symlink_to(inside / "d/f")
                    (self.dir / "hops").symlink_to(inside / "d")
                    folder = self.dir / "folder" if linked_home else self.home / "d"
                    folder.mkdir()
                    (folder / "f").symlink_to(self.dir / goal)
                    if linked_home:
                        (self.home / "d").symlink_to(folder)
                    moved = "d" if linked_home else "d/f"
                    was = os.readlink(self.home / moved)
                    [note] = [note for note in self.install().notes if note.startswith("~/d")]
                    self.assertFalse(os.path.lexists(self.home / "d/f"))
                    if goal == "hops/f" and not linked_home:  # Exactly its own file there.
                        self.assertEqual(note, "~/d/f: removed its link to the checkout, because it is not a live file")
                    else:
                        self.assertEqual(os.readlink(note.removeprefix(f"~/{moved}: moved to ")), was)
                    self.assertEqual((folder / "f").is_symlink(), linked_home)

    def test_path_inside(self) -> None:
        root, out = self.dir / "c/home", self.dir / "o"
        for folder in (root / "real", out, self.dir / "h/sub"):
            folder.mkdir(parents=True)
        (root / "planted").symlink_to(out)
        (out / "to-c").symlink_to("../c")
        (out / "loop").symlink_to("loop")
        (out / "last").symlink_to(root / "f")
        (self.dir / "h/up").symlink_to(self.dir / "o")
        link = self.dir / "h/sub/link"
        cases = {
            str(root / "f"): "f",
            str(root / "real/../f"): "f",
            str(root / "planted/f"): "planted/f",  # Through the checkout, wherever that leads.
            "../../c/home/f": "f",
            "../up/to-c/home/f": "f",
            str(root): ".",
            str(root / "../other"): "../other",
            str(out / "f"): None,
            str(out / "last"): None,
            str(out / "loop/f"): None,
            str(self.dir / "c/homes/f"): None,
            "f": None,
        }
        for text, expected in cases.items():
            with self.subTest(text=text):
                link.unlink(missing_ok=True)
                link.symlink_to(text)
                self.assertEqual(am._path_inside(link, root), expected)
                self.assertEqual(am._path_inside(link, root, to_end=True), "f" if text == str(out / "last") else expected)

    def test_install_leaves_a_linked_folder_that_only_seems_to_lead_to_the_checkout(self) -> None:
        self.commit({"d/f": "x"})
        base = self.commit({"d/f": None})
        (self.checkout / ".git/refs/heads/main").write_text(base + "\n")
        # Read as text from ~/d, this link names the checkout; followed on disk it does not.
        (self.dir / "other/sub/d").mkdir(parents=True)
        (self.dir / "other/checkout/home/d").mkdir(parents=True)
        (self.dir / "other/checkout/home/d/f").write_text("unrelated\n")
        (self.dir / "other/sub/d/f").symlink_to("../../checkout/home/d/f")
        (self.home / "d").symlink_to(self.dir / "other/sub/d")
        self.assertEqual(self.install().notes, [])
        self.assertEqual(os.readlink(self.home / "d"), str(self.dir / "other/sub/d"))
        self.assertEqual((self.home / "d/f").read_text(), "unrelated\n")

    def test_retried_install_puts_back_what_was_moved_and_declining_changes_nothing(self) -> None:
        def broken(*_args: str) -> None:
            raise am.ApplyError("daemon-reload failed")

        (self.checkout / "home/l1").write_text("mine l1\n")
        (self.home / "h2").write_text("mine h2\n")
        self.commit({"l1/new": "n\n", "h2": "n\n", self.UNIT: "[Timer]\nOnBootSec=1\n"})
        with self.assertRaisesRegex(am.ApplyError, "daemon-reload failed"):
            am.install(self.cfg, self.checkout, self.approve, broken, self.confirm)
        self.revert()
        before = self.everything()
        self.answer = False
        with self.assertRaisesRegex(am.ApplyError, "not confirmed, so nothing was changed"):
            self.install()
        self.assertEqual(self.everything(), before)
        self.assertIn("+mine l1\n", self.shown[-1])
        self.answer = True
        self.install()
        self.assertEqual((self.live / "l1").read_text(), "mine l1\n")
        self.assertEqual((self.home / "l1").read_text(), "mine l1\n")
        self.assertEqual((self.home / "h2").read_text(), "mine h2\n")

    def stop_at(self, step: int) -> bool:
        """Run a pass that is cut off before its ``step``-th change on disk. False if it finished."""
        left = step

        def counted(real: Any) -> Any:
            def change(*args: Any, **kwargs: Any) -> Any:
                nonlocal left
                left -= 1
                if left == 0:
                    raise InterruptedError
                return real(*args, **kwargs)

            return change

        names = [(am, "_write"), (am.shutil, "move"), (am.Path, "unlink"), (am.Path, "symlink_to"), (am.Path, "rmdir")]
        with contextlib.ExitStack() as stack:
            for owner, name in names:
                stack.enter_context(mock.patch.object(owner, name, counted(getattr(owner, name))))
            try:
                self.run_pass()
            except InterruptedError:
                return True
        return False

    def test_a_stop_at_any_change_is_undone_after_a_revert(self) -> None:
        self.install()
        (self.live / ".claude/CLAUDE.md").write_text("rules\nmine\n")
        self.obstruct()
        self.run_pass()  # Links the untracked live files.
        job = str(self.cfg.base)

        def visible() -> dict[str, bytes | str]:
            return {path: held for path, held in self.everything().items() if not path.startswith(job)}

        before = visible()
        change = {".tmux.conf": "bad\n", ".newrc": "x\n", ".claude/themes/t.json": None, self.UNIT: "[Timer]\nOnBootSec=1\n", **self.OBSTRUCTED}
        for first in range(1, 120):
            sha = self.commit(change)
            self.assertTrue(self.stop_at(first))
            if json.loads((self.cfg.base / "state.json").read_text())["applied"] == sha:
                break  # Stopped after it was recorded: finished, but its notes were lost.
            self.revert()
            with self.subTest(first=first):
                self.stop_at(first % 7 + 1)  # The recovery is cut off as well.
                self.run_pass()
                self.assertEqual(visible(), before)
        self.assertGreater(first, 30)
        notes = self.run_pass().notes
        self.assertEqual(sorted(note.split(":")[0] for note in notes), [".claude/themes", "l1", "l2", "~/.claude/themes", "~/h1", "~/h2", "~/h3", "~/h4", "~/l1", "~/l2"])
        self.assertTrue(all(os.path.lexists(note.split("moved to ")[1]) for note in notes), notes)
        self.assertEqual(self.run_pass().notes, [])

    def test_declining_a_retried_install_changes_nothing(self) -> None:
        self.half_installed()
        before = self.everything()
        self.answer = False
        with self.assertRaisesRegex(am.ApplyError, "not confirmed, so nothing was changed"):
            self.install()
        self.assertEqual(self.everything(), before)
        self.assertEqual((self.home / ".tmux.conf").read_text(), "bad\n")
        self.assertEqual((self.home / "new.sh").read_text(), "x\n")

        self.answer = True
        self.install()
        self.assertIn("No local edits.", self.shown[-1])
        self.assertEqual((self.home / ".tmux.conf").read_text(), self.TEXT)
        self.assertFalse((self.home / "new.sh").is_symlink())
        self.assertFalse((self.cfg.base / "journal.json").exists())

    def test_retried_install_keeps_an_edit_made_after_it_stopped(self) -> None:
        self.half_installed()
        (self.live / ".claude/CLAUDE.md").write_text("mine\n")
        self.install()
        self.assertIn("+mine\n", self.shown[-1])
        self.assertNotIn("bad", self.shown[-1])
        self.assertEqual((self.home / ".claude/CLAUDE.md").read_text(), "mine\n")

    def test_reload_that_fails_after_an_undo_is_retried(self) -> None:
        def broken(*_args: str) -> None:
            raise am.ApplyError("daemon-reload failed")

        self.install()
        self.commit({self.UNIT: "[Timer]\nOnBootSec=1\n"})
        for _ in range(2):  # The pass that applies it, then the one that undoes it.
            with self.assertRaisesRegex(am.ApplyError, "daemon-reload failed"):
                am.run_pass(self.cfg, self.approve, reload=broken)
            self.revert() if (self.up / "home" / self.UNIT).read_text() != "[Timer]\n" else None
        self.calls.clear()
        self.run_pass()
        self.assertEqual(self.calls, [("daemon-reload",)])
        self.assertEqual((self.live / self.UNIT).read_text(), "[Timer]\n")
        self.calls.clear()
        self.run_pass()
        self.assertEqual(self.calls, [])

    # Links
    def test_folder_becomes_a_file_and_back(self) -> None:
        self.install()
        self.commit({".claude/themes/t.json": None})
        (self.up / "home/.claude/themes").rmdir() if (self.up / "home/.claude/themes").exists() else None
        self.commit({".claude/themes": "file\n"})
        self.assertEqual(self.run_pass().notes, [])
        self.assertEqual((self.home / ".claude/themes").read_text(), "file\n")
        self.commit({".claude/themes": None})
        self.commit({".claude/themes/n.json": "[]"})
        self.assertEqual(self.run_pass().notes, [])
        self.assertEqual((self.home / ".claude/themes/n.json").read_text(), "[]")

    def test_untracked_files_in_a_folder_that_becomes_a_file_are_saved(self) -> None:
        self.install()
        (self.live / ".claude/themes/mine.json").write_text("mine")
        self.commit({".claude/themes/t.json": None})
        (self.up / "home/.claude/themes").rmdir() if (self.up / "home/.claude/themes").exists() else None
        self.commit({".claude/themes": "file\n"})
        note = self.run_pass().notes[0]
        self.assertEqual((self.home / ".claude/themes").read_text(), "file\n")
        self.assertEqual(Path(note.split("moved to ")[1], "mine.json").read_text(), "mine")

    def test_removed_file_loses_its_link(self) -> None:
        self.install()
        self.commit({".tmux.conf": None})
        self.run_pass()
        self.assertFalse((self.home / ".tmux.conf").is_symlink())

    def test_file_in_the_way_is_moved_not_lost(self) -> None:
        self.install()
        (self.home / ".newrc").write_text("precious\n")
        self.commit({".newrc": "managed\n"})
        note = self.run_pass().notes[0]
        self.assertEqual((self.home / ".newrc").read_text(), "managed\n")
        self.assertEqual(Path(note.split("moved to ")[1]).read_text(), "precious\n")

    def test_planted_link_is_replaced_not_written_through(self) -> None:
        self.install()
        victim = self.dir / "victim"
        victim.write_text("safe\n")
        (self.live / ".tmux.conf").unlink()
        (self.live / ".tmux.conf").symlink_to(victim)
        self.cfg.status.parent.mkdir(parents=True)
        self.cfg.status.symlink_to(victim)
        self.commit({".tmux.conf": "new\n"})
        am.write_status(self.cfg, out=self.run_pass())
        self.assertEqual(victim.read_text(), "safe\n")
        self.assertEqual((self.home / ".tmux.conf").read_text(), "new\n")

    # Status
    def test_status_reports_waiting_and_errors(self) -> None:
        self.install()
        bad = self.commit({".tmux.conf": "x\n"})
        self.refused.add(bad)
        am.write_status(self.cfg, out=self.run_pass())
        status = json.loads(self.cfg.status.read_text())
        self.assertEqual((status["ok"], status["applied"], status["waiting"]), (False, self.first, bad))
        am.write_status(self.cfg, error="boom")
        self.assertEqual(json.loads(self.cfg.status.read_text())["error"], "boom")


if __name__ == "__main__":
    unittest.main()
