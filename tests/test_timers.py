"""Timers on the main machine, and the retry of unreachable machines (ticket 017).

No test reaches the real systemd. Inside the fake fleet, tests/bin/systemctl
and tests/bin/loginctl stand in for both and fail loudly; a test that needs
them to answer puts the fakes below first on the PATH (FakeSystemd). Those
keep what they are told under the fleet's root, and the fake systemctl
enables only units written where systemd would read them, under the
fixture's $XDG_CONFIG_HOME.
"""

import io
import os
import shlex
import shutil
import subprocess
import sys
from unittest import mock

from fleetdoctor import results, timers
from tests.fleet import BIN, fix_log
from tests.test_approve import NoOneThere, StaleLinksTest, approval
from tests.test_fix import STOW
from tests.test_show import COMMAND, CommandTest

SYSTEMCTL = """\
#!/usr/bin/env bash
set -u
state=$FD_FAKE_FLEET/systemd
printf '%s\\n' "$*" >>"$state/systemctl.calls"
if [[ ${1-} != --user ]]; then
  echo "fake systemctl: only --user" >&2
  exit 1
fi
shift
case $1 in
  daemon-reload) ;;
  enable | disable)
    verb=$1
    [[ $2 == --now ]] || exit 1
    shift 2
    for unit; do
      if [[ $verb == disable ]]; then
        rm -f "$state/on/$unit"
      elif [[ -f $XDG_CONFIG_HOME/systemd/user/$unit ]]; then
        touch "$state/on/$unit"
      else
        echo "Failed to enable unit: Unit $unit does not exist" >&2
        exit 1
      fi
    done
    ;;
  show)
    [[ -e $state/show-fails ]] && { echo "Failed to connect to bus" >&2; exit 1; }
    if [[ -e $state/on/${*: -1} ]]; then
      printf 'ActiveState=active\\nUnitFileState=enabled\\n'
    else
      printf 'ActiveState=inactive\\nUnitFileState=disabled\\n'
    fi
    ;;
  *) echo "fake systemctl: $1?" >&2; exit 1 ;;
esac
"""

LOGINCTL = """\
#!/usr/bin/env bash
set -u
state=$FD_FAKE_FLEET/systemd
printf '%s\\n' "$*" >>"$state/loginctl.calls"
case $1 in
  show-user)
    [[ -e $state/linger ]] || { echo "User $2 is not logged in or lingering" >&2; exit 1; }
    cat "$state/linger"
    ;;
  enable-linger) echo yes >"$state/linger" ;;
  *) echo "fake loginctl: $1?" >&2; exit 1 ;;
esac
"""


class FakeSystemd:
    """Fake systemctl and loginctl, first on the PATH, with lingering as given."""

    def __init__(self, fleet, linger="no"):
        self.state = fleet.root / "systemd"
        (self.state / "on").mkdir(parents=True)
        fake = fleet.root / "fakebin"
        fake.mkdir()
        for name, text in (("systemctl", SYSTEMCTL), ("loginctl", LOGINCTL)):
            (fake / name).write_text(text)
            (fake / name).chmod(0o755)
        if linger is not None:
            (self.state / "linger").write_text(linger + "\n")
        self.patch = mock.patch.dict(
            os.environ, {"PATH": f"{fake}{os.pathsep}{os.environ['PATH']}"})

    def calls(self, tool):
        path = self.state / f"{tool}.calls"
        return path.read_text().splitlines() if path.exists() else []

    def linger(self):
        return (self.state / "linger").read_text().strip()


def service(text):
    """The [Service] lines of a unit."""
    lines = text.splitlines()
    start = lines.index("[Service]") + 1
    return [line for line in lines[start:] if line and not line.startswith("#")]


def values(lines, key):
    return [line.partition("=")[2] for line in lines if line.startswith(f"{key}=")]


