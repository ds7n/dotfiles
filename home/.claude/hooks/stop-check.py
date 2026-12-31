#!/usr/bin/env python3
"""Stop check: once a brief is approved, an agent may stop only for an agreed reason.

Runs as a Claude Code hook on ``Stop`` and on ``PreToolUse`` for ``AskUserQuestion``.
A session is armed when the agent runs ``echo "BRIEF APPROVED: <slug>"`` and disarmed by
``BRIEF CLOSED: <slug>`` with the same slug (see ~/.claude/brief.md). Before approval the
check does nothing: stopping to talk is what design is for.

The marker is a command because Claude Code may store the text an agent writes between
tool calls only as a summary, so a marker written there is lost. Commands and final
messages are stored word for word; a marker line in stored text counts too.

Armed, the final message must carry a line ``Stop: <reason>`` with a reason from REASONS,
and a ``done`` or ``answer`` message must not hand the user a step.

Modes: ``observe`` only logs what it would have done; ``enforce`` sends the agent back,
at most once in a row. It fails open: an error here never blocks a session.

    stop-check.py -m observe     hook mode, JSON on stdin
    stop-check.py report         what the log says
"""

import argparse
import contextlib
import json
import os
import re
import stat
import sys
from collections import Counter
from collections.abc import Iterable, Iterator
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

REASONS = {
    "done": "the brief's definition of done is met and verified",
    "answer": "the user asked something and this answers it",
    "release": "a full versioned release needs the user's go-ahead",
    "guard-merge": "a guard-rail or security PR passed review and needs the user's approval on GitHub",
    "live-risk": "a live change could cut off access, take the network down or lose data",
    "limit": "the goal is out of reach, or every route crosses a limit",
    "named": "a stop the brief names",
    "secret": "a new account or secret is needed",
    "guided": "the user asked to be guided and do the work",
}
# With these reasons, handing the user a step contradicts the reason itself.
NO_HANDOFF = frozenset({"done", "answer"})

_MARKER = re.compile(r"^\s*BRIEF (APPROVED|CLOSED): *(\S.*?)\s*$", re.MULTILINE)
_MARKER_COMMAND = re.compile(r"""echo (["'])(BRIEF (?:APPROVED|CLOSED): *[\w.-]+)\1""")
_STOP = re.compile(r"^\s*Stop: *([a-z-]+)", re.MULTILINE)
_HANDOFF = re.compile(
    r"\bnext steps?\b\W{0,4}:"
    r"|\b(?:say|reply|type)\b (?:\"|'|`|\u201c|go\b|the word)"
    r"|\b(?:want|would you like) me to\b"
    r"|\b(?:shall|should) i\b"
    r"|\blet me know (?:if|when)\b"
    r"|\bwhen you(?:'re| are) ready\b",
    re.IGNORECASE,
)
_TAIL = 700
STATE = Path(os.environ.get("XDG_STATE_HOME", Path.home() / ".local/state")) / "stop-check"


@dataclass(frozen=True)
class Verdict:
    """What the check decided about one stop.

    Attributes:
        push: Whether the agent should go back to work.
        why: Short code for the log.
        message: What the agent is told when pushed.
    """

    push: bool
    why: str
    message: str = ""


def earlier_texts(lines: Iterable[str], last: str) -> list[str]:
    """Return the main agent's messages and markers before its final message, oldest first.

    The transcript may or may not hold the final message yet. If it does, nothing follows it
    there, so the same words before a command or a reply by the user are an earlier message.
    """
    texts: list[str] = []
    final = False  # Whether the newest text is the final message, as far as read.
    for line in lines:
        if '"assistant"' not in line and '"user"' not in line:
            continue
        try:
            row = json.loads(line)
        except json.JSONDecodeError:
            continue
        if not isinstance(row, dict) or row.get("type") not in ("assistant", "user") or row.get("isSidechain"):
            continue
        final = False
        if row["type"] == "user":
            continue
        content = (row.get("message") or {}).get("content")
        for block in content if isinstance(content, list) else []:
            if not isinstance(block, dict):
                continue
            if block.get("type") == "text":
                texts.append(str(block.get("text", "")))
                final = texts[-1].strip() == last.strip()
            elif block.get("type") == "tool_use":
                final = False
                if marker := _command_marker(block):
                    texts.append(marker)
    return texts[:-1] if final else texts


