"""Tests for home/.config/systemd/apply-merged.py against real git repos and a fake home."""

import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from collections.abc import Callable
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
TMUX = "one\ntwo\nthree\nfour\nfive\n"
TIMER = ".config/systemd/user/apply-merged.timer"
KILLED = 77
IS_SANDBOX_RUNNING = am._is_sandbox_running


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
                ".tmux.conf": TMUX,
                ".claude/settings.json": json.dumps(SETTINGS, indent=2),
                ".claude/CLAUDE.md": "rules\n",
                ".claude/themes/t.json": "{}",
                TIMER: "[Timer]\n",
                ".config/systemd/apply-merged.py": "print('v1')\n",
            },
            link=(".codex/AGENTS.md", "../.claude/CLAUDE.md"),
        )
        self.cfg = am.Config(home=self.home, url=str(self.up))
        self.live = self.cfg.root
        self.calls: list[tuple[str, ...]] = []
        self.refused: set[str] = set()
        self.asked: list[str] = []
        self.answer = True
        # Whether a sandboxed command runs, at each look. No test waits for real.
        self.busy: Callable[[], bool] = lambda: False
        for target, name, fake in (
            (am, "_is_sandbox_running", lambda: self.busy()),
            (am.time, "sleep", self.sleep),
            (am.time, "time", lambda: self.now),
            (am.time, "monotonic", lambda: self.now),
        ):
            patch = mock.patch.object(target, name, fake)
            patch.start()
            self.addCleanup(patch.stop)
        self.slept, self.now = 0.0, 1e6

    def sleep(self, seconds: float) -> None:
        self.slept += seconds
        self.now += seconds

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
        self.asked.append(question)
        return self.answer

    def install(self) -> Any:
        return am.install(self.cfg, self.approve, self.systemctl, self.confirm)

    def run_pass(self) -> Any:
        return am.run_pass(self.cfg, self.approve, reload=self.systemctl)

    def old_layout(self) -> None:
        """The state main's version left: a plain live folder, and no record of versions."""
        shutil.copytree(self.up / "home", self.live, symlinks=True)
        for rel in am._files(self.live):
            (self.home / rel).parent.mkdir(parents=True, exist_ok=True)
            (self.home / rel).symlink_to(self.live / rel)
        self.cfg.base.mkdir(parents=True)
        state = {"applied": self.git("rev-parse", "HEAD"), "accepted": [], "installed": True}
        (self.cfg.base / "state.json").write_text(json.dumps(state))
        (self.cfg.base / "apply-merged.py").write_text("print('v1')\n")

    def linked_layout(self) -> str:
        """The state the version before this one left: the live version is a link into the versions."""
        self.install()
        name = self.live_now()
        (self.live / am.MARK).unlink()
        self.live.rename(self.cfg.versions / name)
        self.live.symlink_to(f"versions/{name}")
        return name

    def replace(self, rel: str, text: str) -> None:
        """Save a file as many editors do: the link in ~ becomes a regular file."""
        temp = self.home / "saving"
        temp.write_text(text)
        temp.replace(self.home / rel)

    def read(self, rel: str) -> str:
        return (self.home / rel).read_text()

    def saved(self) -> dict[str, str]:
        """Every file in the backup folder, by name."""
        found = {}
        for path in (self.cfg.base / "backup").rglob("*"):
            if path.is_file():
                found[str(path.relative_to(self.cfg.base / "backup").as_posix()).split("/", 1)[1]] = path.read_text()
        return found

    def state(self) -> dict[str, Any]:
        found: dict[str, Any] = json.loads((self.cfg.base / "state.json").read_text())
        return found

    # Install
    def test_install_links_a_fresh_home_and_starts_the_timer(self) -> None:
        out = self.install()
        self.assertEqual((out.applied, out.waiting, out.notes), (self.first, None, []))
        self.assertEqual(os.readlink(self.home / ".tmux.conf"), str(self.live / ".tmux.conf"))
        self.assertEqual(self.read(".codex/AGENTS.md"), "rules\n")
        self.assertEqual((self.cfg.base / "apply-merged.py").read_text(), "print('v1')\n")
        self.assertEqual(self.calls, [("daemon-reload",), ("enable", "--now", "apply-merged.timer")])
        self.assertEqual((self.cfg.base.stat().st_mode & 0o777, self.cfg.live.stat().st_mode & 0o777), (0o700, 0o700))
        self.assertIn(self.first[:12], self.asked[0])

    def test_install_renames_dotfiles_that_are_already_there(self) -> None:
        (self.home / ".tmux.conf").write_text("mine\n")
        (self.home / ".claude").mkdir()
        (self.home / ".claude/CLAUDE.md").symlink_to("/elsewhere")
        self.install()
        self.assertEqual((self.read(".tmux.conf"), self.read(".tmux.conf.before-dotfiles")), (TMUX, "mine\n"))
        self.assertEqual(os.readlink(self.home / ".claude/CLAUDE.md.before-dotfiles"), "/elsewhere")

    def test_declined_install_changes_nothing(self) -> None:
        self.answer = False
        with self.assertRaisesRegex(am.ApplyError, "not confirmed, so nothing was changed"):
            self.install()
        self.assertFalse((self.cfg.base / "state.json").exists())
        self.assertFalse(self.cfg.live.exists())
        self.assertEqual((self.calls, (self.home / ".tmux.conf").is_symlink()), ([], False))

    def test_files_already_in_the_live_folder_do_not_go_live(self) -> None:
        planted = self.live / ".config/systemd/user/evil.service"
        planted.parent.mkdir(parents=True)
        planted.write_text("evil")
        self.install()
        self.assertFalse((self.home / ".config/systemd/user/evil.service").is_symlink())
        self.assertFalse(planted.exists())
        aside = self.cfg.live.with_name("dotfiles-live.before-dotfiles-1")
        self.assertEqual((aside / "home/.config/systemd/user/evil.service").read_text(), "evil")

    def test_without_a_terminal_the_answer_is_no(self) -> None:
        with mock.patch.object(am.sys, "stdin") as stdin, mock.patch("builtins.print"), mock.patch("builtins.input", return_value="y") as typed:
            stdin.isatty.return_value = False
            self.assertFalse(am.ask_user("q"))
            stdin.isatty.return_value = True
            self.assertTrue(am.ask_user("q"))
            typed.return_value = ""
            self.assertFalse(am.ask_user("q"))

    def test_stopped_install_is_finished_by_the_next_one_without_asking_again(self) -> None:
        def broken(*_args: str) -> None:
            raise am.ApplyError("systemctl failed")

        with self.assertRaisesRegex(am.ApplyError, "systemctl failed"):
            am.install(self.cfg, self.approve, broken, self.confirm)
        with self.assertRaisesRegex(am.ApplyError, "install did not finish"):
            self.run_pass()
        (self.home / ".tmux.conf").write_text("edited since\n")
        self.install()
        self.assertEqual((self.read(".tmux.conf"), len(self.asked)), ("edited since\n", 1))
        self.assertEqual(self.calls, [("daemon-reload",), ("enable", "--now", "apply-merged.timer")])
        self.assertEqual(self.run_pass().notes, [])

    def test_install_twice_is_refused(self) -> None:
        self.install()
        with self.assertRaisesRegex(am.ApplyError, "already installed"):
            self.install()

    def test_missing_live_version_stops_a_pass_and_install_repairs_it(self) -> None:
        self.install()
        shutil.rmtree(self.live)
        with self.assertRaisesRegex(am.ApplyError, "is gone: run the install command"):
            self.run_pass()
        self.assertTrue((self.home / ".tmux.conf").is_symlink())
        self.install()
        self.assertEqual(self.read(".tmux.conf"), TMUX)

    def test_link_that_leads_elsewhere_than_a_version_stops_a_pass(self) -> None:
        self.install()
        other = self.dir / "other"
        self.live.rename(other)
        self.live.symlink_to(other)
        with self.assertRaisesRegex(am.ApplyError, "does not lead to a version"):
            self.run_pass()

    def test_link_to_a_folder_elsewhere_with_the_name_of_a_version_stops_a_pass(self) -> None:
        name = self.linked_layout()
        other = self.dir / "other" / name
        shutil.copytree(self.cfg.versions / name, other, symlinks=True)
        self.live.unlink()
        self.live.symlink_to(other)
        with self.assertRaisesRegex(am.ApplyError, "does not lead to a version"):
            self.run_pass()

    # Conversion of a machine that ran the version without versions
    def test_plain_live_folder_becomes_a_version_with_its_edits(self) -> None:
        self.old_layout()
        (self.live / ".tmux.conf").write_text("mine\n")
        (self.live / ".config/ghostty").mkdir()
        (self.live / ".config/ghostty/config").write_text("font\n")
        (self.home / ".config/ghostty").mkdir()
        (self.home / ".config/ghostty/config").symlink_to(self.live / ".config/ghostty/config")
        links = {p: os.readlink(p) for p in self.home.rglob("*") if p.is_symlink() and not p.is_relative_to(self.cfg.live)}
        out = self.run_pass()
        self.assertEqual((out.applied, out.notes), (self.first, []))
        self.assertFalse(self.live.is_symlink())
        self.assertEqual(self.cfg.live.stat().st_mode & 0o777, 0o700)
        self.assertEqual({p: os.readlink(p) for p in links}, links)
        self.assertEqual((self.read(".tmux.conf"), self.read(".config/ghostty/config")), ("mine\n", "font\n"))
        self.assertEqual((self.cfg.versions / "before-switch/.tmux.conf").read_text(), "mine\n")
        sha = self.commit({".claude/CLAUDE.md": "new rules\n"})
        self.assertEqual((self.run_pass().applied, self.read(".claude/CLAUDE.md"), self.read(".tmux.conf")), (sha, "new rules\n", "mine\n"))

    def test_link_to_a_version_becomes_a_real_folder_with_its_edits(self) -> None:
        name = self.linked_layout()
        (self.live / ".tmux.conf").write_text("mine\n")
        out = self.run_pass()
        self.assertEqual((out.applied, out.notes, self.live.is_symlink()), (self.first, [], False))
        self.assertEqual([p.name for p in self.cfg.versions.iterdir()], [name])
        self.assertEqual((self.read(".tmux.conf"), (self.cfg.versions / name / ".tmux.conf").read_text()), ("mine\n", "mine\n"))
        live = self.live_now()
        self.assertEqual((self.run_pass().notes, self.live_now()), ([], live))

    def test_leftover_next_folder_does_not_meet_an_earlier_one(self) -> None:
        # An open Claude Code session put the old link back after the live version became a folder.
        self.linked_layout()
        for folder, text in ((self.cfg.versions / "before-switch", "earlier\n"), (self.cfg.live / ".next", "leftover\n")):
            folder.mkdir()
            (folder / ".tmux.conf").write_text(text)
        sha = self.commit({".vimrc": "v\n"})
        out = self.run_pass()
        self.assertEqual((out.applied, out.notes, self.live.is_symlink(), self.read(".vimrc")), (sha, [], False, "v\n"))
        kept = [(self.cfg.versions / name / ".tmux.conf").read_text() for name in ("before-switch", "before-switch-2")]
        self.assertEqual(kept, ["earlier\n", "leftover\n"])
        self.assertFalse((self.cfg.live / ".next").exists())

    def test_no_link_to_a_dotfile_ever_leads_somewhere_else(self) -> None:
        # Claude Code renames a link to its settings when it resolves to another path than before.
        self.install()
        rels = (".claude/settings.json", ".claude/CLAUDE.md", ".tmux.conf")
        before = {rel: (self.home / rel).resolve() for rel in rels}
        self.assertEqual(before, {rel: self.live / rel for rel in rels})
        self.commit({".claude/CLAUDE.md": "new rules\n"})
        self.run_pass()
        (self.live / ".tmux.conf").write_text("edit\n")
        self.commit({".vimrc": "v\n"})
        self.run_pass()
        self.assertEqual({rel: (self.home / rel).resolve() for rel in rels}, before)
        self.assertEqual((self.read(".claude/CLAUDE.md"), self.read(".tmux.conf")), ("new rules\n", "edit\n"))

    def test_replaced_version_keeps_its_name_and_content(self) -> None:
        self.install()
        old = self.live_now()
        self.commit({".tmux.conf": "new\n"})
        self.run_pass()
        self.assertEqual([p.name for p in self.cfg.versions.iterdir()], [old])
        self.assertEqual(((self.cfg.versions / old / ".tmux.conf").read_text(), (self.cfg.versions / old / am.MARK).read_text()), (TMUX, old))
        self.assertEqual((self.read(".tmux.conf"), self.live_now() > old), ("new\n", True))

    def test_older_version_that_is_put_back_by_hand_is_updated_again(self) -> None:
        for how in ("moved", "copied"):
            for number in (0, 1):  # The first version, which replaced nothing, and one in the middle.
                with self.subTest(how=how, number=number):
                    self.setUp()
                    self.install()
                    names = [self.live_now()]
                    for text in ("1\n", "2\n"):
                        self.commit({".vimrc": text})
                        self.run_pass()
                        names.append(self.live_now())
                    old = self.cfg.versions / names[number]
                    self.live.rename(self.cfg.versions / names[2])
                    if how == "moved":
                        old.rename(self.live)
                    else:
                        shutil.copytree(old, self.live, symlinks=True)
                    out = self.run_pass()
                    self.assertEqual((out.applied, out.notes, self.read(".vimrc")), (self.git("rev-parse", "HEAD"), [], "2\n"))
                    live = self.live_now()
                    self.assertNotIn(live, names)
                    self.assertEqual((self.run_pass().notes, self.live_now()), ([], live))
                    self.assertEqual((old / ".tmux.conf").read_text(), TMUX)

    def test_marker_that_names_something_else_is_not_believed(self) -> None:
        self.old_layout()
        self.run_pass()
        first = self.live_now()
        self.replace(".tmux.conf", "mine\n")
        self.run_pass()
        taken = next(name for name in self.state()["versions"] if name.endswith("-taken"))
        others = ("../../elsewhere", "", "before-switch", taken, first)
        for name, has_folder in (*((name, True) for name in others), (taken, False)):
            with self.subTest(name, has_folder=has_folder):
                if not has_folder:
                    shutil.rmtree(self.cfg.versions / name)
                (self.live / am.MARK).write_text(name)
                self.assertEqual(self.run_pass().notes, [])
                live = self.live_now()
                self.assertNotIn(live, others)
                self.assertEqual((self.read(".tmux.conf"), self.read(".claude/CLAUDE.md")), ("mine\n", "rules\n"))
                self.assertEqual((self.run_pass().notes, self.live_now()), ([], live))

    def test_live_folder_from_elsewhere_counts_as_edits_each_time(self) -> None:
        self.install()
        for number, name in enumerate(("before-switch", "before-switch-2"), 1):
            (self.live / am.MARK).unlink()
            (self.live / ".tmux.conf").write_text(f"{number}\n")
            self.assertEqual(self.run_pass().notes, [])
            self.assertEqual((self.read(".tmux.conf"), (self.cfg.versions / name / ".tmux.conf").read_text()), (f"{number}\n",) * 2)

    def test_marker_that_is_not_from_a_built_version_replays_no_old_merge(self) -> None:
        for how in ("before-switch", "taken", "link to a built version", "unknown"):
            with self.subTest(how):
                self.setUp()
                self.old_layout()
                self.run_pass()
                built = self.live_now()
                self.replace(".claude/CLAUDE.md", "my rules\n")
                self.run_pass()
                taken = next(name for name in self.state()["versions"] if name.endswith("-taken"))
                self.commit({".tmux.conf": "merged\n"})
                self.run_pass()
                (self.live / ".tmux.conf").write_text("mine\n")
                mark = self.live / am.MARK
                mark.unlink()
                if how.startswith("link"):
                    mark.symlink_to(built)
                else:
                    mark.write_text({"taken": taken}.get(how, how))
                self.assertEqual(self.run_pass().notes, [])
                self.assertEqual((self.read(".tmux.conf"), self.read(".claude/CLAUDE.md"), self.saved()), ("mine\n", "my rules\n", {}))

    def test_going_back_by_hand_keeps_the_edits_of_the_newer_version_out_of_the_live_one(self) -> None:
        self.install()
        old = self.live_now()
        self.replace(".tmux.conf", "mine\n")
        self.run_pass()
        newer = self.live_now()
        self.live.rename(self.cfg.versions / newer)
        (self.cfg.versions / old).rename(self.live)
        self.assertEqual((self.run_pass().notes, self.read(".tmux.conf")), ([], TMUX))
        self.assertEqual((self.cfg.versions / newer / ".tmux.conf").read_text(), "mine\n")

    def test_marker_name_is_reserved_in_the_repo_and_in_the_live_folder(self) -> None:
        for rel in (am.MARK, f"{am.MARK}/file"):
            with self.subTest(rel):
                self.setUp()
                self.install()
                self.commit({rel: "from the repo\n", ".vimrc": "v\n"})
                self.assertEqual(self.run_pass().notes, [])
                (self.live / am.MARK).unlink()
                (self.live / rel).parent.mkdir(exist_ok=True)
                (self.live / rel).write_text("local\n")
                self.assertEqual(self.run_pass().notes, [])
                self.assertFalse(os.path.lexists(self.home / am.MARK))
                self.assertEqual((self.live_now() in self.state()["versions"], self.read(".vimrc")), (True, "v\n"))

    def test_nothing_is_left_of_a_swap_that_is_done(self) -> None:
        self.install()
        self.commit({".vimrc": "v\n"})
        self.run_pass()
        self.assertNotIn("swap", self.state())

    def test_conversion_together_with_an_update_removes_the_old_link(self) -> None:
        self.old_layout()
        self.commit({".tmux.conf": None})
        self.run_pass()
        self.assertFalse((self.home / ".tmux.conf").is_symlink())

    # A kill at any moment
    def kill_before(self, step: int) -> bool:
        """Run a pass in a child that dies before its ``step``-th change on disk. False if it finished."""
        child = os.fork()
        if child:
            code = os.waitstatus_to_exitcode(os.waitpid(child, 0)[1])
            self.assertIn(code, (0, KILLED), "the pass failed instead of being killed")
            return code == KILLED
        left = [step]

        def counted(real: Callable[..., Any], only: Callable[..., bool] = lambda *_: True) -> Callable[..., Any]:
            def call(*args: Any, **kwargs: Any) -> Any:
                if only(*args):
                    left[0] -= 1
                    if not left[0]:
                        os._exit(KILLED)
                return real(*args, **kwargs)

            return call

        try:
            for name in ("rename", "replace", "unlink", "mkdir", "rmdir", "symlink", "chmod", "fchmod"):
                setattr(os, name, counted(getattr(os, name)))
            os.open = counted(os.open, lambda _path, flags, *_: bool(flags & os.O_CREAT))
            am._rename = counted(am._rename)
            self.run_pass()
            os._exit(0)
        except BaseException:  # noqa: BLE001 - the child must never return into the test runner
            import traceback

            traceback.print_exc()
            os._exit(1)

    def dotfiles(self) -> dict[str, Any]:
        """All of ~ as the user sees it, without the job's own folders."""
        found: dict[str, Any] = {}
        for path in sorted(self.home.rglob("*")):
            rel = str(path.relative_to(self.home))
            if am._is_reserved(rel):
                continue
            found[rel] = os.readlink(path) if path.is_symlink() else path.read_text() if path.is_file() else "folder"
        return found

    def seen(self) -> dict[str, tuple[str, bytes]]:
        return {rel: (entry.mode, entry.data) for rel, entry in am._files(self.live).items()}

    def update_with_everything(self) -> None:
        """An update that meets every kind of local change."""
        self.commit({".gone": "x\n", ".hist": "h\n", ".claude/dir/a.md": "a\n", ".alpha": "1\n2\n3\n4\n5\n"})
        self.run_or_layout()
        (self.live / ".tmux.conf").write_text("ONE\ntwo\nthree\nfour\nfive\n")
        (self.live / ".claude/CLAUDE.md").write_text("my rules\n")
        (self.live / ".mine").write_text("untracked\n")
        self.replace(".alpha", "I\n2\n3\n4\n5\n")
        (self.home / ".newrc").write_text("precious\n")
        self.commit(
            {
                ".tmux.conf": "one\ntwo\nthree\nfour\nFIVE\n",
                ".claude/CLAUDE.md": "merged rules\n",
                ".alpha": "1\n2\n3\n4\nV\n",
                ".gone": None,
                ".claude/dir/a.md": None,
                ".newrc": "managed\n",
                TIMER: "[Timer]\nx\n",
                ".config/systemd/apply-merged.py": "print('v2')\n",
            }
        )
        self.commit({".claude/dir": "now a file\n"})

    def run_or_layout(self) -> None:
        self.start_layout()

    def check_kills(self, start_layout: Callable[[], Any]) -> None:
        self.start_layout = start_layout
        self.update_with_everything()
        start = self.dir / "start"
        shutil.copytree(self.home, start, symlinks=True)
        before = self.seen()
        self.run_pass()
        want, version, saved = self.dotfiles(), self.seen(), self.saved()
        self.assertEqual(self.read(".tmux.conf"), "ONE\ntwo\nthree\nfour\nFIVE\n")
        self.assertEqual((self.read(".alpha"), self.read(".claude/CLAUDE.md")), ("I\n2\n3\n4\nV\n", "merged rules\n"))
        self.assertEqual((saved, self.read(".newrc.before-dotfiles")), ({".claude/CLAUDE.md": "my rules\n"}, "precious\n"))
        adopted = {**before, ".alpha": ("100644", b"I\n2\n3\n4\n5\n")}
        step = 1
        while True:
            shutil.rmtree(self.home)
            shutil.copytree(start, self.home, symlinks=True)
            if not self.kill_before(step):
                break
            with self.subTest(step=step):
                self.assertIn(self.seen(), (before, adopted, version))
                self.assertIn(self.read(".tmux.conf").encode(), (before[".tmux.conf"][1], version[".tmux.conf"][1]))
                self.calls.clear()
                self.run_pass()
                self.assertEqual((self.dotfiles(), self.seen(), self.saved()), (want, version, saved))
                self.assertEqual((self.cfg.base / "apply-merged.py").read_text(), "print('v2')\n")
                self.assertEqual(self.state()["applied"], self.git("rev-parse", "HEAD"))
                self.calls.clear()
                self.assertEqual((self.run_pass().notes, self.calls), ([], []))
            step += 1
        self.assertGreater(step, 40)

    def test_update_killed_anywhere_is_old_or_new_and_the_next_pass_finishes_it(self) -> None:
        self.check_kills(self.install)

    def test_conversion_killed_anywhere_is_old_or_new_and_the_next_pass_finishes_it(self) -> None:
        self.check_kills(self.old_layout)

    def test_conversion_of_a_link_killed_anywhere_is_old_or_new_and_the_next_pass_finishes_it(self) -> None:
        self.check_kills(self.linked_layout)

    def test_killed_update_that_is_reverted_leaves_nothing_behind(self) -> None:
        self.install()
        good = self.seen()
        start = self.dir / "start"
        shutil.copytree(self.home, start, symlinks=True)
        self.commit({".tmux.conf": "bad\n", ".extra": "bad\n"})
        self.git("branch", "bad")
        step, more = 1, True
        while more:
            shutil.rmtree(self.home)
            shutil.copytree(start, self.home, symlinks=True)
            self.git("reset", "-q", "--hard", "bad")
            more = self.kill_before(step)
            self.commit({".tmux.conf": TMUX, ".extra": None})
            self.assertEqual((self.run_pass().notes, self.seen()), ([], good), step)
            self.assertFalse((self.home / ".extra").is_symlink())
            step += 1

    # Approval
    def test_approved_merge_goes_live_and_updates_the_job(self) -> None:
        self.install()
        self.calls.clear()
        sha = self.commit({".tmux.conf": "new\n", ".config/systemd/apply-merged.py": "print('v2')\n"})
        self.assertEqual(self.run_pass().applied, sha)
        self.assertEqual(self.read(".tmux.conf"), "new\n")
        self.assertEqual((self.cfg.base / "apply-merged.py").read_text(), "print('v2')\n")
        self.assertEqual((self.cfg.base / "apply-merged.prev.py").read_text(), "print('v1')\n")
        self.assertEqual(self.calls, [("daemon-reload",)])

    def test_local_edit_to_the_job_does_not_become_the_job(self) -> None:
        self.install()
        (self.live / ".config/systemd/apply-merged.py").write_text("print('edited')\n")
        self.run_pass()
        self.assertEqual((self.cfg.base / "apply-merged.py").read_text(), "print('v1')\n")

    def test_refused_merge_blocks_itself_and_everything_after(self) -> None:
        self.install()
        good = self.commit({".tmux.conf": "good\n"})
        bad = self.commit({".claude/CLAUDE.md": "evil\n"})
        self.refused.add(bad)
        self.commit({".tmux.conf": "later\n"})
        out = self.run_pass()
        self.assertEqual((out.applied, out.waiting, out.why), (good, bad, "PR #9 was merged by bot, not ds7n"))
        self.assertEqual((self.read(".tmux.conf"), self.read(".claude/CLAUDE.md")), ("good\n", "rules\n"))

    def test_accept_lets_a_refused_commit_through(self) -> None:
        self.install()
        bad = self.commit({".claude/CLAUDE.md": "fine really\n"})
        self.refused.add(bad)
        self.run_pass()
        with self.assertRaisesRegex(am.ApplyError, "full 40-character"):
            am.accept(self.cfg, bad[:12])
        am.accept(self.cfg, bad)
        self.assertEqual(self.run_pass().applied, bad)
        self.assertEqual(self.read(".claude/CLAUDE.md"), "fine really\n")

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
        self.assertEqual(self.read(".tmux.conf"), "x\n")

    def test_side_branch_of_a_merge_cannot_undo_what_is_live(self) -> None:
        self.git("checkout", "-qb", "fix")
        fixed = self.commit({".claude/CLAUDE.md": "rules\nsecurity fix\n"})
        self.git("checkout", "-q", "main")
        self.git("merge", "-q", "--ff-only", "fix")
        self.install()
        self.git("reset", "-q", "--hard", self.first)
        self.commit({".claude/themes/t.json": "[]"})
        self.git("merge", "-q", "--no-ff", "-m", "m", "fix")
        with self.assertRaisesRegex(am.ApplyError, f"{fixed[:12]} is not on the main line of main"):
            self.run_pass()
        self.assertEqual(self.read(".claude/CLAUDE.md"), "rules\nsecurity fix\n")

    def merged(self, sha: str, pulls: list[dict[str, Any]], who: str | None, reviews: list[dict[str, Any]] | None = None) -> tuple[bool, str]:
        answers: dict[str, Any] = {f"/commits/{sha}/pulls": pulls, "/pulls/7": {"merged_by": {"login": who} if who else None}}
        for page in range(1, 4):
            answers[f"/pulls/7/reviews?per_page=100&page={page}"] = (reviews or [])[(page - 1) * 100 : page * 100]
        with mock.patch.object(am, "_api", side_effect=lambda _cfg, path: answers[path]):
            found: tuple[bool, str] = am.is_owners_choice(self.cfg, sha)
            return found

    def test_the_owners_approval_of_the_merged_commit_counts_like_a_merge(self) -> None:
        sha, head = "b" * 40, "a" * 40
        pull = {"number": 7, "merge_commit_sha": sha, "merged_at": "2026-12-27", "head": {"sha": head}}
        yes = {"id": 20, "user": {"login": "ds7n"}, "state": "APPROVED", "commit_id": head}
        good = (True, "PR #7 was approved by ds7n")
        no = (False, "PR #7 was merged by ds7n-bot, and ds7n did not approve its last commit")

        def ask(*reviews: dict[str, Any], pull: dict[str, Any] = pull) -> tuple[bool, str]:
            return self.merged(sha, [pull], "ds7n-bot", list(reviews))

        self.assertEqual(ask(yes), good)
        for change in ({"user": {"login": "ds7n-bot"}}, {"user": None}, {"commit_id": "c" * 40}, {"commit_id": None}, {"state": "DISMISSED"}, {"state": "CHANGES_REQUESTED"}, {"state": "COMMENTED"}):
            self.assertEqual(ask({**yes, **change}), no, change)
        self.assertEqual(ask(yes, {**yes, "id": 21, "state": "COMMENTED"}), good)
        self.assertEqual(ask(yes, {**yes, "id": 21, "user": {"login": "ds7n-bot"}, "state": "CHANGES_REQUESTED"}), good)
        for newer in ("DISMISSED", "CHANGES_REQUESTED"):
            self.assertEqual(ask({**yes, "id": 21, "state": newer}, yes), no, newer)
        self.assertEqual(ask({**yes, "id": 19, "state": "CHANGES_REQUESTED"}, yes), good)
        # A pull request GitHub gives no last commit for is not approved, whatever the review says.
        self.assertEqual(ask({**yes, "commit_id": ""}, pull={**pull, "head": None}), no)
        # The newest decision may be on a later page.
        chat = [{**yes, "id": number, "state": "COMMENTED"} for number in range(100)]
        self.assertEqual(ask(*chat, {**yes, "id": 200}), good)
        self.assertEqual(ask({**yes, "id": 0}, *chat[1:], {**yes, "id": 200, "state": "DISMISSED"}), no)

    def test_a_no_from_github_is_remembered_for_ten_minutes(self) -> None:
        self.install()
        bad = self.commit({".claude/CLAUDE.md": "agent\n"})
        answers, asked = [(False, "no"), (False, "still no"), (True, "")], []

        def approve(_cfg: Any, sha: str) -> tuple[bool, str]:
            asked.append(sha)
            return answers[len(asked) - 1]

        def why() -> str | None:
            found: str | None = am.run_pass(self.cfg, approve, reload=self.systemctl).why
            return found

        self.assertEqual((why(), why()), ("no", "no"))
        self.now += am.ASK_AGAIN - 1
        self.assertEqual((why(), asked), ("no", [bad]))
        self.now += 1
        self.assertEqual((why(), asked), ("still no", [bad] * 2))
        self.now -= 1  # A clock that was set back must not keep the answer for longer.
        self.assertEqual((why(), asked), (None, [bad] * 3))
        self.assertEqual(self.read(".claude/CLAUDE.md"), "agent\n")
        self.assertNotIn("refused", am._load_state(self.cfg))

    def test_a_no_counts_for_its_commit_only_and_an_unknown_pull_request_is_asked_again(self) -> None:
        self.install()
        first = self.commit({".claude/CLAUDE.md": "one\n"})
        asked: list[str] = []

        def refuse(_cfg: Any, sha: str) -> tuple[bool, str]:
            asked.append(sha)
            return False, f"no to {sha}" if sha == first else am.NO_PULL

        self.assertEqual(am.run_pass(self.cfg, refuse, reload=self.systemctl).why, f"no to {first}")
        am.accept(self.cfg, first)
        second = self.commit({".claude/CLAUDE.md": "two\n"})
        for _ in range(2):
            self.assertEqual(am.run_pass(self.cfg, refuse, reload=self.systemctl).why, am.NO_PULL)
        self.assertEqual(asked, [first, second, second])

    def test_a_yes_to_an_earlier_commit_that_has_to_wait_keeps_the_no_to_a_later_one(self) -> None:
        self.install()
        good = self.commit({".tmux.conf": "good\n"})
        bad = self.commit({".claude/CLAUDE.md": "agent\n"})
        self.refused.add(bad)
        asked: list[str] = []

        def approve(cfg: Any, sha: str) -> tuple[bool, str]:
            asked.append(sha)
            return self.approve(cfg, sha)

        self.busy = lambda: True
        for _ in range(2):
            out = am.run_pass(self.cfg, approve, reload=self.systemctl)
            self.assertEqual((out.applied, out.waiting), (self.first, bad))
        self.assertEqual(asked, [good, bad, good])
        self.busy = lambda: False
        self.assertEqual(am.run_pass(self.cfg, approve, reload=self.systemctl).applied, good)
        self.assertEqual(asked, [good, bad, good, good])

    def test_who_merged_decides(self) -> None:
        sha = "b" * 40
        pull = {"number": 7, "merge_commit_sha": sha, "merged_at": "2026-12-27"}
        self.assertTrue(self.merged(sha, [pull], "ds7n")[0])
        self.assertEqual(self.merged(sha, [pull], "ds7n-bot"), (False, "PR #7 was merged by ds7n-bot, and ds7n did not approve its last commit"))
        self.assertEqual(self.merged(sha, [pull], None), (False, "PR #7 was merged by None, and ds7n did not approve its last commit"))
        direct = (False, "no merged pull request produced this commit")
        self.assertEqual(self.merged(sha, [], "ds7n"), direct)
        self.assertEqual(self.merged(sha, [{**pull, "merge_commit_sha": "c" * 40}], "ds7n"), direct)
        self.assertEqual(self.merged(sha, [{**pull, "merged_at": None}], "ds7n"), direct)

    def test_unreachable_github_changes_nothing(self) -> None:
        self.install()
        self.commit({".tmux.conf": "new\n"})
        with mock.patch.object(am.urllib.request, "urlopen", side_effect=am.urllib.error.URLError("down")):
            with self.assertRaisesRegex(am.ApplyError, "could not ask GitHub who merged or approved"):
                am.run_pass(self.cfg, reload=self.systemctl)
        self.assertEqual(self.read(".tmux.conf"), TMUX)

    # Local edits
    def test_local_edit_survives_and_merges(self) -> None:
        self.install()
        (self.home / ".tmux.conf").write_text("ONE\ntwo\nthree\nfour\nfive\n")
        self.commit({".claude/CLAUDE.md": "other\n"})
        self.assertEqual(self.run_pass().notes, [])
        self.assertEqual(self.read(".tmux.conf"), "ONE\ntwo\nthree\nfour\nfive\n")
        self.commit({".tmux.conf": "one\ntwo\nthree\nfour\nFIVE\n"})
        self.assertEqual(self.run_pass().notes, [".tmux.conf: merged with your local edits"])
        self.assertEqual(self.read(".tmux.conf"), "ONE\ntwo\nthree\nfour\nFIVE\n")

    def test_conflicting_edit_is_saved_and_the_merge_wins(self) -> None:
        self.install()
        (self.live / ".tmux.conf").write_text("mine\n")
        self.commit({".tmux.conf": "theirs\n"})
        out = self.run_pass()
        self.assertEqual((self.read(".tmux.conf"), self.saved()), ("theirs\n", {".tmux.conf": "mine\n"}))
        self.assertIn("your local version conflicted with a merge; saved in ", out.notes[0])
        # The note must not be gone two minutes later.
        later = self.run_pass()
        self.assertEqual((later.notes, [note.split(" ", 2)[2] for note in later.recent]), ([], out.notes))

    def test_edited_file_that_a_merge_removes_is_saved(self) -> None:
        self.install()
        (self.live / ".tmux.conf").write_text("mine\n")
        self.commit({".tmux.conf": None})
        self.run_pass()
        self.assertEqual((os.path.lexists(self.home / ".tmux.conf"), self.saved()), (False, {".tmux.conf": "mine\n"}))

    def test_file_deleted_from_the_live_version_stays_deleted_until_a_merge_changes_it(self) -> None:
        self.install()
        (self.live / ".tmux.conf").unlink()
        self.commit({".claude/CLAUDE.md": "other\n"})
        self.assertEqual(self.run_pass().notes, [])
        self.assertFalse(os.path.lexists(self.home / ".tmux.conf"))
        self.commit({".tmux.conf": "changed\n"})
        self.assertEqual(self.run_pass().notes, [".tmux.conf: you had deleted it; restored because a merge changed it"])
        self.assertEqual(self.read(".tmux.conf"), "changed\n")

    def test_json_that_merges_into_nonsense_counts_as_a_conflict(self) -> None:
        self.install()
        text = json.dumps(SETTINGS, indent=2)
        broken = text.replace('"a": 1,', '"a": 1')
        (self.live / ".claude/settings.json").write_text(broken)
        self.commit({".claude/settings.json": text.replace('"f": 6', '"f": 7')})
        self.run_pass()
        self.assertEqual(self.saved(), {".claude/settings.json": broken})
        self.assertEqual(json.loads(self.read(".claude/settings.json")), {**SETTINGS, "f": 7})

    def test_executable_bit_set_locally_survives_a_merge(self) -> None:
        self.install()
        (self.live / ".tmux.conf").chmod(0o755)
        self.commit({".tmux.conf": TMUX + "six\n"})
        self.run_pass()
        self.assertEqual((self.read(".tmux.conf"), self.mode(".tmux.conf")), (TMUX + "six\n", 0o755))

    def test_edit_saved_over_the_link_is_kept_and_merged(self) -> None:
        self.install()
        self.replace(".tmux.conf", "ONE\ntwo\nthree\nfour\nfive\n")
        self.commit({".tmux.conf": "one\ntwo\nthree\nfour\nFIVE\n"})
        self.assertEqual(self.run_pass().notes, [".tmux.conf: took in a change made in ~", ".tmux.conf: merged with your local edits"])
        self.assertEqual(os.readlink(self.home / ".tmux.conf"), str(self.live / ".tmux.conf"))
        self.assertEqual(self.read(".tmux.conf"), "ONE\ntwo\nthree\nfour\nFIVE\n")

    def test_edits_in_both_places_are_both_kept(self) -> None:
        self.install()
        (self.live / ".tmux.conf").write_text("in live\n")
        self.replace(".tmux.conf", "in home\n")
        self.run_pass()
        self.assertEqual((self.read(".tmux.conf"), self.saved()), ("in home\n", {".tmux.conf": "in live\n"}))

    def test_program_still_writing_to_a_replaced_link_loses_nothing(self) -> None:
        self.install()
        self.replace(".tmux.conf", "first\n")
        with (self.home / ".tmux.conf").open("a") as writer:
            self.run_pass()
            writer.write("second\n")
            writer.flush()
            self.run_pass()
            self.assertEqual(self.read(".tmux.conf"), "first\nsecond\n")
            self.replace(".tmux.conf", "another program\n")
            self.run_pass()
            writer.write("third\n")
        self.run_pass()
        self.assertEqual((self.read(".tmux.conf"), (self.home / ".tmux.conf").is_symlink()), ("another program\n", True))
        self.assertIn("first\nsecond\nthird\n", self.saved().values())

    def test_file_saved_where_a_link_is_about_to_go_is_never_replaced(self) -> None:
        self.install()
        self.commit({".newrc": "managed\n"})
        real = os.symlink

        def late(source: Any, name: Any, *args: Any, **kwargs: Any) -> None:
            if name == ".newrc":
                self.replace(".newrc", "just now\n")
            real(source, name, *args, **kwargs)

        with mock.patch.object(am.os, "symlink", side_effect=late):
            self.run_pass()
        self.assertEqual((self.read(".newrc"), (self.home / ".newrc").is_symlink()), ("just now\n", False))
        self.run_pass()
        self.assertEqual((self.read(".newrc"), self.read(".newrc.before-dotfiles")), ("managed\n", "just now\n"))

    def save_before_move(self, rel: str, text: str) -> None:
        """Run a pass in which an editor saves over ``rel`` at the last moment before it is moved out."""
        real, name = am._rename, Path(rel).name

        def late(folder: int, first: str, *args: Any, **kwargs: Any) -> None:
            if first == name:
                self.replace(rel, text)
            real(folder, first, *args, **kwargs)

        with mock.patch.object(am, "_rename", side_effect=late):
            self.run_pass()

    def test_second_save_while_the_first_is_taken_in_is_live(self) -> None:
        self.install()
        self.replace(".tmux.conf", "first save\n")
        self.save_before_move(".tmux.conf", "second save\n")
        self.assertEqual((self.read(".tmux.conf"), (self.home / ".tmux.conf").is_symlink()), ("second save\n", True))

    def test_save_over_a_link_that_is_being_removed_is_kept(self) -> None:
        self.install()
        self.commit({".tmux.conf": None})
        self.save_before_move(".tmux.conf", "just now\n")
        self.run_pass()
        self.assertEqual((self.read(".tmux.conf"), (self.home / ".tmux.conf").is_symlink()), ("just now\n", True))

    def test_live_edit_while_a_replaced_link_is_taken_in_is_saved(self) -> None:
        self.install()
        self.replace(".tmux.conf", "in home\n")
        self.during_switch(lambda: (self.live / ".tmux.conf").write_text("in live\n"))
        self.run_pass()
        self.assertEqual((self.read(".tmux.conf"), self.saved()), ("in home\n", {".tmux.conf": "in live\n"}))

    def test_replaced_link_during_the_switch_meets_the_merge(self) -> None:
        for mine, live, saved in (
            ("mine\n", "one\ntwo\nthree\nfour\nFIVE\n", {".tmux.conf": "mine\n"}),
            ("ONE\ntwo\nthree\nfour\nfive\n", "ONE\ntwo\nthree\nfour\nFIVE\n", {}),
        ):
            with self.subTest(mine):
                self.tearDown()
                self.doCleanups()
                self.setUp()
                self.install()
                self.commit({".tmux.conf": "one\ntwo\nthree\nfour\nFIVE\n"})
                self.during_switch(lambda text=mine: self.replace(".tmux.conf", text))
                self.run_pass()
                self.assertEqual((self.read(".tmux.conf"), self.saved()), (live, saved))
                self.assertEqual(self.run_pass().notes, [])

    def test_edit_through_the_link_and_over_it_during_one_switch_are_both_kept(self) -> None:
        self.install()
        self.commit({".claude/CLAUDE.md": "other\n"})

        def both() -> None:
            (self.home / ".tmux.conf").write_text("through\n" + TMUX)
            self.replace(".tmux.conf", TMUX.replace("three", "over"))

        self.during_switch(both)
        self.run_pass()
        backup = self.cfg.base / "backup"
        kept = "".join([self.read(".tmux.conf"), *(p.read_text() for p in backup.rglob("*") if p.is_file())])
        self.assertEqual(("through\n" in kept, "over\n" in kept), (True, True))

    def test_edit_saved_over_the_link_right_after_an_update_is_live(self) -> None:
        self.install()
        self.commit({".tmux.conf": "merged\n"})
        self.run_pass()
        self.replace(".tmux.conf", "merged\nand edited\n")
        self.run_pass()
        self.assertEqual((self.read(".tmux.conf"), self.saved()), ("merged\nand edited\n", {}))

    def test_edit_with_an_old_timestamp_saved_after_an_update_is_live(self) -> None:
        self.install()
        self.commit({".tmux.conf": "merged\n"})
        self.run_pass()
        self.replace(".tmux.conf", "merged\nand edited\n")
        os.utime(self.home / ".tmux.conf", (1, 1))
        self.run_pass()
        self.assertEqual((self.read(".tmux.conf"), self.saved()), ("merged\nand edited\n", {}))

    def test_save_over_the_link_at_the_last_moment_before_the_switch_meets_the_merge(self) -> None:
        self.install()
        self.commit({".tmux.conf": "merged\n"})
        real = am._rename

        def late(folder: int, first: str, to: int, second: str, **kwargs: Any) -> None:
            if second == self.live.name:
                self.replace(".tmux.conf", "editor\n")
            real(folder, first, to, second, **kwargs)

        with mock.patch.object(am, "_rename", side_effect=late):
            self.run_pass()
        self.run_pass()
        self.assertEqual((self.read(".tmux.conf"), self.saved()), ("merged\n", {".tmux.conf": "editor\n"}))

    def test_same_text_made_private_during_the_switch_stays_private(self) -> None:
        self.install()
        self.commit({".tmux.conf": "merged\n"})

        def change() -> None:
            (self.home / ".tmux.conf").write_text("merged\n")
            (self.home / ".tmux.conf").chmod(0o600)

        self.during_switch(change)
        self.run_pass()
        self.assertEqual((self.read(".tmux.conf"), (self.home / ".tmux.conf").stat().st_mode & 0o777), ("merged\n", 0o600))

    def test_stopped_build_does_not_push_out_a_version(self) -> None:
        self.install()
        with mock.patch.object(am, "KEEP_VERSIONS", 3):
            for text in ("0\n", "1\n"):
                self.commit({".vimrc": text})
                self.run_pass()
            self.commit({".vimrc": "2\n"})
            with mock.patch.object(Path, "rename", side_effect=RuntimeError("stopped")), self.assertRaisesRegex(RuntimeError, "stopped"):
                self.run_pass()
            self.run_pass()
        kept = sorted(p.read_text() for p in [*self.cfg.versions.glob("*/.vimrc"), self.live / ".vimrc"])
        self.assertEqual(kept, ["0\n", "1\n", "2\n"])

    def test_deletion_during_a_switch_survives_a_stopped_pass(self) -> None:
        self.install()
        self.commit({".other": "x\n"})
        self.during_switch((self.live / ".tmux.conf").unlink)
        with mock.patch.object(am, "_flush", side_effect=RuntimeError("stopped")), self.assertRaisesRegex(RuntimeError, "stopped"):
            self.run_pass()
        self.run_pass()
        self.assertFalse(os.path.lexists(self.home / ".tmux.conf"))

    def test_save_over_the_link_while_a_merge_removes_the_file_is_kept_aside(self) -> None:
        self.install()
        self.commit({".tmux.conf": None})
        self.during_switch(lambda: self.replace(".tmux.conf", "editor\n"))
        self.run_pass()
        self.assertFalse(os.path.lexists(self.home / ".tmux.conf"))
        self.assertEqual(self.read(".tmux.conf.before-dotfiles"), "editor\n")

    def test_files_moved_out_of_home_do_not_push_out_versions(self) -> None:
        self.install()
        with mock.patch.object(am, "KEEP_VERSIONS", 4):
            for number in range(6):
                self.replace(".tmux.conf", f"{number}\n")
                self.run_pass()
        names = [p.name for p in self.cfg.versions.iterdir()]
        self.assertEqual((sum("taken" in name for name in names), sum("taken" not in name for name in names)), (4, 3))

    def test_versions_folder_that_is_a_link_is_refused(self) -> None:
        other = self.dir / "other"
        (other / ".new").mkdir(parents=True)
        (other / ".new/user").write_text("precious\n")
        self.old_layout()
        self.cfg.versions.symlink_to(other)
        with self.assertRaisesRegex(am.ApplyError, "versions is not a real folder"):
            self.run_pass()
        self.assertEqual((other / ".new/user").read_text(), "precious\n")

    def test_setting_aside_never_replaces_a_file(self) -> None:
        self.install()
        (self.home / "a").write_text("a")
        (self.home / "b").write_text("b")
        folder = os.open(self.home, os.O_RDONLY)
        self.addCleanup(os.close, folder)
        with self.assertRaises(FileExistsError):
            am._rename(folder, "a", folder, "b")
        self.assertEqual((self.read("a"), self.read("b")), ("a", "b"))

    def during_switch(self, change: Callable[[], object]) -> None:
        """Run a pass in which the user changes something after it was read and before the switch."""
        real = am._flush

        def late(*folders: Path) -> None:
            change()
            real(*folders)

        with mock.patch.object(am, "_flush", side_effect=late):
            self.run_pass()

    def edit_during_switch(self, rel: str, text: str) -> None:
        self.during_switch(lambda: (self.home / rel).write_text(text))

    def test_deletion_and_new_permissions_during_the_switch_are_taken_in(self) -> None:
        self.install()
        self.commit({".vimrc": "v\n"})
        self.during_switch(lambda: ((self.live / ".tmux.conf").unlink(), (self.live / ".claude/CLAUDE.md").chmod(0o600)))
        self.run_pass()
        self.assertEqual((os.path.lexists(self.home / ".tmux.conf"), self.mode(".claude/CLAUDE.md")), (False, 0o600))
        self.assertEqual(self.run_pass().notes, [])

    def test_cleaning_up_an_old_version_deletes_nothing_live(self) -> None:
        self.install()
        old = self.cfg.versions / self.live_now()
        self.commit({".vimrc": "v\n"})
        self.run_pass()
        self.run_pass()
        (old / ".tmux.conf").unlink()
        self.assertEqual(self.run_pass().notes, [])
        self.assertEqual(self.read(".tmux.conf"), TMUX)

    def test_change_during_the_switch_never_goes_through_a_link(self) -> None:
        self.install()
        victim = self.dir / "victim"
        victim.mkdir()
        (victim / "data").write_text("safe\n")
        self.commit({".claude/themes/t.json": None})
        self.commit({}, link=(".claude/themes", str(victim)))
        self.during_switch(lambda: (self.live / ".claude/themes/data").write_text("late\n"))
        self.run_pass()
        self.assertEqual({p.name: p.read_text() for p in victim.iterdir()}, {"data": "safe\n"})
        self.assertEqual(self.saved(), {".claude/themes/data": "late\n"})

    def test_edit_made_during_the_switch_is_taken_in(self) -> None:
        self.install()
        self.commit({".claude/CLAUDE.md": "other\n"})
        self.edit_during_switch(".tmux.conf", "just now\n")
        self.assertEqual(self.read(".tmux.conf"), TMUX)
        self.assertEqual(self.run_pass().notes, [".tmux.conf: took in a change made during an update"])
        self.assertEqual((self.read(".tmux.conf"), self.read(".claude/CLAUDE.md")), ("just now\n", "other\n"))
        self.assertEqual(self.run_pass().notes, [])

    def test_edit_made_during_the_switch_to_a_changed_file_is_saved(self) -> None:
        self.install()
        self.commit({".tmux.conf": "theirs\n"})
        self.edit_during_switch(".tmux.conf", "just now\n")
        self.run_pass()
        self.assertEqual((self.read(".tmux.conf"), self.saved()), ("theirs\n", {".tmux.conf": "just now\n"}))
        self.assertEqual(self.run_pass().notes, [])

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

    def test_new_version_has_no_more_readers_than_the_old_copy(self) -> None:
        for git_mode, local, want in (
            ("100755", 0o600, 0o700), ("100755", 0o640, 0o750), ("100755", 0o644, 0o755),
            ("100644", 0o700, 0o600), ("100644", 0o750, 0o640), ("100644", 0o755, 0o644),
        ):
            got = am._as_private_as(am.Entry(git_mode, b""), am.Entry("100644", b"", local)).perm
            self.assertEqual(oct(got), oct(want), (git_mode, oct(local)))

    def test_sandbox_placeholder_over_a_link_is_not_an_edit(self) -> None:
        self.install()
        self.replace(".tmux.conf", "")
        (self.home / ".tmux.conf").chmod(0o444)
        self.run_pass()
        self.assertEqual((self.read(".tmux.conf"), (self.home / ".tmux.conf").is_symlink()), (TMUX, True))
        self.assertFalse((self.home / ".tmux.conf.before-dotfiles").exists())

    def test_unreadable_folder_in_the_live_version_does_not_count_as_deleted(self) -> None:
        self.install()
        (self.live / ".claude/themes").chmod(0)
        self.addCleanup(lambda: (self.live / ".claude/themes").chmod(0o755))
        self.commit({".tmux.conf": "new\n"})
        with self.assertRaises(PermissionError):
            self.run_pass()
        self.assertEqual(self.read(".tmux.conf"), TMUX)

    def test_edit_that_cannot_be_read_is_reported_and_left_alone(self) -> None:
        self.install()
        self.replace(".tmux.conf", "mine\n")
        (self.home / ".tmux.conf").chmod(0)
        self.commit({".claude/CLAUDE.md": "other\n"})
        self.assertIn(".tmux.conf: could not take in your edit: ", self.run_pass().notes[0])
        self.assertEqual((self.read(".claude/CLAUDE.md"), self.mode(".tmux.conf")), ("other\n", 0))
        (self.home / ".tmux.conf").chmod(0o600)
        self.run_pass()
        self.assertEqual((self.read(".tmux.conf"), (self.home / ".tmux.conf").is_symlink()), ("mine\n", True))

    def test_saves_of_the_same_content_never_meet(self) -> None:
        self.install()
        victim = self.dir / "victim"
        victim.mkdir()
        work = am._Pass(self.cfg, self.state())
        for entry in (am.Entry("120000", str(victim).encode()), am.Entry("100644", b"same", 0o644)):
            for rel in ("a", "a/b", "a"):
                work.keep(rel, entry, "x")
        self.assertEqual(list(victim.iterdir()), [])
        saved = [Path(note.split("saved in ")[1]) for note in work.notes]
        self.assertEqual([am._read(path).data for path in saved], [str(victim).encode()] * 3 + [b"same"] * 3)
        self.assertEqual(len(set(saved)), 4)

    def test_new_file_made_during_the_switch_that_no_longer_fits_is_saved(self) -> None:
        self.install()
        self.commit({".claude/themes/t.json": None})
        self.commit({".claude/themes": "now a file\n"})
        self.during_switch(lambda: (self.live / ".claude/themes/new.json").write_text("just now"))
        self.run_pass()
        self.assertEqual((self.read(".claude/themes"), self.saved()), ("now a file\n", {".claude/themes/new.json": "just now"}))

    def test_unreadable_old_version_does_not_stop_updates(self) -> None:
        self.install()
        old = self.cfg.versions / self.live_now()
        self.commit({".vimrc": "v\n"})
        self.run_pass()
        (old / ".claude").chmod(0)
        self.addCleanup(lambda: (old / ".claude").chmod(0o755))
        self.commit({".vimrc": "w\n"})
        self.assertIn(f"versions/{old.name}: not looked at: ", self.run_pass().notes[0])
        self.assertEqual((self.read(".vimrc"), self.read(".claude/CLAUDE.md")), ("w\n", "rules\n"))

    # Links
    def test_pipe_in_the_way_is_renamed(self) -> None:
        self.install()
        os.mkfifo(self.home / ".newrc")
        self.commit({".newrc": "managed\n"})
        self.assertEqual(self.run_pass().notes, ["~/.newrc: was in the way; renamed to .newrc.before-dotfiles"])
        self.assertEqual((self.read(".newrc"), (self.home / ".newrc.before-dotfiles").is_fifo()), ("managed\n", True))

    def test_folder_becomes_a_file_and_back(self) -> None:
        self.install()
        self.commit({".claude/themes/t.json": None})
        self.commit({".claude/themes": "file\n"})
        self.assertEqual(self.run_pass().notes, [])
        self.assertEqual(self.read(".claude/themes"), "file\n")
        self.commit({".claude/themes": None})
        self.commit({".claude/themes/n.json": "[]"})
        self.assertEqual(self.run_pass().notes, [])
        self.assertEqual(self.read(".claude/themes/n.json"), "[]")

    def test_untracked_files_in_a_folder_that_becomes_a_file_are_saved(self) -> None:
        self.install()
        (self.live / ".claude/themes/mine.json").write_text("mine")
        self.run_pass()
        self.commit({".claude/themes/t.json": None})
        self.commit({".claude/themes": "file\n"})
        self.run_pass()
        self.assertEqual((self.read(".claude/themes"), self.saved()), ("file\n", {".claude/themes/mine.json": "mine"}))

    def test_link_and_file_in_the_way_are_renamed_to_free_names(self) -> None:
        self.install()
        (self.home / ".newrc").write_text("precious\n")
        (self.home / ".newrc.before-dotfiles").write_text("older\n")
        (self.home / ".other").symlink_to("/elsewhere")
        self.commit({".newrc": "managed\n", ".other": "managed\n"})
        notes = self.run_pass().notes
        self.assertEqual(notes, ["~/.newrc: was in the way; renamed to .newrc.before-dotfiles-2", "~/.other: was in the way; renamed to .other.before-dotfiles"])
        self.assertEqual((self.read(".newrc"), self.read(".newrc.before-dotfiles"), self.read(".newrc.before-dotfiles-2")), ("managed\n", "older\n", "precious\n"))
        self.assertEqual((self.read(".other"), os.readlink(self.home / ".other.before-dotfiles")), ("managed\n", "/elsewhere"))

    def test_file_where_a_folder_is_needed_is_renamed(self) -> None:
        self.install()
        (self.home / ".tool").write_text("precious\n")
        self.commit({".tool/sub/config": "managed\n"})
        self.assertEqual(self.run_pass().notes, ["~/.tool: was in the way; renamed to .tool.before-dotfiles"])
        self.assertEqual((self.read(".tool/sub/config"), self.read(".tool.before-dotfiles")), ("managed\n", "precious\n"))

    def test_folder_with_files_where_a_file_goes_is_renamed_whole(self) -> None:
        self.install()
        (self.home / ".tool").mkdir()
        (self.home / ".tool/data").write_text("precious\n")
        (self.home / ".tool").chmod(0o555)
        self.addCleanup(lambda: (self.home / ".tool.before-dotfiles").chmod(0o755))
        self.commit({".tool": "managed\n"})
        self.run_pass()
        self.assertEqual((self.read(".tool"), self.read(".tool.before-dotfiles/data")), ("managed\n", "precious\n"))

    def test_nothing_is_read_or_changed_through_a_linked_folder(self) -> None:
        self.install()
        other = self.dir / "other"
        other.mkdir()
        (other / "t.json").write_text("foreign")
        shutil.rmtree(self.home / ".claude/themes")
        (self.home / ".claude/themes").symlink_to(other)
        self.commit({".claude/themes/n.json": "[]", ".tmux.conf": "new\n"})
        out = self.run_pass()
        self.assertEqual(out.notes, [f"~/.claude/themes/{name}.json: not linked: ~/.claude/themes is not a real folder" for name in "nt"])
        self.assertEqual({p.name: p.read_text() for p in other.iterdir()}, {"t.json": "foreign"})
        self.assertEqual((self.live / ".claude/themes/t.json").read_text(), "{}")
        self.assertEqual(self.read(".tmux.conf"), "new\n")

    def test_folder_that_is_a_link_in_the_live_version_does_not_replace_a_real_one(self) -> None:
        self.install()
        (self.home / ".claude/state").write_text("precious")
        other = self.dir / "other"
        (self.live / ".claude").rename(other)
        (self.live / ".claude").symlink_to(other)
        self.assertEqual(self.run_pass().notes, ["~/.claude: not linked, because a folder is there"])
        self.commit({".claude/CLAUDE.md": None})
        self.run_pass()
        self.assertEqual((self.read(".claude/state"), (other / "CLAUDE.md").read_text()), ("precious", "rules\n"))
        self.commit({".claude/settings.json": "{}"})
        self.run_pass()
        self.assertEqual(json.loads((other / "settings.json").read_text()), SETTINGS)
        self.assertEqual((self.read(".claude/settings.json"), self.read(".claude/state")), ("{}", "precious"))

    def test_link_planted_in_the_live_version_is_replaced_not_written_through(self) -> None:
        self.install()
        victim = self.dir / "victim"
        victim.write_text("safe\n")
        (self.live / ".tmux.conf").unlink()
        (self.live / ".tmux.conf").symlink_to(victim)
        self.commit({".tmux.conf": "new\n"})
        self.run_pass()
        self.assertEqual((victim.read_text(), self.read(".tmux.conf")), ("safe\n", "new\n"))

    def test_old_link_that_could_not_be_removed_is_removed_later(self) -> None:
        self.install()
        themes, away = self.home / ".claude/themes", self.dir / "away"
        themes.rename(away)
        themes.symlink_to(self.dir)
        self.commit({".claude/themes/t.json": None})
        self.run_pass()
        self.run_pass()
        themes.unlink()
        away.rename(themes)
        self.run_pass()
        self.assertFalse(os.path.lexists(themes / "t.json"))

    def test_link_the_job_did_not_make_is_not_removed(self) -> None:
        self.install()
        (self.home / ".tmux.conf").unlink()
        (self.home / ".tmux.conf").symlink_to("/elsewhere")
        self.commit({".tmux.conf": None})
        self.run_pass()
        self.assertEqual(os.readlink(self.home / ".tmux.conf"), "/elsewhere")

    def test_dotfile_cannot_be_where_the_job_keeps_its_files(self) -> None:
        self.install()
        self.commit({".ssh/apply-merged/state.json": "{}", ".local/share": "x\n", ".ssh/config": "fine\n"})
        notes = self.run_pass().notes
        self.assertEqual([note.split(":")[0] for note in notes], [".local/share", ".ssh/apply-merged/state.json"])
        self.assertEqual(self.read(".ssh/config"), "fine\n")
        self.assertEqual(self.state()["applied"], self.git("rev-parse", "HEAD"))
        self.assertFalse(self.live.is_symlink())

    def test_install_changes_nothing_through_a_linked_folder(self) -> None:
        other = self.dir / "other"
        (other / "dotfiles-live").mkdir(parents=True)
        (self.home / ".local").mkdir()
        (self.home / ".local/share").symlink_to(other)
        with self.assertRaisesRegex(am.ApplyError, "~/.local/share is not a real folder"):
            self.install()
        self.assertEqual([p.name for p in other.rglob("*")], ["dotfiles-live"])

    def test_live_folder_behind_a_link_is_refused(self) -> None:
        self.install()
        (self.home / ".local/share").rename(self.dir / "moved")
        (self.home / ".local/share").symlink_to(self.dir / "moved")
        with self.assertRaisesRegex(am.ApplyError, "not where it should be: ~/.local/share is not a real folder"):
            self.run_pass()

    def test_names_that_are_not_text_are_carried_along(self) -> None:
        self.install()
        name = os.fsdecode(b".bad\xff")
        (self.live / name).write_text("mine\n")
        self.commit({".tmux.conf": "new\n"})
        self.run_pass()
        self.assertEqual(self.read(name), "mine\n")
        self.assertEqual(am._describe(am.Outcome(self.first, notes=[f"{name}: x"])), f"live at {self.first[:12]}\n  .bad\\udcff: x")
        am.write_status(self.cfg, out=am.Outcome(self.first, notes=[name]))
        self.assertEqual(json.loads(self.cfg.status.read_text())["notes"], [name])

    # systemd and old versions
    def test_failed_reload_is_repeated_until_it_works(self) -> None:
        self.install()
        self.calls.clear()

        def broken(*_args: str) -> None:
            raise am.ApplyError("daemon-reload failed")

        self.commit({TIMER: "[Timer]\nx\n"})
        for _ in range(2):
            with self.assertRaisesRegex(am.ApplyError, "daemon-reload failed"):
                am.run_pass(self.cfg, self.approve, reload=broken)
        self.run_pass()
        self.run_pass()
        self.assertEqual(self.calls, [("daemon-reload",)])

    def test_reload_that_may_have_happened_is_repeated_after_a_revert(self) -> None:
        self.install()
        self.commit({TIMER: "[Timer]\nx\n"})
        loaded = []

        def then_killed(*_args: str) -> None:
            loaded.append(self.read(TIMER))
            raise KeyboardInterrupt

        with self.assertRaises(KeyboardInterrupt):
            am.run_pass(self.cfg, self.approve, reload=then_killed)
        self.commit({TIMER: "[Timer]\n"})
        am.run_pass(self.cfg, self.approve, reload=lambda *_: loaded.append(self.read(TIMER)))
        self.assertEqual(loaded, ["[Timer]\nx\n", "[Timer]\n"])

    def test_unit_that_is_linked_late_is_loaded_then(self) -> None:
        self.install()
        units, away = self.home / ".config/systemd/user", self.dir / "away"
        units.rename(away)
        units.symlink_to(self.dir)
        self.commit({".config/systemd/user/new.service": "[Service]\n"})
        self.run_pass()
        units.unlink()
        away.rename(units)
        self.calls.clear()
        self.run_pass()
        self.run_pass()
        self.assertEqual((self.read(".config/systemd/user/new.service"), self.calls), ("[Service]\n", [("daemon-reload",)]))

    def test_only_the_newest_versions_are_kept(self) -> None:
        self.install()
        with mock.patch.object(am, "KEEP_VERSIONS", 3):
            for number in range(5):
                self.commit({".tmux.conf": f"{number}\n"})
                self.run_pass()
        kept = sorted((p / ".tmux.conf").read_text() for p in [*self.cfg.versions.iterdir(), self.live])
        self.assertEqual((kept, len(self.state()["versions"])), (["2\n", "3\n", "4\n"], 3))
        self.assertEqual(self.read(".tmux.conf"), "4\n")

    def test_pass_without_changes_builds_nothing(self) -> None:
        self.install()
        before = self.live_now()
        sha = self.commit({"README.md": "r"}, root=".")
        self.assertEqual((self.run_pass().applied, self.live_now()), (sha, before))
        self.assertEqual(self.state()["versions"][before]["sha"], sha)
        self.assertEqual(self.run_pass().applied, sha)

    def test_systemctl_failure_is_an_error(self) -> None:
        tool = self.dir / "systemctl"
        tool.write_text('#!/bin/sh\necho "no $2" >&2\nexit 1\n')
        tool.chmod(0o755)
        with mock.patch.dict(os.environ, {"PATH": f"{self.dir}:{os.environ['PATH']}"}):
            with self.assertRaisesRegex(am.ApplyError, "systemctl daemon-reload failed: no daemon-reload"):
                am._systemctl("daemon-reload")

    def test_state_that_cannot_be_used_stops_a_pass(self) -> None:
        with self.assertRaisesRegex(am.ApplyError, "not where it should be"):
            self.run_pass()
        self.install()
        path = self.cfg.base / "state.json"
        for text, message in (("{", "state.json is damaged"), ('{"applied": "x"}', "no valid applied commit"), (None, "not installed: run the install")):
            path.unlink() if text is None else path.write_text(text)
            with self.assertRaisesRegex(am.ApplyError, message):
                self.run_pass()
        self.assertEqual(self.read(".tmux.conf"), TMUX)

    # Sandboxed commands
    def live_now(self) -> str:
        return (self.live / am.MARK).read_text()

    def test_an_update_waits_for_a_gap_between_sandboxed_commands(self) -> None:
        self.install()
        looks = [True, True, False, True, False, False]
        self.busy = lambda: looks.pop(0)
        sha = self.commit({".tmux.conf": "new\n"})
        out = self.run_pass()
        self.assertEqual((out.applied, out.notes, looks, self.slept), (sha, [], [], 5))
        self.assertEqual(self.read(".tmux.conf"), "new\n")
        self.assertNotIn("postponed", self.state())

    def test_two_quiet_looks_count_only_a_full_second_apart(self) -> None:
        # Each look takes a moment, so the last sleep before the 60 seconds are over is a short one.
        for busy_looks, goes_live in ((58, True), (59, False)):
            with self.subTest(busy_looks=busy_looks):
                self.setUp()
                self.install()
                looks = [True] * busy_looks

                def busy(looks: Any = looks) -> bool:
                    self.now += 0.015625
                    return bool(looks) and looks.pop()

                self.busy = busy
                sha = self.commit({".tmux.conf": "new\n"})
                self.assertEqual(self.run_pass().applied, sha if goes_live else self.first)

    def test_an_update_is_postponed_while_a_sandboxed_command_runs(self) -> None:
        self.install()
        live = self.live_now()
        self.busy = lambda: True
        start = self.now
        sha = self.commit({".tmux.conf": "new\n"})
        out = self.run_pass()
        self.assertEqual((out.applied, out.waiting, self.live_now(), self.slept), (self.first, None, live, am.GAP_WAIT))
        self.assertEqual(out.notes, [f"{sha[:12]}: goes live once no sandboxed command is running, or after about 30 minutes"])
        self.assertEqual((self.read(".tmux.conf"), self.state()["applied"], self.state()["postponed"]), (TMUX, self.first, start))
        self.now = start + am.MAX_POSTPONED - am.GAP_WAIT - 1
        self.assertEqual(self.run_pass().applied, self.first)

    def test_an_update_goes_live_at_the_limit(self) -> None:
        for early in (0, 10, am.GAP_WAIT):  # A pass that starts this long before the limit waits just until then.
            with self.subTest(early=early):
                self.busy = lambda: False
                self.setUp()
                self.install()
                self.busy = lambda: True
                sha = self.commit({".tmux.conf": "new\n"})
                limit = self.now + am.MAX_POSTPONED
                self.run_pass()
                self.now, self.slept = limit - early, 0
                self.assertEqual((self.run_pass().applied, self.slept, self.now), (sha, early, limit))
                self.assertEqual(self.read(".tmux.conf"), "new\n")
                self.assertNotIn("postponed", self.state())

    def test_a_wait_that_was_stopped_counts(self) -> None:
        self.install()
        self.busy = mock.Mock(side_effect=KeyboardInterrupt)
        start = self.now
        self.commit({".tmux.conf": "new\n"})
        with self.assertRaises(KeyboardInterrupt):
            self.run_pass()
        self.assertEqual(self.state()["postponed"], start)

    def test_each_update_is_postponed_anew(self) -> None:
        for how in ("live", "reverted"):
            with self.subTest(how):
                self.setUp()
                self.install()
                self.busy = lambda: True
                self.commit({".tmux.conf": "new\n"})
                self.run_pass()
                if how == "live":
                    self.busy = lambda: False
                else:
                    self.commit({".tmux.conf": TMUX})
                before = self.run_pass().applied
                self.busy = lambda: True
                self.commit({".tmux.conf": "newer\n"})
                self.now += am.MAX_POSTPONED
                self.assertEqual(self.run_pass().applied, before)

    def test_a_clock_set_back_does_not_stop_updates(self) -> None:
        self.install()
        self.busy = lambda: True
        sha = self.commit({".tmux.conf": "new\n"})
        self.run_pass()
        self.now -= 1e5
        self.assertEqual(self.run_pass().applied, sha)

    def test_an_edit_goes_live_while_an_update_is_postponed(self) -> None:
        self.install()
        self.busy = lambda: True
        self.commit({".claude/CLAUDE.md": "new rules\n"})
        self.replace(".tmux.conf", "mine\n")
        self.assertEqual(self.run_pass().applied, self.first)
        self.assertEqual((self.read(".tmux.conf"), self.read(".claude/CLAUDE.md")), ("mine\n", "rules\n"))
        self.assertEqual((self.live / ".tmux.conf").read_text(), "mine\n")
        self.assertTrue((self.home / ".tmux.conf").is_symlink())

    def test_an_edit_alone_is_never_postponed(self) -> None:
        self.install()
        self.busy = lambda: True
        self.replace(".tmux.conf", "mine\n")
        out = self.run_pass()
        self.assertEqual((out.notes, self.slept), ([".tmux.conf: took in a change made in ~"], am.GAP_WAIT))
        self.assertEqual(((self.live / ".tmux.conf").read_text(), "postponed" in self.state()), ("mine\n", False))

    def test_an_edit_made_while_waiting_is_kept(self) -> None:
        self.install()
        looks = [True, False, False]

        def busy() -> bool:
            if len(looks) == 3:
                (self.live / ".tmux.conf").write_text(TMUX.replace("five", "FIVE"))
            return looks.pop(0)

        self.busy = busy
        self.commit({".tmux.conf": TMUX.replace("one", "ONE")})
        self.run_pass()
        self.assertEqual((self.read(".tmux.conf"), self.saved()), ("ONE\ntwo\nthree\nfour\nFIVE\n", {}))

    def test_an_edit_saved_just_before_the_move_stays_in_place_during_the_wait(self) -> None:
        # What is saved right before each swap of the file and its link, and what is seen in ~ from then on.
        one, two, three, four = (("mine\n", 0o644), ("second\n", 0o644), ("third\n", 0o644), ("fourth\n", 0o644))
        cases = (
            ("text", [one], False),
            ("private", [(TMUX, 0o600)], False),
            ("with an update", [one], True),
            ("twice", [one, two], False),
            ("three times", [one, two, three], False),
            ("three times, then private", [one, two, ("second\n", 0o600)], False),
            ("three times with an update", [one, two, three], True),
            ("four times", [one, two, three, four], False),
            ("back to the first text", [one, two, one], False),
        )
        for name, saves, update in cases:
            with self.subTest(name):
                self.setUp()
                self.install()
                if update:  # The live file is the same as the update, until the save.
                    self.commit({".claude/CLAUDE.md": "new rules\n"})
                    (self.live / ".claude/CLAUDE.md").write_text("new rules\n")
                self.replace(".tmux.conf", TMUX)  # Changes nothing, so the dry run expects no switch.
                rename, left, seen = am._rename, list(saves), set()
                text, mode = saves[-1]

                def save_and_rename(*args: Any, swap: bool = False, rename: Any = rename, left: Any = left, update: bool = update) -> None:
                    if swap and left:
                        new_text, new_mode = left.pop(0)
                        self.replace(".tmux.conf", new_text)
                        (self.home / ".tmux.conf").chmod(new_mode)
                        if update:
                            (self.live / ".claude/CLAUDE.md").write_text("rules\n")
                    rename(*args, swap=swap)

                def busy(seen: Any = seen) -> bool:
                    seen.add((self.read(".tmux.conf"), (self.home / ".tmux.conf").stat().st_mode & 0o777))
                    return True

                self.busy = busy
                with mock.patch.object(am, "_rename", save_and_rename):
                    out = self.run_pass()
                self.assertEqual((left, seen, self.slept), ([], {(text, mode)}, am.GAP_WAIT))
                self.assertEqual(out.applied, self.first)
                self.assertEqual(((self.live / ".tmux.conf").read_text(), self.read(".tmux.conf")), (text, text))
                self.assertEqual((self.live / ".tmux.conf").stat().st_mode & 0o777, mode)
                self.assertTrue((self.home / ".tmux.conf").is_symlink())
                self.run_pass()  # Nor does an older save come back later.
                self.assertEqual((self.read(".tmux.conf"), self.saved()), (text, {}))

    def test_an_edit_saved_over_a_link_while_waiting_goes_live_in_that_pass(self) -> None:
        self.install()
        looks = [True, False, False]

        def busy() -> bool:
            if len(looks) == 3:
                self.replace(".tmux.conf", "mine\n")
            return looks.pop(0)

        self.busy = busy
        sha = self.commit({".claude/CLAUDE.md": "new rules\n"})
        self.assertEqual(self.run_pass().applied, sha)
        self.assertEqual(((self.live / ".tmux.conf").read_text(), self.read(".claude/CLAUDE.md")), ("mine\n", "new rules\n"))
        self.assertTrue((self.home / ".tmux.conf").is_symlink())

    def test_every_local_edit_that_needs_a_switch_waits_for_a_gap(self) -> None:
        def saved_over() -> None:
            self.replace(".tmux.conf", "mine\n")

        def open_writer() -> None:
            self.replace(".tmux.conf", "start\n")
            with (self.home / ".tmux.conf").open("a") as writer:
                self.run_pass()
                writer.write("mine\n")

        def during_a_switch() -> None:
            old = self.cfg.versions / self.live_now() / ".tmux.conf"
            self.commit({".claude/CLAUDE.md": "new rules\n"})
            self.run_pass()
            old.write_text("mine\n")

        def private() -> None:
            self.replace(".tmux.conf", TMUX)
            (self.home / ".tmux.conf").chmod(0o600)

        for edit, text in ((saved_over, "mine\n"), (open_writer, "start\nmine\n"), (during_a_switch, "mine\n"), (private, TMUX)):
            with self.subTest(edit.__name__):
                self.setUp()
                self.install()
                edit()
                live, self.slept = self.live_now(), 0
                looks = [True, True, False, False]
                self.busy = lambda looks=looks: looks.pop(0)
                self.run_pass()
                self.assertEqual((self.read(".tmux.conf"), looks, self.slept), (text, [], 3))
                self.assertNotEqual(self.live_now(), live)

    def test_the_old_layout_is_converted_in_a_gap(self) -> None:
        self.old_layout()
        self.replace(".tmux.conf", "mine\n")
        looks = [True, False, False]
        self.busy = lambda: looks.pop(0)
        self.run_pass()
        self.assertEqual((looks, self.slept, self.live.is_symlink(), self.read(".tmux.conf")), ([], 2, False, "mine\n"))

    def test_a_pass_that_does_not_switch_does_not_wait_and_restores_links(self) -> None:
        def nothing() -> None:
            pass

        def placeholder() -> None:
            self.replace(".tmux.conf", "")
            (self.home / ".tmux.conf").chmod(0o444)

        def same_content() -> None:
            self.replace(".tmux.conf", TMUX)

        def readme_only() -> None:
            self.commit({"README.md": "hello\n"}, root=".")

        def reverted() -> None:
            self.commit({".tmux.conf": "new\n"})
            self.commit({".tmux.conf": TMUX})

        for change in (nothing, placeholder, same_content, readme_only, reverted):
            with self.subTest(change.__name__):
                self.setUp()
                self.install()
                live = self.live_now()
                change()
                self.busy = lambda: True
                (self.home / ".claude/CLAUDE.md").rename(self.home / ".claude/.CLAUDE.md.claude-sandbox-quarantine-0")
                out = self.run_pass()
                self.assertEqual((out.applied, out.notes, self.slept), (self.git("rev-parse", "HEAD"), [], 0))
                self.assertEqual((self.read(".claude/CLAUDE.md"), self.live_now()), ("rules\n", live))
                self.assertTrue((self.home / ".tmux.conf").is_symlink())

    def test_a_postponed_update_saves_no_copy_of_an_edit_it_conflicts_with(self) -> None:
        self.install()
        (self.live / ".tmux.conf").write_text("mine\n")
        self.busy = lambda: True
        self.commit({".tmux.conf": "new\n"})
        self.run_pass()
        self.assertEqual((self.read(".tmux.conf"), self.saved(), self.state().get("recent", [])), ("mine\n", {}, []))
        self.busy = lambda: False
        self.run_pass()
        self.assertEqual((self.read(".tmux.conf"), self.saved()), ("new\n", {".tmux.conf": "mine\n"}))

    def test_an_edit_during_the_fetch_causes_no_switch_without_a_gap(self) -> None:
        for how in ("same as the update", "saved twice"):
            with self.subTest(how):
                self.setUp()
                self.install()
                live = self.live_now()
                if how == "same as the update":
                    self.commit({".tmux.conf": "new\n"})
                fetch = am.fetch

                def edit_and_fetch(cfg: Any, how: str = how, fetch: Any = fetch) -> str:
                    (self.live / ".tmux.conf").write_text("new\n")
                    if how == "saved twice":
                        self.replace(".tmux.conf", "new\n")
                    return str(fetch(cfg))

                self.busy = lambda: True
                with mock.patch.object(am, "fetch", edit_and_fetch):
                    out = self.run_pass()
                self.assertEqual((out.applied, self.live_now(), self.slept), (self.git("rev-parse", "HEAD"), live, 0))
                self.assertEqual((self.read(".tmux.conf"), self.saved()), ("new\n", {}))

    def test_an_edit_right_after_the_dry_run_causes_no_switch_without_a_gap(self) -> None:
        def update() -> None:
            (self.live / ".tmux.conf").write_text(TMUX)

        def saved_over() -> None:
            self.replace(".tmux.conf", "mine\n")

        def private() -> None:
            self.replace(".tmux.conf", TMUX)
            (self.home / ".tmux.conf").chmod(0o600)

        def both() -> None:
            update()
            saved_over()

        def saved_again() -> None:
            self.replace(".tmux.conf", "mine\n")

        cases = (
            (update, TMUX, False),
            (saved_over, "mine\n", True),
            (private, TMUX, True),
            (both, "mine\n", False),
            (saved_again, "mine\n", True),
        )
        for edit, text, applied in cases:
            with self.subTest(edit.__name__):
                self.setUp()
                self.install()
                if edit in (update, both):  # The live file is the same as the update, until just after the dry run.
                    self.commit({".tmux.conf": "new\n"})
                    (self.live / ".tmux.conf").write_text("new\n")
                if edit is saved_again:  # The first save changes nothing, so the dry run expects no switch.
                    self.replace(".tmux.conf", TMUX)
                seen: set[tuple[str, int]] = set()  # What programs read in ~ during the wait.

                def busy(seen: Any = seen) -> bool:
                    seen.add((self.read(".tmux.conf"), (self.home / ".tmux.conf").stat().st_mode & 0o777))
                    return True

                self.busy = busy
                gather, trials, live = am._Pass.gather, [], self.live_now()

                def gather_and_edit(work: Any, *args: Any, edit: Any = edit, gather: Any = gather, trials: Any = trials) -> Any:
                    found = gather(work, *args)
                    if work.dry:
                        trials.append(1)
                        if len(trials) == 1:
                            edit()
                    return found

                with mock.patch.object(am._Pass, "gather", gather_and_edit):
                    out = self.run_pass()
                self.assertEqual((out.applied == self.git("rev-parse", "HEAD"), self.slept, len(trials)), (applied, am.GAP_WAIT, 2))
                self.assertEqual((self.read(".tmux.conf"), self.saved(), self.live_now() != live), (text, {}, applied or edit is both))
                self.assertEqual(seen, {(text, 0o600 if edit is private else 0o644)})

    def test_nothing_is_moved_or_saved_before_the_wait(self) -> None:
        self.install()
        old = self.cfg.versions / self.live_now() / ".tmux.conf"
        self.commit({".tmux.conf": "new\n"})
        self.run_pass()
        old.write_text("mine\n")  # Conflicts with what is live now.
        self.replace(".claude/CLAUDE.md", "my rules\n")
        self.busy = mock.Mock(side_effect=KeyboardInterrupt)
        with self.assertRaises(KeyboardInterrupt):
            self.run_pass()
        self.assertEqual((self.saved(), (self.home / ".claude/CLAUDE.md").is_symlink()), ({}, False))
        self.busy = lambda: False
        self.run_pass()
        self.assertEqual((self.saved(), self.read(".claude/CLAUDE.md")), ({".tmux.conf": "mine\n"}, "my rules\n"))

    def test_a_running_sandbox_is_found_by_its_name(self) -> None:
        proc = self.dir / "proc"
        for name, comm in (("1", "systemd"), ("20", "not-bwrap"), ("self", "bwrap"), ("sys", None), ("31", None)):
            (proc / name).mkdir(parents=True)
            if comm:
                (proc / name / "comm").write_text(f"{comm}\n")
        self.assertFalse(IS_SANDBOX_RUNNING(proc))
        (proc / "44").mkdir()
        (proc / "44/comm").write_text("bwrap\n")
        self.assertTrue(IS_SANDBOX_RUNNING(proc))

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

    def test_status_is_not_written_through_a_link(self) -> None:
        self.install()
        victim = self.dir / "victim"
        victim.write_text("safe\n")
        self.cfg.status.parent.mkdir(parents=True)
        self.cfg.status.symlink_to(victim)
        am.write_status(self.cfg, error="boom")
        self.assertEqual((victim.read_text(), self.cfg.status.is_symlink()), ("safe\n", False))
        shutil.rmtree(self.cfg.status.parent)
        self.cfg.status.parent.symlink_to(self.live / ".claude")
        with mock.patch("builtins.print") as printed:
            am.write_status(self.cfg, error="boom")
        self.assertIn("no status written", printed.call_args.args[0])
        self.assertFalse((self.live / ".claude/status.json").exists())

    def test_unexpected_error_reaches_the_status_file(self) -> None:
        self.install()
        with mock.patch.object(am, "Config", return_value=self.cfg), mock.patch.object(am, "run_pass", side_effect=KeyError("odd")):
            with mock.patch.object(am.sys, "argv", ["x", "run"]), mock.patch("builtins.print"):
                self.assertEqual(am.main(), 1)
        self.assertEqual(json.loads(self.cfg.status.read_text())["error"], "KeyError: 'odd'")


if __name__ == "__main__":
    unittest.main()