class UnitsTest(CommandTest):
    def units(self):
        return timers.units(timers.command(), timers.environment())

    def test_each_service_runs_this_fleetdoctor_by_absolute_path(self):
        texts = self.units()
        self.assertEqual(set(texts), set(timers.FILES))
        for t in timers.TIMERS:
            with self.subTest(t.name):
                lines = service(texts[t.service])
                [start] = values(lines, "ExecStart")
                argv = shlex.split(start)
                self.assertEqual(argv, [sys.executable, str(COMMAND.resolve()), *t.args])
                self.assertTrue(all(os.path.isabs(a) for a in argv[:2]))
                env = dict(shlex.split(v)[0].split("=", 1) for v in values(lines, "Environment"))
                self.assertEqual(env, {"XDG_CONFIG_HOME": str(self.config_dir),
                                       "XDG_STATE_HOME": str(self.state.parent.parent)})
                self.assertEqual(values(lines, "Type"), ["oneshot"])
                self.assertEqual(values(lines, "SuccessExitStatus"), ["1"])
                # Nothing a shell, systemd's specifiers or variables would change.
                for line in lines:
                    self.assertNotRegex(line, r"[$%~\\]|\bsh\b")

    def test_the_services_run_at_low_priority(self):
        texts = self.units()
        for t in timers.TIMERS:
            with self.subTest(t.name):
                lines = service(texts[t.service])
                self.assertEqual(values(lines, "Nice"), ["10"])
                self.assertEqual(values(lines, "IOSchedulingClass"), ["idle"])

    def test_the_schedules(self):
        texts = self.units()
        check, retry = timers.TIMERS
        self.assertIn("\n[Timer]\nOnCalendar=hourly\nPersistent=true\n", texts[check.timer])
        self.assertIn("\n[Timer]\nOnCalendar=*:02/5\n", texts[retry.timer])
        for t in timers.TIMERS:
            self.assertTrue(texts[t.timer].endswith("[Install]\nWantedBy=timers.target\n"))
            self.assertTrue(texts[t.timer].startswith(timers.MARK + "\n"))
            self.assertTrue(texts[t.service].startswith(timers.MARK + "\n"))
        # The retry's report goes nowhere; its errors still reach the journal.
        self.assertEqual(values(service(texts[retry.service]), "StandardOutput"), ["null"])
        self.assertEqual(values(service(texts[check.service]), "StandardOutput"), [])

    def test_the_command_runs_as_written_with_no_shell(self):
        lines = service(self.units()[timers.TIMERS[0].service])
        argv = shlex.split(values(lines, "ExecStart")[0])
        env = dict(shlex.split(v)[0].split("=", 1) for v in values(lines, "Environment"))
        # As systemd would start it: no shell, no PATH needed to find it.
        done = subprocess.run(argv, env={**os.environ, "PATH": "/nonexistent:" + str(BIN),
                                         **env},
                              capture_output=True, text=True, timeout=60)
        self.assertIn(done.returncode, (0, 1), done.stderr)
        stored = results.load(self.state / results.FILE)
        self.assertIsNotNone(stored.last_full_run)

    def test_a_path_systemd_would_read_differently_is_refused(self):
        self.assertEqual(timers.quoted("/home/x/my dir"), '"/home/x/my dir"')
        self.assertEqual(timers.quoted("/home/x/.config"), "/home/x/.config")
        for odd in ("/home/x/100%", "/home/$USER", "/a\\b", '/a"b', "/a\nb", ""):
            with self.subTest(odd=odd), self.assertRaises(timers.TimersError):
                timers.quoted(odd)

    def test_install_writes_nothing_for_such_a_path(self):
        odd = self.fleet.root / "100%state"
        with mock.patch.dict(os.environ, {"XDG_STATE_HOME": str(odd)}):
            code, _, err = self.main("timers", "install")
        self.assertEqual(code, 2)
        self.assertIn("systemd would read % differently", err)
        self.assertFalse((self.config_dir / "systemd").exists())


