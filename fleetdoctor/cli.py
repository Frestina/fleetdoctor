"""Command line entry point.

Exit codes: 0 clean, 1 drift, unknown, unreachable or stale, 2 error.
Ctrl-C while a command works is exit 2 too, with one line saying what it
had done by then (stop.py), never a traceback.
"""

import argparse
import datetime
import json
import os
import secrets
import shlex
import shutil
import socket
import subprocess
import sys
import time
from collections.abc import Sequence
from pathlib import Path

from fleetdoctor import (__version__, approve, ask, checks, config, diff, findings, first_run,
                         fix, key, news, notify, results, run, show, stop, timers,
                         uninstall, viewer)
from fleetdoctor.show import EXIT_ERROR

# In the state dir: needs-key fixes handed back to a viewer, until it says
# how they went (viewer.py).
HANDED = "handed"
# A hand-back the viewer never answered is removed after this many seconds.
_HANDED_KEEP = 24 * 3600


class _Error(Exception):
    """Ends the command with this message and exit code 2."""


# The commands that print results, so the only ones --json works with: the
# results (no command), check and news. With any other it is refused, so a
# script never takes text for JSON.
_WITH_JSON = (None, "check", "news")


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
    # Added by a viewer passing its command to the main machine (viewer.py).
    parser.add_argument("--from-viewer", metavar="NAME", help=argparse.SUPPRESS)
    parser.add_argument("--hand-back", metavar="NONCE", help=argparse.SUPPRESS)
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
        "terminal to ask on; a copy of a file to a machine without it shows "
        "the file first. A needs-key fix runs in front of you, with your own "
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

    news_ = commands.add_parser(
        "news", help="what has not been shown to you yet",
        description="Open findings, unknowns and the stale notice not shown to you "
        "yet on this machine. A finding that changes is news again. Exit codes: 0, "
        "or 2 on an error.")
    news_.add_argument("--json", action="store_true", default=argparse.SUPPRESS,
                       help="machine-readable output, each item with its key")
    news_.add_argument("--mark-shown", nargs="*", metavar="KEY",
                       help="record the news as shown: those keys only, when given")
    news_.add_argument("--notify", action="store_true",
                       help="on a viewer: raise the news here with notify-send and mark "
                       "what went out, as the notification timer does")

    commands.add_parser("edit", help="open the config in $EDITOR")

    commands.add_parser(
        "init", help="first run: propose a config from what is here, and write it "
        "when you accept it",
        description="Asks first whether this is the main machine or a viewer. On the "
        "main machine: look around, ask which machines belong and about what differs "
        "between them, and propose a config. On a viewer: ask for the main machine, "
        "check that Fleet doctor answers there, and which machine in its list this "
        "one is. Nothing changes until you accept the config, and an existing config "
        "is never replaced. Then offers the timers.")

    timers_ = commands.add_parser(
        "timers", help="install, remove or show the systemd user timers",
        description="The systemd user timers on the main machine: the hourly run "
        "and the retry of unreachable machines every 5 minutes. install also "
        "offers to turn lingering on, without which they stop when you log out. "
        "status exits 0 when both run and lingering is on, 1 when not, 2 when "
        "systemd cannot tell. With --notify, the notification timer on a viewer "
        "instead: news --notify every 10 minutes.")
    timers_.add_argument("action", nargs="?", default="status",
                         choices=("install", "remove", "status"),
                         help="default: status")
    timers_.add_argument("--notify", action="store_true",
                         help="the notification timer on this viewer")

    commands.add_parser(
        "uninstall", help="remove Fleet doctor from this machine, after asking",
        description="Lists what Fleet doctor added on this machine (its timers, its "
        "config and state folders, the hosts file when no other Fleet tool uses it, "
        "the ~/.local/bin link to this checkout) and, after one yes, removes it. On a "
        "viewer it acts on the viewer only. It needs no config. Exits 0, 1 when "
        "something listed could not be removed, 2 on an error.")

    # Not listed: a viewer's answer about the needs-key fixes handed back to it.
    handed = commands.add_parser("handed")
    handed.add_argument("token")
    handed.add_argument("ran")
    return parser


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else list(argv)
    args = build_parser().parse_args(argv)
    try:
        with stop.hangup():
            return _command(args, argv)
    except KeyboardInterrupt as e:
        # Ctrl-C while the command worked, or its terminal or ssh call closed.
        said = str(e) if isinstance(e, stop.Stopped) and str(e) else stop.REASON
        try:
            if sys.stderr.isatty():
                print(file=sys.stderr)  # past the ^C
            print(f"fleetdoctor: {show.plain(said)}", file=sys.stderr)
        except (OSError, ValueError):  # a terminal or call gone
            pass
        return EXIT_ERROR


