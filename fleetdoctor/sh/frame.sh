# shellcheck shell=bash disable=SC2154
# The frame around every collector. collect.py puts this at the top of each
# call's script, after setting fd_nonce, and follows it with one fd_run line
# per check.
#
# Each collector runs in its own bash under timeout, with stdin from /dev/null
# so it cannot read the rest of this script (the call runs it with bash -s).
# Its stdout goes out through a pipe that cat drains. Only the end of its
# stderr is kept, so a collector that floods stderr cannot fill memory here,
# and its last line is the reason when the collector fails. fd_nonce is not
# exported, so a collector cannot print a frame line, and neither can the
# files and names it reports.
#
# A collector's output ends with it. timeout puts it in a process group of its
# own, and fd_wrap, which runs it there, kills that whole group once it exits,
# so a background job it left cannot go on printing. The frame closes only
# when both pipes have reached their end: a process that left the group
# (setsid) and still holds one keeps the frame open until the call's deadline
# cuts it off, unknown. Only the collector's own group is signalled.
exec 3>&1

# Runs under timeout: $0 is the check id, $1 the code. The exit code goes to
# fd 4, which the collector does not get, so nothing it prints can stand in
# for it. TERM from timeout ends the collector; the trap only notes it, so
# the group is still killed after. bash's own report of a collector killed by
# a signal goes nowhere, so the collector's last line of stderr stays last.
# shellcheck disable=SC2016
fd_wrap='exec 5>&2 2>/dev/null
t=
trap t=1 TERM
bash -c "$1" "$0" 2>&5 4>&- 5>&-
r=$?
[ -z "$t" ] || r=124
printf %d "$r" >&4
kill -KILL 0'

# fd_run <check id> <timeout seconds> <code>
fd_run() {
  local out rc
  printf '@@begin %s %s\n' "$fd_nonce" "$1"
  # out is "<fd_wrap's code> <timeout's code>\n" then the end of stderr. Both
  # codes are written before stderr can reach its end, so before tail prints.
  # fd_wrap's is missing when it was killed (timeout's -k): then timeout's
  # counts.
  out=$(
    exec 5>&1
    {
      {
        timeout -k 5 "$2" bash -c "$fd_wrap" "$1" "$3" \
          </dev/null 2>&6 4>&5 3>&- 5>&- 6>&-
        printf ' %d\n' "$?" >&5
      } 2>/dev/null | cat >&3 5>&- 6>&-
    } 6>&1 | tail -c 4096
  )
  rc=${out%%$'\n'*}
  case $out in
    *$'\n'*) out=${out#*$'\n'} ;;
    *) out= ;;
  esac
  case $rc in
    [0-9]*' '[0-9]*) rc=${rc%% *} ;;
    ' '[0-9]*) rc=${rc# } ;;
    *) rc=125 out="the frame lost the exit code" ;;
  esac
  # Ends a last line printed without a newline, so the markers below start
  # their own lines. collect.py drops the empty line this makes otherwise.
  printf '\n'
  out=${out%"${out##*[![:space:]]}"}
  out=${out##*$'\n'}
  if [ -n "$out" ]; then
    printf '@@stderr %s %s %s\n' "$fd_nonce" "$1" "$out"
  fi
  printf '@@end %s %s rc=%d\n' "$fd_nonce" "$1" "$rc"
}
