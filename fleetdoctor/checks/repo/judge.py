"""The git repos judge: collect.sh's facts and one [[repo]] rule to findings.

Each machine is judged against its own upstream as it last fetched it, and
across machines. With `reference = "upstream"`, a machine is also behind any
machine on the same upstream branch whose HEAD holds its HEAD and more. With
`reference = "<machine>"`, each other machine is compared with that one's
HEAD. Commits are placed with the main machine's own clone of the repo
(Clone); where it lacks a commit, each machine's list of recent commits
places them (_listed), and where that fails too, a machine's own counts are
all there is to go on.

Findings, by subject:
- the repo path, ~/dotfiles: where its branch stands. Missing, not a repo, no
  commits, detached, no upstream or an upstream that is gone, diverged from
  its upstream or another machine, ahead of the reference machine, or at a
  commit that cannot be placed against it: no fix. Unpushed commits:
  git.push. Behind its upstream or another machine: git.pull-ff.
- uncommitted:~/dotfiles: changed or untracked files. No fix: a commit needs
  a message from the user. The facts hold a sha256 of the changes to tracked
  files, so the fingerprint changes when one is edited again; untracked
  files count by name only.

With `local_work = false`, where work was left is fleetlog's to show: no
uncommitted finding and no unpushed one. A machine with unpushed commits is
judged on the rest, placed against the others by what it has pushed. The
facts are the same either way.

Facts come from the checked machine and are not trusted. Facts that do not
read as collect.sh writes them make that machine unknown, never clean.
"""

import os
import re
import subprocess
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field

from fleetdoctor.checks import CONTROL, fields, shown
from fleetdoctor.config import Repo
from fleetdoctor.findings import Finding, Fix, Judgement

CHECK = "repo"
UNCOMMITTED = "uncommitted:"  # before the path, in the subject of that finding
_SHA = re.compile(r"[0-9a-f]{40}|[0-9a-f]{64}")
_SHA256 = re.compile(r"[0-9a-f]{64}")
_COUNT = re.compile(r"0|[1-9][0-9]{0,8}")
_STATES = ("ok", "missing", "not a repo")
_WHAT = {"missing": "missing", "not a repo": "not a git repo"}
# Remote URLs fetched without the user's key. Anything else, ssh above all,
# may need it.
_KEYLESS = re.compile(r"(https?|git|file)://", re.IGNORECASE)
_GIT_TIMEOUT = 10  # seconds, for one git command in the main machine's clone
_RECENT = 200  # commits in a machine's list, as collect.sh prints it


@dataclass(frozen=True)
class _Upstream:
    remote: str
    merge: str  # refs/heads/<branch> on the remote
    url: str    # empty for a branch of the repo itself (remote ".")

    @property
    def name(self) -> str:
        branch = self.merge.removeprefix("refs/heads/")
        return branch if self.remote == "." else f"{self.remote}/{branch}"


@dataclass
class _Facts:
    state: str
    branch: str | None = None    # None when detached
    head: str | None = None      # None before the first commit
    upstream: _Upstream | None = None
    fetch_failed: str | None = None
    ahead: int | None = None     # against the upstream; None when it is gone
    behind: int | None = None
    upstream_head: str | None = None
    recent: list[str] = field(default_factory=list)  # by first parent, from the HEAD
    changed: list[list[str]] = field(default_factory=list)  # [XY, path]
    changed_count: int = 0
    diff: str | None = None  # sha256 of the changes, with changed files
    untracked: list[str] = field(default_factory=list)
    untracked_count: int = 0