def _command(args, argv: list[str]) -> int:
    try:
        # Here, so a viewer refuses it before its call; init and uninstall
        # say why they have none themselves.
        if args.json and args.command not in _WITH_JSON + ("init", "uninstall"):
            raise _Error(f"--json works with the results, check and news, not with "
                         f"{args.command}")
        # Both run where the user is, never on the main machine.
        if args.command == "timers" and args.notify:
            return _notify_timers(args)
        if args.command == "news" and args.notify:
            return _notify(args)
        # On this machine, viewer or not, and before any config is read: it
        # needs none, so a broken one never keeps Fleet doctor in place.
        if args.command == "uninstall":
            return _uninstall(args)
        # Before any config is read: there is none yet.
        if args.command == "init":
            return _init(args)
        cfg = _viewer_config(args)
        if cfg is not None:
            asks = args.command == "edit" or args.command == "fix" and not args.approved
            return viewer.pass_through(
                cfg, argv, asks=asks,
                hand_back=args.command == "fix" and not args.approved and key.can_run())
        if args.command == "handed":
            return _handed(args)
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
        if args.command == "news":
            return _news(args)
        return _show(args)
    except (_Error, config.ConfigError, results.ResultsError, fix.FixError,
            diff.Unavailable, timers.TimersError, viewer.ViewerError,
            news.NewsError, first_run.InitError, uninstall.UninstallError) as e:
        # Through plain, as an error may quote what a machine said.
        print(f"fleetdoctor: {show.plain(str(e))}", file=sys.stderr)
        return EXIT_ERROR
    except Exception as e:  # noqa: BLE001 - a bug must never read as exit 1, drift
        print(f"fleetdoctor: internal error: {type(e).__name__}: {show.plain(str(e))}",
              file=sys.stderr)
        return EXIT_ERROR


def _viewer_config(args) -> config.Config | None:
    """The config when this is a viewer, whose commands go to the main machine.

    A command a viewer passed on runs here. edit, and timers other than
    install, need no config to load here, so a config that does not load
    leaves them here: edit opens it to mend it.
    """
    if args.from_viewer is not None:
        return None
    try:
        cfg = config.load()
    except config.ConfigError:
        if args.command == "edit" or args.command == "timers" and args.action != "install":
            return None
        raise
    return cfg if cfg.is_viewer else None


def _main_config() -> config.Config:
    cfg = config.load()
    if cfg.is_viewer:
        # Only a viewer's command passed on gets here.
        raise _Error(
            f"{cfg.path} is a viewer's config too (main = {cfg.main}); a viewer's "
            "main must name the machine with the full config"
        )
    return cfg


def _show(args) -> int:
    cfg = _main_config()
    wanted = checks.for_config(cfg)
    if args.command == "check":
        unknown = [n for n in args.machines if n not in cfg.machine_names]
        if unknown:
            raise _Error(f"not a machine Fleet doctor checks: {', '.join(unknown)}")
        if args.scheduled and args.machines:
            raise _Error("check --scheduled checks every machine; it takes no "
                         "machine names")
        if args.unreachable and args.machines:
            raise _Error("check --unreachable checks the machines unreachable now; "
                         "it takes no machine names")
        try:
            if args.unreachable:
                stored = results.load(results.state_dir() / results.FILE)
                gone = [n for n in cfg.machine_names
                        if (r := stored.machines.get(n)) is not None
                        and r.state == "unreachable"]
                if gone:
                    stored = run.run(cfg.machines, wanted, gone,
                                     ssh_options=cfg.ssh_options, leaves=cfg.leaves)
            else:
                stored = run.run(cfg.machines, wanted, args.machines or None,
                                 ssh_options=cfg.ssh_options, leaves=cfg.leaves)
        except KeyboardInterrupt:
            raise stop.Stopped("stopped while checking; no results were written, so "
                               "they are as before") from None
        # Auto mode applies approved fixes after a run the user started, and
        # after the hourly run only with unattended = true (which needs auto).
        # A retry only checks: a machine back gets its fixes from the next of
        # those, so fixes happen at few, predictable times.
        if cfg.mode == "auto" and not args.unreachable and (
                cfg.unattended or not args.scheduled):
            stored = _auto(cfg, wanted, stored, args.machines or cfg.machine_names,
                           sys.stderr if args.json else sys.stdout, args.from_viewer)
    else:
        stored = None
    rep = _report(cfg, wanted, stored)
    sys.stdout.write(show.to_json(rep) if args.json else show.to_text(rep, args.all))
    return rep.exit_code


