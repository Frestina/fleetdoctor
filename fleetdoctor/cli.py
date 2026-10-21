"""Command line entry point.

Exit codes: 0 clean, 1 drift, unknown, unreachable or stale, 2 error.
"""

import argparse
import datetime
import os
import shlex
import subprocess
import sys
from collections.abc import Sequence

from fleetdoctor import (__version__, approve, checks, config, diff, findings, fix, key,
                         results, run, show, timers)
from fleetdoctor.show import EXIT_ERROR


class _Error(Exception):
    """Ends the command with this message and exit code 2."""


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="fleetdoctor",
        description="Find drift between Linux machines and offer fixes you approve. "
        "With no command, show the latest results.",
        epilog="Exit codes: 0 clean, 1 drift, unknown, unreachable or stale, 2 error.",
    )
    parser.add_argument(
        "--version", action="version", version=f"fleetdoctor {__version__}"
    )
    parser.add_argument("--json", action="store_true", help="machine-readable output")
    parser.add_argument("--all", action="store_true",
                        help="show findings left on purpose too")
    commands = parser.add_subparsers(dest="command", metavar="command")

    check = commands.add_parser("check", help="run the checks now, then show the results")
    check.add_argument("machines", nargs="*", metavar="machine",
                       help="check only these machines (default: all)")
    check.add_argument("--json", action="store_true", default=argparse.SUPPRESS,
                       help="machine-readable output")
    check.add_argument("--all", action="store_true", default=argparse.SUPPRESS,
                       help="show findings left on purpose too")
    timed = check.add_mutually_exclusive_group()
    timed.add_argument("--scheduled", action="store_true",
                       help="the hourly run: checks every machine, and applies "
                       "approved fixes only with unattended = true")
    timed.add_argument("--unreachable", action="store_true",
                       help="the retry: checks only the machines unreachable now, "
                       "and never applies a fix")

    fix = commands.add_parser(
        "fix", help="fix findings, asking before each",
        description="Fix findings, asking before each; the default answer is No. "
        "A destructive fix shows what it would change first, and needs a "
        "terminal to ask on. A needs-key fix runs in front of you, with your own "
        "ssh, in this terminal or a new window. "
        "Exit codes: 0 every fix said yes to is fixed, 1 one failed, 2 error.")
    fix.add_argument("findings", nargs="*", metavar="finding-id")
    fix.add_argument("--use", metavar="KIND",
                     help="the fix to offer, where a finding has more than one")
    fix.add_argument("--approve", action="store_true",
                     help="also approve the kind of each fix said yes to, on its "
                     "finding's machine, so auto mode applies it without asking")
    fix.add_argument("--approved", action="store_true",
                     help="apply every open finding's approved fix, without asking, "
                     "in place of naming findings")

    diff_ = commands.add_parser(
        "diff", help="fetch and show what a finding's fix would change")
    diff_.add_argument("finding", metavar="finding-id")

    leave = commands.add_parser(
        "leave", help="mark a finding as on purpose, with a rule in the config")
    leave.add_argument("finding", metavar="finding-id")
    leave.add_argument("--always", action="store_true",
                       help="leave it whatever it becomes (default: only as it stands)")
    leave.add_argument("--note", default="", metavar="TEXT", help="why, for the config")

    commands.add_parser("edit", help="open the config in $EDITOR")

    timers_ = commands.add_parser(
        "timers", help="install, remove or show the systemd user timers",
        description="The systemd user timers on the main machine: the hourly run "
        "and the retry of unreachable machines every 5 minutes. install also "
        "offers to turn lingering on, without which they stop when you log out. "
        "status exits 0 when both run and lingering is on, 1 when not, 2 when "
        "systemd cannot tell.")
    timers_.add_argument("action", nargs="?", default="status",
                         choices=("install", "remove", "status"),
                         help="default: status")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        if args.command == "edit":
            return _edit()
        if args.command == "leave":
            return _leave(args)
        if args.command == "fix":
            return _fix(args)
        if args.command == "diff":
            return _diff(args)
        if args.command == "timers":
            return _timers(args)
        return _show(args)
    except (_Error, config.ConfigError, results.ResultsError, fix.FixError,
            diff.Unavailable, timers.TimersError) as e:
        print(f"fleetdoctor: {e}", file=sys.stderr)
        return EXIT_ERROR
    except Exception as e:  # noqa: BLE001: a bug must never read as exit 1, drift
        print(f"fleetdoctor: internal error: {type(e).__name__}: {e}", file=sys.stderr)
        return EXIT_ERROR


