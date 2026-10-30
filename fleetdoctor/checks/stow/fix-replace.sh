# shellcheck shell=bash disable=SC2154
# The stow.replace and stow.adopt fixes (ticket 014), for something in the
# way of a stow link. fix.py sets FD_DIR (the stow dir as the config writes
# it, ~ not yet expanded), FD_AT (the path in the way, relative to $HOME,
# which it has checked), FD_PACKAGES (the packages that want it, an array),
# FD_ACTION (replace or adopt) and, from the diff the user was shown,
# FD_LOST (fd_lost of the path) and FD_PKG_LOST (fd_lost of the package's
# file, for adopt) before it, after sh/shown.sh.
#
# Nothing is destroyed until stow has linked. The thing in the way is moved
# aside, into a new directory beside it, and is checked there against what
# the user was shown. Then stow links the packages, with --no-folding (see
# fix-stow.sh). When stow fails, or what was moved aside is not what was
# shown, it goes back and nothing changed.
#   replace: what was moved aside is deleted.
#   adopt: the plain file moved aside replaces the package's own file, which
#     must also still be what was shown, so the link now leads to it. Only
#     that one file is adopted: stow --adopt would adopt every plain file in
#     the package's way. It ends with "adopted <fd_lost of the package's
#     file>" so the change to the dotfiles can be shown.
#
# stow adds the options in ./.stowrc and ~/.stowrc to its own; it runs from
# $HOME, and with a ~/.stowrc there the fix does not run (see fix-stow.sh).
set -u
fd_need stow
fd_need sha256sum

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

IFS=/ read -r -a parts <<<"$FD_AT"
for p in "${parts[@]}"; do
  if [[ -z $p || $p == . || $p == .. ]]; then
    echo "not a path in \$HOME: ~/$FD_AT" >&2
    exit 1
  fi
done
path=$home/$FD_AT
shown="~/$FD_AT"
if ((${#FD_PACKAGES[@]} == 0)); then
  echo "no package to link" >&2
  exit 1
fi
for pkg in "${FD_PACKAGES[@]}"; do
  if [[ $pkg == */* || $pkg == -* || $pkg == . || $pkg == .. ]]; then
    echo "not a stow package name: $pkg" >&2
    exit 1
  fi
  if [[ ! -d $dir/$pkg ]]; then
    echo "$pkg is not in $FD_DIR here" >&2
    exit 1
  fi
done
case $FD_ACTION in
  replace) ;;
  adopt)
    if ((${#FD_PACKAGES[@]} != 1)); then
      echo "adopt takes one package" >&2
      exit 1
    fi
    own=$dir/${FD_PACKAGES[0]}/$FD_AT
    ;;
  *)
    echo "not an action: $FD_ACTION" >&2
    exit 1
    ;;
esac

cd "$home" || exit 1
if [[ -e .stowrc || -L .stowrc ]]; then
  echo "~/.stowrc may change what stow does, and Fleet doctor does not read it; stow was not run" >&2
  exit 1
fi

# Where it is, once links are followed: in $HOME, and not in the stow dir.
parent=${path%/*}
chome=$(readlink -f -- "$home") || exit 1
real=$(readlink -f -- "$parent") || exit 1
if [[ $real != "$chome" && $real != "$chome"/* ]]; then
  echo "$shown is outside \$HOME once links are followed, in $real; left alone" >&2
  exit 1
fi
roots=("$(readlink -f -- "$dir")") || exit 1
for pkgdir in "$dir"/*/; do
  [[ -d $pkgdir ]] || continue
  roots+=("$(readlink -f -- "$pkgdir")") || exit 1
done
for r in "${roots[@]}"; do
  if [[ $real == "$r" || $real == "$r"/* ]]; then
    echo "$shown is inside $FD_DIR; left alone" >&2
    exit 1
  fi
done
if [[ ! -e $path && ! -L $path ]]; then
  echo "$shown is gone since it was shown; nothing was changed" >&2
  exit 1
fi
if [[ $FD_ACTION == adopt ]] && [[ -L $path || ! -f $path ]]; then
  echo "$shown is no longer a plain file; nothing was changed" >&2
  exit 1
fi

aside=$(mktemp -d -- "$parent/.fleetdoctor-aside.XXXXXX") || exit 1
moved=$aside/moved
if ! mv -T -- "$path" "$moved"; then
  rmdir -- "$aside"
  exit 1
fi

# put_back <why>: what was moved aside goes back, and the fix fails.
put_back() {
  if [[ -e $path || -L $path ]] || ! mv -T -- "$moved" "$path"; then
    echo "$1; what was at $shown is kept at ~/${moved#"$home"/}" >&2
  else
    rmdir -- "$aside"
    echo "$1; $shown was put back" >&2
  fi
  exit 1
}

lost=$(fd_lost "$moved") || put_back "cannot read $shown"
if [[ $lost != "$FD_LOST" ]]; then
  put_back "$shown has changed since it was shown"
fi
if [[ $FD_ACTION == adopt ]]; then
  if [[ -L $own || ! -f $own ]]; then
    put_back "${FD_PACKAGES[0]}'s own file is not a plain file"
  fi
  lost=$(fd_lost "$own") || put_back "cannot read ${FD_PACKAGES[0]}'s own file"
  if [[ $lost != "$FD_PKG_LOST" ]]; then
    put_back "${FD_PACKAGES[0]}'s own file has changed since it was shown"
  fi
fi

if ! out=$(stow --dir="$dir" --target="$home" --no-folding -S "${FD_PACKAGES[@]}" 2>&1); then
  # stow ends with "All operations aborted."; its first conflict says why.
  why=$(grep -m 1 -- '^ *\* ' <<<"$out")
  why=${why#*\* }
  if [[ -z $why ]]; then
    why=${out%"${out##*[![:space:]]}"}
    why=${why##*$'\n'}
  fi
  put_back "stow failed: ${why:-no reason given}"
fi

if [[ $FD_ACTION == replace ]]; then
  if ! rm -rf -- "$aside"; then
    echo "linked, but what was at $shown could not all be deleted from ~/${aside#"$home"/}" >&2
    exit 1
  fi
  echo "replaced $shown with a stow link"
  exit 0
fi

# adopt: the link is there now, and leads to the package's own file.
if ! mv -fT -- "$moved" "$own"; then
  # The link loses nothing; it goes so the plain file can go back.
  [[ -L $path ]] && rm -f -- "$path"
  put_back "cannot move $shown into ${FD_PACKAGES[0]}"
fi
rmdir -- "$aside"
lost=$(fd_lost "$own") || lost=unknown
fd_put adopted "$lost"
