# shellcheck shell=bash disable=SC2154
# The stow.remove-stale-link fix. fix.py sets FD_DIR (the stow dir as the
# config writes it, ~ not yet expanded) and FD_LINK (the link's path relative
# to $HOME, which it has checked) before it.
#
# It removes the path only while it is still what the stow check reported: a
# link, in $HOME once links are followed and not inside the stow dir, whose
# first step into the stow dir finds nothing, as fd_follow sees it. Anything
# else at the path is left alone and the fix fails, and so is a link it
# cannot follow (a directory on the way it cannot search), since then
# "nothing there" may be wrong. A link already gone is nothing to do.
set -u

fd_home
dir=$(fd_expand "$FD_DIR")
dir=${dir%/}

IFS=/ read -r -a parts <<<"$FD_LINK"
for p in "${parts[@]}"; do
  if [[ -z $p || $p == . || $p == .. ]]; then
    echo "not a path in \$HOME: ~/$FD_LINK" >&2
    exit 1
  fi
done
link=$home/$FD_LINK
shown="~/$FD_LINK"

if [[ ! -L $link ]]; then
  if [[ -e $link ]]; then
    echo "$shown is no longer a link; left alone" >&2
    exit 1
  fi
  echo "$shown is already gone"
  exit 0
fi
fd_follow "$link"
case $fd_state in
  resolves)
    echo "$shown points at something that exists again; left alone" >&2
    exit 1
    ;;
  unseen)
    echo "cannot look at where $shown leads: $fd_why; left alone" >&2
    exit 1
    ;;
esac

chome=$(readlink -f -- "$home") || fd_fail "cannot resolve" "$home"
parent=$(readlink -f -- "${link%/*}") || fd_fail "cannot resolve" "${link%/*}"
if [[ $parent != "$chome" && $parent != "$chome"/* ]]; then
  echo "$shown is outside \$HOME once links are followed, in $parent; left alone" >&2
  exit 1
fi

# The stow dir, and the directories its packages link to, as the check sees them.
if [[ ! -d $dir ]]; then
  echo "$FD_DIR is not here" >&2
  exit 1
fi
fd_stow_roots "$dir"

if fd_owned "$parent"; then
  echo "$shown is inside $FD_DIR; left alone" >&2
  exit 1
fi
fd_chain "$link"
if ! fd_stow_hop; then
  echo "$shown no longer points into $FD_DIR; left alone" >&2
  exit 1
fi
if [[ -L $fd_hop ]]; then
  echo "$shown leads to a link in $FD_DIR, so it is not stale; left alone" >&2
  exit 1
fi

# Looked at once more right before: rm on anything but a link would lose data.
if [[ ! -L $link ]] || ! rm -- "$link"; then
  echo "$shown changed while it was being removed; left alone" >&2
  exit 1
fi
echo "removed $shown"
