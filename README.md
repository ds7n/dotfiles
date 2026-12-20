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
| Give Claude Code secrets it can use but not read | `claude-secure` (below) |

### claude-secure

Starts Claude Code with secrets from a 1Password service account. Sandboxed
commands see a placeholder; the sandbox proxy swaps in the real value only on
HTTPS requests to the hosts you allow. Each launch reads the vault, so adding a
key means adding an item in 1Password and restarting.

Setup, once per machine:
1. Put a read-only service account token for the vault in
   `~/.config/op/claude-sa-token` (mode 600).
2. Enable TLS termination in `~/.config/claude/secure-settings.json`:
   `{"sandbox": {"network": {"tlsTerminate": {}}}}`.
3. Run `claude-secure -s` and answer for each item in the vault (`dev`, or set
   `CLAUDE_SECURE_VAULT`).

Every filled-in field of an item is a secret, exported as `ITEM_FIELD`:
`pypi` / `graphdblite` becomes `PYPI_GRAPHDBLITE`. The `credential` field of
an API Credential item is named `TOKEN`: `github` becomes `GITHUB_TOKEN`
(`url` and `notes` are not secrets). For each item you're asked:

| Question | Answer |
|---|---|
| hosts | where the real value may be sent, comma-separated: `api.github.com,github.com`. Defaults to the item's URL host; `-` disables the item |
| extra env names | names tools need: `GH_TOKEN`, or `NAME:field` if the item has several secrets |

Answers are saved in `~/.config/claude/secure-keys.json` (item title to
`{"hosts": [...], "env": [...]}`). A launch in a terminal asks only about items
it hasn't seen; without a terminal, new items are skipped. `claude-secure -s`
asks about every item again. A disabled item, a bad alias or a name clash is
never exposed; if 1Password is unreachable Claude starts with no secrets.
`claude-secure -c` lists every secret with its hosts and exits non-zero on any
problem.
Tests: `tests/claude-secure.sh`.

## Layout

```
home/                    mirrors ~
  .bashrc .zshrc         thin; both source .config/shell/common.sh
  .config/shell/         shared aliases, env, colors; starship template
  .config/mise/          the tool list
  .config/git/           global ignore and pre-commit secret guard
  .claude/               Claude Code: CLAUDE.md, settings, hooks, skills, agents, commands
  .local/bin/            claude-secure
install.sh
tests/                   script tests
```