class Clone:
    """The main machine's own clone of a repo, which places one commit against another.

    It is the repo's path on the machine running the judge. A clone that is
    not there, lacks a commit or fails places nothing, and why() says which.
    main is the main machine's name in the config, for those reasons.
    """

    def __init__(self, path: str, main: str | None = None):
        self.path = path
        self.main = main
        self._known: dict[tuple[str, str], tuple[int, int]] = {}

    def counts(self, a: str, b: str) -> tuple[int, int] | None:
        """(commits in a and not b, commits in b and not a), or None."""
        if a == b:
            return (0, 0)
        # How two commits stand never changes; a commit the clone lacks may
        # arrive with its next fetch.
        if (a, b) not in self._known:
            counts = self._counts(a, b)
            if counts is None:
                return None
            self._known[(a, b)] = counts
        return self._known[(a, b)]

    def why(self, a: str, b: str) -> str:
        """Why counts(a, b) is None, and what to do about it."""
        where = f"{self.main or 'the main machine'}'s {self.path}"
        if not os.path.isdir(os.path.expanduser(self.path)):
            return f"{where} is not there"
        for sha in (a, b):
            if _SHA.fullmatch(sha) and self._git("cat-file", "-e", f"{sha}^{{commit}}") is None:
                return f"{where} lacks {sha[:7]}; pull there or set fetch = true"
        return f"git could not compare them in {where}"

    def remote(self) -> str | None:
        """The remote the clone's branch follows, or None: no clone there, no
        branch, or no upstream on a remote."""
        top = self._git("rev-parse", "--show-toplevel")
        path = os.path.expanduser(self.path)
        if top is None or os.path.realpath(top.rstrip("\n")) != os.path.realpath(path):
            return None
        branch = (self._git("symbolic-ref", "-q", "--short", "HEAD") or "").rstrip("\n")
        if not branch:
            return None
        remote = (self._git("config", f"branch.{branch}.remote") or "").rstrip("\n")
        return remote if remote and remote != "." else None

    def _counts(self, a: str, b: str) -> tuple[int, int] | None:
        # Only plain object ids reach git, never something it could read as
        # an option or a revision range.
        if not (_SHA.fullmatch(a) and _SHA.fullmatch(b)):
            return None
        out = self._git("rev-list", "--left-right", "--count", f"{a}...{b}")
        try:
            ahead, behind = out.split()
            return (int(ahead), int(behind))
        except (AttributeError, ValueError):
            return None

    def _git(self, *args: str) -> str | None:
        path = os.path.expanduser(self.path)
        if not os.path.isdir(path):
            return None
        # Nothing from the environment points git at another repo.
        env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
        env["GIT_OPTIONAL_LOCKS"] = "0"
        try:
            done = subprocess.run(
                ["git", "-C", path, *args], env=env, stdin=subprocess.DEVNULL,
                capture_output=True, text=True, timeout=_GIT_TIMEOUT,
            )
        except (OSError, subprocess.TimeoutExpired):
            return None
        return done.stdout if done.returncode == 0 else None


def judge(repo: Repo, clone: Clone, facts: Mapping[str, Sequence[str]]) -> Judgement:
    verdict = Judgement()
    machines = {}
    for machine, lines in facts.items():
        try:
            machines[machine] = _parse(lines)
        except ValueError as e:
            verdict.unknown[machine] = f"unreadable facts: {e}"
    unread = [m for m in facts if m not in machines]
    for machine, f in machines.items():
        if f.state != "ok":
            verdict.findings.append(_finding(
                machine, repo.path, f"{repo.path} is {_WHAT[f.state]} here",
                {"state": f.state}))
            continue
        if repo.local_work and (f.changed_count or f.untracked_count):
            verdict.findings.append(_uncommitted(repo, machine, f))
        _branch(repo, clone, machine, f, machines, unread, verdict)
    return verdict


def _uncommitted(repo: Repo, machine: str, f: _Facts) -> Finding:
    parts = [_count(f.changed_count, "changed file"),
             _count(f.untracked_count, "untracked file")]
    return _finding(
        machine, UNCOMMITTED + repo.path,
        f"{repo.path} has uncommitted changes here: "
        + " and ".join(p for p in parts if not p.startswith("0 ")),
        {"changed": f.changed, "changed_count": f.changed_count,
         "diff": f.diff and "sha256:" + f.diff,
         "untracked": f.untracked, "untracked_count": f.untracked_count},
    )


