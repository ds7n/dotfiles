# ~/.profile: login shells (sh, and bash via ~/.bash_profile).
# shellcheck shell=sh
[ -d "$HOME/.local/bin" ] && PATH="$HOME/.local/bin:$PATH"
[ -d "$HOME/bin" ] && PATH="$HOME/bin:$PATH"
export PATH

# Interactive bash login shells (tmux panes, SSH) still want ~/.bashrc
if [ -n "$BASH_VERSION" ] && [ -f "$HOME/.bashrc" ]; then
    . "$HOME/.bashrc"
fi
