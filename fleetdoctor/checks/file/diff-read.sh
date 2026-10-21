# shellcheck shell=bash disable=SC2154
# The read behind the diff of file.copy (ticket 014), on the source and on
# the machine it would go to. diff.py sets FD_PATH (the file as the config
# writes it, ~ not yet expanded), FD_FOLLOW (yes to follow a link there, as
# the check does for content) and FD_MAX (the most bytes of a file to show)
# before it, after sh/shown.sh.
#
# It changes nothing. It prints what is at the path, tagged path, as fd_show
# does.
set -u
fd_need sha256sum
fd_need base64

home=${HOME:-}
home=${home%/}
if [[ $home != /* ]]; then
  echo "HOME is not an absolute path: '${HOME:-}'" >&2
  exit 1
fi
case $FD_PATH in
  "~/"*) path=$home/${FD_PATH#"~/"} ;;
  *)
    echo "not a path in \$HOME: $FD_PATH" >&2
    exit 1
    ;;
esac
if [[ $FD_FOLLOW == yes && -L $path ]]; then
  path=$(readlink -f -- "$path") || exit 1
fi
fd_show path "$path" "$FD_MAX"
