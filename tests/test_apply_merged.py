"""Tests for home/.config/systemd/apply-merged.py against real git repos and a fake home."""

import importlib.util
import json
import os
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

    def git(self, *args: str) -> str:
        cmd = ["git", "-C", str(self.up), "-c", "user.name=t", "-c", "user.email=t@t", "-c", "commit.gpgsign=false", "-c", "core.hooksPath=/dev/null", *args]
        return subprocess.run(cmd, check=True, capture_output=True, text=True).stdout.strip()

    def commit(self, files: dict[str, str | None], link: tuple[str, str] | None = None, root: str = "home") -> str:
        for rel, text in files.items():
            path = self.up / root / rel
            if text is None:
                path.unlink()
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

    def install(self) -> Any:
        return am.install(self.cfg, self.checkout, self.approve, self.systemctl)

    def run_pass(self) -> Any:
        return am.run_pass(self.cfg, self.approve, reload=self.systemctl)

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
        self.assertFalse((self.cfg.base / "state.json").exists())
        self.assertNotIn(("enable", "--now", "apply-merged.timer"), self.calls)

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
        for path in ("home/.tmux.conf", "home/.vimrc", "home/.claude/hooks/x.sh", "home/.config/mise/config.toml", am.SELF):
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

    # Links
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
