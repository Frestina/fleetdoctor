"""Viewer mode (ticket 018).

bench is the viewer and anvil the main machine. The viewer runs as the real
command, with HOME at bench's fixture home, which holds its config. Its call
to the main machine goes through the fake ssh, which runs the command in
anvil's fixture home: there ~/.local/bin/fleetdoctor links to this checkout,
and the main machine's config lists the fleet. The main machine reaches
crate through the fake ssh too, as it would from a check.

A needs-key fix handed back to the viewer runs in a new window there: a
fake terminal first on the viewer's PATH runs what it is given.
"""

import contextlib
import datetime
import io
import json
import os
import pty
import re
import shlex
import socket
import subprocess
import threading
import unittest
from pathlib import Path
from unittest import mock

from fleetdoctor import cli, collect, config, fix, results, viewer
from tests.fleet import FleetTest, fix_log
from tests.test_key import KeyTest
from tests.test_repo import git
from tests.test_show import COMMAND

ID = "user.marker:crate:marker"
MAIN = """\
[[check]]
name = "marker"
run = '''
if [ -e ~/marker ]; then echo ok; else printf 'finding\\tmarker\\t{summary}\\n'; fi
'''
machines = ["crate"]
fix = '{fix}'
fix_class = "{fix_class}"
"""
TIME = re.compile(r'"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ"')


class ViewerTest(FleetTest):
    def setUp(self):
        super().setUp()
        self.main_config()
        self.fleet.link("anvil", ".local/bin/fleetdoctor", COMMAND)
        self.viewer_config()

    def main_config(self, fix_="touch ~/marker", fix_class="normal",
                    summary="no marker here"):
        path = self.fleet.write("anvil", ".config/fleet/doctor/config.toml",
                                MAIN.format(fix=fix_, fix_class=fix_class, summary=summary))
        path.chmod(0o600)

    def viewer_config(self, extra="", local=None):
        """bench's config and hosts file, which lists every machine and says
        local is this one (none by default: bench's line has no hostname)."""
        self.fleet.hosts("".join(f"{n} {'local' if n == local else n}\n" for n in self.names),
                         "bench")
        path = self.fleet.write("bench", ".config/fleet/doctor/config.toml",
                                'main = "anvil"\n' + extra)
        path.chmod(0o600)
        return path

    def view(self, *argv, input="", env=None):
        """The viewer's command: (exit code, stdout, stderr)."""
        done = subprocess.run(
            [str(COMMAND), *argv], input=input, capture_output=True, text=True,
            env={**os.environ, "HOME": str(self.fleet.home("bench")), **(env or {})},
            timeout=60)
        return done.returncode, done.stdout, done.stderr

    def on_main(self, *argv):
        """The same command run on the main machine itself."""
        done = subprocess.run(
            [str(COMMAND), *argv], capture_output=True, text=True, stdin=subprocess.DEVNULL,
            env={**os.environ, "HOME": str(self.fleet.home("anvil"))}, timeout=60)
        return done.returncode, done.stdout, done.stderr

    def state(self):
        return self.fleet.home("anvil") / ".local" / "state" / "fleet" / "doctor"

    def stored(self):
        return results.load(self.state() / results.FILE)

    def window(self):
        """A fake terminal for the viewer, which runs what it is given."""
        bin_ = self.fleet.root / "viewer-bin"
        bin_.mkdir(exist_ok=True)
        term = bin_ / "xdg-terminal-exec"
        term.write_text('#!/usr/bin/env bash\nexec "$@"\n')
        term.chmod(0o755)
        return {"PATH": f"{bin_}{os.pathsep}{os.environ['PATH']}"}


