# shellcheck shell=bash disable=SC2154
# The frame around every collector. collect.py puts this at the top of each
# call's script, after setting fd_nonce, and follows it with one fd_run line
# per check.
#
# Each collector runs in its own bash under timeout, with stdin from /dev/null
# so it cannot read the rest of this script (the call runs it with bash -s).
# Its stdout goes straight out. The last line of its stderr is kept, for the
# reason when it fails. fd_nonce is not exported, so a collector cannot print
# a frame line, and neither can the files and names it reports.
exec 3>&1

# fd_run <check id> <timeout seconds> <code>
fd_run() {
  local err rc
  printf '@@begin %s %s\n' "$fd_nonce" "$1"
  err=$(timeout -k 5 "$2" bash -c "$3" "$1" </dev/null 2>&1 >&3 3>&-)
  rc=$?
  # Ends a last line printed without a newline, so the markers below start
  # their own lines. collect.py drops the empty line this makes otherwise.
  printf '\n'
  err=${err%"${err##*[![:space:]]}"}
  err=${err##*$'\n'}
  if [ -n "$err" ]; then
    printf '@@stderr %s %s %s\n' "$fd_nonce" "$1" "$err"
  fi
  printf '@@end %s %s rc=%d\n' "$fd_nonce" "$1" "$rc"
}
