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

## Day to day

Files in `~` are links into this repo, so editing `~/.bashrc` edits
`home/.bashrc`. Commit and push when you like; there is no save step.

| To... | Do |
|---|---|
| Add a tool | Add a line to `home/.config/mise/config.toml`, run `mise install` |
| Track a new config file | Move it into `home/` at the same path, run `./install.sh` |
| Machine-specific shell settings | `~/.shell.local` (sourced last, untracked) |
| Machine-specific git settings | `~/.gitconfig.local` (included last, untracked) |
| Remove all links | `stow -D -d ~/dotfiles -t ~ home` |
| Test the PR merge guard hook | `bash tests/guard-pr-merge.test.sh home/.claude/hooks/guard-pr-merge.sh` |
| Give Claude Code or Codex secrets they can use but not read | [cred-steward](https://github.com/ds7n/cred-steward) (separate repo) |

## Layout

```
home/                    mirrors ~
  .bashrc .zshrc         thin; both source .config/shell/common.sh
  .config/shell/         shared aliases, env, colors; starship template
  .config/mise/          the tool list
  .config/git/           global ignore and pre-commit secret guard
  .claude/               Claude Code: CLAUDE.md, settings, hooks, skills, agents, commands
  .config/systemd/user/  pr-reviewer timer (the PR review gate, see .claude/github.md)
tests/                   shell tests for hooks (not linked into ~)
install.sh
```