class PassThroughTest(ViewerTest):
    def test_quoting_survives_spaces_and_quotes(self):
        args = self.fleet.write("anvil", "my tools/fd",
                                "#!/usr/bin/env bash\nprintf '[%s]\\n' \"$@\"\n")
        args.chmod(0o755)
        self.viewer_config('main_command = "~/my tools/fd"\n')
        finding = "user.marker:crate:it's a \"b\" c"
        note = "two  spaces, $(touch ~/ran) `touch ~/ran` \\ ; | ' \" *"
        code, out, err = self.view("leave", finding, "--note", note)
        self.assertEqual(code, 0, err)
        self.assertEqual(out, f"[--from-viewer]\n[{socket.gethostname()}]\n[leave]\n"
                         f"[{finding}]\n[--note]\n[{note}]\n")
        self.assertFalse(self.fleet.path("anvil", "ran").exists())

    def test_the_call_has_the_check_options_and_the_viewers(self):
        self.viewer_config('ssh_options = "-o IdentityAgent=none -p 2222"\n')
        code, out, err = self.view()
        self.assertEqual(code, 1, err)
        [call] = self.fleet.calls("anvil")
        self.assertEqual(call[:11], ["-T", "-o", "BatchMode=yes", "-o", "ConnectTimeout=4",
                                     "-o", "ForwardAgent=no", "-o", "IdentityAgent=none",
                                     "-p", "2222"])
        self.assertEqual(call[11:13], ["--", "anvil"])
        self.assertEqual(len(call), 14)
        self.assertTrue(call[13].startswith(f"bash -c '{viewer.key.UNPACK}' "))

    def test_forwarding_the_agent_is_refused_as_on_the_main_machine(self):
        for options, message in (("-A", "-A is never allowed"),
                                 ("-o ForwardAgent=yes", "ForwardAgent is never allowed")):
            with self.subTest(options=options):
                self.viewer_config(f'ssh_options = "{options}"\n')
                code, out, err = self.view("check")
                self.assertEqual((code, out), (2, ""))
                self.assertIn(message, err)
                self.assertEqual(self.fleet.calls(), [])

    def test_output_and_exit_code_come_back_unchanged(self):
        code, out, err = self.view("check")
        self.assertEqual(code, 1, err)
        self.assertIn(f"  {ID}\n    no marker here\n", out)
        here = self.view("--json")
        there = self.on_main("--json")
        self.assertEqual(here[0], there[0])
        self.assertEqual(TIME.sub("<time>", here[1]), TIME.sub("<time>", there[1]))
        self.assertEqual(json.loads(here[1])["machines"][2]["state"], "drift")

        self.fleet.write("crate", "marker")
        self.assertEqual(self.view("check")[0], 0)
        self.assertEqual(self.view()[:2], self.on_main()[:2])
        # An error there is an error here, with its message and nothing on stdout.
        code, out, err = self.view("leave", "nothing:anvil:here")
        self.assertEqual((code, out), (2, ""))
        self.assertIn("'nothing:anvil:here' is not a current finding", err)

    def test_main_unreachable(self):
        self.view("check")
        self.fleet.unreachable("anvil")
        for argv in ((), ("--json",), ("check",)):
            with self.subTest(argv=argv):
                code, out, err = self.view(*argv)
                self.assertEqual((code, out), (2, ""))
                self.assertTrue(err.endswith(
                    "fleetdoctor: cannot reach the main machine, anvil: ssh: connect to "
                    "host anvil port 22: No route to host\n"), err)

    def test_main_without_fleetdoctor(self):
        self.fleet.path("anvil", ".local/bin/fleetdoctor").unlink()
        code, out, err = self.view()
        self.assertEqual((code, out), (2, ""))
        self.assertIn("fleetdoctor: fleetdoctor did not run on anvil", err)
        self.assertIn("(~/.local/bin/fleetdoctor exited 127); main_command in", err)

    def test_main_off_for_three_hours(self):
        # Scenario 8: back on, before its first run, it shows when it last ran.
        self.assertEqual(self.view("check")[0], 1)
        r = self.stored()
        r.last_full_run -= datetime.timedelta(hours=3)
        results.save(r, self.state() / results.FILE)
        code, out, err = self.view()
        self.assertEqual(code, 1, err)
        when = r.last_full_run.astimezone().strftime("%Y-%m-%d %H:%M")
        self.assertTrue(out.startswith(f"Fleet doctor hasn't run since {when}.\n\n"), out)
        code, out, _ = self.view("--json")
        self.assertEqual(code, 1)
        data = json.loads(out)
        self.assertIs(data["stale"], True)
        self.assertEqual(data["last_full_run"], results.stamp(r.last_full_run))

    def test_a_viewer_does_not_pass_it_on_again(self):
        # The main machine's config is a viewer's too: an error, not a loop.
        self.fleet.write("anvil", ".config/fleet/doctor/config.toml", 'main = "bench"\n')
        code, out, err = self.view()
        self.assertEqual((code, out), (2, ""))
        self.assertIn("is a viewer's config too (main = bench)", err)
        self.assertEqual(len(self.fleet.calls()), 1)

    def test_json_with_a_command_that_has_none_is_refused_before_the_call(self):
        for argv, command in ((["fix", ID], "fix"), (["leave", ID], "leave"),
                              (["timers"], "timers")):
            with self.subTest(argv=argv):
                code, out, err = self.view("--json", *argv, input="y\n")
                self.assertEqual((code, out), (2, ""))
                self.assertEqual(err, "fleetdoctor: --json works with the results, "
                                 f"check and news, not with {command}\n")
        self.assertEqual(self.fleet.calls(), [])
        self.assertFalse(self.fleet.path("crate", "marker").exists())

    def test_far_side_text_cannot_hand_back_a_fix(self):
        # Without the nonce made for this call, a hand-back line is only text.
        fake = viewer.hand_back("0" * 32, "1" * 32, [{
            "finding": ID, "kind": "user.marker", "machine": "crate", "main": False,
            "script": "touch ~/faked", "then": None, "then_what": None}]).strip()
        self.main_config(fix_class="needs_key", summary=fake)
        self.view("check")
        code, out, err = self.view("fix", ID, input="n\n", env=self.window())
        self.assertEqual(code, 0, err)
        self.assertIn(fake, out)
        self.assertTrue(out.endswith("nothing fixed\n"), out)
        self.assertFalse(self.fleet.path("crate", "faked").exists())
        self.assertEqual([c for c in self.fleet.calls() if c[0] == "-t"], [])