def _branch(repo: Repo, clone: Clone, machine: str, f: _Facts,
            machines: Mapping[str, _Facts], unread: Sequence[str],
            verdict: Judgement) -> None:
    """Where the branch stands on one machine: at most one finding."""
    path = repo.path

    def found(summary: str, facts: dict, fix: Fix | None = None) -> None:
        verdict.findings.append(_finding(machine, path, summary, facts, fix=fix))

    if f.head is None:
        return found(f"{path} has no commits here", {"state": "no commits"})
    if f.branch is None:
        return found(f"{path} has a detached HEAD here, at {f.head[:7]}",
                     {"state": "detached", "head": f.head})
    if f.upstream is None:
        return found(f"{path} is on {f.branch} here, which has no upstream",
                     {"state": "no upstream", "branch": f.branch})
    up = f.upstream
    own = None  # (ahead, behind) against the upstream, when known
    if f.fetch_failed is not None:
        verdict.add(Judgement(unknown={machine: f"fetch failed: {f.fetch_failed}"}))
    elif f.ahead is None:
        return found(f"{path} is on {f.branch} here, whose upstream {up.name} is gone",
                     {"state": "upstream gone", "branch": f.branch, "upstream": up.name})
    else:
        own = (f.ahead, f.behind)

    # The other machines this one is compared with, and how it stands to each.
    others: dict[str, tuple[int, int] | None] = {}
    named = None if repo.reference == "upstream" else repo.reference
    if named is None:
        for other, g in machines.items():
            if other != machine and _same_upstream(f, g):
                counts, why = _against(clone, f, g)
                if counts is None:
                    # Not placed is not known: never taken as clean (rule 1).
                    verdict.add(Judgement(unknown={
                        machine: f"cannot compare with {other}: {why}"}))
                others[other] = counts
        # It may hold commits this machine lacks: not known is not clean (rule 1).
        for other in unread:
            verdict.add(Judgement(unknown={
                machine: f"cannot compare with {other}: its facts do not read"}))
    elif named != machine:
        g = machines.get(named)
        if g is None:
            verdict.add(Judgement(unknown={machine: f"reference machine {named} has no result"}))
        elif g.state != "ok":
            verdict.add(Judgement(unknown={
                machine: f"{path} is {_WHAT[g.state]} on reference machine {named}"}))
        elif g.head is None:
            verdict.add(Judgement(unknown={
                machine: f"{path} has no commits on reference machine {named}"}))
        else:
            counts = clone.counts(f.head, g.head)
            others[named] = _listed(f, g, g.head) if counts is None else counts
    ref = f"{named} (the reference)" if named else None

    base = {"head": f.head, "branch": f.branch, "upstream": up.name}
    if own and own[0] and own[1]:
        return found(f"{path} has diverged from {up.name} here: {own[0]} ahead, "
                     f"{own[1]} behind", {**base, "state": "diverged", "ahead": own[0],
                                          "behind": own[1]})
    if own and own[0] and repo.local_work:
        return found(f"{path} has {_count(own[0], 'unpushed commit')} here",
                     {**base, "state": "unpushed", "ahead": own[0]},
                     Fix("git.push", "needs_key", f"push {f.branch} to {up.name}"))
    vs = others.get(named) if named else None
    if vs and vs[0] and vs[1]:
        return found(f"{path} has diverged from {ref} here: {vs[0]} ahead, {vs[1]} behind",
                     {**base, "state": "diverged", "from": named, "ahead": vs[0],
                      "behind": vs[1]})

    # Commits here that another machine lacks, and pushed ones there that
    # this one lacks: with this machine's own unpushed commits on top of an
    # older upstream, say. A pull cannot fast-forward it.
    split = {m: c for m, c in others.items() if c and c[0] and c[1]} if not named else {}
    if split:
        most = max(split.values(), key=lambda c: (c[1], c[0]))
        who = ", ".join(sorted(m for m, c in split.items() if c == most))
        return found(f"{path} has diverged from {who} here: {most[0]} ahead, "
                     f"{most[1]} behind",
                     {**base, "state": "diverged",
                      "machines": {m: list(c) for m, c in sorted(split.items())}})

    behind = {m: c[1] for m, c in others.items() if c and not c[0] and c[1]}
    if behind or own and own[1]:
        most = max([*behind.values(), own[1] if own else 0])
        ahead_here = sorted(m for m, n in behind.items() if n == most)
        if ahead_here:
            who = ref if named else ", ".join(ahead_here)
        else:
            who = f"its upstream {up.name}"
        return found(
            f"{path} is {_count(most, 'commit')} behind {who} here",
            {**base, "state": "behind", "behind": {
                "upstream": own[1] if own else None, "machines": behind}},
            Fix("git.pull-ff", _pull_class(up.url),
                f"pull {up.name} into {f.branch}, fast-forward only"),
        )
    if vs and vs[0]:
        return found(f"{path} is {_count(vs[0], 'commit')} ahead of {ref} here",
                     {**base, "state": "ahead", "of": named, "ahead": vs[0]})
    if named in others and vs is None:
        theirs = machines[named].head
        return found(f"{path} is at {f.head[:7]} here and {theirs[:7]} on {ref}, "
                     "and the main machine's clone cannot place them",
                     {**base, "state": "unplaced", "of": named, "theirs": theirs})
    return None