def _command_marker(block: dict[str, Any]) -> str | None:
    """Return the marker a tool call records, or None.

    Only a Bash command that is nothing but the echo counts, so a search or a script
    that mentions the marker does not arm the session.
    """
    if block.get("name") != "Bash" or not isinstance(block.get("input"), dict):
        return None
    found = _MARKER_COMMAND.fullmatch(str(block["input"].get("command", "")).strip())
    return found[2] if found else None


def armed_brief(texts: Iterable[str], last: str) -> str | None:
    """Return the latest approved brief that is still open, or None.

    Args:
        texts: Earlier messages, oldest first, without ``last``.
        last: The final message. A brief closed in it still counts as open for this
            stop, so closing a brief does not skip the check on its own debrief.
    """
    briefs: list[str] = []  # Still open, latest approval last.
    for text in texts:
        for kind, name in _MARKER.findall(text):
            if name in briefs:
                briefs.remove(name)
            if kind == "APPROVED":
                briefs.append(name)
    briefs += [name for kind, name in _MARKER.findall(last) if kind == "APPROVED"]
    return briefs[-1] if briefs else None


def _outside_code(text: str) -> str:
    return re.sub(r"```.*?(?:```|\Z)", "", text, flags=re.DOTALL)


def judge_stop(last: str, *, waiting: bool) -> Verdict:
    """Decide on a stop in an armed session.

    Args:
        last: The agent's final message.
        waiting: Whether background work is still running, which wakes the agent again.
    """
    if waiting:
        return Verdict(False, "waiting")
    prose = _outside_code(last)
    found = _STOP.findall(prose)
    reason = found[-1] if found else None
    if reason not in REASONS:
        options = "; ".join(f"{name}: {text}" for name, text in REASONS.items())
        return Verdict(
            True,
            "no-reason" if reason is None else "unknown-reason",
            "The approved brief covers everything through shipped and verified. If work is "
            "left, do it now. If you must stop, end with a line 'Stop: <reason>', one of: "
            f"{options}.",
        )
    if reason in NO_HANDOFF and _HANDOFF.search(prose[-_TAIL:]):
        return Verdict(
            True,
            "handoff",
            f"You stopped with '{reason}' but hand the user a step or ask for a go-ahead. The "
            "approved brief already covers it: do it yourself, or name the reason that applies.",
        )
    return Verdict(False, reason)


def judge_question() -> Verdict:
    """Decide on an AskUserQuestion call in an armed session."""
    return Verdict(
        True,
        "question",
        "The brief is approved, so decide this yourself and log why. If it truly is the user's, "
        "finish everything else first, then raise it in the final message.",
    )


def _read_lines(path: str) -> Iterator[str]:
    with Path(path).open(encoding="utf-8", errors="replace") as handle:
        yield from handle


def _open_log() -> int:
    """Open the log for appending, refusing anything that could aim the write elsewhere.

    The hook runs outside the agent's sandbox, so a link planted at the log, or at a folder on
    the way to it from your home, would otherwise have it append to another file of yours.
    """
    top = Path.home() if STATE.is_relative_to(Path.home()) else STATE.parent
    top.mkdir(parents=True, exist_ok=True)
    folder = os.open(top, os.O_RDONLY | os.O_DIRECTORY)
    try:
        for part in STATE.relative_to(top).parts:
            with contextlib.suppress(FileExistsError):
                os.mkdir(part, 0o700, dir_fd=folder)
            below = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=folder)
            os.close(folder)
            folder = below
        # Non-blocking, so a pipe planted here cannot stall the stop.
        flags = os.O_WRONLY | os.O_APPEND | os.O_CREAT | os.O_NOFOLLOW | os.O_NONBLOCK
        fd = os.open("log.jsonl", flags, 0o600, dir_fd=folder)
    finally:
        os.close(folder)
    info = os.fstat(fd)
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
        os.close(fd)
        raise OSError("log.jsonl is not a plain file with a single name")
    return fd


