# ~/.bashrc: interactive bash. Shared settings live in ~/.config/shell/common.sh.
# shellcheck shell=bash
[[ $- != *i* ]] && return

HISTCONTROL=ignoreboth
HISTSIZE=10000
HISTFILESIZE=20000
shopt -s histappend checkwinsize

[ -f "$HOME/.config/shell/common.sh" ] && . "$HOME/.config/shell/common.sh"

# Completion (Linux distro path, then Homebrew)
if ! shopt -oq posix; then
    for _f in /usr/share/bash-completion/bash_completion /etc/bash_completion \
              /opt/homebrew/etc/profile.d/bash_completion.sh; do
        [ -f "$_f" ] && . "$_f" && break
    done
    unset _f
fi

command -v mise     >/dev/null && eval "$(mise activate bash)"
command -v fzf      >/dev/null && eval "$(fzf --bash)"
command -v starship >/dev/null && eval "$(starship init bash)"

# Per-machine extras (untracked)
[ -f "$HOME/.shell.local" ] && . "$HOME/.shell.local"
#eval "$(/home/linuxbrew/.linuxbrew/bin/brew shellenv)"
[ -x "$HOME/.homebrew/bin/brew" ] && eval "$("$HOME/.homebrew/bin/brew" shellenv)"

glow() { command glow -w "$(tput cols)" "$@"; }
