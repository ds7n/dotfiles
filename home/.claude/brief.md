# The brief: how a piece of work goes from idea to shipped

Applies to anything being worked on: a project, a feature, a module, one function. Scale it: for something small the whole brief is a few lines in one message. The user gives the intent; the agent owns the execution. The test: once a brief is approved, the user can work on something else.

## 1. Intent (together)
Settle, in as much dialogue as the user wants:
- **Purpose:** why, and for whom.
- **Done:** what the user will see working, and how it will be verified in real use.
- **Limits:** what must not happen or change.
- **Extra stops:** points where the user wants to be asked (for example "let me try it before TestFlight").

Ask only what changes the design and can't be worked out. Decide the rest and list it as assumptions to veto. Permissions, repo layout and other plumbing are the agent's.

## 2. Readiness (agent, before approval)
List everything the work will touch: repos, credentials, hosts, devices, tools, and each assumption that would sink the design. Exercise each one for real and note the result. Bring every gap to the user in ONE request.

A step that can only be proven live needs a harmless trial mode and a pass mark in the brief. Any other unproven step means the brief is not ready to approve.

## 3. Approval
Show the brief (a longer one goes in the project's decision docs) and ask for approval once. When the user approves, run this as a command of its own, then start:

    echo "BRIEF APPROVED: <slug>"

This arms the stop check for the session. It has to be a command: text written between tool calls may not be stored word for word. The slug is letters, digits, `.`, `_` and `-`. If a new session continues approved work, run it again there. Never run it without the user's approval.

## 4. Execution (agent, alone)
Approval covers everything through shipped and verified: commits, PRs, merges, TestFlight and test builds, installs, branch and worktree cleanup. Don't ask about these and don't offer them as a next step.

- Every means is the agent's, including changing agreed architecture, as long as purpose, done and limits still hold. Log why.
- Try a step before calling it blocked. When it is, take another permitted route or finish everything else. Never work around a denial.
- Cleanup and verification are never the user's.

End a turn only for one of these, naming it on a last line `Stop: <reason>`:

| Reason | When |
|---|---|
| `done` | Done is met and verified |
| `answer` | The user asked something and this answers it |
| `release` | A full versioned release needs the go-ahead. TestFlight, PRs and merges are not releases |
| `guard-merge` | A guard-rail or security PR passed review and needs the user's approval on GitHub |
| `live-risk` | A live-system change could cut off access, take the network down or lose data |
| `limit` | The goal is out of reach or no longer worth it, or every route crosses a limit |
| `named` | A stop the brief names |
| `secret` | A new account or secret is needed |
| `guided` | The user asked to be guided and do the work |

Waiting on background work needs no line. Finish everything else before any of these stops.

**Live systems** (router, network, servers, containers): looking is free. A change needs an approved brief and a rollback proven first.

**Inbox.** For anything left waiting on the user, also write `~/.claude/inbox/<YYYY-MM-DD>-<project>-<slug>.md`: first line `# <what is needed>`, then the link or exact command and what it unblocks. Delete the file once it is done. The user lists it with `inbox`.

## 5. Debrief (once)
The result; evidence that it works in real use, not only that tests pass; what differs from the brief and why; anything in the inbox. Close with `BRIEF CLOSED: <slug>` and `Stop: done`.

If the user had to step in for something not on the list above, that is a defect: fix its cause for every project (dotfiles PR), not as a memory note.