def _log(entry: dict[str, Any]) -> None:
    """Append one entry, or say why not: an unwritable log must not change the verdict."""
    try:
        with os.fdopen(_open_log(), "a", encoding="utf-8") as handle:
            handle.write(json.dumps(entry) + "\n")
    except OSError as error:
        print(f"stop-check: not logged: {type(error).__name__}: {error}", file=sys.stderr)


def run_hook(event: dict[str, Any], mode: str) -> dict[str, Any] | None:
    """Handle one hook event; return the JSON to print, or None to let it pass."""
    transcript = event.get("transcript_path") or ""
    last = str(event.get("last_assistant_message") or "")
    asking = event.get("hook_event_name") == "PreToolUse"
    texts = earlier_texts(_read_lines(transcript), last) if transcript and Path(transcript).is_file() else []
    brief = armed_brief(texts, last)
    if brief is None:
        return None
    if asking:
        verdict = judge_question()
    else:
        verdict = judge_stop(last, waiting=bool(event.get("background_tasks")))
    repeat = bool(event.get("stop_hook_active"))
    _log(
        {
            "at": datetime.now(UTC).isoformat(timespec="seconds"),
            "mode": mode,
            "session": event.get("session_id"),
            "cwd": event.get("cwd"),
            "brief": brief,
            "repeat": repeat,
            **asdict(verdict),
            "tail": last[-300:],
        }
    )
    if mode != "enforce" or not verdict.push or repeat:
        return None
    if asking:
        return {
            "hookSpecificOutput": {
                "hookEventName": "PreToolUse",
                "permissionDecision": "deny",
                "permissionDecisionReason": verdict.message,
            }
        }
    return {"decision": "block", "reason": verdict.message}


def report() -> str:
    """Summarize the log: how often it would have pushed, and the cases to judge."""
    path = STATE / "log.jsonl"
    if not path.is_file():
        return "No approved brief has stopped yet: nothing logged."
    rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
    pushes = [r for r in rows if r["push"]]
    lines = [
        f"{len(rows)} stops in {len({r['session'] for r in rows})} sessions with an approved brief; "
        f"{len(pushes)} would be sent back.",
        "Reasons: " + ", ".join(f"{why} {n}" for why, n in Counter(r["why"] for r in rows).most_common()),
    ]
    for row in pushes[-30:]:
        tail = " ".join(row["tail"].split())[-160:]
        lines.append(f"- {row['at']} {row['why']} [{row['brief']}] ...{tail}")
    return "\n".join(lines)


def main() -> int:
    """Command-line entry point."""
    parser = argparse.ArgumentParser(description="Check that an agent with an approved brief stops only for an agreed reason.")
    parser.add_argument("command", nargs="?", choices=["hook", "report"], default="hook")
    parser.add_argument("-m", "--mode", choices=["observe", "enforce"], default="observe")
    args = parser.parse_args()
    if args.command == "report":
        print(report())
        return 0
    try:
        event = json.load(sys.stdin)
        output = run_hook(event if isinstance(event, dict) else {}, args.mode)
    except Exception as error:  # noqa: BLE001 (top level of a hook: fail open, never block a session)
        print(f"stop-check: {type(error).__name__}: {error}", file=sys.stderr)
        return 0
    if output is not None:
        print(json.dumps(output))
    return 0


if __name__ == "__main__":
    sys.exit(main())
