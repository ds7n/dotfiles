# ~/.bash_profile: bash login shells. Delegate to ~/.profile (which sources ~/.bashrc).
# shellcheck shell=bash
[ -f "$HOME/.profile" ] && . "$HOME/.profile"