class FixFromViewerTest(ViewerTest):
    """Scenario 12, with bench as xps: a fix approved there runs from the main
    machine, re-checks, and is fixed only when the re-check is clean."""

    def test_from_a_terminal_ssh_adds_no_line_of_its_own(self):
        # bench's stdin is a terminal, so fix goes as ssh -t, which would end
        # with "Connection to anvil closed." without LogLevel=ERROR.
        self.view("check")
        master, slave = pty.openpty()
        try:
            os.write(master, b"y\n")
            done = subprocess.run(
                [str(COMMAND), "fix", ID], stdin=slave, capture_output=True, text=True,
                env={**os.environ, "HOME": str(self.fleet.home("bench"))}, timeout=60)
        finally:
            os.close(slave)
            os.close(master)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertTrue(done.stdout.endswith(f"fixed {ID}\n"), done.stdout)
        tty, own = [], []
        for c in self.fleet.calls("anvil"):
            (tty if c[0] == "-t" else own).append(c)
        [t] = tty
        self.assertEqual(t[:3], ["-t", "-o", "LogLevel=ERROR"])
        self.assertNotIn("-T", t)
        self.assertEqual(len(own), 1)  # the check
        self.assertEqual(own[0][0], "-T")
        self.assertNotIn("LogLevel=ERROR", own[0])

    def test_fixed_when_the_recheck_is_clean(self):
        self.view("check")
        code, out, err = self.view("fix", ID, input="y\n")
        self.assertEqual(code, 0, err)
        self.assertIn(f"{ID}\n  no marker here\nfix: run the fix of check marker "
                      "(user.marker, normal)? [y/N] ", out)
        self.assertTrue(out.endswith(f"fixed {ID}\n"), out)
        self.assertTrue(self.fleet.path("crate", "marker").exists())
        # Carried out by the main machine, in its own calls: none from bench.
        self.assertTrue(all("BatchMode=yes" in c for c in self.fleet.calls("crate")))
        self.assertEqual(len(self.fleet.calls("anvil")), 2)
        [f] = self.stored().findings
        self.assertEqual(f.state, "fixed")
        [line] = fix_log(self.state())
        self.assertEqual(line[1:], ["crate", "user.marker", "marker",
                                    socket.gethostname(), "fixed"])

    def test_failed_when_the_recheck_still_finds_it(self):
        self.main_config(fix_="true")
        self.view("check")
        code, out, err = self.view("fix", ID, input="y\n")
        self.assertEqual(code, 1, err)
        self.assertTrue(out.endswith(f"failed {ID}: the re-check still finds it\n"), out)
        [f] = self.stored().findings
        self.assertEqual(f.state, "failed")
        code, out, _ = self.view()
        self.assertEqual(code, 1)
        self.assertIn(f"  {ID} (fix failed)\n", out)
        [line] = fix_log(self.state())
        self.assertEqual(line[4:], [socket.gethostname(), "failed: the re-check still finds it"])

    def test_approved_fixes_after_a_check_log_the_viewer(self):
        text = MAIN.format(fix="touch ~/marker", fix_class="normal", summary="no marker")
        path = self.fleet.write("anvil", ".config/fleet/doctor/config.toml",
                                'mode = "auto"\n' + text
                                + '\n[[approve]]\nfix = "user.marker"\nmachines = ["crate"]\n')
        path.chmod(0o600)
        code, out, err = self.view("check")
        self.assertEqual(code, 0, out + err)
        self.assertTrue(out.startswith(f"fixed {ID}\n"), out)
        [line] = fix_log(self.state())
        self.assertEqual(line[4:], [socket.gethostname(), "fixed"])