class TimersTest(CommandTest):
    linger = "no"

    def setUp(self):
        super().setUp()
        self.systemd = FakeSystemd(self.fleet, self.linger)
        self.enterContext(self.systemd.patch)
        self.units = self.config_dir / "systemd" / "user"

    def install(self, answer=""):
        with mock.patch("sys.stdin", io.StringIO(answer)):
            return self.main("timers", "install")

    def written(self):
        return {p.name: p.read_text() for p in self.units.iterdir()} if self.units.exists() else {}


class InstallTest(TimersTest):
    linger = "yes"

    def test_install_writes_the_units_and_starts_the_timers(self):
        code, out, err = self.install()
        self.assertEqual(code, 0, err)
        self.assertEqual(self.written(), timers.units(timers.command(), timers.environment()))
        self.assertEqual(self.systemd.calls("systemctl"), [
            "--user daemon-reload",
            "--user enable --now fleetdoctor-check.timer fleetdoctor-retry.timer",
        ])
        self.assertIn("lingering is on, so the timers run while you are logged out", out)
        self.assertNotIn("enable-linger", self.systemd.calls("loginctl"))
        code, out, _ = self.main("timers", "status")
        self.assertEqual(code, 0, out)
        self.assertIn("fleetdoctor-check.timer (the hourly run): installed, enabled, active", out)
        self.assertIn("lingering: on", out)

    def test_the_installed_services_carry_their_time_limits(self):
        # Already installed without them, as before ticket 040: rewritten.
        (self.units).mkdir(parents=True)
        for t in timers.TIMERS:
            (self.units / t.service).write_text(timers.MARK + "\n[Service]\nType=oneshot\n")
        self.assertEqual(self.install()[0], 0)
        written = self.written()
        check, retry = timers.TIMERS
        # The retry ends before the next is due, 5 minutes on.
        self.assertEqual(values(service(written[check.service]), "TimeoutStartSec"),
                         ["30min"])
        self.assertEqual(values(service(written[retry.service]), "TimeoutStartSec"),
                         ["4min"])

    def test_status_is_the_default(self):
        self.install()
        self.assertEqual(self.main("timers"), self.main("timers", "status"))

    def test_install_again_rewrites_its_own_units(self):
        self.install()
        (self.units / "fleetdoctor-check.service").write_text(timers.MARK + "\nold\n")
        self.assertEqual(self.install()[0], 0)
        self.assertEqual(self.written(), timers.units(timers.command(), timers.environment()))

    def test_a_unit_it_did_not_write_stops_the_install(self):
        self.units.mkdir(parents=True)
        mine = self.units / "fleetdoctor-retry.timer"
        mine.write_text("[Timer]\nOnCalendar=daily\n")
        code, _, err = self.install()
        self.assertEqual(code, 2)
        self.assertIn("fleetdoctor did not write it; nothing was installed", err)
        self.assertEqual(self.written(), {"fleetdoctor-retry.timer": "[Timer]\nOnCalendar=daily\n"})
        self.assertEqual(self.systemd.calls("systemctl"), [])

    def test_not_on_a_viewer(self):
        # A viewer passes it to the main machine (ticket 018), here without
        # fleetdoctor, and installs nothing itself.
        self.write_config(text='main = "anvil"\n')
        code, _, err = self.install()
        self.assertEqual(code, 2)
        self.assertIn("fleetdoctor did not run on anvil", err)
        self.assertEqual(self.written(), {})
        self.assertEqual(self.systemd.calls("systemctl"), [])

    def test_status_says_when_systemd_cannot_tell(self):
        self.install()
        (self.systemd.state / "show-fails").touch()
        code, out, _ = self.main("timers", "status")
        self.assertEqual(code, 2)
        self.assertIn("installed, state unknown: systemctl --user show", out)


