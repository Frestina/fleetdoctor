# shellcheck shell=bash disable=SC2154
# The read behind the diff of something in the way of a stow link (ticket
# 014). diff.py sets FD_DIR (the stow dir as the config writes it, ~ not yet
# expanded), FD_AT (the path in the way, relative to $HOME, which it has
# checked), FD_PACKAGES (the packages that want it, an array) and FD_MAX
# (the most bytes of a file to show) before it, after sh/shown.sh.
#
# It changes nothing. It prints what is at the path, tagged home, and each
# package's own file there, tagged package:<name>, as fd_show does.
set -u
fd_need sha256sum
fd_need base64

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

fd_show home "$home/$FD_AT" "$FD_MAX"
for pkg in "${FD_PACKAGES[@]}"; do
  if [[ $pkg == */* || $pkg == -* || $pkg == . || $pkg == .. ]]; then
    echo "not a stow package name: $pkg" >&2
    exit 1
  fi
  fd_show "package:$pkg" "$dir/$pkg/$FD_AT" "$FD_MAX"
done
