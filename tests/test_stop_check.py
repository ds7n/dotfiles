"""Tests for home/.claude/hooks/stop-check.py, driven as the hook is: JSON in, JSON out."""

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any

HOOK = Path(__file__).parent.parent / "home/.claude/hooks/stop-check.py"
APPROVED = "Starting now.\nBRIEF APPROVED: export-csv"


def row(text: str, **extra: Any) -> str:
    return json.dumps({"type": "assistant", "message": {"content": [{"type": "text", "text": text}]}, **extra})


def command(text: str, name: str = "Bash", **extra: Any) -> str:
    block = {"type": "tool_use", "id": "t1", "name": name, "input": {"command": text}}
    return json.dumps({"type": "assistant", "message": {"content": [block]}, **extra})


class StopCheck(unittest.TestCase):
    def setUp(self) -> None:
        self.dir = Path(tempfile.mkdtemp())
        self.transcript = self.dir / "t.jsonl"
        self.log = self.dir / "state/stop-check/log.jsonl"

    def run_hook(self, last: str, *before: str, mode: str = "enforce", raw: str | None = None, home: Path | None = None, **event: Any) -> dict[str, Any] | None:
        self.transcript.write_text("\n".join(before) + "\n")
        payload = {
            "hook_event_name": "Stop",
            "session_id": "s1",
            "transcript_path": str(self.transcript),
            "last_assistant_message": last,
            **event,
        }
        done = subprocess.run(
            [sys.executable, "-I", str(HOOK), "-m", mode],
            timeout=20,
            input=raw if raw is not None else json.dumps(payload),
            capture_output=True,
            text=True,
            check=True,
            env={**os.environ, "XDG_STATE_HOME": str(self.dir / "state")} if home is None else {"HOME": str(home)},
        )
        self.stderr = done.stderr
        return json.loads(done.stdout) if done.stdout.strip() else None

    def logged(self) -> list[dict[str, Any]]:
        return [json.loads(line) for line in self.log.read_text().splitlines()] if self.log.exists() else []

    # Not armed: design talk is never touched or logged.
    def test_no_brief_passes_and_logs_nothing(self) -> None:
        self.assertIsNone(self.run_hook("Should I use option A? Next step: say go", row("Let's design.")))
        self.assertEqual(self.logged(), [])

    def test_closed_brief_disarms(self) -> None:
        self.assertIsNone(self.run_hook("Want me to look?", row(APPROVED), row("BRIEF CLOSED: export-csv")))
        self.assertEqual(self.logged(), [])

    def test_closing_another_brief_leaves_the_active_one_armed(self) -> None:
        both = (row("BRIEF APPROVED: a"), row("BRIEF APPROVED: b"))
        for closed, active in (("a", "b"), ("b", "a"), ("never-approved", "b")):
            self.assertIsNotNone(self.run_hook("Paused.", *both, row(f"BRIEF CLOSED: {closed}")), closed)
            self.assertEqual(self.logged()[-1]["brief"], active)

    def test_closing_every_brief_disarms(self) -> None:
        before = ("BRIEF APPROVED: a", "BRIEF APPROVED: b", "BRIEF CLOSED: a", "BRIEF CLOSED: b")
        self.assertIsNone(self.run_hook("Paused.", *map(row, before)))
        self.assertEqual(self.logged(), [])

    def test_repeating_a_closing_message_does_not_reopen_its_brief(self) -> None:
        close, reply = "BRIEF CLOSED: b", json.dumps({"type": "user", "message": {"content": "ok"}})
        approve_a, approve_b = command('echo "BRIEF APPROVED: a"'), command('echo "BRIEF APPROVED: b"')
        said, ran = json.loads(row(close)), json.loads(command("ls"))
        said["message"]["content"] += ran["message"]["content"]
        # How b was closed for real, before a final message with the same words.
        for closed in (
            (command(f'echo "{close}"'),),
            (row(close), reply),
            (row(close), command("ls")),
            (json.dumps(said),),
            (row(close), row("More.")),
        ):
            # The transcript may or may not hold the final message already.
            for written in ((), (row(close),)):
                with self.subTest(closed=closed, written=written):
                    count = len(self.logged())
                    self.assertIsNone(self.run_hook(close, approve_b, *closed, *written))
                    self.assertEqual(len(self.logged()), count)
                    self.assertIsNotNone(self.run_hook(close, approve_a, approve_b, *closed, *written))
                    self.assertEqual(self.logged()[-1]["brief"], "a")

    def test_a_closing_message_is_checked_whatever_a_subagent_wrote_after_it(self) -> None:
        close = "Paused.\nBRIEF CLOSED: export-csv"
        for after in ((), (row("Done.", isSidechain=True),), (json.dumps({"type": "system", "content": "assistant user"}),)):
            with self.subTest(after=after):
                self.assertIsNotNone(self.run_hook(close, row(APPROVED), row(close), *after))
                self.assertEqual(self.logged()[-1]["brief"], "export-csv")

    def test_approving_again_does_not_need_closing_twice(self) -> None:
        before = ("BRIEF APPROVED: a", "BRIEF APPROVED: a", "BRIEF CLOSED: a")
        self.assertIsNone(self.run_hook("Paused.", *map(row, before)))
        self.assertEqual(self.logged(), [])

    def test_marker_from_subagent_user_or_mid_line_does_not_arm(self) -> None:
        user = json.dumps({"type": "user", "message": {"content": APPROVED}})
        inline = row("Write `BRIEF APPROVED: x` when the user agrees.")
        self.assertIsNone(self.run_hook("Shall I?", row(APPROVED, isSidechain=True), user, inline))
        self.assertEqual(self.logged(), [])

    # The marker as a command: the only form that survives when work starts right away.
    def test_marker_command_arms_and_disarms(self) -> None:
        for quote in ('"', "'"):
            approve = command(f"echo {quote}BRIEF APPROVED: export-csv{quote}")
            self.assertIsNotNone(self.run_hook("The PR is open.", approve), quote)
            self.assertEqual([(r["why"], r["brief"]) for r in self.logged()][-1], ("no-reason", "export-csv"))
        count = len(self.logged())
        self.assertIsNone(self.run_hook("The PR is open.", approve, command('echo "BRIEF CLOSED: export-csv"')))
        self.assertEqual(len(self.logged()), count)

    def test_a_close_command_for_another_brief_does_not_disarm(self) -> None:
        approve, other = command('echo "BRIEF APPROVED: a"'), command('echo "BRIEF CLOSED: b"')
        self.assertIsNotNone(self.run_hook("The PR is open.", approve, other))
        self.assertEqual([(r["why"], r["brief"]) for r in self.logged()], [("no-reason", "a")])

    def test_only_the_bare_command_from_the_main_agent_arms(self) -> None:
        marker = 'echo "BRIEF APPROVED: x"'
        for text in (
            "grep 'BRIEF APPROVED: x' log",
            f"{marker} >> notes.md",
            f"cd /tmp && {marker}",
            f"{marker}\nrm notes",
            'echo "BRIEF APPROVED: <slug>"',
            'echo "BRIEF APPROVED: $(id)"',
            'echo "BRIEF APPROVED: "',
            "echo \"BRIEF APPROVED: x'",
        ):
            self.assertIsNone(self.run_hook("Shall I?", command(text)), text)
        self.assertIsNone(self.run_hook("Shall I?", command(marker, isSidechain=True)))
        self.assertIsNone(self.run_hook("Shall I?", command(marker, name="Write")))
        self.assertEqual(self.logged(), [])

    # Armed: a reason is required.
    def test_missing_reason_is_sent_back_with_the_reasons(self) -> None:
        out = self.run_hook("The PR is open.", row(APPROVED))
        assert out is not None
        self.assertEqual(out["decision"], "block")
        self.assertIn("guard-merge:", out["reason"])
        self.assertEqual([(r["why"], r["brief"]) for r in self.logged()], [("no-reason", "export-csv")])

    def test_unknown_reason_is_sent_back(self) -> None:
        self.assertIsNotNone(self.run_hook("Stop: tired", row(APPROVED)))
        self.assertEqual(self.logged()[0]["why"], "unknown-reason")

    def test_every_listed_reason_passes(self) -> None:
        for reason in ("done", "answer", "release", "guard-merge", "live-risk", "limit", "named", "secret", "guided"):
            self.assertIsNone(self.run_hook(f"Report.\n\nStop: {reason}", row(APPROVED)), reason)
            self.assertEqual(self.logged()[-1]["why"], reason)

    def test_reason_inside_a_code_block_does_not_count(self) -> None:
        self.assertIsNotNone(self.run_hook("```\nStop: done\n```", row(APPROVED)))
        self.assertEqual(self.logged()[0]["why"], "no-reason")

    # Armed: done must not hand work back.
    def test_done_with_a_handoff_is_sent_back(self) -> None:
        for text in ('Next step: say "merge it".', "Want me to open the PR?", "Should I clean up the branch?"):
            out = self.run_hook(f"Built.\n{text}\nStop: done", row(APPROVED))
            assert out is not None, text
            self.assertIn("do it yourself", out["reason"])
            self.assertEqual(self.logged()[-1]["why"], "handoff")

    def test_real_stop_may_ask(self) -> None:
        self.assertIsNone(self.run_hook("Should I release 2.0?\nStop: release", row(APPROVED)))

    def test_closing_message_is_still_checked(self) -> None:
        self.assertIsNotNone(self.run_hook("BRIEF CLOSED: export-csv\nNext step: say go", row(APPROVED)))
        self.assertIsNone(self.run_hook("Shipped.\nBRIEF CLOSED: export-csv\nStop: done", row(APPROVED)))

    def test_closing_message_already_in_transcript_is_still_checked(self) -> None:
        closing = "BRIEF CLOSED: export-csv\nNext step: say go"
        self.assertIsNotNone(self.run_hook(closing, row(APPROVED), row(closing)))

    def test_background_work_passes(self) -> None:
        self.assertIsNone(self.run_hook("Waiting for CI.", row(APPROVED), background_tasks=[{"id": "1"}]))
        self.assertEqual(self.logged()[0]["why"], "waiting")

    # Loops, modes, questions, failures.
    def test_never_pushes_twice_in_a_row(self) -> None:
        self.assertIsNone(self.run_hook("Still here.", row(APPROVED), stop_hook_active=True))
        self.assertTrue(self.logged()[0]["repeat"])

    def test_observe_logs_but_never_blocks(self) -> None:
        self.assertIsNone(self.run_hook("The PR is open.", row(APPROVED), mode="observe"))
        self.assertEqual([(r["mode"], r["push"]) for r in self.logged()], [("observe", True)])
        self.assertEqual(self.log.stat().st_mode & 0o777, 0o600)

    def test_question_denied_only_when_armed(self) -> None:
        event = {"hook_event_name": "PreToolUse", "tool_name": "AskUserQuestion", "last_assistant_message": None}
        self.assertIsNone(self.run_hook("", row("Designing."), **event))
        out = self.run_hook("", row(APPROVED), **event)
        assert out is not None
        self.assertEqual(out["hookSpecificOutput"]["permissionDecision"], "deny")

    def test_bad_input_fails_open(self) -> None:
        self.assertIsNone(self.run_hook("", raw="not json"))
        self.assertIsNone(self.run_hook("Hi", transcript_path="/nonexistent"))
        self.assertIsNone(self.run_hook("Hi", "{broken \"assistant\"", row(APPROVED)[:-5]))

    # The log: the hook runs outside the sandbox, so it must not be steered through a link.
    def assert_refused(self) -> None:
        """A stop whose log is refused is still judged, and says why it was not logged."""
        out = self.run_hook("The PR is open.", row(APPROVED))
        assert out is not None
        self.assertEqual(out["decision"], "block")
        self.assertIn("stop-check: not logged:", self.stderr)

    def victim(self) -> Path:
        path = self.dir / "victim"
        path.write_text("precious\n")
        self.log.parent.mkdir(parents=True)
        return path

    def test_log_that_is_a_symlink_is_not_written_through(self) -> None:
        victim = self.victim()
        self.log.symlink_to(victim)
        self.assert_refused()
        self.assertEqual(victim.read_text(), "precious\n")

    def test_dangling_log_symlink_creates_nothing(self) -> None:
        self.log.parent.mkdir(parents=True)
        self.log.symlink_to(self.dir / "new-file")
        self.assert_refused()
        self.assertFalse((self.dir / "new-file").exists())

    def test_no_folder_on_the_way_from_home_may_be_a_link(self) -> None:
        for linked in (None, ".local", ".local/state", ".local/state/stop-check"):
            with self.subTest(linked=linked):
                home = self.dir / f"home-{str(linked).count('/')}-{linked is None}"
                other = self.dir / f"{home.name}-other"
                home.mkdir()
                if linked is not None:
                    rest = Path(".local/state/stop-check").relative_to(linked)
                    (other / rest).mkdir(parents=True)
                    (other / rest / "log.jsonl").write_text("precious\n")
                    (home / linked).parent.mkdir(parents=True, exist_ok=True)
                    (home / linked).symlink_to(other)
                out = self.run_hook("The PR is open.", row(APPROVED), home=home)
                assert out is not None
                self.assertEqual(out["decision"], "block")
                if linked is None:
                    self.assertEqual(len((home / ".local/state/stop-check/log.jsonl").read_text().splitlines()), 1)
                else:
                    self.assertIn("stop-check: not logged:", self.stderr)
                    self.assertEqual((other / rest / "log.jsonl").read_text(), "precious\n")

    def test_linked_state_folder_is_not_written_into(self) -> None:
        other = self.dir / "other"
        other.mkdir()
        (other / "log.jsonl").write_text("precious\n")
        self.log.parent.parent.mkdir()
        self.log.parent.symlink_to(other)
        self.assert_refused()
        self.assertEqual([(p.name, p.read_text()) for p in other.iterdir()], [("log.jsonl", "precious\n")])

    def test_dangling_state_folder_link_creates_nothing(self) -> None:
        self.log.parent.parent.mkdir()
        self.log.parent.symlink_to(self.dir / "new-folder")
        self.assert_refused()
        self.assertFalse((self.dir / "new-folder").exists())

    def test_hard_linked_log_is_not_written_to(self) -> None:
        victim = self.victim()
        os.link(victim, self.log)
        self.assert_refused()
        self.assertEqual(victim.read_text(), "precious\n")

    def test_pipe_as_log_does_not_hang_the_stop(self) -> None:
        self.log.parent.mkdir(parents=True)
        os.mkfifo(self.log)
        self.assert_refused()

    def test_log_appends_and_a_linked_parent_of_the_state_folder_is_fine(self) -> None:
        (self.dir / "real").mkdir()
        (self.dir / "state").symlink_to(self.dir / "real")
        for _ in range(2):
            self.run_hook("The PR is open.", row(APPROVED))
        self.assertEqual([r["why"] for r in self.logged()], ["no-reason", "no-reason"])
        self.assertEqual(self.stderr, "")


if __name__ == "__main__":
    unittest.main()
