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

fd_home
bin=$home/.local/bin

# The stow dir, as the stow check sees it, when it is there.
fd_roots=()
if [[ -n $FD_STOW ]]; then
  dir=$(fd_expand "$FD_STOW")
  dir=${dir%/}
  [[ -d $dir ]] && fd_stow_roots "$dir"
fi

if [[ ! -d $bin ]]; then
  fd_follow "$bin"
  case $fd_state in
    resolves) fd_put bin other "" ;;
    nothing) fd_put bin missing "" ;;
    *)
      echo "cannot look at ~/.local/bin: $fd_why" >&2
      exit 1
      ;;
  esac
  exit 0
fi

inside=
if ((${#fd_roots[@]})); then
  cbin=$(readlink -f -- "$bin") || fd_fail "cannot resolve" "$bin"
  fd_owned "$cbin" && inside=stow
fi
fd_put bin there "$inside"

# Whether the stow check's stale-link scan covers ~/.local/bin, as above.
scanned=
if ((${#fd_roots[@]})) && [[ $FD_DEPTH =~ ^[0-9]+$ ]] && ((FD_DEPTH >= 2)) &&
  [[ ! -L $bin ]]; then
  dev_local=$(stat -L -c %d -- "$home/.local") || exit 1
  dev_bin=$(stat -c %d -- "$bin") || exit 1
  [[ $dev_local == "$dev_bin" ]] && scanned=1
fi

# A find that fails ends the collector.
fd_found links -H "$bin" -mindepth 1 -maxdepth 1 -type l

for l in "${links[@]}"; do
  # The x keeps a target's own trailing newlines.
  if ! target=$(readlink -- "$l" && printf x); then
    [[ -L $l ]] || continue  # removed since it was listed
    fd_fail "cannot read the link" "$l"
  fi
  target=${target%$'\n'x}
  fd_follow "$l"
  stow=
  if [[ $fd_state == nothing ]] && ((${#fd_roots[@]})); then
    fd_chain "$l"
    if fd_stow_hop; then
      if [[ -L $fd_hop ]]; then
        stow=dotfiles
      elif [[ -n $scanned ]]; then
        stow=stale
      fi
    fi
  fi
  fd_put link "${l##*/}" "$target" "$fd_state" "$stow" "$fd_why"
done
