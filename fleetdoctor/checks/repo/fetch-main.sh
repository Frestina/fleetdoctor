# shellcheck shell=bash disable=SC2154
# After a git.push from a machine other than the main one (ticket 024), the
# main machine's clone of the repo fetches its upstream's remote, so the
# re-check can place the commits just pushed. key.py runs it on the main
# machine, without ssh, in front of the user right after the push, so git
# and ssh may ask for their key. It sets FD_PATH (the repo as the config
# writes it, ~ not yet expanded) and FD_ERR (a file for git's error) before
# it.
#
# It only fetches: the branch, work tree and index stay as they are, and
# neither tags, FETCH_HEAD nor maintenance in the background are written.
# With no clone there, or a branch with no upstream on a remote, there is
# nothing to fetch, and the re-check decides.
set -u
fd_need git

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
unset $(git rev-parse --local-env-vars)
if ! cd -- "$dir" 2>/dev/null ||
  [[ $(git rev-parse --show-toplevel 2>/dev/null) != "$(pwd -P)" ]]; then
  echo "$FD_PATH is not a git repo here; nothing to fetch"
  exit 0
fi
branch=$(git symbolic-ref -q --short HEAD)
remote=""
[[ -z $branch ]] || remote=$(git config "branch.$branch.remote")
if [[ -z $remote || $remote == . ]]; then
  echo "$FD_PATH here follows no remote; nothing to fetch"
  exit 0
fi

# git's error goes to the terminal and to $FD_ERR, for the reason.
set -o pipefail
{
  git -c gc.auto=0 -c maintenance.auto=false fetch --no-tags --no-write-fetch-head \
    --no-recurse-submodules -- "$remote" 2>&1 >&3 3>&- | tee -- "$FD_ERR" >&2
} 3>&1
