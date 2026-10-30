# shellcheck shell=bash
# Helpers every collector can use. collect.py puts this at the top of each
# collector, before its variables.

# fd_need <tool>: ends the check as unknown, "<tool> not installed", when the
# tool is not on the PATH. Call it at the top level of the collector, not
# inside $( ), so it ends the collector and not only a subshell.
fd_need() {
  if ! command -v "$1" >/dev/null 2>&1; then
    printf '%s not installed\n' "$1" >&2
    exit 69
  fi
}

# fd_put <field>...: one line of facts, fields separated by tabs. In each
# field a backslash, tab or newline is written \\, \t or \n, so any name or
# path stays on its line; checks.fields() reads it back.
fd_put() {
  local IFS=$'\t' f
  local -a fields=()
  for f in "$@"; do
    f=${f//\\/\\\\}
    f=${f//$'\t'/\\t}
    fields+=("${f//$'\n'/\\n}")
  done
  printf '%s\n' "${fields[*]}"
}

# fd_chain <path>: where the path leads, one link at a time, into the array
# fd_hops: the path, then each link's target. Each has its parent directories
# resolved and its last name kept, so a link on the way shows as itself and not
# as where it ends. It stops at what is not a link, or after 40 links, as the
# kernel does.
fd_chain() {
  local at=$1 parent target n
  fd_hops=()
  for ((n = 0; n <= 40; n++)); do
    case ${at##*/} in
      "" | . | ..) at=$(readlink -m -- "$at") ;;
      *)
        parent=$(readlink -m -- "${at%/*}/")
        at=${parent%/}/${at##*/}
        ;;
    esac
    fd_hops+=("$at")
    [[ -L $at ]] || return 0
    target=$(readlink -- "$at") || return 0
    [[ $target == /* ]] || target=${at%/*}/$target
    at=$target
  done
}

# fd_reaches <entry>: whether fd_hops holds the entry.
fd_reaches() {
  local hop
  for hop in "${fd_hops[@]}"; do
    [[ $hop == "$1" ]] && return 0
  done
  return 1
}