class RemoveTest(TimersTest):
    linger = "yes"

    def test_remove_takes_away_only_its_own_units(self):
        self.install()
        other = self.units / "backup.timer"
        other.write_text("[Timer]\nOnCalendar=daily\n")
        theirs = self.units / "fleetdoctor-retry.service"
        theirs.write_text("[Service]\nExecStart=/bin/true\n")
        calls = len(self.systemd.calls("systemctl"))
        asked = self.systemd.calls("loginctl")
        code, out, err = self.main("timers", "remove")
        self.assertEqual(code, 0, err)
        self.assertEqual(set(self.written()), {"backup.timer", "fleetdoctor-retry.service"})
        self.assertIn(f"left {theirs}: fleetdoctor did not write it", out)
        self.assertEqual(self.systemd.calls("systemctl")[calls:], [
            "--user disable --now fleetdoctor-check.timer fleetdoctor-retry.timer",
            "--user daemon-reload",
        ])
        self.assertIn("lingering not changed", out)
        self.assertEqual(self.systemd.calls("loginctl"), asked)
        code, out, _ = self.main("timers", "status")
        self.assertEqual(code, 1)
        self.assertIn("fleetdoctor-check.timer (the hourly run): not installed", out)
        self.assertIn("fleetdoctor-retry.timer (the retry of unreachable machines): "
                      f"not installed; fleetdoctor did not write {theirs}\n", out)

    def test_with_nothing_installed_it_does_nothing(self):
        code, out, _ = self.main("timers", "remove")
        self.assertEqual(code, 0)
        self.assertIn("no fleetdoctor units installed; nothing removed", out)
        self.assertEqual(self.systemd.calls("systemctl"), [])

    def test_a_broken_config_does_not_keep_the_timers(self):
        self.install()
        self.write_config(text="not toml [")
        self.assertEqual(self.main("timers", "remove")[0], 0)
        self.assertEqual(self.written(), {})


class LingerTest(TimersTest):
    linger = "no"

    def test_without_a_yes_lingering_is_not_changed(self):
        for answer in ("", "\n", "n\n", "no\n", "yes please\n", "Y es\n"):
            with self.subTest(answer=answer):
                code, out, err = self.install(answer)
                self.assertEqual(code, 0, err)
                self.assertIn("lingering is off. " + timers.WHY, out)
                self.assertIn("lingering not changed", out)
                self.assertNotIn("enable-linger", self.systemd.calls("loginctl"))
                self.assertEqual(self.systemd.linger(), "no")
        code, out, _ = self.main("timers", "status")
        self.assertEqual(code, 1)
        self.assertIn("lingering: off. " + timers.WHY, out)

    def test_a_yes_turns_it_on(self):
        code, out, err = self.install("y\n")
        self.assertEqual(code, 0, err)
        self.assertEqual(self.systemd.calls("loginctl")[-1], "enable-linger")
        self.assertEqual(self.systemd.linger(), "yes")
        self.assertEqual(self.main("timers", "status")[0], 0)


class LingerUnknownTest(TimersTest):
    linger = None  # loginctl cannot say

    def test_it_says_so_and_still_asks(self):
        code, out, _ = self.install()
        self.assertEqual(code, 0)
        self.assertIn("cannot tell whether lingering is on: loginctl show-user: "
                      "User", out)
        self.assertIn("Turn lingering on now", out)
        self.assertNotIn("enable-linger", self.systemd.calls("loginctl"))
        code, out, _ = self.main("timers", "status")
        self.assertEqual(code, 2)
        self.assertIn("lingering: unknown", out)


class StandInTest(CommandTest):
    """Without fakes of its own, a test reaches only the loud stand-ins."""

    def test_both_are_stand_ins(self):
        for tool in ("systemctl", "loginctl"):
            self.assertEqual(shutil.which(tool), str(BIN / tool))

    def test_status_reaches_only_the_stand_in(self):
        code, out, _ = self.main("timers", "status")
        self.assertEqual(code, 2)
        self.assertIn("a test reached the real loginctl", out)

    def test_install_reaches_only_the_stand_in(self):
        code, _, err = self.main("timers", "install")
        self.assertEqual(code, 2)
        self.assertIn("a test reached the real systemctl", err)