def _against(clone: Clone, f: _Facts, g: _Facts) -> tuple[tuple[int, int] | None, str]:
    """How f's HEAD stands to what g has pushed, or None and why not.

    What g has yet to push is not there to pull, so it does not count. Nor
    does what f has yet to push: when the clone lacks f's HEAD, what f has
    pushed may already hold all of g's.
    """
    theirs = g.upstream_head if g.ahead and g.upstream_head is not None else g.head
    counts = clone.counts(f.head, theirs)
    if counts is not None:
        return counts, ""
    pushed = None
    if f.ahead and f.upstream_head is not None:
        pushed = clone.counts(f.upstream_head, theirs)
        if pushed is not None and not pushed[1]:
            return (pushed[0] + f.ahead, 0), ""
    listed = _listed(f, g, theirs)
    if listed is not None:
        return listed, ""
    if f.ahead and f.upstream_head is not None and pushed is None:
        return None, clone.why(f.upstream_head, theirs)
    return None, clone.why(f.head, theirs)


def _listed(f: _Facts, g: _Facts, theirs: str) -> tuple[int, int] | None:
    """How f's HEAD stands to theirs, a commit of g's, by their lists of
    recent commits, as Clone.counts would say, or None: neither list holds
    both. A list follows first parents, so any two commits in one are in one
    line, never diverged, and how far apart they are is the count.
    """
    if f.head in g.recent and theirs in g.recent:
        apart = g.recent.index(f.head) - g.recent.index(theirs)
        return (0, apart) if apart >= 0 else (-apart, 0)
    if theirs in f.recent:
        return (f.recent.index(theirs), 0)
    return None


def _same_upstream(f: _Facts, g: _Facts) -> bool:
    """Both machines' branches follow the same branch of a remote, by name."""
    return (g.state == "ok" and g.head is not None and g.branch is not None
            and g.upstream is not None and f.upstream is not None
            and g.upstream.remote != "." and f.upstream.remote != "."
            and g.upstream.merge == f.upstream.merge)


def _pull_class(url: str) -> str:
    """needs_key when pulling from the URL may need the user's key."""
    if not url or url.startswith("/") or _KEYLESS.match(url):
        return "normal"
    return "needs_key"


def _count(n: int, what: str) -> str:
    return f"{n} {what}" if n == 1 else f"{n} {what}s"


def _finding(machine: str, subject: str, summary: str, facts, **fix) -> Finding:
    return Finding(CHECK, machine, subject, shown(summary), facts, **fix)


# Fact lines, and how many fields follow the kind.
_ARITY = {
    "branch": 1, "detached": 0, "head": 1, "no-commits": 0,
    "upstream": 3, "no-upstream": 0, "fetch": None, "counts": 3,
    "upstream-gone": 0, "recent": None, "changed": 1, "changed-file": 2,
    "untracked": 1, "untracked-file": 1, "diff": 1,
}
_LISTS = ("changed-file", "untracked-file")


