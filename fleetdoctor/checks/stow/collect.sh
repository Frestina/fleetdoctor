# shellcheck shell=bash disable=SC2154
# The stow links collector. collect.py sets FD_DIR (the stow dir as the config
# writes it, ~ not yet expanded) and FD_DEPTH (scan_depth) before it.
#
# It reads with find, readlink and stat only: stow itself need not be installed to
# check. It prints facts with fd_put, one per line, fields separated by tabs.
# In every field a backslash, tab or newline is written \\, \t or \n. Paths
# in $HOME are relative to it.
#
#   dir <ok|missing|not a directory> <the stow dir>     always the first line
#   global-ignore                     ~/.stow-global-ignore exists
#   global-ignore-line <line>
#   package <name>                    a directory in the stow dir
#   local-ignore <package>            its .stow-local-ignore exists
#   local-ignore-line <package> <line>
#   absolute <package> <path>         a file in it that is an absolute link
#   file <package> <path> <state> <where> <target>
#   content <where> <sha256>          before the first file line whose state
#                                     is file at <where>
#   stale <path> <target>
#
# file: one per file in a package, whatever stow would ignore: the judge
# applies the ignore lists. The one exception is .git, skipped where stow's
# built-in list applies (no .stow-local-ignore, no ~/.stow-global-ignore),
# since that list always ignores it. A package directory may be a link.
# <state> says what is at <where>, which is <path>
# or the first of its parent directories that is in the way:
#   linked         <path> leads to the package's own entry, one link at a time
#                  (a folded directory counts). Ending at the same file is not
#                  enough when the entry is itself a link
#   missing        nothing there, or only directories stow can make or unfold.
#                  A directory on the way that cannot be searched ends the
#                  collector instead (fd_seen)
#   file, dir, other  a plain file, a directory, or something else. A plain
#                  file's content is hashed, so a "leave it" rule notices an
#                  edit; one that cannot be read ends the collector
#   link           a link that does not resolve into the stow dir; <target>
#                  is what it points at
#   other-package  leads to something else in the stow dir, <target>: the first
#                  thing there on the way
#
# "In the stow dir" here means in it once links are resolved, or in a
# directory one of its packages links to.
#
# stale: a link whose first step into the stow dir finds nothing there, as
# fd_follow sees it. A stow dir, or a directory in it on the way, that cannot
# be searched ends the collector instead (fd_stow_roots, fd_follow), and so
# does a stow dir that cannot be read.
# Looked for in $HOME itself, in ~/.config and ~/.local to FD_DEPTH, on one
# filesystem, and in every directory holding a path a package would manage.
# Links inside the stow dir itself are never reported, and neither is a link
# that reaches one.
set -u
fd_need sha256sum

fd_home
dir=$(fd_expand "$FD_DIR")
dir=${dir%/}

if [[ ! -e $dir ]]; then
  fd_put dir missing "$dir"
  exit 0
fi
if [[ ! -d $dir ]]; then
  fd_put dir "not a directory" "$dir"
  exit 0
fi
fd_put dir ok "$dir"
fd_stow_roots "$dir"

if [[ -e $home/.stow-global-ignore ]]; then
  fd_put global-ignore
  fd_lines "$home/.stow-global-ignore" global-ignore-line
fi

declare -A watch=()    # links to look at for the stale scan, besides those found
declare -A parents=()  # directories holding paths a package would manage
declare -A hashed=()   # plain files in the way whose content line is out