class RetryTest(CommandTest):
    """check --unreachable tries only the machines unreachable now."""

    def calls(self):
        return {n: len(self.fleet.calls(n)) for n in self.names}

    def checked(self):
        return {n: r.last_checked for n, r in self.stored().machines.items()}

    def test_it_touches_no_reachable_machine(self):
        self.main("check")
        self.fleet.unreachable("crate")
        self.main("check")
        calls, checked = self.calls(), self.checked()
        code, _, err = self.main("check", "--unreachable")
        self.assertEqual(code, 1, err)
        self.assertEqual(self.calls(), {**calls, "crate": calls["crate"] + 1})
        self.assertEqual(self.checked(), checked)
        self.assertEqual(self.stored().machines["crate"].state, "unreachable")

    def test_with_none_unreachable_it_calls_nothing(self):
        self.main("check")
        before = (self.state / results.FILE).read_bytes()
        calls = self.calls()
        self.assertEqual(self.main("check", "--unreachable")[0], 0)
        self.assertEqual(self.calls(), calls)
        self.assertEqual((self.state / results.FILE).read_bytes(), before)

    def test_a_machine_never_checked_is_left_to_the_hourly_run(self):
        self.assertEqual(self.main("check", "--unreachable")[0], 1)
        self.assertEqual(self.fleet.calls(), [])

    def test_a_machine_that_comes_back_is_checked_and_its_state_updates(self):
        # Scenario 7.
        self.main("check")
        self.fleet.unreachable("crate")
        self.main("check")
        _, data = self.json()
        crate = next(m for m in data["machines"] if m["name"] == "crate")
        self.assertEqual(crate["state"], "unreachable")
        self.assertIn("No route to host", crate["error"])
        before = self.stored().machines["crate"].last_checked

        self.fleet.back("crate")
        self.fleet.write("crate", "value", "other\n")
        code, data = self.json("check", "--unreachable")
        self.assertEqual(code, 1)
        crate = next(m for m in data["machines"] if m["name"] == "crate")
        self.assertEqual((crate["state"], crate["error"]), ("drift", None))
        self.assertGreater(self.stored().machines["crate"].last_checked, before)
        self.assertEqual([f["machine"] for f in data["findings"]], ["crate"])

    def test_it_takes_no_machine_names_or_scheduled(self):
        code, _, err = self.main("check", "--unreachable", "bench")
        self.assertEqual(code, 2)
        self.assertIn("takes no machine names", err)
        with mock.patch("sys.stderr", io.StringIO()), self.assertRaises(SystemExit):
            self.main("check", "--unreachable", "--scheduled")


class RetryFixesNothingTest(StaleLinksTest):
    """Auto mode with unattended on, and bench's fix approved: a retry that
    reaches bench still fixes nothing there. The next hourly run does."""

    config_text = 'mode = "auto"\nunattended = true\n' + STOW + approval("bench")

    def test_the_retry_applies_no_fix(self):
        self.fleet.unreachable("bench")
        with mock.patch("sys.stdin", NoOneThere()):
            self.assertEqual(self.main("check", "--scheduled")[0], 1)
        self.assertEqual(self.states()[1]["bench"], "unreachable")
        self.fleet.back("bench")
        before, calls = self.homes(), len(self.fleet.calls("bench"))

        with mock.patch("sys.stdin", NoOneThere()):
            code, out, err = self.main("check", "--unreachable")
        self.assertEqual(code, 1, err)
        self.assertNotIn("fixed", out + err)
        self.assertEqual(self.homes(), before)
        self.assertEqual(fix_log(self.state), [])
        self.assertEqual(len(self.fleet.calls("bench")), calls + 1)  # the check only
        found, machines = self.states()
        self.assertEqual(machines["bench"], "drift")
        self.assertEqual({i: found[i] for i in self.ids["bench"]},
                         dict.fromkeys(self.ids["bench"], "open"))

        self.assertEqual(self.scheduled()[0], 1)
        self.assertEqual(self.linked("bench"), [False] * 3)