class NeedsKeyFromViewerTest(ViewerTest):
    """A needs-key fix from a viewer runs there, in front of the user, and the
    main machine re-checks."""

    def setUp(self):
        super().setUp()
        self.main_config(fix_class="needs_key")
        self.view("check")

    def keyed(self, alias):
        """The calls to alias in front of the user (ssh -t), and the others."""
        calls = self.fleet.calls(alias)
        return [c for c in calls if c[0] == "-t"], [c for c in calls if c[0] != "-t"]

    def test_it_runs_in_the_viewers_terminal_and_the_main_machine_rechecks(self):
        _, before = self.keyed("crate")
        code, out, err = self.view("fix", ID, input="y\n", env=self.window())
        self.assertEqual(code, 0, out + err)
        self.assertIn(f"{ID}: user.marker runs on crate through your own ssh, so your "
                      "key can be asked for\nopened a terminal window for it "
                      "(xdg-terminal-exec); waiting for it to close\n", out)
        self.assertTrue(out.endswith(f"fixed {ID}\n"), out)
        self.assertTrue(self.fleet.path("crate", "marker").exists())

        # The fix through the user's own ssh, from bench, with -t and nothing
        # else; the re-check in the main machine's own call.
        [ran], after = self.keyed("crate")
        self.assertEqual(ran[:3], ["-t", "--", "crate"])
        self.assertEqual(len(ran), 4)
        self.assertEqual(len(after), len(before) + 1)
        self.assertTrue(all("BatchMode=yes" in c for c in after))
        # The fix, then the answer: two calls to the main machine.
        self.assertEqual(len(self.fleet.calls("anvil")), 3)
        [f] = self.stored().findings
        self.assertEqual(f.state, "fixed")
        [line] = fix_log(self.state())
        self.assertEqual(line[1:], ["crate", "user.marker", "marker",
                                    socket.gethostname(), "fixed"])
        self.assertEqual(list((self.state() / cli.HANDED).iterdir()), [])

    def test_a_launcher_that_returns_at_once_is_waited_for_before_the_re_check(self):
        # The window outlives its launcher; the marker is there only once the
        # command ended, so the main machine's re-check, in the viewer's
        # second call, finds it only if the viewer waited for the window.
        self.main_config(fix_="sleep 2; touch ~/marker", fix_class="needs_key")
        env = self.window()
        (self.fleet.root / "viewer-bin" / "xdg-terminal-exec").write_text(
            '#!/usr/bin/env bash\n"$@" >/dev/null 2>&1 &\nexit 0\n')
        code, out, err = self.view("fix", ID, input="y\n", env=env)
        self.assertEqual(code, 0, out + err)
        self.assertIn("waiting for the window to finish\n", out)
        self.assertTrue(out.endswith(f"fixed {ID}\n"), out)
        [f] = self.stored().findings
        self.assertEqual(f.state, "fixed")

    def test_it_failed_when_it_exited_non_zero(self):
        self.main_config(fix_="exit 3", fix_class="needs_key")
        code, out, err = self.view("fix", ID, input="y\n", env=self.window())
        self.assertEqual(code, 1, out + err)
        self.assertTrue(out.endswith(f"failed {ID}: it exited 3\n"), out)
        [f] = self.stored().findings
        self.assertEqual(f.state, "failed")
        [line] = fix_log(self.state())
        self.assertEqual(line[4:], [socket.gethostname(), "failed: it exited 3"])

    def test_no_terminal_on_the_viewer_runs_nothing(self):
        # The viewer in this process, with no terminal, so that it cannot find
        # a real one on the PATH. Its call reads stdin from /dev/null.
        null = os.open(os.devnull, os.O_RDONLY)
        saved = os.dup(0)
        os.dup2(null, 0)
        os.close(null)
        try:
            with mock.patch.dict(os.environ, {"HOME": str(self.fleet.home("bench"))}), \
                    mock.patch("sys.stdin", io.StringIO("")), \
                    mock.patch.object(viewer.key, "terminal", return_value=None), \
                    contextlib.redirect_stdout(io.StringIO()) as out, \
                    contextlib.redirect_stderr(io.StringIO()) as err:
                code = cli.main(["fix", ID])
        finally:
            os.dup2(saved, 0)
            os.close(saved)
        self.assertEqual((code, out.getvalue()), (2, ""))
        self.assertIn(f"{ID}: its fix needs your key, and there is no terminal on "
                      f"{socket.gethostname()} to run it in", err.getvalue())
        self.assertFalse(self.fleet.path("crate", "marker").exists())
        self.assertFalse((self.state() / fix.LOG).exists())

    def test_an_answer_is_only_about_what_was_handed_back(self):
        self.view("fix", ID, input="y\n", env=self.window())
        for token in ("0" * 32, "../results"):
            with self.subTest(token=token):
                code, out, err = self.on_main("--from-viewer", "bench", "handed", token,
                                              "[[0]]")
                self.assertEqual((code, out), (2, ""))
        self.assertEqual(len(fix_log(self.state())), 1)

    def test_on_the_main_machine_itself(self):
        # The viewer reaches the main machine by its main alias.
        text = MAIN.format(fix="touch ~/marker", fix_class="needs_key", summary="none")
        path = self.fleet.write("anvil", ".config/fleet/doctor/config.toml",
                                text.replace('machines = ["crate"]', 'machines = ["anvil"]'))
        path.chmod(0o600)
        self.view("check")
        mine = ID.replace("crate", "anvil")
        code, out, err = self.view("fix", mine, input="y\n", env=self.window())
        self.assertEqual(code, 0, out + err)
        self.assertIn(f"{mine}: user.marker runs on anvil through your own ssh", out)
        self.assertTrue(self.fleet.path("anvil", "marker").exists())
        [ran], _ = self.keyed("anvil")
        self.assertEqual(ran[:3], ["-t", "--", "anvil"])

    def mine(self, local):
        """A needs-key fix for bench, the viewer, fixed from there: the calls
        to bench in front of the user, and the others since the check."""
        text = MAIN.format(fix="touch ~/marker", fix_class="needs_key", summary="none")
        path = self.fleet.write("anvil", ".config/fleet/doctor/config.toml",
                                text.replace('machines = ["crate"]', 'machines = ["bench"]'))
        path.chmod(0o600)
        self.viewer_config(local=local)
        self.view("check")
        _, before = self.keyed("bench")
        mine = ID.replace("crate", "bench")
        code, out, err = self.view("fix", mine, input="y\n", env=self.window())
        self.assertEqual(code, 0, out + err)
        self.assertTrue(out.endswith(f"fixed {mine}\n"), out)
        self.assertTrue(self.fleet.path("bench", "marker").exists())
        [f] = self.stored().findings
        self.assertEqual(f.state, "fixed")
        ran, after = self.keyed("bench")
        return out, ran, after[len(before):]

    def test_on_the_viewers_own_machine_without_ssh(self):
        out, ran, since = self.mine("bench")
        mine = ID.replace("crate", "bench")
        self.assertIn(f"{mine}: user.marker runs here, so your key can be asked for\n", out)
        # No ssh to bench for the fix; the main machine's re-check, in its own call.
        self.assertEqual(ran, [])
        [recheck] = since
        self.assertIn("BatchMode=yes", recheck)
        [line] = fix_log(self.state())
        self.assertEqual(line[1:], ["bench", "user.marker", "marker",
                                    socket.gethostname(), "fixed"])

    def test_without_a_line_for_this_machine_its_own_goes_through_ssh(self):
        out, ran, _ = self.mine(None)
        self.assertIn("runs on bench through your own ssh", out)
        [ran] = ran
        self.assertEqual(ran[:3], ["-t", "--", "bench"])

    def test_this_machine_never_takes_the_main_machines_fixes(self):
        self.viewer_config(local="anvil")
        self.test_on_the_main_machine_itself()

    def test_a_machine_not_in_the_viewers_hosts_file_runs_nothing(self):
        self.fleet.hosts("anvil anvil\nbench bench\n", "bench")
        code, out, err = self.view("fix", ID, input="y\n", env=self.window())
        self.assertNotEqual(code, 0)
        self.assertIn("crate is not in this machine's hosts file", out + err)
        self.assertFalse(self.fleet.path("crate", "marker").exists())
        self.assertEqual(self.keyed("crate")[0], [])

    def test_the_main_machine_is_reached_by_its_target(self):
        self.fleet.hosts("main anvil\nbench bench\ncrate crate\n", "bench")
        path = self.fleet.write("bench", ".config/fleet/doctor/config.toml", 'main = "main"\n')
        path.chmod(0o600)
        before = len(self.fleet.calls("anvil"))
        code, out, err = self.view("--json")
        self.assertIn(code, (0, 1), err)
        self.assertEqual(len(self.fleet.calls("anvil")), before + 1)


