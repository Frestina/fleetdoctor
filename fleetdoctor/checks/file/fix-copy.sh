# shellcheck shell=bash disable=SC2154
# The second half of file.copy: write the file where it is missing, or over
# a plain file there. fix.py sets FD_PATH (the file as the config writes it,
# ~ not yet expanded, which it has checked), FD_CONTENT (the source's bytes,
# base64), FD_SHA256 (their hash), FD_MODE (the source's permission bits,
# octal) and FD_LOST before it. FD_LOST is empty for a copy where the file is
# missing; for a copy over a file it is fd_lost of that file as the user was
# shown it, and sh/shown.sh comes first.
#
# Without FD_LOST it never overwrites. The bytes go to a temp file beside the
# path, and a hard link puts them at the path, which fails if anything is
# there by then, so the file appears whole or not at all. Missing parent
# directories are made, but only inside $HOME once links are followed, and
# only once the bytes hash to FD_SHA256; when the copy then does not go
# ahead, those it made are removed again while still empty, so the home is
# as it was. The file gets the source's read and write bits, less what a new
# file here would not have (0666 less the umask): never more readable than
# the source, never executable.
#
# With FD_LOST it overwrites only a plain file, not a link, that is still
# what was shown, and renames the temp file over it, so it too is replaced
# whole or not at all. The file keeps its own permission bits, less any read
# or write bit the source lacks.
set -u
fd_need base64
fd_need sha256sum

fd_home
if [[ $FD_PATH != "~/"* ]]; then
  echo "not a path in \$HOME: $FD_PATH" >&2
  exit 1
fi
path=$(fd_expand "$FD_PATH")
rel=${path#"$home"/}
IFS=/ read -r -a parts <<<"$rel"
for p in "${parts[@]}"; do
  if [[ -z $p || $p == . || $p == .. ]]; then
    echo "not a path in \$HOME: $FD_PATH" >&2
    exit 1
  fi
done
if [[ ! $FD_MODE =~ ^[0-7]{1,4}$ ]]; then
  echo "not a file mode: $FD_MODE" >&2
  exit 1
fi

if [[ -n $FD_LOST ]]; then
  if [[ -L $path || ! -f $path ]]; then
    echo "$FD_PATH is no longer a plain file; not overwritten" >&2
    exit 1
  fi
  lost=$(fd_lost "$path") || exit 1
  if [[ $lost != "$FD_LOST" ]]; then
    echo "$FD_PATH has changed since it was shown; not overwritten" >&2
    exit 1
  fi
  old=$(stat -c %a -- "$path") || exit 1
  mode=$((8#$old & 0777 & ~(~8#$FD_MODE & 0666)))
elif [[ -e $path || -L $path ]]; then
  echo "$FD_PATH is there now; not overwritten" >&2
  exit 1
else
  mode=$((8#$FD_MODE & 0666 & ~$(umask)))
fi
parent=${path%/*}
chome=$(readlink -f -- "$home") || fd_fail "cannot resolve" "$home"
real=$(readlink -m -- "$parent") || fd_fail "cannot resolve" "$parent"
if [[ $real != "$chome" && $real != "$chome"/* ]]; then
  echo "$FD_PATH is outside \$HOME once links are followed, in $real" >&2
  exit 1
fi

# The bytes are checked before anything here changes, then again as written.
sum=$(base64 -d <<<"$FD_CONTENT" | sha256sum) || exit 1
if [[ ${sum%% *} != "$FD_SHA256" ]]; then
  echo "the copy written here does not match the source's" >&2
  exit 1
fi

# A copy that does not go ahead removes the temp file, then each directory it
# made, deepest first, only while that one is still empty.
tmp=
made=()
kept=
undo() {
  [[ -n $tmp ]] && rm -f -- "$tmp"
  [[ -n $kept ]] && return
  local i
  for ((i = ${#made[@]} - 1; i >= 0; i--)); do
    rmdir -- "${made[i]}" 2>/dev/null
  done
}
trap undo EXIT

if [[ -z $FD_LOST ]]; then
  d=$home
  for p in "${parts[@]:0:${#parts[@]}-1}"; do
    d=$d/$p
    [[ -d $d ]] && continue
    if err=$(mkdir -- "$d" 2>&1); then
      made+=("$d")
    elif [[ ! -d $d ]]; then
      echo "${err##*$'\n'}" >&2
      exit 1
    fi
  done
fi
tmp=$(mktemp -- "$parent/.fleetdoctor-copy.XXXXXX") || exit 1
base64 -d <<<"$FD_CONTENT" >"$tmp" || exit 1
sum=$(sha256sum <"$tmp") || exit 1
if [[ ${sum%% *} != "$FD_SHA256" ]]; then
  echo "the copy written here does not match the source's" >&2
  exit 1
fi
chmod "$(printf '%o' "$mode")" -- "$tmp" || exit 1
if [[ -n $FD_LOST ]]; then
  if ! err=$(mv -fT -- "$tmp" "$path" 2>&1); then
    echo "${err##*$'\n'}" >&2
    exit 1
  fi
  kept=1
  echo "copied $FD_PATH over the file there"
  exit 0
fi
if ! err=$(ln -T -- "$tmp" "$path" 2>&1); then
  if [[ -e $path || -L $path ]]; then
    echo "$FD_PATH appeared meanwhile; not overwritten" >&2
  else
    echo "${err##*$'\n'}" >&2
  fi
  exit 1
fi
kept=1
echo "copied $FD_PATH"
