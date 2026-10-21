# shellcheck shell=bash disable=SC2154
# The read behind the diff of git.push and git.pull-ff (ticket 014): the
# commits they would move, as the last fetch left the repo. diff.py sets
# FD_PATH (the repo as the config writes it, ~ not yet expanded) and
# FD_RANGE (push: what HEAD has that its upstream lacks; pull: the other way)
# before it, after sh/shown.sh.
#
# It fetches nothing and writes nothing (GIT_OPTIONAL_LOCKS=0). It prints:
#   head <sha>              where HEAD is
#   count <n>               how many commits the range holds
#   commit <sha> <subject>  the first 50 of them, newest first
set -u
fd_need git
export GIT_OPTIONAL_LOCKS=0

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
case $FD_RANGE in
  push) range='@{upstream}..HEAD' ;;
  pull) range='HEAD..@{upstream}' ;;
  *)
    echo "not a range: $FD_RANGE" >&2
    exit 1
    ;;
esac
cd -- "$dir" || exit 1

head=$(git rev-parse -q --verify 'HEAD^{commit}') || exit 1
fd_put head "$head"
count=$(git rev-list --count "$range") || exit 1
fd_put count "$count"
mapfile -d '' commits < <(git log --no-decorate --no-color -z -n 50 \
  --format='%H %s' "$range")
for c in "${commits[@]}"; do
  c=${c#$'\n'}
  fd_put commit "${c%% *}" "${c#* }"
done