class PushFromViewerTest(KeyTest):
    """A git.push from a viewer, and then (ticket 024) the main machine's clone
    fetching it, also in front of the user, through the viewer's own ssh.

    The main machine's config is KeyTest's, read through $XDG_CONFIG_HOME,
    which the viewer's call would carry there from the viewer's own: so its
    main_command sets the main machine's before it runs fleetdoctor.
    """

    PUSH = "repo:bench:~/dotfiles"

    def setUp(self):
        super().setUp()
        self.over_ssh("anvil")
        self.over_ssh("bench")
        self.commit("bench")
        self.main("check")
        seed = self.fleet.root / "seed"
        git(seed, "checkout", "-q", "-b", "other")
        git(seed, "commit", "-q", "--allow-empty", "-m", "other")
        git(seed, "push", "-q", "origin", "other")

        wrapper = self.fleet.root / "main-fleetdoctor"
        wrapper.write_text(
            "#!/usr/bin/env bash\n"
            f"export XDG_CONFIG_HOME={shlex.quote(os.environ['XDG_CONFIG_HOME'])}\n"
            f"export XDG_STATE_HOME={shlex.quote(os.environ['XDG_STATE_HOME'])}\n"
            f'exec {shlex.quote(str(COMMAND))} "$@"\n')
        wrapper.chmod(0o755)
        self.viewer_home = self.fleet.root / "viewer-config"
        path = self.viewer_home / "fleet" / "doctor" / "config.toml"
        path.parent.mkdir(parents=True)
        (self.viewer_home / "fleet" / "hosts").write_text("anvil anvil\nbench bench\n")
        path.write_text(f'main = "anvil"\nmain_command = "{wrapper}"\n')
        path.chmod(0o600)

    def view(self, *argv):
        bin_ = self.fleet.root / "viewer-bin"
        bin_.mkdir(exist_ok=True)
        (bin_ / "xdg-terminal-exec").write_text('#!/usr/bin/env bash\nexec "$@"\n')
        (bin_ / "xdg-terminal-exec").chmod(0o755)
        done = subprocess.run(
            [str(COMMAND), *argv], input="y\n", capture_output=True, text=True,
            env={**os.environ, "XDG_CONFIG_HOME": str(self.viewer_home),
                 "PATH": f"{bin_}{os.pathsep}{os.environ['PATH']}"}, timeout=60)
        return done.returncode, done.stdout, done.stderr

    def fetched(self):
        return "refs/remotes/origin/other" in self.git(
            "anvil", "for-each-ref", "--format=%(refname)")

    def test_the_push_and_the_fetch_run_on_the_viewer(self):
        code, out, err = self.view("fix", self.PUSH)
        self.assertEqual(code, 0, out + err)
        self.assertIn(f"{self.PUSH}: git.push runs on bench through your own ssh, so your "
                      "key can be asked for\nthen the fetch of origin into anvil's "
                      "~/dotfiles runs on anvil through your own ssh, which can ask for "
                      "it too\n", out)
        self.assertTrue(out.endswith(f"fixed {self.PUSH}\n"), out)
        self.assertEqual(git(self.remote, "rev-parse", "main"), self.head("bench"))
        self.assertTrue(self.fetched())
        # The fetch reached anvil through ssh -t, as the push reached bench.
        [fetch] = [c for c in self.fleet.calls("anvil") if c[0] == "-t"]
        self.assertEqual(fetch[:3], ["-t", "--", "anvil"])
        self.assertEqual(self.states()[self.PUSH], "fixed")

    def test_a_fetch_that_fails_says_why(self):
        missing = self.fleet.root / "missing.git"
        self.git("anvil", "remote", "set-url", "origin", f"forge.example:{missing}")
        code, out, err = self.view("fix", self.PUSH)
        self.assertEqual(code, 1, out + err)
        self.assertIn(f"failed {self.PUSH}: git.push exited 0, but then the fetch of "
                      "origin into anvil's ~/dotfiles failed: fatal: ", out)
        self.assertEqual(self.states()[self.PUSH], "failed")
        self.assertEqual(list((self.state / cli.HANDED).iterdir()), [])


