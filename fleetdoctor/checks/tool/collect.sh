# shellcheck shell=bash disable=SC2154
# The tool and plugin locations collector, one [[tool]] rule. collect.py sets
# FD_NAME (the rule's name), FD_COMMAND, FD_PATH (as the config writes it, ~
# not yet expanded), FD_VERSION_FILE (relative to FD_PATH) and FD_PROCESS
# before it, each empty when the rule does not set it.
#
# It only reads: links, files and /proc. It never signals a process. It prints
# facts with fd_put, one per line, fields separated by tabs. In every field a
# backslash, tab or newline is written \\, \t or \n. Paths are absolute, or
# written ~/... when inside $HOME, links followed with readlink -f.
#
#   tool <name>                                 always the first line
#   command missing                             with FD_COMMAND: not found
#   command <found|dangling> <at> <resolves>    the first match, in
#                                               ~/.local/bin and then the
#                                               PATH; dangling when it is a
#                                               link to nothing
#   path missing <path>                         with FD_PATH
#   path <dangling|other> <path> <resolves>
#   path dir <path> <resolves> <own>            <own> is where the path
#                                               would be were it no link:
#                                               its parent resolved, plus
#                                               its name
#   version <line>                              with FD_VERSION_FILE, when
#                                               the path is a directory: the
#                                               file's first line
#   version-missing
#   version-unreadable <reason>
#   process <pid> <running|deleted> <path>      with FD_PROCESS: one per
#                                               matching process
#   process <pid> unplaced <name>               one whose path it cannot
#                                               tell
#
# ~/.local/bin is searched first, since a non-interactive ssh shell often
# lacks it and a login shell usually puts it first.
#
# A process matches when it is the user's own and the file name of its
# executable or of its first argument (argv[0]) is FD_PROCESS: its path is
# the executable, so a process started through a link reports where the link
# led. It also matches when its executable is an interpreter and the first
# argument after argv[0] not starting with "-", the script it runs, has that
# file name: its path is that script, resolved against the process's working
# directory. Only interpreters, so an editor or viewer with the tool's file
# open is not the tool running. deleted:
# the file it was started from has been removed or replaced since. unplaced:
# the executable cannot be read, or the script is a bare name not in the
# working directory (found on the process's own PATH).
#
# A path it cannot look at (a parent directory it may not enter) ends the
# collector with an error, so the check reads unknown and never missing.
set -u