def _report(cfg: config.Config, wanted,
            stored: results.Results | None = None) -> show.Report:
    """The report as of now: on the stored results, or those given."""
    if stored is None:
        stored = results.load(results.state_dir() / results.FILE)
    return show.report(cfg, stored, wanted, datetime.datetime.now(datetime.timezone.utc))


def _auto(cfg: config.Config, wanted, stored: results.Results, names: Sequence[str],
          out, asker: str | None) -> results.Results:
    """Apply the approved fixes on the machines this run judged; the results after.

    A machine this run did not reach (unreachable, busy) keeps its findings
    as they were, unfixed. Fixes too large to send are a warning: the
    results still show their findings open. asker is the viewer that asked,
    if any, for the log.
    """
    reached = [n for n in names if (r := stored.machines.get(n)) is not None
               and r.state != "unreachable" and r.error is None]
    current = _report(cfg, wanted, stored).findings
    try:
        outcomes = _apply_approved(cfg, wanted, current, reached, out, asker)
    except fix.FixError as e:
        print(f"fleetdoctor: approved fixes not applied: {show.plain(str(e))}", file=sys.stderr)
        return stored
    if not outcomes:
        return stored
    print(file=out)
    return results.load(results.state_dir() / results.FILE)


def _apply_approved(cfg: config.Config, wanted, current: Sequence[findings.Finding],
                    machines: Sequence[str] | None, out,
                    asker: str | None) -> list[fix.Outcome]:
    """Carry out the approved fix of each open finding, on those machines or
    all, without asking; warn about each approval ignored. The outcomes."""
    todo = approve.pending(cfg, current, machines)
    for warning in todo.warnings:
        print(f"fleetdoctor: warning: {show.plain(warning)}", file=sys.stderr)
    if not todo.fixes:
        return []
    try:
        outcomes = fix.apply(cfg, wanted, todo.fixes, requested_from=asker)
    except fix.Stopped as e:
        for o in e.outcomes:
            _said(o, out)
        raise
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
    rep = _report(cfg, checks.for_config(cfg))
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
    current = {f.id: f for f in _report(cfg, wanted).findings}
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
    it is asked about, as is a file.copy's, which puts another machine's file
    where there was none. The answers all come first, so each machine's fixes
    go in one call. With --approve, the kind of each fix said yes to is
    approved on its finding's machine before any fix runs. With --approved,
    every open finding's approved fix runs, without asking.
    """
    if args.approved:
        if args.findings or args.use is not None or args.approve:
            raise _Error("fix --approved takes no finding ids, --use or --approve: "
                         "it applies what the approvals in the config cover")
        return _fix_approved(args)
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
    if keyed and args.from_viewer is not None and args.hand_back is None:
        raise _Error(f"{show.plain(keyed[0].id)}: its fix needs your key, and there "
                     f"is no terminal on {show.plain(args.from_viewer)} to run it in "
                     "(no xdg-terminal-exec, no $TERMINAL); nothing was run")
    if keyed and args.from_viewer is None and not key.can_run():
        raise _Error(f"{show.plain(keyed[0].id)}: its fix needs your key, and there "
                     "is no terminal to run it in (no xdg-terminal-exec, no "
                     "$TERMINAL); nothing was run")
    # Over a file, file.copy is destructive; to a machine without the file,
    # what it writes there is seen first all the same (the spec's Permission
    # modes).
    seen = [f for f, fixes in offered
            if any(x.fix_class == "destructive" or x.kind == "file.copy" for x in fixes)]
    try:
        shown = dict(zip((f.id for f in seen), diff.fetch(cfg, seen)))
    except diff.Unavailable as e:
        raise _Error(f"{e}; nothing was run") from None
    except KeyboardInterrupt:
        raise stop.Stopped("stopped while fetching what the fixes would change; "
                           "nothing was run") from None

    said_yes = []
    try:
        for finding, fixes in offered:
            chosen = _ask(finding, fixes, shown.get(finding.id))
            if chosen is not None:
                said_yes.append((finding, chosen))
    except ask.Stopped:
        # Ctrl-C: No to every finding, those already answered yes too.
        said_yes = []
    if not said_yes:
        print("nothing fixed")
        return 0
    try:
        if args.approve:
            _approve(cfg, said_yes)
        here, handed, why = said_yes, [], {}
        token = secrets.token_hex(16)
        if args.hand_back is not None:
            here, handed, why = _to_hand_back(cfg, wanted, said_yes, token)
    except KeyboardInterrupt:
        raise stop.Stopped("stopped before any fix ran") from None
    outcomes = []
    if here:
        try:
            outcomes = fix.apply(
                cfg, wanted, here, diffs={i: d.guard for i, d in shown.items()},
                # Handing back, a needs-key fix runs here only to fail, with why.
                in_front=key.run if args.hand_back is None
                else lambda machine, finding, *_: why.get(finding.id, "it did not run"),
                requested_from=args.from_viewer)
        except fix.Stopped as e:
            # The needs-key fixes not handed back yet never are.
            _said_with_changes(e.outcomes, shown)
            raise
    _said_with_changes(outcomes, shown)
    if handed:
        _hand_back(args, token, handed)
    return 0 if all(o.fixed for o in outcomes) else show.EXIT_ATTENTION


def _said_with_changes(outcomes: Sequence[fix.Outcome], shown: dict) -> None:
    """Each outcome, with the change a fix reports making, if any."""
    for o in outcomes:
        _said(o)
        d = shown.get(o.finding.id)
        report = d.after.get(o.fix.kind) if d is not None else None
        change = report(o.said) if report is not None else None
        if change is not None:
            print("\n".join(f"  {line}" for line in change.split("\n")))


def _to_hand_back(cfg: config.Config, wanted,
                  said_yes: Sequence[tuple[findings.Finding, findings.Fix]], token: str):
    """Split the fixes said yes to: those to run here, and the needs-key ones
    to hand back to the viewer, each as the entry viewer.hand_back takes.

    A needs-key fix that cannot run as things stand stays here, where
    fix.apply refuses it, failed, and logs it. Returns (here, handed, why
    each needs-key fix still here did not run, by finding id).
    """
    here, handed, why = [], [], {}
    main = cfg.local_machine
    for finding, x in said_yes:
        if x.fix_class != "needs_key":
            here.append((finding, x))
            continue
        try:
            s = fix.prepare(cfg, wanted, finding, x)
            entry = {
                "finding": finding.id, "kind": x.kind, "machine": finding.machine,
                "main": finding.machine == main,
                "script": key.script(s),
                "then": None, "then_what": None,
            }
            if s.then is not None:
                # Its error goes to a file here, for the reason (key.reason).
                entry["then"] = key.script(s.then, _handed_error(token, len(handed)))
                entry["then_what"] = s.then.what
        except fix.Refused:
            here.append((finding, x))
        except ValueError as e:
            why[finding.id] = f"it does not fit in one command: {e}"
            here.append((finding, x))
        else:
            handed.append(((finding, x), entry))
    return here, handed, why


def _handed_error(token: str, i: int) -> Path:
    return results.state_dir() / HANDED / f"{token}.{i}.err"


def _hand_back(args, token: str, handed) -> None:
    """Keep the needs-key fixes handed back, under token, and print the
    hand-back line for the viewer, last.

    What is kept here is the findings as they were said yes to, so the
    viewer's answer (the handed command) can only be about these.
    """
    where = results.state_dir() / HANDED
    where.mkdir(parents=True, exist_ok=True, mode=0o700)
    for old in where.iterdir():
        try:
            if old.stat().st_mtime < time.time() - _HANDED_KEEP:
                old.unlink()
        except FileNotFoundError:
            pass
    kept = {"viewer": args.from_viewer,
            "fixes": [{"finding": results.dump_finding(f), "kind": x.kind}
                      for (f, x), _ in handed]}
    fd = os.open(where / f"{token}.json", os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w") as f:
        json.dump(kept, f)
    sys.stdout.write(viewer.hand_back(args.hand_back, token, [e for _, e in handed]))
    sys.stdout.flush()


def _handed(args) -> int:
    """Re-check the needs-key fixes a viewer ran, and record and log them.

    The viewer says, for each fix handed back under the token, what
    key.in_front returned there. A fix is fixed only when that says it
    exited 0 and the re-check no longer finds it, as for one run here.
    """
    cfg = _main_config()
    wanted = checks.for_config(cfg)
    if not viewer.TOKEN.fullmatch(args.token):
        raise _Error(f"{show.plain(args.token)!r} is not a hand-back")
    path = results.state_dir() / HANDED / f"{args.token}.json"
    taken = path.with_suffix(".taken")
    try:
        # Claimed by the rename, so two answers cannot both read it.
        os.rename(path, taken)
        kept = json.loads(taken.read_text())
        taken.unlink()
        chosen = []
        for x in kept["fixes"]:
            finding = results.load_finding(x["finding"])
            chosen.append((finding, next(f for f in finding.fixes if f.kind == x["kind"])))
    except FileNotFoundError:
        raise _Error(f"nothing was handed back as {args.token}, or its answer came "
                     "already") from None
    except (ValueError, KeyError, TypeError, StopIteration) as e:
        taken.unlink(missing_ok=True)
        raise _Error(f"{path}: cannot read it ({type(e).__name__}: {e})") from None
    try:
        ran = json.loads(args.ran)
        if not isinstance(ran, list) or len(ran) != len(chosen):
            raise ValueError
    except ValueError:
        ran = [None] * len(chosen)
    at = {finding.id: i for i, (finding, _) in enumerate(chosen)}

    def answer(machine, finding, x, step) -> str | None:
        i = at[finding.id]
        rcs = ran[i]
        if not (isinstance(rcs, str) or isinstance(rcs, list) and 1 <= len(rcs) <= 2
                and type(rcs[0]) is int
                and all(type(r) is int or isinstance(r, str) for r in rcs[1:])):
            return f"{show.plain(kept['viewer'])} did not say how it went"
        return key.reason(x, step.then, rcs, _handed_error(args.token, i))

    try:
        outcomes = fix.apply(cfg, wanted, chosen, in_front=answer,
                             requested_from=kept["viewer"])
    finally:
        for i in range(len(chosen)):
            _handed_error(args.token, i).unlink(missing_ok=True)
    for o in outcomes:
        _said(o)
    return 0 if all(o.fixed for o in outcomes) else show.EXIT_ATTENTION


def _approve(cfg: config.Config,
             said_yes: Sequence[tuple[findings.Finding, findings.Fix]]) -> None:
    """Approve each kind said yes to on its finding's machine only.

    An approval of a fix that is not normal would be ignored, so none is
    written; nor is one already there. For a file.copy from a machine other
    than the main one, the line says the approval, written or found, does
    not cover that copy.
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
            continue
        # Said yes to once, a copy from elsewhere still asks every time.
        elsewhere = x.kind == "file.copy" and approve.ignored(cfg, finding, x) is not None
        but = ""
        if elsewhere:
            source = show.plain(approve.copied_from(finding) or "a machine it does not name")
            but = f"; it covers only copies from the main machine, so not this one from {source}"
        if approve.covers(cfg, finding, x):
            print(f"{kind} is approved on {machine} already; nothing written{but}")
            continue
        cfg = config.add_approve(config.Approve(x.kind, (machine,)), cfg.path)
        print(f"approved {kind} on {machine}"
              + (but or f"; the rule is at the end of {cfg.path}"))


