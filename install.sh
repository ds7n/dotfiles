#!/usr/bin/env bash
# Set up this machine from the dotfiles repo (macOS or Debian/Ubuntu).
# Safe to re-run: existing files are moved to ~/.dotfiles-backup/<time>/ first.
set -euo pipefail

REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PKG="home"
THEMES="https://raw.githubusercontent.com/folke/tokyonight.nvim/main/extras"

B=$'\e[34m'; G=$'\e[32m'; Y=$'\e[33m'; R=$'\e[31m'; N=$'\e[0m'
info() { printf '%s==>%s %s\n' "$B" "$N" "$1"; }
ok()   { printf '%s ok%s %s\n' "$G" "$N" "$1"; }
warn() { printf '%s  !%s %s\n' "$Y" "$N" "$1"; }
die()  { printf '%serror:%s %s\n' "$R" "$N" "$1" >&2; exit 1; }

usage() {
    cat <<USAGE
Usage: $(basename "$0") [-n] [-p] [-h]
  -n, --dry-run        Show what would be linked or backed up; change nothing
  -p, --no-packages    Skip apt/brew (no sudo); install everything else
  -h, --help           Show this help
USAGE
}

DRY=0; PACKAGES=1
while [[ $# -gt 0 ]]; do
    case "$1" in
        -n|--dry-run)     DRY=1 ;;
        -p|--no-packages) PACKAGES=0 ;;
        -h|--help)        usage; exit 0 ;;
        *) usage >&2; die "unknown option: $1" ;;
    esac
    shift
done

# 1. OS packages: the few things mise doesn't cover
install_packages() {
    if [[ "$(uname -s)" == "Darwin" ]]; then
        command -v brew >/dev/null || die "Homebrew is required on macOS: https://brew.sh"
        brew install git tmux stow btop
    elif command -v apt-get >/dev/null; then
        sudo apt-get update -qq
        sudo apt-get install -y git curl tmux zsh stow btop
    else
        warn "No apt or brew: install git curl tmux zsh stow btop yourself"
    fi
}

# 2. Move aside real files that would block a link (stow never overwrites)
backup_conflicts() {
    local backup rel target moved=0
    backup="$HOME/.dotfiles-backup/$(date +%Y%m%d-%H%M%S)"
    while IFS= read -r rel; do
        # A symlinked parent folder (e.g. ~/.claude/skills/x -> elsewhere) would make
        # stow write through it: move the link itself aside, never its contents.
        local sub="" part linked=0
        while IFS= read -r part; do
            sub="${sub:+$sub/}$part"
            [[ -L "$HOME/$sub" ]] || continue
            if (( DRY )); then warn "would back up link ~/$sub"; linked=1; break; fi
            mkdir -p "$backup/$(dirname "$sub")"
            mv "$HOME/$sub" "$backup/$sub"
            moved=1
            break
        done < <(dirname "$rel" | tr '/' '\n' | grep -v '^\.$')
        (( linked )) && continue
        target="$HOME/$rel"
        [[ -e "$target" || -L "$target" ]] || continue
        [[ "$(readlink -f "$target")" == "$REPO/$PKG/$rel" ]] && continue
        if (( DRY )); then
            warn "would back up ~/$rel"
            continue
        fi
        mkdir -p "$backup/$(dirname "$rel")"
        mv "$target" "$backup/$rel"
        moved=1
    done < <(cd "$REPO/$PKG" && find . -type f | sed 's#^\./##')
    if (( moved )); then ok "Backed up replaced files to $backup"; fi
}

# 3. Downloadable assets (not stored in the repo)
fetch_themes() {
    mkdir -p "$HOME/.vim/colors" "$HOME/.config/bat/themes" \
             "$HOME/.vim/.backup" "$HOME/.vim/.swap" "$HOME/.vim/.undo"
    curl -fsSL "$THEMES/vim/colors/tokyonight-night.vim" -o "$HOME/.vim/colors/tokyonight-night.vim"
    curl -fsSL "$THEMES/sublime/tokyonight_night.tmTheme" -o "$HOME/.config/bat/themes/tokyonight_night.tmTheme"
    ok "Themes downloaded (vim, bat)"
}

# 4. Per-machine git identity, kept out of the repo
git_identity() {
    [[ -f "$HOME/.gitconfig.local" ]] && return 0
    if [[ ! -t 0 ]]; then
        warn "Set your git identity: git config --file ~/.gitconfig.local user.email you@example.com"
        return 0
    fi
    local name email
    read -rp "git user.name for this machine (blank to skip): " name
    [[ -z "$name" ]] && return 0
    read -rp "git user.email: " email
    git config --file "$HOME/.gitconfig.local" user.name "$name"
    git config --file "$HOME/.gitconfig.local" user.email "$email"
    ok "Wrote ~/.gitconfig.local"
}

if (( DRY )); then
    info "Dry run"
    backup_conflicts
    command -v stow >/dev/null && stow -n -v --no-folding -d "$REPO" -t "$HOME" -R "$PKG"
    exit 0
fi

if (( PACKAGES )); then info "OS packages"; install_packages; fi
command -v stow >/dev/null || die "stow is required (install it, or drop -p)"

info "Linking configs into ~"
backup_conflicts
stow --no-folding -d "$REPO" -t "$HOME" -R "$PKG"
ok "Linked $PKG/ into ~"

info "Themes"
fetch_themes

info "CLI tools (mise)"
if ! command -v mise >/dev/null && [[ ! -x "$HOME/.local/bin/mise" ]]; then
    curl -fsSL https://mise.run | sh
fi
MISE="$(command -v mise || echo "$HOME/.local/bin/mise")"
"$MISE" install
"$MISE" exec -- bat cache --build >/dev/null && ok "bat theme cache built"

info "Git identity"
git_identity

ok "Done. Open a new shell (or: exec \$SHELL -l)"
