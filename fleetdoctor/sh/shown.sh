# shellcheck shell=bash
# What a destructive fix would lose, as shown before it is asked for and as
# checked again right before it runs (ticket 014). diff.py puts this before
# the read that fetches a diff, and fix.py before every destructive fix's
# template, so both run the same fd_lost.

# fd_lost <path>: one word for what is at the path, without following a link
# there. A fix compares it with the word its diff showed, and changes nothing
# when they differ:
#   missing | link:<sha256 of its target> | file:<sha256 of its bytes>
#   dir:<sha256 of a listing: kind, size, modification time and path of
#        everything in it> | other:<file type>
# It fails when the path cannot be read, so nothing is compared with a guess.
fd_lost() {
  local out sum
  if [[ -L $1 ]]; then
    out=$(readlink -- "$1") || return 1
    sum=$(printf '%s' "$out" | sha256sum) || return 1
    printf 'link:%s\n' "${sum%% *}"
  elif [[ -f $1 ]]; then
    [[ -r $1 ]] || return 1
    sum=$(sha256sum <"$1") || return 1
    printf 'file:%s\n' "${sum%% *}"
  elif [[ -d $1 ]]; then
    out=$(cd -- "$1" && find . -mindepth 1 -printf '%y %s %T@ %P\n') || return 1
    sum=$(LC_ALL=C sort <<<"$out" | sha256sum) || return 1
    printf 'dir:%s\n' "${sum%% *}"
  elif [[ -e $1 ]]; then
    out=$(stat -c %F -- "$1") || return 1
    printf 'other:%s\n' "$out"
  else
    printf 'missing\n'
  fi
}

# fd_show <tag> <path> <max bytes>: what is at the path, for a diff. Each
# line starts with the tag:
#   <tag> is <missing|link|file|dir|other> <fd_lost>   always the first line
#   <tag> target <target>             a link
#   <tag> content <base64>            a file of at most <max bytes>
#   <tag> big <size>                  a larger file
#   <tag> entry <kind> <size> <path>  a directory: the first 200 things in
#                                     it, sorted; find's %y is the kind
#   <tag> more <count>                how many more there are
# A path it cannot read ends the read with an error.
fd_show() {
  local tag=$1 path=$2 max=$3 lost kind size data entry rest n=0
  local -a entries
  lost=$(fd_lost "$path") || {
    echo "cannot read ${path/#"$HOME"/"~"}" >&2
    exit 1
  }
  kind=${lost%%:*}
  fd_put "$tag" is "$kind" "$lost"
  case $kind in
    link) fd_put "$tag" target "$(readlink -- "$path")" ;;
    file)
      size=$(stat -c %s -- "$path") || exit 1
      if ((size > max)); then
        fd_put "$tag" big "$size"
      else
        data=$(base64 -w 0 <"$path") || exit 1
        fd_put "$tag" content "$data"
      fi
      ;;
    dir)
      mapfile -d '' entries < <(cd -- "$path" &&
        find . -mindepth 1 -printf '%y\t%s\t%P\0' | LC_ALL=C sort -z)
      for entry in "${entries[@]}"; do
        ((n++ < 200)) || continue
        rest=${entry#*$'\t'}
        fd_put "$tag" entry "${entry%%$'\t'*}" "${rest%%$'\t'*}" "${rest#*$'\t'}"
      done
      ((n <= 200)) || fd_put "$tag" more "$((n - 200))"
      ;;
  esac
}