def _main_config() -> config.Config:
    cfg = config.load()
    if cfg.is_viewer:
        raise _Error(
            f"{cfg.path} is a viewer's config (main = {cfg.main}); passing commands "
            "to the main machine is not supported yet"
        )
    return cfg


def _show(args) -> int:
    cfg = _main_config()
    wanted = checks.for_config(cfg)
    if args.command == "check":
        unknown = [n for n in args.machines if n not in cfg.machine_names]
        if unknown:
            raise _Error(f"not in [machines]: {', '.join(unknown)}")
        if args.scheduled and args.machines:
            raise _Error("check --scheduled checks every machine; it takes no "
                         "machine names")
        if args.unreachable and args.machines:
            raise _Error("check --unreachable checks the machines unreachable now; "
                         "it takes no machine names")
        if args.unreachable:
            stored = results.load(results.state_dir() / results.FILE)
            gone = [n for n in cfg.machine_names
                    if (r := stored.machines.get(n)) is not None and r.state == "unreachable"]
            if gone:
                stored = run.run(cfg.machines, wanted, gone,
                                 ssh_options=cfg.ssh_options, leaves=cfg.leaves)
        else:
            stored = run.run(cfg.machines, wanted, args.machines or None,
                             ssh_options=cfg.ssh_options, leaves=cfg.leaves)
        # Auto mode applies approved fixes after a run the user started, and
        # after the hourly run only with unattended = true (which needs auto).
        # A retry only checks: a machine back gets its fixes from the next of
        # those, so fixes happen at few, predictable times.
        if cfg.mode == "auto" and not args.unreachable and (
                cfg.unattended or not args.scheduled):
            stored = _auto(cfg, wanted, stored, args.machines or cfg.machine_names,
                           sys.stderr if args.json else sys.stdout)
    else:
        stored = results.load(results.state_dir() / results.FILE)
    now = datetime.datetime.now(datetime.timezone.utc)
    rep = show.report(cfg, stored, wanted, now)
    sys.stdout.write(show.to_json(rep) if args.json else show.to_text(rep, args.all))
    return rep.exit_code


def _auto(cfg: config.Config, wanted, stored: results.Results, names: Sequence[str],
          out) -> results.Results:
    """Apply the approved fixes on the machines this run judged; the results after.

    A machine this run did not reach (unreachable, busy) keeps its findings
    as they were, unfixed. Fixes too large to send are a warning: the
    results still show their findings open.
    """
    reached = [n for n in names if (r := stored.machines.get(n)) is not None
               and r.state != "unreachable" and r.error is None]
    now = datetime.datetime.now(datetime.timezone.utc)
    current = show.report(cfg, stored, wanted, now).findings
    try:
        outcomes = _apply_approved(cfg, wanted, current, reached, out)
    except fix.FixError as e:
        print(f"fleetdoctor: approved fixes not applied: {e}", file=sys.stderr)
        return stored
    if not outcomes:
        return stored
    print(file=out)
    return results.load(results.state_dir() / results.FILE)


def _apply_approved(cfg: config.Config, wanted, current: Sequence[findings.Finding],
                    machines: Sequence[str] | None, out) -> list[fix.Outcome]:
    """Carry out the approved fix of each open finding, on those machines or
    all, without asking; warn about each approval ignored. The outcomes."""
    todo = approve.pending(cfg, current, machines)
    for warning in todo.warnings:
        print(f"fleetdoctor: warning: {show.plain(warning)}", file=sys.stderr)
    if not todo.fixes:
        return []
    outcomes = fix.apply(cfg, wanted, todo.fixes)
    for o in outcomes:
        _said(o, out)
    return outcomes


def _said(o: fix.Outcome, out=None) -> None:
    """Print one fix's outcome: fixed, or failed and why."""
    if o.fixed:
        print(f"fixed {show.plain(o.finding.id)}", file=out)
    else:
        print(f"failed {show.plain(o.finding.id)}: {show.plain(o.reason or '')}", file=out)