class CommandTest(unittest.TestCase):
    def cfg(self, **kw):
        return config.Config(path=Path("/nowhere"), main="anvil", **kw)

    def test_commands_that_ask_get_a_terminal(self):
        cmd = viewer.command(self.cfg(), ["edit"], tty=True)
        self.assertEqual(cmd[:4], ["ssh", "-t", "-o", "LogLevel=ERROR"])
        self.assertNotIn("-T", cmd)
        plain = viewer.command(self.cfg(), ["edit"])
        self.assertEqual(plain[:2], ["ssh", "-T"])
        self.assertNotIn("LogLevel=ERROR", plain)
        self.assertEqual(collect.SSH[1], "-T")  # left as it was

    def test_which_commands_ask(self):
        cfg = self.cfg()
        for argv, asks, hand_back in ((["edit"], True, False),
                                      (["fix", "a:b:c"], True, True),
                                      (["fix", "--approved"], False, False),
                                      (["check", "--json"], False, False),
                                      (["--all"], False, False)):
            with self.subTest(argv=argv), \
                    mock.patch.object(cli, "_viewer_config", lambda args: cfg), \
                    mock.patch.object(viewer, "pass_through", return_value=0) as passed, \
                    mock.patch.object(cli.key, "can_run", return_value=True):
                self.assertEqual(cli.main(argv), 0)
                passed.assert_called_once_with(cfg, argv, asks=asks, hand_back=hand_back)

    def test_edit_chooses_no_editor_on_the_viewer(self):
        cfg = self.cfg()
        with mock.patch.dict(os.environ, {"PATH": "/nonexistent"}), \
                mock.patch.object(cli, "_viewer_config", lambda args: cfg), \
                mock.patch.object(viewer, "pass_through", return_value=0) as passed, \
                mock.patch.object(cli, "_editor", side_effect=AssertionError) as chosen:
            for name in ("VISUAL", "EDITOR"):
                os.environ.pop(name, None)  # the patch puts them back when it stops
            self.assertEqual(cli.main(["edit"]), 0)
        passed.assert_called_once_with(cfg, ["edit"], asks=True, hand_back=False)
        chosen.assert_not_called()

    def test_main_command_runs_under_nice(self):
        script = viewer.command(self.cfg(main_command="/opt/fd/bin/fleetdoctor"),
                                ["check"])[-1]
        import base64
        packed = script.rsplit(" ", 1)[1]
        self.assertEqual(base64.b64decode(packed).decode(),
                         "exec nice -n 10 /opt/fd/bin/fleetdoctor check")


