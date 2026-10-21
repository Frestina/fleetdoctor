# shellcheck shell=bash disable=SC2154
# The first half of file.copy: read the file on the source machine. fix.py
# sets FD_PATH (the file as the config writes it, ~ not yet expanded) and
# FD_MAX (the most bytes a copy carries) before it. It changes nothing.
#
#   content <base64> <mode>   the file's bytes and its permission bits
#                             (stat %a), links followed
#
# fix.py checks the bytes against the sha256 the check found, so a file that
# changed since is never copied.
set -u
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

if [[ ! -f $path ]]; then
  echo "$FD_PATH is not a file here" >&2
  exit 1
fi
size=$(stat -L -c %s -- "$path") || exit 1
if ((size > FD_MAX)); then
  echo "$FD_PATH is $size bytes, over the $FD_MAX bytes a copy carries" >&2
  exit 1
fi
mode=$(stat -L -c %a -- "$path") || exit 1
data=$(base64 -w 0 <"$path") || exit 1
fd_put content "$data" "$mode"