def _leave(args) -> int:
    """Write a "leave it" rule for a current finding, as it stands or always."""
    cfg = _main_config()
    stored = results.load(results.state_dir() / results.FILE)
    now = datetime.datetime.now(datetime.timezone.utc)
    rep = show.report(cfg, stored, checks.for_config(cfg), now)
    finding = next((f for f in rep.findings if f.id == args.finding), None)
    if finding is None:
        raise _Error(f"{show.plain(args.finding)!r} is not a current finding; "
                     "fleetdoctor --all lists them")
    scope = "always" if args.always else "as-is"
    there = findings.covering(finding, cfg.leaves)
    if there is not None and (there.scope == "always" or scope == "as-is"):
        since = f", added {there.added}" if there.added else ""
        print(f"{show.plain(finding.id)} is already left by a rule ({there.scope}{since}); "
              "nothing written")
        return 0
    rule = config.Leave(
        finding=finding.id,
        scope=scope,
        fingerprint=finding.fingerprint if scope == "as-is" else None,
        note=args.note,
        added=datetime.date.today(),
    )
    config.add_leave(rule, cfg.path)
    how = "whatever it becomes" if args.always else "until it changes"
    print(f"left {show.plain(finding.id)} {how}; the rule is at the end of {cfg.path}")
    return 0


def _current(cfg: config.Config, wanted, ids: Sequence[str]) -> list[findings.Finding]:
    """The current findings named, each with a fix it has not had yet, or _Error."""
    stored = results.load(results.state_dir() / results.FILE)
    now = datetime.datetime.now(datetime.timezone.utc)
    current = {f.id: f for f in show.report(cfg, stored, wanted, now).findings}
    named = []
    for fid in dict.fromkeys(ids):
        finding = current.get(fid)
        if finding is None:
            raise _Error(f"{show.plain(fid)!r} is not a current finding; "
                         "fleetdoctor --all lists them")
        if finding.state == "fixed":
            raise _Error(f"{show.plain(fid)} is fixed already; fleetdoctor check "
                         "looks again")
        if finding.fix is None:
            raise _Error(f"{show.plain(fid)} has no fix")
        named.append(finding)
    return named


def _fix(args) -> int:
    """Ask about each finding's fix, then carry out those said yes to.

    Every finding named must be a current one with a fix that can run, and
    offer the --use kind when one is given, or nothing runs. A destructive
    fix needs a terminal to ask on, and its diff is fetched and shown before
    it is asked about. The answers all come first, so each machine's fixes
    go in one call. With --approve, the kind of each fix said yes to is
    approved on its finding's machine before any fix runs. With --approved,
    every open finding's approved fix runs, without asking.
    """
    if args.approved:
        if args.findings or args.use is not None or args.approve:
            raise _Error("fix --approved takes no finding ids, --use or --approve: "
                         "it applies what the approvals in the config cover")
        return _fix_approved()
    if not args.findings:
        raise _Error("fix needs finding ids, or --approved")
    cfg = _main_config()
    wanted = checks.for_config(cfg)
    offered: list[tuple[findings.Finding, tuple[findings.Fix, ...]]] = []
    for finding in _current(cfg, wanted, args.findings):
        fid = finding.id
        fixes = finding.fixes
        if args.use is not None:
            fixes = tuple(x for x in fixes if x.kind == args.use)
            if not fixes:
                kinds = ", ".join(x.kind for x in finding.fixes)
                raise _Error(f"{show.plain(fid)} offers no {show.plain(args.use)} fix "
                             f"(it offers {kinds}); nothing was run")
        offered.append((finding, fixes))

    destructive = [f for f, fixes in offered
                   if any(x.fix_class == "destructive" for x in fixes)]
    if destructive and not sys.stdin.isatty():
        raise _Error(f"{show.plain(destructive[0].id)}: its fix is destructive, and "
                     "there is no terminal to ask on; nothing was run")
    keyed = [f for f, fixes in offered if any(x.fix_class == "needs_key" for x in fixes)]
    if keyed and not key.can_run():
        raise _Error(f"{show.plain(keyed[0].id)}: its fix needs your key, and there "
                     "is no terminal to run it in (no xdg-terminal-exec, no "
                     "$TERMINAL); nothing was run")
    try:
        shown = dict(zip((f.id for f in destructive), diff.fetch(cfg, destructive)))
    except diff.Unavailable as e:
        raise _Error(f"{e}; nothing was run") from None

    said_yes = []
    for finding, fixes in offered:
        chosen = _ask(finding, fixes, shown.get(finding.id))
        if chosen is not None:
            said_yes.append((finding, chosen))
    if not said_yes:
        print("nothing fixed")
        return 0
    if args.approve:
        _approve(cfg, said_yes)
    outcomes = fix.apply(cfg, wanted, said_yes,
                         diffs={i: d.guard for i, d in shown.items()}, in_front=key.run)
    for o in outcomes:
        _said(o)
        d = shown.get(o.finding.id)
        report = d.after.get(o.fix.kind) if d is not None else None
        change = report(o.said) if report is not None else None
        if change is not None:
            print("\n".join(f"  {line}" for line in change.split("\n")))
    return 0 if all(o.fixed for o in outcomes) else show.EXIT_ATTENTION


