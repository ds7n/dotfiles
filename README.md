# dotfiles

Shell, git, tmux, vim, prompt, CLI tool and Claude Code configuration for
macOS and Debian/Ubuntu. Tokyo Night colors throughout.

## Set up a machine

```bash
git clone https://github.com/ds7n/dotfiles ~/dotfiles
cd ~/dotfiles && ./install.sh
```

`install.sh` is safe to re-run. It:

1. Installs a few OS packages with `apt` or `brew` (`git curl tmux zsh stow btop`).
   Use `-p` to skip this step when you have no `sudo`.
2. Moves any existing file it would replace to `~/.dotfiles-backup/<time>/`.
3. Symlinks everything in `home/` into `~` with [GNU stow](https://www.gnu.org/software/stow/).
4. Downloads the vim and bat Tokyo Night themes.
5. Installs the CLI tools listed in `home/.config/mise/config.toml` with [mise](https://mise.jdx.dev).
6. Asks for this machine's git name and email (stored in `~/.gitconfig.local`, not in the repo).

Preview without changing anything: `./install.sh -n`

## Merged changes go live by themselves

On a machine with the `apply-merged` job, `~` links into `~/.local/share/dotfiles-live/home`,
not into a checkout. Every two minutes the job fetches `main` and applies commits whose pull
request **you** merged, or whose last commit you approved on GitHub before an agent merged it
(theme and display data need no approval). It stops at the first commit without either, and
asks GitHub about it again every ten minutes.

Each update is built as a complete folder in `dotfiles-live/versions`, then swapped with
`home` in one step, so an update is live as a whole or not at all. The last 20 are kept.

`home` is a real folder, not a link to a version. An open Claude Code session remembers where
the links to its settings led. If one leads somewhere else later, it renames
`~/.claude/settings.json`, `~/.claude/CLAUDE.md` or the link to the version after its next
command. With the swap no link ever changes. The next pass makes missing links again.

An update also waits for a moment when no agent is running a sandboxed command, for about 30
minutes at most.

| To... | Do |
|---|---|
| Set it up, once | `python3 -I home/.config/systemd/apply-merged.py install` (run `stow -D` first if `~` links to a checkout) |
| See its state | `python3 -I ~/.ssh/apply-merged/apply-merged.py status` |
| Approve a commit it refused | `python3 -I ~/.ssh/apply-merged/apply-merged.py accept <sha>` |
| Recover from a broken update of the job itself | Merge a revert on GitHub, then `cp ~/.ssh/apply-merged/apply-merged.prev.py ~/.ssh/apply-merged/apply-merged.py` |

- **Local edits:** editing `~/.tmux.conf` and friends still works at once. The edits are carried
  along and combined with later changes. If they conflict, the merged version wins and yours is
  saved in `~/.ssh/apply-merged/backup/`; the status lists it under `recent`.
- **Going back by hand:** move `home` into `versions/` and one of the versions there to `home`.
  Its content is live at once, without local edits that are only in newer versions; those stay in
  `versions/`. Merged changes are applied to it again by the next pass, so revert one on GitHub first.
- **Your own file where a new link goes:** renamed to `<name>.before-dotfiles`.
- **Don't run `install.sh`** on such a machine: it links `~` back to the checkout.

## Agents

- `~/.claude/brief.md`: how work goes from intent to shipped, and when an agent may stop.
- `inbox`: what agents in any project are waiting on you for.
- `claude` and `codex` start through cred-steward when it is installed, so each session has
  the same access. `command claude` starts without it.
- `python3 ~/.claude/hooks/stop-check.py report`: how often the stop check would have sent an
  agent back to work. It only watches (`-m observe` in `settings.json`) until set to `enforce`.

## Day to day

Without that job, files in `~` are links into this repo, so editing `~/.bashrc` edits
`home/.bashrc`. Commit and push when you like; there is no save step.

| To... | Do |
|---|---|
| Add a tool | Add a line to `home/.config/mise/config.toml`, run `mise install` |
| Track a new config file | Move it into `home/` at the same path, run `./install.sh` |
| Machine-specific shell settings | `~/.shell.local` (sourced last, untracked) |
| Machine-specific git settings | `~/.gitconfig.local` (included last, untracked) |
| Remove all links | `stow -D -d ~/dotfiles -t ~ home` |
| Test the PR merge guard hook | `bash tests/guard-pr-merge.test.sh home/.claude/hooks/guard-pr-merge.sh` |
| Give Claude Code or Codex secrets they can use but not read | cred-steward(https://github.com/ds7n/cred-steward) (separate repo) |

## Layout

```
home/                    mirrors ~
  .bashrc .zshrc         thin; both source .config/shell/common.sh
  .config/shell/         shared aliases, env, colors; starship template
  .config/mise/          the tool list
  .config/git/           global ignore and pre-commit secret guard
  .claude/               Claude Code: CLAUDE.md, settings, hooks, skills, agents, commands
  .config/systemd/       the apply-merged job and its timer
tests/                   shell tests for hooks (not linked into ~)
install.sh
```
