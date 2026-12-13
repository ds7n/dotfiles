# ~/.zshrc: interactive zsh. Shared settings live in ~/.config/shell/common.sh.

HISTFILE="$HOME/.zsh_history"
HISTSIZE=10000
SAVEHIST=20000
setopt APPEND_HISTORY HIST_IGNORE_DUPS HIST_IGNORE_SPACE SHARE_HISTORY

[ -f "$HOME/.config/shell/common.sh" ] && . "$HOME/.config/shell/common.sh"

autoload -Uz compinit && compinit

command -v mise     >/dev/null && eval "$(mise activate zsh)"
command -v fzf      >/dev/null && source <(fzf --zsh)
command -v starship >/dev/null && eval "$(starship init zsh)"

# Per-machine extras (untracked)
[ -f "$HOME/.shell.local" ] && . "$HOME/.shell.local"
