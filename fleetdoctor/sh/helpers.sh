# shellcheck shell=bash
# Helpers every far-side script can use: collectors, fixes and the reads
# behind diffs. collect.prepared() puts this at the top of each, before its
# variables, so each script gets it once and none keeps a copy of its own.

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

# fd_home: $HOME, without a trailing /, into home. Ends the script when it is
# not an absolute path, so no path is built on it. Call it at the top level,
# as fd_need.
fd_home() {
  home=${HOME:-}
  home=${home%/}
  if [[ $home != /* ]]; then
    echo "HOME is not an absolute path: '${HOME:-}'" >&2
    exit 1
  fi
}

# fd_fail <what failed> <path>: ends the script with one line on stderr, what
# failed and the path, shell-quoted with %q and $home (after fd_home) written
# ~, so the check is unknown with a reason that says where. For commands that
# fail without a word, such as readlink without -v.
fd_fail() {
  local p=$2 h=${home:-}
  if [[ -n $h && $p == "$h" ]]; then
    p="~"
  elif [[ -n $h && $p == "$h"/* ]]; then
    p="~/$(printf %q "${p#"$h"/}")"
  else
    p=$(printf %q "$p")
  fi
  printf '%s %s\n' "$1" "$p" >&2
  exit 1
}

# fd_expand <path>: the path as the config writes it, with a leading ~ made
# $home (after fd_home). Any other path is printed as it is.
fd_expand() {
  case $1 in
    "~") printf '%s' "$home" ;;
    "~/"*) printf '%s' "$home/${1#"~/"}" ;;
    *) printf '%s' "$1" ;;
  esac
}

# fd_seen <stat option>... <path>: nothing when stat can look at the path or
# it is not there; else ends the script with stat's error, since the path may
# be hidden behind a directory it may not enter.
fd_seen() {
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

# fd_found <array> <find argument>...: the paths find prints, into the array.
# A find that fails (a directory it could not read) ends the script with its
# exit code, after find's own error, so a check reads unknown and never
# clean. Call it at the top level, as fd_need. Every path given must start
# with /: the exit code comes last, as "!<code>", and only that tells the two
# apart.
fd_found() {
  local -n fd_found_into=$1
  local fd_found_p fd_found_rc=
  shift
  fd_found_into=()
  while IFS= read -r -d '' fd_found_p; do
    if [[ $fd_found_p == /* ]]; then
      fd_found_into+=("$fd_found_p")
    else
      fd_found_rc=${fd_found_p#!}
    fi
  done < <(find "$@" -print0; printf '!%d\0' "$?")
  if [[ $fd_found_rc != 0 ]]; then
    exit "${fd_found_rc:-1}"
  fi
}

# fd_follow <path>: where following the path ends, into fd_state:
#   resolves   it reaches something
#   nothing    it leads to nothing: a missing target, something that is not a
#              directory where one should be, or a loop
#   unseen     it cannot be followed for another reason, such as a directory
#              on the way that cannot be searched; fd_why is stat's error
# fd_why is empty but for unseen. A check and its fix both ask here, so a fix
# never reads "leads to nothing" differently from the check it acts on.
# shellcheck disable=SC2034 # fd_state and fd_why are for the script that called it
fd_follow() {
  local err
  fd_why=
  if err=$(LC_ALL=C stat -L -c %n -- "$1" 2>&1); then
    fd_state=resolves
    return
  fi
  case $err in
    *"No such file or directory"* | *"Too many levels of symbolic links"* | \
      *"Not a directory"*)
      fd_state=nothing
      ;;
    *)
      fd_state=unseen
      err=${err##*$'\n'}
      fd_why=${err##*: }
      ;;
  esac
}

# fd_lines <file> <field>...: one line of facts per line of the file, after
# the fields given. A file it cannot read ends the script.
fd_lines() {
  local file=$1 line
  shift
  if [[ ! -f $file || ! -r $file ]]; then
    fd_fail "cannot read" "$file"
  fi
  while IFS= read -r line || [[ -n $line ]]; do
    fd_put "$@" "$line"
  done <"$file"
}

# fd_stow_roots <dir>: what "in the stow dir" means, into the array fd_roots:
# the stow dir (a directory, ~ expanded) resolved, then each directory one of
# its packages resolves to that is not already in one of those. A path is in
# the stow dir when fd_owned says so. Every collector and fix of the stow and
# bin checks takes it from here, so a fix acts on the stow dir its check saw.
# A path it cannot resolve ends the script, and so does a package that
# resolves to $home (fd_home) or above: all of $HOME would be stow's, and no
# check could tell what stow owns there. So does a stow dir, or an entry in
# it, that cannot be searched (fd_seen): its names can be listed, but every
# test of what is in it would say "not there". And a stow dir that cannot be
# read: its names cannot be listed, so it would seem to hold no package.
fd_stow_roots() {
  local pkgdir r h
  h=$(readlink -f -- "$home") || fd_fail "cannot resolve" "$home"
  r=$(readlink -f -- "$1") || fd_fail "cannot resolve" "$1"
  fd_roots=("$r")
  fd_seen -- "$1/."
  [[ -r $1 ]] || fd_fail "cannot read" "$1"
  for pkgdir in "$1"/*; do
    fd_seen -- "$pkgdir/."
    [[ -d $pkgdir ]] || continue
    pkgdir=$pkgdir/
    r=$(readlink -f -- "$pkgdir") || fd_fail "cannot resolve" "${pkgdir%/}"
    if [[ $h/ == "${r%/}"/* ]]; then
      pkgdir=${pkgdir%/}
      [[ $r == "$h" ]] && r="~"
      echo "${pkgdir##*/} in ${1/#"$home"\//"~/"} links to $r, which holds all of ~" >&2
      exit 1
    fi
    fd_owned "$r" || fd_roots+=("$r")
  done
}

# fd_owned <path>: whether a resolved path is in the stow dir, as
# fd_stow_roots set it. False before it, or with no stow dir.
fd_owned() {
  local r
  for r in ${fd_roots[@]+"${fd_roots[@]}"}; do
    [[ $1 == "$r" || $1 == "$r"/* ]] && return 0
  done
  return 1
}

# fd_stow_hop: the first of fd_hops (fd_chain) in the stow dir, into fd_hop:
# where a path first steps into it. False, with fd_hop empty, when none is.
fd_stow_hop() {
  local hop
  fd_hop=
  for hop in "${fd_hops[@]}"; do
    if fd_owned "$hop"; then
      # shellcheck disable=SC2034 # for the script that called it
      fd_hop=$hop
      return 0
    fi
  done
  return 1
}
