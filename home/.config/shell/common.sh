# ~/.config/shell/common.sh: shared by bash and zsh (interactive shells).
# shellcheck shell=bash
# Environment, PATH, colors, aliases and small functions. Shell-specific
# setup (history, completion, prompt init) lives in ~/.bashrc and ~/.zshrc.

# --- Environment ---
export XDG_CONFIG_HOME="${XDG_CONFIG_HOME:-$HOME/.config}"   # macOS tools default to ~/Library otherwise
export EDITOR=vim
export VISUAL=vim
export RIPGREP_CONFIG_PATH="$XDG_CONFIG_HOME/rg/config"
export MANPAGER="sh -c 'sed -u -e \"s/\\x1B\[[0-9;]*m//g; s/.\\x08//g\" | bat -l man -p'"

# --- PATH (prepend only if present and not already there) ---
_path_prepend() {
    [ -d "$1" ] || return 0
    case ":$PATH:" in *":$1:"*) ;; *) PATH="$1:$PATH" ;; esac
}
_path_prepend "$HOME/go/bin"
_path_prepend "$HOME/.local/go/bin"
_path_prepend "$HOME/.cargo/bin"
_path_prepend "$HOME/.opencode/bin"
_path_prepend "$HOME/bin"
_path_prepend "$HOME/.local/bin"
export PATH
unset -f _path_prepend

# --- Tokyo Night colors ---
export LS_COLORS="\
di=38;2;122;162;247:ln=38;2;125;207;255:ex=38;2;158;206;106:fi=0:\
pi=38;2;224;175;104:so=38;2;187;154;247:bd=38;2;224;175;104;1:cd=38;2;224;175;104;1:\
or=38;2;247;118;142:mi=38;2;247;118;142;9:su=38;2;247;118;142;1:sg=38;2;224;175;104;1:\
*.tar=38;2;255;158;100:*.gz=38;2;255;158;100:*.tgz=38;2;255;158;100:*.zip=38;2;255;158;100:\
*.7z=38;2;255;158;100:*.bz2=38;2;255;158;100:*.xz=38;2;255;158;100:*.zst=38;2;255;158;100:\
*.rar=38;2;255;158;100:*.deb=38;2;255;158;100:*.rpm=38;2;255;158;100:*.jar=38;2;255;158;100:\
*.jpg=38;2;187;154;247:*.jpeg=38;2;187;154;247:*.png=38;2;187;154;247:*.gif=38;2;187;154;247:\
*.bmp=38;2;187;154;247:*.svg=38;2;187;154;247:*.webp=38;2;187;154;247:*.ico=38;2;187;154;247:\
*.mp3=38;2;125;207;255:*.flac=38;2;125;207;255:*.wav=38;2;125;207;255:*.ogg=38;2;125;207;255:\
*.mp4=38;2;125;207;255:*.mkv=38;2;125;207;255:*.avi=38;2;125;207;255:*.webm=38;2;125;207;255:\
*.mov=38;2;125;207;255:\
*.py=38;2;158;206;106:*.rs=38;2;158;206;106:*.go=38;2;158;206;106:*.js=38;2;158;206;106:\
*.ts=38;2;158;206;106:*.sh=38;2;158;206;106:*.c=38;2;158;206;106:*.cpp=38;2;158;206;106:\
*.h=38;2;158;206;106:*.java=38;2;158;206;106:*.rb=38;2;158;206;106:*.lua=38;2;158;206;106:\
*.toml=38;2;224;175;104:*.yaml=38;2;224;175;104:*.yml=38;2;224;175;104:*.json=38;2;224;175;104:\
*.xml=38;2;224;175;104:*.ini=38;2;224;175;104:*.cfg=38;2;224;175;104:*.conf=38;2;224;175;104:\
*.md=38;2;169;177;214:*.txt=38;2;169;177;214:*.rst=38;2;169;177;214:\
*.log=38;2;86;95;137:*.bak=38;2;86;95;137:*.swp=38;2;86;95;137:*.tmp=38;2;86;95;137"

export EZA_COLORS="\
da=38;2;86;95;137:uu=38;2;125;207;255:un=38;2;224;175;104:gu=38;2;125;207;255:\
gn=38;2;224;175;104:sn=38;2;158;206;106:sb=38;2;115;218;202:hd=1;38;2;122;162;247:\
lp=38;2;125;207;255:xx=38;2;86;95;137:ur=38;2;158;206;106:uw=38;2;224;175;104:\
ux=38;2;247;118;142:ue=38;2;247;118;142:gr=38;2;158;206;106:gw=38;2;224;175;104:\
gx=38;2;247;118;142:tr=38;2;158;206;106:tw=38;2;224;175;104:tx=38;2;247;118;142"

export GREP_COLORS="ms=38;2;122;162;247:mc=38;2;122;162;247:sl=:cx=38;2;86;95;137:fn=38;2;187;154;247:ln=38;2;158;206;106:bn=38;2;224;175;104:se=38;2;86;95;137"

