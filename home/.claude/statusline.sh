#!/bin/bash
# Claude Code Status Line
# dir | model | ctx: N% | 5h: N% | 7d: N%

BLUE=$(tput setaf 33)
DIVIDER=$(tput setaf 240)
ORANGE=$(tput setaf 214)
GREEN=$(tput setaf 2)
YELLOW=$(tput setaf 3)
RED=$(tput setaf 1)
RESET=$(tput sgr0)

# Color a percentage value by threshold
color_pct() {
    local val="$1"
    if [ -z "$val" ] || [ "$val" = "null" ]; then
        echo "${DIVIDER}--${RESET}"
        return
    fi
    local int_val="${val%.*}"
    if [ "$int_val" -ge 80 ]; then
        echo "${RED}${int_val}%${RESET}"
    elif [ "$int_val" -ge 60 ]; then
        echo "${YELLOW}${int_val}%${RESET}"
    else
        echo "${GREEN}${int_val}%${RESET}"
    fi
}

if [ -t 0 ]; then
    current_dir=$(basename "$PWD")
    model_name="claude"
    ctx_pct=""
    five_hr=""
    seven_day=""
else
    json_input=$(cat)
    current_dir=$(echo "$json_input" | jq -r '.workspace.current_dir // empty' | xargs basename 2>/dev/null)
    [ -z "$current_dir" ] && current_dir=$(basename "$PWD")
    model_name=$(echo "$json_input" | jq -r '.model.display_name // "claude"' | tr '[:upper:]' '[:lower:]')
    ctx_pct=$(echo "$json_input" | jq -r '.context_window.used_percentage // empty')
    five_hr=$(echo "$json_input" | jq -r '.rate_limits.five_hour.used_percentage // empty')
    seven_day=$(echo "$json_input" | jq -r '.rate_limits.seven_day.used_percentage // empty')
fi

line="${BLUE}${current_dir}${RESET} ${DIVIDER}|${RESET} ${ORANGE}${model_name}${RESET}"

if [ -n "$ctx_pct" ] && [ "$ctx_pct" != "null" ]; then
    line="${line} ${DIVIDER}|${RESET} ctx: $(color_pct "$ctx_pct")"
fi

if [ -n "$five_hr" ] && [ "$five_hr" != "null" ]; then
    line="${line} ${DIVIDER}|${RESET} 5h: $(color_pct "$five_hr")"
fi

if [ -n "$seven_day" ] && [ "$seven_day" != "null" ]; then
    line="${line} ${DIVIDER}|${RESET} 7d: $(color_pct "$seven_day")"
fi

echo "$line"