def _fix_approved(args) -> int:
    """Apply every open finding's approved fix, without asking."""
    cfg = _main_config()
    wanted = checks.for_config(cfg)
    outcomes = _apply_approved(cfg, wanted, _report(cfg, wanted).findings, None,
                               sys.stdout, args.from_viewer)
    if not outcomes:
        print("nothing fixed: no open finding has an approved fix")
    return 0 if all(o.fixed for o in outcomes) else show.EXIT_ATTENTION


def _ask(finding: findings.Finding, fixes: Sequence[findings.Fix],
         shown: diff.Diff | None) -> findings.Fix | None:
    """The fix the user says yes to, or None. Anything not asked for is No,
    and so is the end of input; Ctrl-C is ask.Stopped.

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
        return fixes[0] if ask.yes(f"fix: {what(fixes[0])}?") else None
    for n, x in enumerate(fixes, 1):
        print(f"  {n}) {what(x)}")
    numbers = "/".join(str(n) for n in range(1, len(fixes) + 1))
    answer = (ask.answer(f"fix with which? [{numbers}/N] ") or "").lower()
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


def _news(args) -> int:
    """List the news, and with --mark-shown, record it as shown."""
    cfg = _main_config()
    rep = _report(cfg, checks.for_config(cfg))
    items, gone = news.read(rep, args.from_viewer or socket.gethostname(), args.mark_shown)
    for k in gone:
        print(f"fleetdoctor: not news now, so not marked: {show.plain(k)}", file=sys.stderr)
    if args.json:
        sys.stdout.write(news.to_json(items, cfg.notify, rep.generated_at))
        return 0
    for i in items:
        print(news.line(i))
    if args.mark_shown is not None:
        print(f"marked {len(items)} shown")
    elif not items:
        print("no news")
    return 0


def _viewer_only(what: str) -> config.Config:
    cfg = config.load()
    if not cfg.is_viewer:
        raise _Error(f"{what} is for a viewer, the machine you sit at; this is the main "
                     "machine, which raises no notifications")
    return cfg


def _notify(args) -> int:
    """Raise the news here, as the notification timer does."""
    if args.mark_shown is not None:
        raise _Error("news --notify marks what went out itself; it takes no "
                     "--mark-shown")
    return notify.run(_viewer_only("news --notify"))


def _notify_timers(args) -> int:
    """Install, remove or show the notification timer on this viewer.

    install needs the viewer's config to load, as the timer would; remove
    and status need none.
    """
    if args.action == "install":
        _viewer_only("the notification timer")
        return timers.install(timers.NOTIFY)
    if args.action == "remove":
        return timers.remove(timers.NOTIFY)
    return timers.status(timers.NOTIFY)


def _init(args) -> int:
    """First run, on the main machine or a viewer."""
    if args.json:
        raise _Error("init asks questions; it has no --json")
    if args.from_viewer is not None:
        raise _Error("init runs on the main machine itself, not from a viewer")
    return first_run.init()


def _uninstall(args) -> int:
    """Remove Fleet doctor from this machine, after asking."""
    if args.json:
        raise _Error("uninstall asks before it removes anything; it has no --json")
    if args.from_viewer is not None:
        raise _Error("uninstall runs on the machine it removes, not from a viewer")
    return uninstall.run()


EDITORS = ("nvim", "vim", "nano", "vi")


def _editor() -> list[str]:
    """$VISUAL, else $EDITOR, else the first usual editor on the PATH.

    A call from a viewer comes through ssh's bash -c, which reads none of the
    shell setup that sets EDITOR, so the list is what makes it work there.
    """
    for name in ("VISUAL", "EDITOR"):
        value = os.environ.get(name)
        if value:
            editor = shlex.split(value)
            if not editor:
                raise _Error(f"{name} is set but empty")
            return editor
    for name in EDITORS:
        if shutil.which(name):
            return [name]
    raise _Error(f"no editor found on {socket.gethostname()}: set EDITOR there "
                 f"({', '.join(EDITORS[:-1])} and {EDITORS[-1]} are not on the PATH)")


def _edit() -> int:
    """Open the config in an editor, then say whether it still loads."""
    path = config.config_path()
    editor = _editor()
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    try:
        done = subprocess.run([*editor, str(path)])
    except OSError as e:
        raise _Error(f"cannot run {editor[0]}: {e.strerror}") from None
    if done.returncode != 0:
        raise _Error(f"{editor[0]} exited with {done.returncode}")
    config.load(path)
    return 0
