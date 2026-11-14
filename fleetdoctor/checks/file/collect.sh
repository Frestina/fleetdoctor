# shellcheck shell=bash disable=SC2154
# The config file collector, one [[file]] rule. collect.py sets FD_PATH (the
# file as the config writes it, ~ not yet expanded) and FD_STOW (the stow dir
# from [stow], the same way, or empty without one) before it.
#
# It reads the file to hash it and prints no contents. It prints facts with
# fd_put, one per line, fields separated by tabs. In every field a backslash,
# tab or newline is written \\, \t or \n.
#
#   path <missing|file|link|dir|other> <path>   always the first line
#   link <target> <missing|file|dir|other>      when the path is a link: what
#                                               it points at, written ~/...
#                                               when inside $HOME, and what
#                                               that resolves to
#   content <sha256> <size>                     when it resolves to a regular
#                                               file that could be read
#   unreadable <reason>                         when it resolves to a regular
#                                               file that could not be
#   stow <path>                                 the path relative to $HOME,
#                                               when the stow dir is there
#   global-ignore                               ~/.stow-global-ignore exists
#   global-ignore-line <line>
#   package <name> <linked|not-linked>          a package in the stow dir
#                                               holding the path, and whether
#                                               the path leads to that
#                                               package's own entry (a stowed
#                                               link, or inside a folded
#                                               directory)
#   local-ignore <package>                      its .stow-local-ignore exists
#   local-ignore-line <package> <line>
#
# The stow lines come only with FD_STOW and a path inside $HOME. A package
# holds the path when it has something other than a directory there, as the
# stow collector finds its files: the package directory may be a link,
# directories inside it may not. The judge applies the ignore lists.
#
# A path it cannot look at (a parent directory it may not enter, of the path
# or of a link's target) ends the collector with an error, so the check reads
# unknown and never missing.
set -u
fd_need sha256sum

fd_home

# kind <path>: what is at the path, links followed.
kind() {
  if [[ -f $1 ]]; then
    echo file
  elif [[ -d $1 ]]; then
    echo dir
  elif [[ -e $1 ]]; then
    echo other
  else
    echo missing
  fi
}

path=$(fd_expand "$FD_PATH")

if [[ -L $path ]]; then
  fd_put path link "$path"
  target=$(readlink -- "$path") || fd_fail "cannot read the link" "$path"
  if [[ $target == "$home" ]]; then
    target="~"
  elif [[ $target == "$home"/* ]]; then
    target="~/${target#"$home"/}"
  fi
  resolves=$(kind "$path")
  [[ $resolves == missing ]] && fd_seen -L -- "$path"
  fd_put link "$target" "$resolves"
else
  resolves=$(kind "$path")
  [[ $resolves == missing ]] && fd_seen -- "$path"
  fd_put path "$resolves" "$path"
fi

if [[ $resolves == file ]]; then
  if [[ ! -r $path ]]; then
    fd_put unreadable "permission denied"
  elif ! sum=$(sha256sum 2>&1 <"$path"); then
    fd_put unreadable "${sum##*$'\n'}"
  elif ! size=$(stat -L -c %s -- "$path" 2>&1); then
    fd_put unreadable "${size##*$'\n'}"
  else
    fd_put content "${sum%% *}" "$size"
  fi
fi

if [[ -z $FD_STOW || $path != "$home"/* ]]; then
  exit 0
fi
rel=${path#"$home"/}
IFS=/ read -r -a parts <<<"$rel"
for p in "${parts[@]}"; do
  # A path such as ~/a/../b is not one stow would link.
  [[ -n $p && $p != . && $p != .. ]] || exit 0
done
dir=$(fd_expand "$FD_STOW")
dir=${dir%/}
[[ -d $dir ]] || exit 0
fd_stow_roots "$dir"
fd_put stow "$rel"

if [[ -e $home/.stow-global-ignore ]]; then
  fd_put global-ignore
  fd_lines "$home/.stow-global-ignore" global-ignore-line
fi
fd_chain "$path"
for pkgdir in "$dir"/*/; do
  pkgdir=${pkgdir%/}
  [[ -d $pkgdir ]] || continue
  pkg=${pkgdir##*/}
  # find does not follow links inside a package, so neither does stow's
  # collector: a linked directory on the way hides the path from it.
  at=$pkgdir held=yes
  for p in "${parts[@]::${#parts[@]}-1}"; do
    at=$at/$p
    if [[ -L $at || ! -d $at ]]; then
      held=no
      break
    fi
  done
  f=$pkgdir/$rel
  if [[ $held == yes ]] && { [[ -L $f ]] || [[ -e $f && ! -d $f ]]; }; then
    # Reaching the package's entry, not ending at the same file: when the
    # entry is a link, a machine's own link can end there too.
    cpkg=$(readlink -f -- "$pkgdir") || fd_fail "cannot resolve" "$pkgdir"
    if fd_reaches "$cpkg/$rel"; then
      fd_put package "$pkg" linked
    else
      fd_put package "$pkg" not-linked
    fi
    if [[ -e $pkgdir/.stow-local-ignore ]]; then
      fd_put local-ignore "$pkg"
      fd_lines "$pkgdir/.stow-local-ignore" local-ignore-line "$pkg"
    fi
  fi
done
