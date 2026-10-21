# shellcheck shell=bash disable=SC2154
# The git.push and git.pull-ff fixes (ticket 015), for one [[repo]]. fix.py
# sets FD_PATH (the repo as the config writes it, ~ not yet expanded),
# FD_ACTION (push or pull), FD_BRANCH and FD_HEAD (the branch and HEAD the
# check found) and FD_ASK before it.
#
# FD_ASK=yes when it runs in front of the user (key.py), through their own
# ssh, so git and ssh may ask for their key. With FD_ASK=no it runs in Fleet
# doctor's own call, and nothing may ask: no terminal prompt, and ssh in
# batch mode with no agent, as the check's fetch.
#
# Nothing runs unless the repo is still on that branch at that HEAD: a push
# sends only the commits that were found, and a pull moves only the branch
# that was found behind. The push sends HEAD to the branch's upstream, and
# the pull is fast-forward only, so neither rewrites history.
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
cd -- "$dir" || exit 1

branch=$(git symbolic-ref -q --short HEAD)
head=$(git rev-parse -q --verify 'HEAD^{commit}')
if [[ $branch != "$FD_BRANCH" || $head != "$FD_HEAD" ]]; then
  echo "$FD_PATH is no longer on $FD_BRANCH at ${FD_HEAD:0:7}; check again first" >&2
  exit 1
fi
remote=$(git config "branch.$branch.remote")
merge=$(git config "branch.$branch.merge")
if [[ -z $remote || -z $merge ]]; then
  echo "$branch has no upstream now" >&2
  exit 1
fi

if [[ $FD_ASK != yes ]]; then
  ssh_cmd=${GIT_SSH_COMMAND:-$(git config core.sshCommand)}
  export GIT_TERMINAL_PROMPT=0
  export GIT_SSH_COMMAND="${ssh_cmd:-ssh} -o BatchMode=yes -o ForwardAgent=no -o IdentityAgent=none"
fi

case $FD_ACTION in
  push) git push -- "$remote" "HEAD:$merge" ;;
  pull) git pull --no-rebase --ff-only --no-recurse-submodules ;;
  *)
    echo "not a git fix: $FD_ACTION" >&2
    exit 1
    ;;
esac