def _approve(cfg: config.Config,
             said_yes: Sequence[tuple[findings.Finding, findings.Fix]]) -> None:
    """Approve each kind said yes to on its finding's machine only.

    An approval of a fix that is not normal would be ignored, so none is
    written; nor is one already there.
    """
    seen = set()
    for finding, x in said_yes:
        kind, machine = show.plain(x.kind), finding.machine
        if (x.kind, machine, x.fix_class) in seen:
            continue
        seen.add((x.kind, machine, x.fix_class))
        if x.fix_class != "normal":
            print(f"not approved: {kind} on {machine}: {approve.IGNORED[x.fix_class]}; "
                  "an approval would be ignored, so none was written")
        elif approve.covers(cfg, finding, x):
            print(f"{kind} is approved on {machine} already; nothing written")
        else:
            cfg = config.add_approve(config.Approve(x.kind, (machine,)), cfg.path)
            print(f"approved {kind} on {machine}; the rule is at the end of {cfg.path}")


def _fix_approved() -> int:
    """Apply every open finding's approved fix, without asking."""
    cfg = _main_config()
    wanted = checks.for_config(cfg)
    stored = results.load(results.state_dir() / results.FILE)
    now = datetime.datetime.now(datetime.timezone.utc)
    outcomes = _apply_approved(cfg, wanted, show.report(cfg, stored, wanted, now).findings,
                               None, sys.stdout)
    if not outcomes:
        print("nothing fixed: no open finding has an approved fix")
    return 0 if all(o.fixed for o in outcomes) else show.EXIT_ATTENTION


def _ask(finding: findings.Finding, fixes: Sequence[findings.Fix],
         shown: diff.Diff | None) -> findings.Fix | None:
    """The fix the user says yes to, or None. Anything not asked for is No.

    One fix is yes only with y or yes. Among several, the answer is a fix's
    number or kind.
    """
    print(f"{show.plain(finding.id)}\n  {show.plain(finding.summary)}")
    if shown is not None:
        print("\n".join(shown.text))

    def what(x: findings.Fix) -> str:
        return (f"{show.plain(x.description)} "
                f"({x.kind}, {x.fix_class.replace('_', ' ')})")

    if len(fixes) == 1:
        print(f"fix: {what(fixes[0])}? [y/N] ", end="", flush=True)
    else:
        for n, x in enumerate(fixes, 1):
            print(f"  {n}) {what(x)}")
        numbers = "/".join(str(n) for n in range(1, len(fixes) + 1))
        print(f"fix with which? [{numbers}/N] ", end="", flush=True)
    answer = sys.stdin.readline()
    if not answer.endswith("\n"):
        print()  # no line was typed, so end the prompt's
    answer = answer.strip().lower()
    if len(fixes) == 1:
        return fixes[0] if answer in ("y", "yes") else None
    for n, x in enumerate(fixes, 1):
        if answer in (str(n), x.kind):
            return x
    return None


def _diff(args) -> int:
    """Fetch and show what a finding's fix would change."""
    cfg = _main_config()
    [finding] = _current(cfg, checks.for_config(cfg), [args.finding])
    [shown] = diff.fetch(cfg, [finding])
    print(f"{show.plain(finding.id)}\n  {show.plain(finding.summary)}")
    print("\n".join(shown.text))
    return 0


def _timers(args) -> int:
    """Install, remove or show the timers.

    install needs the main machine's config to load: on a viewer, or with a
    config the runs would refuse, the timers would only fail. remove and
    status need no config, so a broken one never keeps the timers in place.
    """
    if args.action == "install":
        _main_config()
        return timers.install()
    if args.action == "remove":
        return timers.remove()
    return timers.status()


def _edit() -> int:
    """Open the config in $EDITOR, then say whether it still loads."""
    path = config.config_path()
    editor = shlex.split(os.environ.get("EDITOR") or "vi")
    if not editor:
        raise _Error("EDITOR is set but empty")
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    try:
        done = subprocess.run([*editor, str(path)])
    except OSError as e:
        raise _Error(f"cannot run {editor[0]}: {e.strerror}") from None
    if done.returncode != 0:
        raise _Error(f"{editor[0]} exited with {done.returncode}")
    config.load(path)
    return 0
