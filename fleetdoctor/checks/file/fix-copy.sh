# shellcheck shell=bash disable=SC2154
# The second half of file.copy: write the file where it is missing. fix.py
# sets FD_PATH (the file as the config writes it, ~ not yet expanded, which
# it has checked), FD_CONTENT (the source's bytes, base64), FD_SHA256
# (their hash) and FD_MODE (the source's permission bits, octal) before it.
#
# It never overwrites. The bytes go to a temp file beside the path, and a
# hard link puts them at the path, which fails if anything is there by then,
# so the file appears whole or not at all. Missing parent directories are
# made, but only inside $HOME once links are followed. The file gets the
# source's read and write bits, less what a new file here would not have
# (0666 less the umask): never more readable than the source, never
# executable.
set -u
fd_need base64
fd_need sha256sum

home=${HOME:-}
home=${home%/}
if [[ $home != /* ]]; then
  echo "HOME is not an absolute path: '${HOME:-}'" >&2
  exit 1
fi
case $FD_PATH in
  "~/"*) rel=${FD_PATH#"~/"} ;;
  *)
    echo "not a path in \$HOME: $FD_PATH" >&2
    exit 1
    ;;
esac
IFS=/ read -r -a parts <<<"$rel"
for p in "${parts[@]}"; do
  if [[ -z $p || $p == . || $p == .. ]]; then
    echo "not a path in \$HOME: $FD_PATH" >&2
    exit 1
  fi
done
path=$home/$rel
if [[ ! $FD_MODE =~ ^[0-7]{1,4}$ ]]; then
  echo "not a file mode: $FD_MODE" >&2
  exit 1
fi

if [[ -e $path || -L $path ]]; then
  echo "$FD_PATH is there now; not overwritten" >&2
  exit 1
fi
parent=${path%/*}
chome=$(readlink -f -- "$home") || exit 1
real=$(readlink -m -- "$parent") || exit 1
if [[ $real != "$chome" && $real != "$chome"/* ]]; then
  echo "$FD_PATH is outside \$HOME once links are followed, in $real" >&2
  exit 1
fi

mkdir -p -- "$parent" || exit 1
tmp=$(mktemp -- "$parent/.fleetdoctor-copy.XXXXXX") || exit 1
trap 'rm -f -- "$tmp"' EXIT
base64 -d <<<"$FD_CONTENT" >"$tmp" || exit 1
sum=$(sha256sum <"$tmp") || exit 1
if [[ ${sum%% *} != "$FD_SHA256" ]]; then
  echo "the copy written here does not match the source's" >&2
  exit 1
fi
chmod "$(printf '%o' $((8#$FD_MODE & 0666 & ~$(umask))))" -- "$tmp" || exit 1
if ! err=$(ln -T -- "$tmp" "$path" 2>&1); then
  if [[ -e $path || -L $path ]]; then
    echo "$FD_PATH appeared meanwhile; not overwritten" >&2
  else
    echo "${err##*$'\n'}" >&2
  fi
  exit 1
fi
echo "copied $FD_PATH"
