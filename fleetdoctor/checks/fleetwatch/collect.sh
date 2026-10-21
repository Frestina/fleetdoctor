# shellcheck shell=bash
# The Fleetwatch hosts collector. It takes no variables.
#
# It only reads. It prints facts with fd_put, one per line, fields separated
# by tabs. In every field a backslash, tab or newline is written \\, \t or \n.
#
#   hostname <name>          always the first line: uname -n, the name
#                            Fleetwatch's socket.gethostname() reads
#   hosts <missing|file>     whether Fleetwatch's hosts file is there:
#                            $XDG_CONFIG_HOME/fleetwatch/hosts, else
#                            ~/.config/fleetwatch/hosts, as Fleetwatch finds it
#   line <text>              each line of the hosts file, as written
#
# The judge reads the lines the way Fleetwatch does. A hosts file that is
# there but is not a readable file, or a path it cannot look at, ends the
# collector with an error, so the check reads unknown and never "no hosts
# file".
set -u

home=${HOME:-}
home=${home%/}
if [[ $home != /* ]]; then
  echo "HOME is not an absolute path: '${HOME:-}'" >&2
  exit 1
fi
config=${XDG_CONFIG_HOME:-}
[[ $config == /* ]] || config=$home/.config
hosts=$config/fleetwatch/hosts

name=$(uname -n) || exit 1
fd_put hostname "$name"

if [[ ! -e $hosts && ! -L $hosts ]]; then
  # Not there, or hidden behind a directory it may not enter: stat says which.
  if ! err=$(LC_ALL=C stat -c %n -- "$hosts" 2>&1); then
    case $err in
      *"No such file or directory"* | *"Not a directory"*) ;;
      *)
        echo "${err##*$'\n'}" >&2
        exit 1
        ;;
    esac
  fi
  fd_put hosts missing
  exit 0
fi
if [[ ! -f $hosts || ! -r $hosts ]]; then
  echo "cannot read $hosts" >&2
  exit 1
fi
fd_put hosts file
while IFS= read -r line || [[ -n $line ]]; do
  fd_put line "$line"
done <"$hosts"