class RelayTest(unittest.TestCase):
    MARK = b"@@fleetdoctor-hand-back abc "

    def relay(self, *pieces):
        r, w = os.pipe()

        def write():
            with os.fdopen(w, "wb", buffering=0) as f:
                for p in pieces:
                    f.write(p)

        t = threading.Thread(target=write)
        t.start()
        out = _Bytes()
        with os.fdopen(r, "rb") as stream:
            rest = viewer._relay(stream, out, self.MARK)
        t.join()
        return bytes(out.got), rest

    def test_a_mark_split_across_reads(self):
        out, rest = self.relay(b"asked? [y/N] y\r\n@@fleetdoctor-ha", b"nd-back abc ",
                               b"eyJ9\r\n")
        self.assertEqual((out, rest), (b"asked? [y/N] y\r\n", b"eyJ9\r\n"))

    def test_what_only_starts_like_a_mark_is_passed_on(self):
        out, rest = self.relay(b"x @@fleetdoctor-hand", b"-back abd and on\n")
        self.assertEqual((out, rest), (b"x @@fleetdoctor-hand-back abd and on\n", None))

    def test_no_mark(self):
        self.assertEqual(self.relay(b"one\n", b"two"), (b"one\ntwo", None))


class _Bytes:
    def __init__(self):
        self.got = bytearray()
        self.buffer = self

    def write(self, data):
        self.got += data

    def flush(self):
        pass