def _parse(lines: Sequence[str]) -> _Facts:
    rows = [fields(line) for line in lines]
    if not rows or rows[0][0] != "repo" or len(rows[0]) != 3:
        raise ValueError("does not start with the repo")
    f = _Facts(state=rows[0][1])
    if f.state not in _STATES:
        raise ValueError(f"repo state {f.state!r}")
    if f.state != "ok":
        if len(rows) > 1:
            raise ValueError(f"facts after a repo that is {f.state}")
        return f

    seen: dict[str, list[str]] = {}
    for row in rows[1:]:
        kind, values = row[0], row[1:]
        arity = _ARITY.get(kind, -1)
        if kind == "fetch":
            ok = values == ["ok"] or len(values) == 2 and values[0] == "failed"
        elif kind == "recent":
            ok = 0 < len(values) <= _RECENT
        else:
            ok = len(values) == arity
        if not ok:
            raise ValueError(f"line {_line(kind)!r} with {len(values)} fields")
        if kind in _LISTS:
            if kind == "changed-file":
                if not re.fullmatch(r"[ MTADRCU?!]{2}", values[0]):
                    raise ValueError(f"status {values[0]!r}")
                f.changed.append([values[0], _path(values[1])])
            else:
                f.untracked.append(_path(values[0]))
            continue
        if kind in seen:
            raise ValueError(f"{kind} twice")
        seen[kind] = values

    def one_of(*kinds: str) -> str:
        there = [k for k in kinds if k in seen]
        if len(there) != 1:
            raise ValueError(f"not one of {', '.join(kinds)}")
        return there[0]

    if one_of("branch", "detached") == "branch":
        f.branch = _line(seen["branch"][0])
    if one_of("head", "no-commits") == "head":
        f.head = _sha(seen["head"][0])
    upstream = f.branch is not None and one_of("upstream", "no-upstream") == "upstream"
    if upstream:
        remote, merge, url = seen["upstream"]
        if not merge.startswith("refs/") or not remote:
            raise ValueError(f"upstream {remote!r} {merge!r}")
        f.upstream = _Upstream(_line(remote), _line(merge), url)
        if "fetch" in seen and seen["fetch"][0] == "failed":
            f.fetch_failed = seen["fetch"][1] or "no reason given"
        if f.head is not None and one_of("counts", "upstream-gone") == "counts":
            ahead, behind, sha = seen["counts"]
            f.ahead, f.behind = _number(ahead), _number(behind)
            f.upstream_head = _sha(sha)
    if f.head is not None:
        f.recent = [_sha(sha) for sha in seen[one_of("recent")]]
        if f.recent[0] != f.head or len(set(f.recent)) != len(f.recent):
            raise ValueError("a recent list that does not start at the head, or repeats")
    unexpected = {"upstream", "no-upstream"} if f.branch is None else set()
    if not upstream:
        unexpected |= {"fetch", "counts", "upstream-gone"}
    if f.head is None:
        unexpected |= {"counts", "upstream-gone", "recent"}
    if unexpected & seen.keys():
        raise ValueError(f"{', '.join(sorted(unexpected & seen.keys()))} out of place")

    f.changed_count = _number(seen[one_of("changed")][0])
    if bool(f.changed_count) != ("diff" in seen):
        raise ValueError("a diff only and always with changed files")
    if "diff" in seen:
        if not _SHA256.fullmatch(seen["diff"][0]):
            raise ValueError(f"sha256 {seen['diff'][0]!r}")
        f.diff = seen["diff"][0]
    f.untracked_count = _number(seen[one_of("untracked")][0])
    if len(f.changed) > f.changed_count or len(f.untracked) > f.untracked_count:
        raise ValueError("more file names than the count")
    return f


def _line(text: str) -> str:
    if not text or CONTROL.search(text):
        raise ValueError(f"{text!r} is empty or holds a control character")
    return text


def _sha(text: str) -> str:
    if not _SHA.fullmatch(text):
        raise ValueError(f"commit {text!r}")
    return text


def _number(text: str) -> int:
    if not _COUNT.fullmatch(text):
        raise ValueError(f"count {text!r}")
    return int(text)


def _path(path: str) -> str:
    """A path in the repo as git status gives it: relative, without . or .."""
    parts = path.rstrip("/").split("/")
    if not path or path.startswith("/") or any(p in ("", ".", "..") for p in parts):
        raise ValueError(f"path {path!r}")
    return path
