# shellcheck shell=bash disable=SC2154
# The stow.remove-stale-link fix. fix.py sets FD_DIR (the stow dir as the
# config writes it, ~ not yet expanded) and FD_LINK (the link's path relative
# to $HOME, which it has checked) before it.
#
# It removes the path only while it is still what the stow check reported: a
# link, in $HOME once links are followed and not inside the stow dir, whose
# first step into the stow dir finds nothing. Anything else at the path is
# left alone and the fix fails. A link already gone is nothing to do.
set -u

home=${HOME:-}
home=${home%/}
if [[ $home != /* ]]; then
  echo "HOME is not an absolute path: '${HOME:-}'" >&2
  exit 1
fi
case $FD_DIR in
  "~") dir=$home ;;
  "~/"*) dir=$home/${FD_DIR#"~/"} ;;
  *) dir=$FD_DIR ;;
esac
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
if [[ -e $link ]]; then
  echo "$shown points at something that exists again; left alone" >&2
  exit 1
fi

chome=$(readlink -f -- "$home") || exit 1
parent=$(readlink -f -- "${link%/*}") || exit 1
if [[ $parent != "$chome" && $parent != "$chome"/* ]]; then
  echo "$shown is outside \$HOME once links are followed, in $parent; left alone" >&2
  exit 1
fi

# The stow dir, and the directories its packages link to, as the check sees them.
if [[ ! -d $dir ]]; then
  echo "$FD_DIR is not here" >&2
  exit 1
fi
roots=("$(readlink -f -- "$dir")") || exit 1
for pkgdir in "$dir"/*/; do
  [[ -d $pkgdir ]] || continue
  roots+=("$(readlink -f -- "$pkgdir")") || exit 1
done
owned() {
  local r
  for r in "${roots[@]}"; do
    [[ $1 == "$r" || $1 == "$r"/* ]] && return 0
  done
  return 1
}

if owned "$parent"; then
  echo "$shown is inside $FD_DIR; left alone" >&2
  exit 1
fi
fd_chain "$link"
into=
for hop in "${fd_hops[@]}"; do
  if owned "$hop"; then
    into=$hop
    break
  fi
done
if [[ -z $into ]]; then
  echo "$shown no longer points into $FD_DIR; left alone" >&2
  exit 1
fi
if [[ -L $into ]]; then
  echo "$shown leads to a link in $FD_DIR, so it is not stale; left alone" >&2
  exit 1
fi

# Looked at once more right before: rm on anything but a link would lose data.
if [[ ! -L $link ]] || ! rm -- "$link"; then
  echo "$shown changed while it was being removed; left alone" >&2
  exit 1
fi
echo "removed $shown"
