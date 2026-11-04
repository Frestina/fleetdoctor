# shellcheck shell=bash disable=SC2154
# The dangling commands collector (ticket 032). collect.py sets FD_STOW (the
# config's stow dir as it writes it, ~ not yet expanded, or empty without
# [stow]) and FD_DEPTH (its scan_depth) before it.
#
# It only reads. It prints facts with fd_put, one per line, fields separated
# by tabs. In every field a backslash, tab or newline is written \\, \t or \n.
#
#   bin <there|missing|other> <inside>   always the first line: ~/.local/bin
#                                        is a directory (or a link to one), is
#                                        not there, or is something else.
#                                        <inside> is "stow" when it resolves
#                                        into the stow dir, else empty
#   link <name> <target> <state> <stow> <why>
#                                        one per link directly in it, when it
#                                        is there
#
# <target> is what the link points at, as readlink says. <state>:
#   resolves   following it reaches something
#   nothing    following it ends at a missing target, at something that is
#              not a directory where one should be, or goes round in a loop
#   unseen     it cannot be followed for another reason, such as a directory
#              on the way that cannot be searched; <why> is stat's error
# <stow>, for a link that leads to nothing, with the stow dir there:
#   dotfiles   its first step into the stow dir finds a link there, such as
#              a package's own file that is a link to nothing: it is stowed,
#              and removing it would unstow it. Whatever the stow check's
#              scan covers
#   stale      the stow check reports it as its stale link: its first step
#              into the stow dir finds nothing there, and the stow check's
#              scan covers ~/.local/bin (scan_depth is 2 or more, and
#              ~/.local/bin is a directory of its own and not a link, on the
#              filesystem of ~/.local). Where the scan reaches it otherwise,
#              it is not marked, so a link is at worst reported twice, never
#              missed
# else empty.
#
# A ~/.local/bin, or a link directly in it, that cannot be listed or read ends
# the collector with an error, so the check reads unknown and never clean.
set -u

home=${HOME:-}
home=${home%/}
if [[ $home != /* ]]; then
  echo "HOME is not an absolute path: '${HOME:-}'" >&2
  exit 1
fi
bin=$home/.local/bin

# follow <path>: where following the path ends, into state: resolves,
# nothing, or unseen with stat's error in why.
follow() {
  local err
  why=
  if err=$(LC_ALL=C stat -L -c %n -- "$1" 2>&1); then
    state=resolves
    return
  fi
  case $err in
    *"No such file or directory"* | *"Too many levels of symbolic links"* | \
      *"Not a directory"*)
      state=nothing
      ;;
    *)
      state=unseen
      err=${err##*$'\n'}
      why=${err##*: }
      ;;
  esac
}

# The stow dir, and the directories its packages link to, as the stow check
# sees them.
roots=()
owned() {
  local r
  for r in "${roots[@]}"; do
    [[ $1 == "$r" || $1 == "$r"/* ]] && return 0
  done
  return 1
}
if [[ -n $FD_STOW ]]; then
  case $FD_STOW in
    "~") dir=$home ;;
    "~/"*) dir=$home/${FD_STOW#"~/"} ;;
    *) dir=$FD_STOW ;;
  esac
  dir=${dir%/}
  if [[ -d $dir ]]; then
    roots=("$(readlink -f -- "$dir")") || exit 1
    for pkgdir in "$dir"/*/; do
      [[ -d $pkgdir ]] || continue
      r=$(readlink -f -- "$pkgdir") || exit 1
      owned "$r" || roots+=("$r")
    done
  fi
fi

if [[ ! -d $bin ]]; then
  follow "$bin"
  case $state in
    resolves) fd_put bin other "" ;;
    nothing) fd_put bin missing "" ;;
    *)
      echo "cannot look at ~/.local/bin: $why" >&2
      exit 1
      ;;
  esac
  exit 0
fi

inside=
if ((${#roots[@]})); then
  cbin=$(readlink -f -- "$bin") || exit 1
  owned "$cbin" && inside=stow
fi
fd_put bin there "$inside"

# Whether the stow check's stale-link scan covers ~/.local/bin, as above.
scanned=
if ((${#roots[@]})) && [[ $FD_DEPTH =~ ^[0-9]+$ ]] && ((FD_DEPTH >= 2)) &&
  [[ ! -L $bin ]]; then
  dev_local=$(stat -L -c %d -- "$home/.local") || exit 1
  dev_bin=$(stat -c %d -- "$bin") || exit 1
  [[ $dev_local == "$dev_bin" ]] && scanned=1
fi

# The links, and find's exit code last as "!<code>": every path starts with
# /, so neither is taken for the other. A find that fails ends the collector.
links=()
rc=
while IFS= read -r -d '' p; do
  if [[ $p == /* ]]; then
    links+=("$p")
  else
    rc=${p#!}
  fi
done < <(find -H "$bin" -mindepth 1 -maxdepth 1 -type l -print0
  printf '!%d\0' "$?")
if [[ $rc != 0 ]]; then
  echo "cannot list ~/.local/bin" >&2
  exit "${rc:-1}"
fi

for l in "${links[@]}"; do
  # The x keeps a target's own trailing newlines.
  if ! target=$(readlink -- "$l" && printf x); then
    [[ -L $l ]] || continue  # removed since it was listed
    exit 1
  fi
  target=${target%$'\n'x}
  follow "$l"
  stow=
  if [[ $state == nothing ]] && ((${#roots[@]})); then
    fd_chain "$l"
    for hop in "${fd_hops[@]}"; do
      if owned "$hop"; then
        if [[ -L $hop ]]; then
          stow=dotfiles
        elif [[ -n $scanned ]]; then
          stow=stale
        fi
        break
      fi
    done
  fi
  fd_put link "${l##*/}" "$target" "$state" "$stow" "$why"
done