# --- fzf (fd for file search, Tokyo Night colors) ---
export FZF_DEFAULT_COMMAND="fd --type f --hidden --follow --exclude .git"
export FZF_CTRL_T_COMMAND="$FZF_DEFAULT_COMMAND"
export FZF_ALT_C_COMMAND="fd --type d --hidden --follow --exclude .git"
export FZF_DEFAULT_OPTS="\
  --color=bg+:#292e42,bg:#1a1b26,fg:#c0caf5,fg+:#c0caf5 \
  --color=hl:#7aa2f7,hl+:#7dcfff,info:#e0af68,marker:#9ece6a \
  --color=prompt:#bb9af7,spinner:#bb9af7,pointer:#ff9e64,header:#7aa2f7 \
  --color=border:#565f89,gutter:#1a1b26 \
  --layout=default --height=40% --border=rounded"
export FZF_CTRL_T_OPTS="--preview 'head -80 {}'"
export FZF_ALT_C_OPTS="--preview 'eza --icons=always --tree --level=2 {} | head -50'"
export FZF_CTRL_R_OPTS="--layout=default"

# --- Prompt: per-host hostname color (tells SSH sessions apart) ---
# The template's __HOSTNAME_COLOR__ is filled from a hash of the hostname into
# a cached copy, regenerated whenever the template changes.
_starship_tpl="$XDG_CONFIG_HOME/shell/starship.toml"
_starship_out="$HOME/.cache/starship.toml"
if [ -f "$_starship_tpl" ]; then
    if [ ! -f "$_starship_out" ] || [ "$_starship_tpl" -nt "$_starship_out" ]; then
        _n=$(( $(uname -n | cksum | cut -d' ' -f1) % 8 + 1 ))
        _c=$(echo "7aa2f7 7dcfff bb9af7 9ece6a e0af68 ff9e64 f7768e 73daca" | cut -d' ' -f"$_n")
        mkdir -p "$HOME/.cache"
        sed "s/__HOSTNAME_COLOR__/#$_c/" "$_starship_tpl" > "$_starship_out"
        unset _n _c
    fi
    export STARSHIP_CONFIG="$_starship_out"
fi
unset _starship_tpl _starship_out

# --- Aliases ---
alias ls='eza --icons=auto'
alias ll='eza -lBo --icons=auto'
alias la='eza -lABo --icons=auto'
alias lt='eza -lABo -s=modified --icons=auto'
alias grep='grep --color=auto'
alias tailspin='tspin --disable-builtin-keywords'
alias pipr='python3 -m pip install -r requirements.txt'
alias vnv='. .venv/bin/activate'

# --- Functions ---
jql()   { gojq -C . "$@" | less -r; }     # pretty JSON in a pager
sless() { strings "$@" | less; }          # browse strings of a binary

venvinit() {                              # create + activate .venv named after the folder
    python3 -m venv .venv --prompt "$(printf '\033[33m%s\033[0m' "$(basename "$PWD")")" \
        && . .venv/bin/activate \
        && python3 -m pip install --upgrade pip
}

# Start agents through cred-steward, so every session has the same GitHub access whatever
# folder it starts in. Maintenance subcommands and calls from inside a session go straight
# to the program. To start without it: `command claude`.
_agent_start() {
    local _agent="$1"; shift
    if [ -n "${CLAUDECODE:-}${CRED_STEWARD_REDACT_NAMES:-}" ] || ! command -v cred-steward >/dev/null 2>&1; then
        command "$_agent" "$@"; return
    fi
    case "$_agent:${1:-}" in
        claude:accept-program|claude:attach|claude:auth|claude:auto-mode|claude:doctor|claude:gateway|claude:import|claude:install|claude:logs|claude:mcp|claude:plugin|claude:plugins|claude:purge|claude:rm|claude:setup-token|claude:stop|claude:kill|claude:update|claude:upgrade|*:-h|*:--help|*:-v|*:-V|*:--version)
            command "$_agent" "$@" ;;
        codex:login|codex:logout|codex:mcp|codex:plugin|codex:completion|codex:update|codex:doctor|codex:sandbox|codex:debug|codex:archive|codex:delete|codex:unarchive|codex:migrate-*|codex:features|codex:help)
            command "$_agent" "$@" ;;
        *) command cred-steward "$_agent" "$@" ;;
    esac
}
claude() { _agent_start claude "$@"; }
codex()  { _agent_start codex "$@"; }

inbox() {                                 # what agents in any project are waiting on you for
    if ! find "$HOME/.claude/inbox" -name '*.md' -type f 2>/dev/null | grep -q .; then
        echo "Nothing is waiting on you."; return
    fi
    find "$HOME/.claude/inbox" -name '*.md' -type f | sort | while IFS= read -r _item; do
        printf '\033[33m%s\033[0m\n' "$(basename "$_item" .md)"
        sed 's/^/  /' "$_item"
    done
}

# Desktop notification when a long command finishes: `sleep 10; alert`
if command -v notify-send >/dev/null 2>&1; then
    alert() { notify-send --urgency=low "$(fc -ln -1 | sed 's/[;&|][[:space:]]*alert$//')"; }
fi