home=${HOME:-}
home=${home%/}
if [[ $home != /* ]]; then
  echo "HOME is not an absolute path: '${HOME:-}'" >&2
  exit 1
fi
# $HOME itself may be a link, and readlink -f gives the path behind it.
real_home=$(readlink -f -- "$home") || real_home=$home

# expand <path>: the path with a leading ~ made $HOME.
expand() {
  case $1 in
    "~") printf '%s' "$home" ;;
    "~/"*) printf '%s' "$home/${1#"~/"}" ;;
    *) printf '%s' "$1" ;;
  esac
}

# tilde <path>: an absolute path, written ~/... when inside $HOME.
tilde() {
  local h
  for h in "$home" "$real_home"; do
    if [[ $1 == "$h" ]]; then
      printf '~'
      return
    elif [[ $1 == "$h"/* ]]; then
      printf '%s' "~/${1#"$h"/}"
      return
    fi
  done
  printf '%s' "$1"
}

# resolve <path>: where the path leads, links followed, whether it is there
# or not.
resolve() {
  tilde "$(readlink -m -- "$1")"
}

# seen <stat option>... <path>: nothing when stat can look at the path or it
# is not there; else ends the collector with stat's error, since the path may
# be hidden behind a directory it may not enter.
seen() {
  local err
  if ! err=$(LC_ALL=C stat -c %n "$@" 2>&1); then
    case $err in
      *"No such file or directory"* | *"Not a directory"*) ;;
      *)
        echo "${err##*$'\n'}" >&2
        exit 1
        ;;
    esac
  fi
}

fd_put tool "$FD_NAME"

if [[ -n $FD_COMMAND ]]; then
  dirs=("$home/.local/bin")
  IFS=: read -r -a path_dirs <<<"${PATH:-}"
  for d in "${path_dirs[@]}"; do
    # An empty or relative entry means the working directory, which says
    # nothing about the machine.
    [[ $d == /* && ${d%/} != "$home/.local/bin" ]] && dirs+=("${d%/}")
  done
  at=
  for d in "${dirs[@]}"; do
    f=$d/$FD_COMMAND
    if [[ -L $f || (-f $f && -x $f) ]]; then
      at=$f
      break
    fi
    seen -L -- "$f"
  done
  if [[ -z $at ]]; then
    fd_put command missing
  else
    if [[ -e $at ]]; then
      state=found
    else
      seen -L -- "$at"
      state=dangling
    fi
    fd_put command "$state" "$(tilde "$at")" "$(resolve "$at")"
  fi
fi

if [[ -n $FD_PATH ]]; then
  path=$(expand "$FD_PATH")
  path=${path%/}
  if [[ -d $path ]]; then
    own=$(readlink -f -- "$(dirname -- "$path")") || exit 1
    fd_put path dir "$(tilde "$path")" "$(resolve "$path")" \
      "$(tilde "${own%/}/${path##*/}")"
    if [[ -n $FD_VERSION_FILE ]]; then
      vf=$path/$FD_VERSION_FILE
      if [[ ! -e $vf ]]; then
        seen -- "$vf"
        fd_put version-missing
      elif ! version=$(head -c 1024 -- "$vf" 2>&1); then
        fd_put version-unreadable "${version##*$'\n'}"
      else
        fd_put version "${version%%$'\n'*}"
      fi
    fi
  elif [[ -e $path ]]; then
    fd_put path other "$(tilde "$path")" "$(resolve "$path")"
  elif [[ -L $path ]]; then
    seen -L -- "$path"
    fd_put path dangling "$(tilde "$path")" "$(resolve "$path")"
  else
    seen -- "$path"
    fd_put path missing "$(tilde "$path")"
  fi
fi

if [[ -z $FD_PROCESS ]]; then
  exit 0
fi
for proc in /proc/[0-9]*; do
  pid=${proc#/proc/}
  # Only the user's own, and never this collector.
  [[ -O $proc && $pid != "$$" && $pid != "$BASHPID" ]] || continue
  args=()
  mapfile -d '' -t args 2>/dev/null <"$proc/cmdline" || continue
  ((${#args[@]})) || continue
  exe=$(readlink -- "$proc/exe" 2>/dev/null) || exe=
  exe_state=running
  if [[ $exe == *" (deleted)" ]]; then
    exe=${exe%" (deleted)"}
    exe_state=deleted
  fi
  script=
  case ${exe##*/} in
    sh | bash | dash | zsh | python | python[0-9]* | perl | ruby | node)
      for a in "${args[@]:1}"; do
        if [[ $a != -* ]]; then
          script=$a
          break
        fi
      done
      ;;
  esac
  if [[ ${exe##*/} == "$FD_PROCESS" || ${args[0]##*/} == "$FD_PROCESS" ]]; then
    # Started as the tool itself, perhaps through a link: the executable.
    if [[ -n $exe ]]; then
      fd_put process "$pid" "$exe_state" "$(tilde "$exe")"
    else
      fd_put process "$pid" unplaced "${args[0]}"
    fi
  elif [[ -n $script && ${script##*/} == "$FD_PROCESS" ]]; then
    # A script an interpreter runs, relative to the process's working
    # directory. A bare name not there was found on the process's own PATH.
    given=$script
    if [[ $script != /* ]]; then
      cwd=$(readlink -- "$proc/cwd" 2>/dev/null) || continue
      script=$cwd/$script
    fi
    if [[ -e $script ]]; then
      fd_put process "$pid" running "$(resolve "$script")"
    elif [[ $given == */* ]]; then
      fd_put process "$pid" deleted "$(resolve "$script")"
    else
      fd_put process "$pid" unplaced "$given"
    fi
  fi
done
