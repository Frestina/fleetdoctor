# shellcheck shell=bash disable=SC2154
# The stow.link and stow.unlink fixes, for one package. fix.py sets FD_DIR
# (the stow dir as the config writes it, ~ not yet expanded), FD_PACKAGE (a
# package name it has checked) and FD_ACTION (-S to link, -D to unlink)
# before it.
#
# stow itself does the work, so it links what stow would link and, with -D,
# removes only links into the package. Anything in the way makes stow change
# nothing for the package and fail, with the first conflict as the reason.
# Linking runs with --no-folding: a directory the package needs is made real,
# and one already folded stays as it is.
#
# stow adds the options in ./.stowrc and ~/.stowrc to its own, and one such
# as --adopt would make it do more than the fix that was approved. It runs
# from $HOME, so both are ~/.stowrc, and with one there the fix does not run.
set -u
fd_need stow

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
if [[ $FD_PACKAGE == */* || $FD_PACKAGE == -* || $FD_PACKAGE == . || $FD_PACKAGE == .. ]]; then
  echo "not a stow package name: $FD_PACKAGE" >&2
  exit 1
fi
if [[ ! -d $dir/$FD_PACKAGE ]]; then
  echo "$FD_PACKAGE is not in $FD_DIR here" >&2
  exit 1
fi
cd "$home" || exit 1
if [[ -e .stowrc || -L .stowrc ]]; then
  echo "~/.stowrc may change what stow does, and Fleet doctor does not read it; stow was not run" >&2
  exit 1
fi

options=()
if [[ $FD_ACTION == -S ]]; then
  options=(--no-folding)
fi
if ! out=$(stow --dir="$dir" --target="$home" "${options[@]}" "$FD_ACTION" "$FD_PACKAGE" 2>&1); then
  # stow ends with "All operations aborted."; its first conflict says why.
  why=$(grep -m 1 -- '^ *\* ' <<<"$out")
  why=${why#*\* }
  if [[ -z $why ]]; then
    why=${out%"${out##*[![:space:]]}"}
    why=${why##*$'\n'}
  fi
  echo "stow failed: ${why:-no reason given}" >&2
  exit 1
fi
echo "stow $FD_ACTION $FD_PACKAGE"
