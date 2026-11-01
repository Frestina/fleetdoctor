# shellcheck shell=bash disable=SC2154
# The git repo collector, one [[repo]] rule. collect.py sets FD_PATH (the repo
# as the config writes it, ~ not yet expanded) and FD_FETCH (yes or no)
# before it.
#
# It reads the repo as the last fetch left it, and fetches first only with
# FD_FETCH=yes. Nothing else it runs writes to the repo: GIT_OPTIONAL_LOCKS=0
# keeps git status from refreshing the index, and no fsmonitor daemon is
# started. The diff is taken with git diff-index, since git diff refreshes
# the index even then; it is the same patch, and no diff program or textconv
# the user configured runs. It prints facts with fd_put, one per line, fields
# separated by tabs:
#
#   repo <ok|missing|not a repo> <path>   always the first line
#   branch <name> | detached
#   head <sha> | no-commits
#   recent <sha>...                       with a head: its last 200 commits
#                                         by first parent, the head first
#   upstream <remote> <merge ref> <url> | no-upstream   with a branch
#   fetch ok | fetch failed <reason>      when FD_FETCH=yes and the upstream
#                                         is on a remote
#   counts <ahead> <behind> <upstream sha> | upstream-gone
#                                         with a head and an upstream: against
#                                         the upstream as last fetched
#   changed <count>
#   changed-file <XY> <path>              the first 20, as git status shows
#   diff <sha256>                         with changed files: of the patch
#                                         from HEAD to the work tree, binary
#                                         files included
#   untracked <count>
#   untracked-file <path>                 the first 20
#
# A repo is "ok" only when it is the top of its own work tree: a directory
# inside another repo, such as $HOME, is "not a repo". A .git that git
# cannot read (such as one owned by another user) ends the collector with
# git's error, so the check reads unknown.
set -u
fd_need git
fd_need sha256sum

home=${HOME:-}
home=${home%/}
if [[ $home != /* ]]; then
  echo "HOME is not an absolute path: '${HOME:-}'" >&2
  exit 1
fi

case $FD_PATH in
  "~") dir=$home ;;
  "~/"*) dir=$home/${FD_PATH#"~/"} ;;
  *) dir=$FD_PATH ;;
esac

# Whatever points git at another repo, such as GIT_DIR, goes.
# shellcheck disable=SC2046
unset $(command git rev-parse --local-env-vars)
export GIT_OPTIONAL_LOCKS=0
git() { command git -c core.fsmonitor=false "$@"; }

if [[ ! -e $dir ]]; then
  fd_put repo missing "$dir"
  exit 0
fi
if [[ ! -d $dir ]]; then
  fd_put repo "not a repo" "$dir"
  exit 0
fi
cd -- "$dir" || exit 1
if [[ -e .git ]]; then
  top=$(git rev-parse --show-toplevel) || exit 1
else
  top=$(git rev-parse --show-toplevel 2>/dev/null)
fi
if [[ $top != "$(pwd -P)" ]]; then
  fd_put repo "not a repo" "$dir"
  exit 0
fi
fd_put repo ok "$dir"

branch=$(git symbolic-ref -q --short HEAD)
case $? in
  0) fd_put branch "$branch" ;;
  1) branch="" && fd_put detached ;;
  *) exit 1 ;;
esac

head=$(git rev-parse -q --verify 'HEAD^{commit}')
if [[ -n $head ]]; then
  fd_put head "$head"
  recent=$(git rev-list --first-parent -n 200 "$head") || exit 1
  mapfile -t recent <<<"$recent"
  fd_put recent "${recent[@]}"
else
  fd_put no-commits
fi

if [[ -n $branch ]]; then
  remote=$(git config "branch.$branch.remote")
  merge=$(git config "branch.$branch.merge")
  if [[ -z $remote || -z $merge ]]; then
    fd_put no-upstream
  else
    # A remote's URL with insteadOf applied; a remote may also be a URL.
    url=""
    if [[ $remote != . ]]; then
      url=$(git remote get-url "$remote" 2>/dev/null) || url=$remote
    fi
    fd_put upstream "$remote" "$merge" "$url"

    if [[ $FD_FETCH == yes && $remote != . ]]; then
      # Never a prompt: no terminal for a password, and ssh in batch mode
      # with no agent at all, not forwarded and not asked (a password
      # manager's agent would ask on the desktop). Nor maintenance in the
      # background.
      ssh_cmd=${GIT_SSH_COMMAND:-$(git config core.sshCommand)}
      if err=$(GIT_TERMINAL_PROMPT=0 \
        GIT_SSH_COMMAND="${ssh_cmd:-ssh} -o BatchMode=yes -o ForwardAgent=no -o IdentityAgent=none" \
        timeout -k 2 10 git -c gc.auto=0 -c maintenance.auto=false \
        fetch --quiet --no-recurse-submodules "$remote" 2>&1 </dev/null); then
        fd_put fetch ok
      else
        rc=$?
        err=${err#"${err%%[![:space:]]*}"}
        err=${err%%$'\n'*}
        if ((rc == 124 || rc == 137)); then
          err="timed out after 10s"
        fi
        fd_put fetch failed "${err:-git fetch exited $rc}"
      fi
    fi

    if [[ -n $head ]]; then
      if up=$(git rev-parse -q --verify '@{upstream}^{commit}'); then
        counts=$(git rev-list --left-right --count "HEAD...$up") || exit 1
        read -r ahead behind <<<"$counts"
        fd_put counts "$ahead" "$behind" "$up"
      else
        fd_put upstream-gone
      fi
    fi
  fi
fi

# git status -z: "XY path", one per NUL, its exit code last after the final
# NUL. Without renames, every entry is one path.
mapfile -d '' entries < <(git status --porcelain -z --no-renames; printf '%d' "$?")
rc=${entries[-1]}
unset 'entries[-1]'
if [[ $rc != 0 ]]; then
  exit "$rc"
fi
changed=() untracked=()
for e in "${entries[@]}"; do
  if [[ $e == '?? '* ]]; then
    untracked+=("${e:3}")
  else
    changed+=("$e")
  fi
done
fd_put changed "${#changed[@]}"
for e in "${changed[@]:0:20}"; do
  fd_put changed-file "${e:0:2}" "${e:3}"
done
if ((${#changed[@]})); then
  # Before the first commit, everything is new against the empty tree.
  base=HEAD
  [[ -n $head ]] || base=$(git hash-object -t tree /dev/null) || exit 1
  sum=$(set -o pipefail
    git diff-index -p --binary --no-ext-diff --no-textconv "$base" -- | sha256sum) ||
    exit
  fd_put diff "${sum%% *}"
fi
fd_put untracked "${#untracked[@]}"
for e in "${untracked[@]:0:20}"; do
  fd_put untracked-file "$e"
done