for pkgdir in "$dir"/*/; do
  pkgdir=${pkgdir%/}
  [[ -d $pkgdir ]] || continue
  pkg=${pkgdir##*/}
  fd_put package "$pkg"
  if [[ -e $pkgdir/.stow-local-ignore ]]; then
    fd_put local-ignore "$pkg"
    fd_lines "$pkgdir/.stow-local-ignore" local-ignore-line "$pkg"
  fi
  cpkg=$(readlink -f -- "$pkgdir") || fd_fail "cannot resolve" "$pkgdir"

  prune=(-name .git -prune -o)
  if [[ -e $pkgdir/.stow-local-ignore || -e $home/.stow-global-ignore ]]; then
    prune=()
  fi
  fd_found files -H "$pkgdir" -mindepth 1 "${prune[@]}" ! -type d
  # Where each path in $HOME resolves to, in one go. Should readlink not
  # answer for every path, each is asked on its own, so no answer can land on
  # the wrong path.
  gots=()
  if ((${#files[@]})); then
    mapfile -d '' gots < <(printf '%s\0' "${files[@]/#"$pkgdir"/"$home"}" |
      xargs -0 readlink -m -z --)
    ((${#gots[@]} == ${#files[@]})) || gots=()
  fi
  for i in "${!files[@]}"; do
    f=${files[i]}
    rel=${f#"$pkgdir"/}
    t=$home/$rel
    parents[${t%/*}]=1
    if [[ -L $f ]]; then
      link=$(readlink -- "$f") || fd_fail "cannot read the link" "$f"
      [[ $link == /* ]] && fd_put absolute "$pkg" "$rel"
    fi
    want=$cpkg/$rel
    got=${gots[i]-$(readlink -m -- "$t")}
    # A path that is no link leads only to itself, and one that ends at a
    # plain entry went through it: neither needs walking, link by link.
    # shellcheck disable=SC2034 # fd_reaches and fd_stow_hop read it
    fd_hops=("$got")
    if [[ -L $t && (-L $f || $got != "$want") ]]; then
      fd_chain "$t"
    fi
    if fd_reaches "$want"; then
      fd_put file "$pkg" "$rel" linked "$rel" ""
      continue
    fi
    if fd_stow_hop && [[ -e $fd_hop || -L $fd_hop ]]; then
      fd_put file "$pkg" "$rel" other-package "$rel" "$fd_hop"
      continue
    fi

    # Walk down from $HOME to the first thing in the way.
    state="" at=$rel target="" pre="" rest=$rel
    while [[ $rest == */* ]]; do
      pre=${pre:+$pre/}${rest%%/*}
      rest=${rest#*/}
      p=$home/$pre
      if [[ -L $p ]]; then
        watch[$p]=1
        # Another package's folded directory: stow unfolds it itself.
        fd_chain "$p"
        fd_stow_hop && continue
        state=link at=$pre target=$(readlink -- "$p")
        break
      fi
      if [[ ! -e $p ]]; then
        state=missing
        break
      fi
      if [[ ! -d $p ]]; then
        state=file at=$pre
        [[ -f $p ]] || state=other
        break
      fi
    done
    if [[ -z $state ]]; then
      if [[ -L $t ]]; then
        watch[$t]=1
        state=link target=$(readlink -- "$t")
      elif [[ -d $t ]]; then
        state=dir
      elif [[ -f $t ]]; then
        state="file"
      elif [[ -e $t ]]; then
        state=other
      else
        state=missing
      fi
    fi
    # Missing only when looking says so: a directory on the way that cannot
    # be searched makes every test above say "not there".
    [[ $state == missing ]] && fd_seen -- "$t"
    if [[ $state == file && -z ${hashed[$at]:-} ]]; then
      hashed[$at]=1
      if [[ ! -r $home/$at ]] || ! sum=$(sha256sum <"$home/$at"); then
        fd_fail "cannot read" "$home/$at"
      fi
      fd_put content "$at" "${sum%% *}"
    fi
    fd_put file "$pkg" "$rel" "$state" "$at" "$target"
  done
done

# The stale-link scan.
fd_found links -H "$home" -maxdepth 1 -type l
for d in .config .local; do
  if [[ -d $home/$d ]]; then
    fd_found more -H "$home/$d" -xdev -maxdepth "$FD_DEPTH" -type l
    links+=("${more[@]}")
  fi
done
starts=()
for d in "${!parents[@]}"; do
  [[ -d $d ]] && starts+=("$d")
done
if ((${#starts[@]})); then
  fd_found more -H "${starts[@]}" -maxdepth 1 -type l
  links+=("${more[@]}")
fi

declare -A seen=()
for l in "${links[@]}" "${!watch[@]}"; do
  [[ -z ${seen[$l]:-} ]] || continue
  seen[$l]=1
  [[ -L $l && ! -e $l ]] || continue
  fd_chain "$l"
  fd_stow_hop || continue
  # A link inside the stow dir, seen through a folded directory or reached
  # from $HOME, is the dotfiles' own, not a stale link in $HOME.
  [[ -L $fd_hop ]] && continue
  # Gone only when looking says so: a directory on the way it cannot search
  # makes every test above say "not there".
  fd_follow "$l"
  if [[ $fd_state == unseen ]]; then
    echo "cannot look at where ~/$(printf %q "${l#"$home"/}") leads: $fd_why" >&2
    exit 1
  fi
  [[ $fd_state == nothing ]] || continue
  fd_put stale "${l#"$home"/}" "$(readlink -- "$l")"
done
