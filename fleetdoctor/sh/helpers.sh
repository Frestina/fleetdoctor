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
