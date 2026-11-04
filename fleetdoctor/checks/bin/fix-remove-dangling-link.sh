# shellcheck shell=bash disable=SC2154
# The bin.remove-dangling-link fix. fix.py sets FD_NAME (the link's name in
# ~/.local/bin, which it has read back from the finding's subject), FD_SHOWN
# (that subject, the name on one line, for messages) and FD_STOW (the
# config's stow dir as it writes it, ~ not yet expanded, or empty without
# [stow]) before it.
#
# It removes the path only while it is still what the check reported: a
# link directly in ~/.local/bin that leads to nothing, with ~/.local/bin not
# in the stow dir. Anything else at the path is left alone and the fix fails.
# A link already gone is nothing to do.
set -u

home=${HOME:-}
home=${home%/}
if [[ $home != /* ]]; then
  echo "HOME is not an absolute path: '${HOME:-}'" >&2
  exit 1
fi
if [[ -z $FD_NAME || $FD_NAME == */* || $FD_NAME == . || $FD_NAME == .. ]]; then
  echo "not a name directly in ~/.local/bin" >&2
  exit 1
fi
bin=$home/.local/bin
link=$bin/$FD_NAME
shown=$FD_SHOWN

if [[ ! -L $link ]]; then
  if [[ -e $link ]]; then
    echo "$shown is no longer a link; left alone" >&2
    exit 1
  fi
  echo "$shown is already gone"
  exit 0
fi
if err=$(LC_ALL=C stat -L -c %n -- "$link" 2>&1); then
  echo "$shown leads to something again; left alone" >&2
  exit 1
fi
case $err in
  *"No such file or directory"* | *"Too many levels of symbolic links"* | \
    *"Not a directory"*) ;;
  *)
    echo "cannot look at where $shown leads; left alone" >&2
    exit 1
    ;;
esac

if [[ -n $FD_STOW ]]; then
  case $FD_STOW in
    "~") dir=$home ;;
    "~/"*) dir=$home/${FD_STOW#"~/"} ;;
    *) dir=$FD_STOW ;;
  esac
  dir=${dir%/}
  if [[ -d $dir ]]; then
    cbin=$(readlink -f -- "$bin") || exit 1
    roots=("$(readlink -f -- "$dir")") || exit 1
    for pkgdir in "$dir"/*/; do
      [[ -d $pkgdir ]] || continue
      roots+=("$(readlink -f -- "$pkgdir")") || exit 1
    done
    for r in "${roots[@]}"; do
      if [[ $cbin == "$r" || $cbin == "$r"/* ]]; then
        echo "~/.local/bin is inside $FD_STOW; left alone" >&2
        exit 1
      fi
    done
  fi
fi

# Looked at once more right before: rm on anything but a link would lose data.
if [[ ! -L $link ]] || ! rm -- "$link"; then
  echo "$shown changed while it was being removed; left alone" >&2
  exit 1
fi
echo "removed $shown"
