"""News and notifications (ticket 019).

anvil is the main machine, with a config whose checks run on crate: one
report check with a finding for each ~/news-* file there, its content as
the summary, and one that is unknown while ~/quiet is there. Its commands
run in this process, with HOME at anvil's fixture home.

bench, and in one test crate, are viewers, run as the real command with
HOME at their own fixture homes; their calls to the main machine go through
the fake ssh. A fake notify-send first on their PATH (Notifier) records what
it is given, and fails when told to.
"""

import contextlib
import dataclasses
import datetime
import html
import io
import json
import os
import shlex
import shutil
import socket
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from fleetdoctor import cli, news, notify, results, timers, viewer
from tests.fleet import BIN, FleetTest
from tests.test_show import COMMAND
from tests.test_timers import FakeSystemd, service, values

CONFIG = """\
{top}
[[check]]
name = "news"
run = '''
found=0
for f in ~/news-*; do
  [ -e "$f" ] || continue
  printf 'finding\\t%s\\t%s\\n' "${{f##*/}}" "$(cat "$f")"
  found=1
done
[ "$found" = 1 ] || echo ok
'''
machines = ["crate"]

[[check]]
name = "quiet"
run = 'if [ -e ~/quiet ]; then echo "gone quiet" >&2; exit 3; fi; echo ok'
machines = ["crate"]
"""

NOTIFY_SEND = """\
#!/usr/bin/env bash
# Records each call, NUL-separated, as call.<n>. Runs the script "between",
# once, when it is there. Fails call <n> when "fail" holds the line <n>, and
# every call when "fail" holds "all".
set -u
dir=$FD_FAKE_FLEET/notify
n=$(find "$dir" -name 'call.*' | wc -l)
n=$((n + 1))
printf '%s\\0' "$@" >"$dir/call.$(printf %03d "$n")"
if [[ -e $dir/between ]]; then
  mv "$dir/between" "$dir/between.ran"
  bash "$dir/between.ran"
fi
if [[ -e $dir/fail ]] && grep -qx -e "$n" -e all "$dir/fail"; then
  echo "Cannot connect to the notification daemon" >&2
  exit 1
fi
"""


class NewsTest(FleetTest):
    top = ""

    def setUp(self):
        super().setUp()
        self.write_config()
        self.fleet.link("anvil", ".local/bin/fleetdoctor", COMMAND)

    def write_config(self, top=None):
        path = self.fleet.write("anvil", ".config/fleet/doctor/config.toml",
                                CONFIG.format(top=self.top if top is None else top))
        path.chmod(0o600)

    def main(self, *argv):
        """(exit code, stdout, stderr) of the command on the main machine."""
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = cli.main(list(argv))
        return code, out.getvalue(), err.getvalue()

    def check(self):
        code, _, err = self.main("check")
        self.assertIn(code, (0, 1), err)

    def news(self, *argv):
        """The news --json lists, on the main machine."""
        code, out, err = self.main("news", "--json", *argv)
        self.assertEqual(code, 0, err)
        return json.loads(out)["news"]

    def keys(self, *argv):
        return [i["key"] for i in self.news(*argv)]

    def drift(self, name, summary):
        self.fleet.write("crate", f"news-{name}", summary + "\n")

    def state(self):
        return self.fleet.home("anvil") / ".local" / "state" / "fleet" / "doctor"

    def make_stale(self, hours=3):
        path = self.state() / results.FILE
        stored = results.load(path)
        stored.last_full_run -= datetime.timedelta(hours=hours)
        results.save(stored, path)


class MainTest(NewsTest):
    def test_open_findings_are_news_with_their_keys(self):
        self.drift("a", "a is here")
        self.check()
        code, out, err = self.main("news", "--json")
        self.assertEqual(code, 0, err)
        data = json.loads(out)
        self.assertEqual(list(data), ["schema", "generated_at", "notify", "news"])
        self.assertEqual((data["schema"], data["notify"]), (1, "auto"))
        [item] = data["news"]
        fp = item["fingerprint"]
        self.assertEqual(item, {
            "key": f"finding {fp} user.news:crate:news-a", "kind": "finding",
            "id": "user.news:crate:news-a", "machine": "crate", "summary": "a is here",
            "fingerprint": fp})
        self.assertEqual(self.main("news")[1], "user.news:crate:news-a: a is here\n")

    def test_marked_shown_it_is_not_news_again(self):
        self.drift("a", "a is here")
        self.check()
        code, out, _ = self.main("news", "--mark-shown")
        self.assertEqual(code, 0)
        self.assertEqual(out, "user.news:crate:news-a: a is here\nmarked 1 shown\n")
        self.assertEqual(self.news(), [])
        self.check()
        self.assertEqual(self.news(), [])
        self.assertEqual(self.main("news")[1], "no news\n")
        shown = json.loads((self.state() / news.FILE).read_text())
        self.assertEqual(list(shown["shown"]), [socket.gethostname()])
        self.assertEqual(list(shown["shown"][socket.gethostname()]),
                         [f"finding {self.fingerprint('a')} user.news:crate:news-a"])

    def fingerprint(self, name):
        stored = results.load(self.state() / results.FILE)
        return next(f.fingerprint for f in stored.findings if f.subject == f"news-{name}")

    def test_a_finding_whose_fingerprint_changes_is_news_again(self):
        self.drift("a", "a is here")
        self.check()
        [before] = self.keys("--mark-shown")
        self.drift("a", "a is here, and more")
        self.check()
        [item] = self.news()
        self.assertEqual(item["id"], "user.news:crate:news-a")
        self.assertNotEqual(item["key"], before)
        self.assertEqual(item["summary"], "a is here, and more")

    def test_a_finding_that_went_away_and_came_back_is_news_again(self):
        self.drift("a", "a is here")
        self.check()
        self.keys("--mark-shown")
        self.fleet.path("crate", "news-a").unlink()
        self.check()
        self.assertEqual(self.news(), [])
        self.drift("a", "a is here")
        self.check()
        self.assertEqual([i["id"] for i in self.news()], ["user.news:crate:news-a"])

    def test_a_new_unknown_is_news(self):
        self.check()
        self.assertEqual(self.news(), [])
        self.fleet.write("crate", "quiet")
        self.check()
        [item] = self.news()
        self.assertEqual(item, {"key": "unknown crate user.quiet", "kind": "unknown",
                                "machine": "crate", "check": "user.quiet",
                                "reason": item["reason"]})
        self.assertIn("gone quiet", item["reason"])
        self.assertEqual(self.main("news")[1],
                         f"unknown user.quiet on crate: {item['reason']}\n")
        self.keys("--mark-shown")
        self.check()
        self.assertEqual(self.news(), [])
        # Answering again and then going quiet again is news again, once
        # news was read in between, as the timer does every 10 minutes.
        self.fleet.path("crate", "quiet").unlink()
        self.check()
        self.assertEqual(self.news(), [])
        self.fleet.write("crate", "quiet")
        self.check()
        self.assertEqual(self.keys(), ["unknown crate user.quiet"])

    def test_not_checked_yet_is_not_news_but_no_run_is(self):
        # No run yet: every machine is "not checked yet", which is not news,
        # and the results are stale, which is.
        [item] = self.news()
        self.assertEqual(item, {"key": "stale never", "kind": "stale",
                                "last_full_run": None})
        self.assertEqual(self.main("news")[1], "Fleet doctor hasn't made a full run yet.\n")

    def test_the_stale_notice_is_news_once(self):
        self.check()
        self.assertEqual(self.news(), [])
        self.make_stale()
        [item] = self.news("--mark-shown")
        when = results.load(self.state() / results.FILE).last_full_run
        self.assertEqual(item, {"key": f"stale {results.stamp(when)}", "kind": "stale",
                                "last_full_run": results.stamp(when)})
        self.assertEqual(self.news(), [])
        self.assertEqual(self.news(), [])
        # Fresh again, then stale again: a new notice.
        self.check()
        self.assertEqual(self.news(), [])
        self.make_stale()
        self.assertEqual([i["kind"] for i in self.news()], ["stale"])

    def test_left_and_fixed_findings_are_not_news(self):
        self.drift("a", "a is here")
        self.drift("b", "b is here")
        self.check()
        code, _, err = self.main("leave", "user.news:crate:news-a")
        self.assertEqual(code, 0, err)
        self.assertEqual([i["id"] for i in self.news()], ["user.news:crate:news-b"])

    def test_only_the_keys_given_are_marked(self):
        self.drift("a", "a is here")
        self.drift("b", "b is here")
        self.check()
        a, b = self.keys()
        code, out, err = self.main("news", "--mark-shown", a, "finding sha256:0 gone:x:y")
        self.assertEqual(code, 0, err)
        self.assertEqual(out, "user.news:crate:news-a: a is here\nmarked 1 shown\n")
        self.assertIn("not news now, so not marked: finding sha256:0 gone:x:y", err)
        self.assertEqual(self.keys(), [b])

    def test_a_key_that_changed_meanwhile_is_not_marked(self):
        self.drift("a", "a is here")
        self.check()
        [old] = self.keys()
        self.drift("a", "a changed")
        self.check()
        code, out, err = self.main("news", "--mark-shown", old)
        self.assertEqual((code, out), (0, "marked 0 shown\n"))
        self.assertEqual([i["summary"] for i in self.news()], ["a changed"])

    def test_a_shown_file_that_does_not_read_is_an_error(self):
        self.check()
        self.state().joinpath(news.FILE).write_text("{not json")
        code, out, err = self.main("news", "--json")
        self.assertEqual((code, out), (2, ""))
        self.assertIn("shown.json: cannot read it", err)

    def test_a_shown_file_of_the_version_before_is_an_error(self):
        self.check()
        self.fleet.write("anvil", ".local/state/fleet/doctor/shown.json",
                         '{"version": 1, "shown": {}}\n')
        code, _, err = self.main("news")
        self.assertEqual(code, 2)
        self.assertIn("version 1, this fleetdoctor reads 2", err)

    def test_the_main_machine_raises_no_notification(self):
        notifier = Notifier(self.fleet)
        self.enterContext(mock.patch.dict(os.environ, notifier.env()))
        self.drift("a", "a is here")
        self.check()
        self.assertEqual(self.main("check", "--scheduled")[0], 1)
        self.assertEqual(self.main("news")[0], 0)
        code, _, err = self.main("news", "--notify")
        self.assertEqual(code, 2)
        self.assertIn("news --notify is for a viewer", err)
        self.assertEqual(notifier.calls(), [])
        self.assertEqual(len(self.news()), 1)


class Notifier:
    """A fake notify-send, first on the PATH of what env() is given to."""

    def __init__(self, fleet):
        self.dir = fleet.root / "notify"
        self.dir.mkdir()
        self.bin = fleet.root / "notify-bin"
        self.bin.mkdir()
        fake = self.bin / "notify-send"
        fake.write_text(NOTIFY_SEND)
        fake.chmod(0o755)

    def env(self):
        return {"PATH": f"{self.bin}{os.pathsep}{os.environ['PATH']}"}

    def calls(self):
        return [p.read_bytes().decode().split("\0")[:-1]
                for p in sorted(self.dir.glob("call.*"))]

    def fail(self, *which):
        self.dir.joinpath("fail").write_text("".join(f"{w}\n" for w in which))

    def between(self, script):
        self.dir.joinpath("between").write_text(script)


class ViewerTest(NewsTest):
    def setUp(self):
        super().setUp()
        self.notifier = Notifier(self.fleet)
        self.viewer_config("bench")

    def viewer_config(self, name, extra=""):
        self.fleet.copy_hosts(name)
        path = self.fleet.write(name, ".config/fleet/doctor/config.toml",
                                'main = "anvil"\n' + extra)
        path.chmod(0o600)

    def view(self, *argv, home="bench"):
        """The viewer's command: (exit code, stdout, stderr)."""
        done = subprocess.run(
            [str(COMMAND), *argv], capture_output=True, text=True, stdin=subprocess.DEVNULL,
            env={**os.environ, "HOME": str(self.fleet.home(home)), **self.notifier.env(),
                 "FD_FAKE_HOSTNAME": home},
            timeout=60)
        return done.returncode, done.stdout, done.stderr

    def news(self, *argv, viewer="bench"):
        """The news --json lists for that viewer, on the main machine."""
        code, out, err = self.main("--from-viewer", viewer, "news", "--json", *argv)
        self.assertEqual(code, 0, err)
        return json.loads(out)["news"]

    def timer(self, home="bench"):
        """One run of the notification timer on that viewer."""
        return self.view("news", "--notify", home=home)

    def said(self, home="bench"):
        return self.fleet.home(home) / ".local" / "state" / "fleet" / "doctor" / notify.SAID


class NotifyTest(ViewerTest):
    def test_each_item_is_one_notification_and_then_shown(self):
        self.drift("a", "a is here")
        self.drift("b", "b <b>bold</b> & more")
        self.check()
        code, out, err = self.timer()
        self.assertEqual(code, 0, err)
        self.assertEqual(self.notifier.calls(), [
            ["--app-name=Fleet doctor", "--", "Fleet doctor",
             "user.news:crate:news-a: a is here"],
            ["--app-name=Fleet doctor", "--", "Fleet doctor",
             "user.news:crate:news-b: b &lt;b&gt;bold&lt;/b&gt; &amp; more"],
        ])
        self.assertIn("notified: user.news:crate:news-a: a is here\n", out)
        self.assertEqual(self.news(), [])
        self.assertEqual(self.timer()[0], 0)
        self.assertEqual(len(self.notifier.calls()), 2)

    def test_a_finding_goes_out_once_on_each_viewer(self):
        self.viewer_config("crate")
        self.drift("a", "a is here")
        self.check()
        self.assertEqual(self.timer("bench")[0], 0)
        self.assertEqual(len(self.notifier.calls()), 1)
        self.assertEqual(self.news(viewer="bench"), [])
        self.assertEqual(len(self.news(viewer="crate")), 1)
        self.assertEqual(self.timer("crate")[0], 0)
        self.assertEqual(len(self.notifier.calls()), 2)
        self.assertEqual(self.news(viewer="crate"), [])
        for home in ("bench", "crate"):
            self.assertEqual(self.timer(home)[0], 0)
        self.assertEqual(len(self.notifier.calls()), 2)

    def test_a_viewer_that_was_off_gets_what_is_still_current(self):
        self.viewer_config("crate")
        self.drift("a", "a is here")
        self.drift("b", "b is here")
        self.check()
        self.assertEqual(self.timer("bench")[0], 0)  # crate is off meanwhile
        self.fleet.path("crate", "news-b").unlink()
        self.check()
        self.assertEqual([i["id"] for i in self.news(viewer="crate")],
                         ["user.news:crate:news-a"])

    def test_gone_and_back_is_news_again_on_each(self):
        self.viewer_config("crate")
        self.drift("a", "a is here")
        self.check()
        for home in ("bench", "crate"):
            self.assertEqual(self.timer(home)[0], 0)
        self.fleet.path("crate", "news-a").unlink()
        self.check()
        self.assertEqual(self.timer("bench")[0], 0)  # one read sees it gone
        self.drift("a", "a is here")
        self.check()
        for home in ("bench", "crate"):
            self.assertEqual(len(self.news(viewer=home)), 1, home)

    def test_more_than_three_are_one_notification(self):
        for name in "abcd":
            self.drift(name, f"{name} is here")
        self.check()
        code, _, err = self.timer()
        self.assertEqual(code, 0, err)
        [call] = self.notifier.calls()
        self.assertEqual(call[:3], ["--app-name=Fleet doctor", "--", "Fleet doctor: 4 new"])
        self.assertEqual(call[3].split("\n"), [f"user.news:crate:news-{n}: {n} is here"
                                               for n in "abcd"])
        self.assertEqual(self.news(), [])

    def test_three_are_three(self):
        for name in "abc":
            self.drift(name, f"{name} is here")
        self.check()
        self.assertEqual(self.timer()[0], 0)
        self.assertEqual([c[2] for c in self.notifier.calls()], ["Fleet doctor"] * 3)

    def test_a_notify_send_that_fails_marks_nothing(self):
        self.drift("a", "a is here")
        self.check()
        self.notifier.fail("all")
        code, _, err = self.timer()
        self.assertEqual(code, 1)
        self.assertIn("notify-send exited 1: Cannot connect to the notification daemon", err)
        self.assertEqual(len(self.news()), 1)
        # The next run raises the same news again.
        self.notifier.fail()
        self.assertEqual(self.timer()[0], 0)
        first, again = self.notifier.calls()
        self.assertEqual(first, again)
        self.assertEqual(self.news(), [])

    def test_only_what_went_out_is_marked(self):
        self.drift("a", "a is here")
        self.drift("b", "b is here")
        self.check()
        self.notifier.fail(2)
        self.assertEqual(self.timer()[0], 1)
        self.assertEqual([i["id"] for i in self.news()], ["user.news:crate:news-b"])

    def test_news_that_arrives_between_the_two_calls_is_not_marked(self):
        self.drift("a", "a is here")
        self.check()
        # While the notification goes out, crate drifts again and the main
        # machine runs.
        self.notifier.between(
            f'echo "b is here" >{self.fleet.path("crate", "news-b")}\n'
            f'HOME={self.fleet.home("anvil")} {COMMAND} check >/dev/null\n')
        code, _, err = self.timer()
        self.assertEqual(code, 0, err)
        self.assertEqual(len(self.notifier.calls()), 1)
        self.assertEqual([i["id"] for i in self.news()], ["user.news:crate:news-b"])
        self.assertEqual(self.timer()[0], 0)
        self.assertEqual(self.notifier.calls()[1][3], "user.news:crate:news-b: b is here")

    def test_the_stale_notice_goes_out_once(self):
        self.check()
        self.make_stale()
        for _ in range(2):
            self.assertEqual(self.timer()[0], 0)
        [call] = self.notifier.calls()
        self.assertRegex(call[3], r"^Fleet doctor hasn't run since \d{4}-\d\d-\d\d \d\d:\d\d\.$")

    def test_no_news_raises_nothing_and_makes_one_call(self):
        self.check()
        calls = len(self.fleet.calls("anvil"))
        code, out, err = self.timer()
        self.assertEqual((code, out), (0, ""), err)
        self.assertEqual(self.notifier.calls(), [])
        self.assertEqual(len(self.fleet.calls("anvil")), calls + 1)


class NotifySettingTest(ViewerTest):
    FLEETWATCH = ".config/omarchy/plugins/io.github.frestina.fleetwatch"

    def test_auto_is_a_notification(self):
        self.drift("a", "a is here")
        self.check()
        self.assertEqual(self.timer()[0], 0)
        self.assertEqual(len(self.notifier.calls()), 1)
        self.assertEqual(self.news(), [])

    def test_auto_is_a_notification_with_fleetwatch_here(self):
        # 019 made it a badge there, for a Fleetwatch section never built.
        self.fleet.mkdir("bench", self.FLEETWATCH)
        self.drift("a", "a is here")
        self.check()
        code, out, err = self.timer()
        self.assertEqual(code, 0, err)
        self.assertIn("notified: ", out)
        self.assertEqual(len(self.notifier.calls()), 1)
        self.assertEqual(self.news(), [])  # marked shown

    def test_badge_raises_nothing_and_both_raises_them(self):
        self.drift("a", "a is here")
        self.check()
        self.write_config('notify = "badge"\n')
        self.assertEqual(self.timer()[0], 0)
        self.assertEqual(self.notifier.calls(), [])
        self.write_config('notify = "both"\n')
        self.assertEqual(self.timer()[0], 0)
        self.assertEqual(len(self.notifier.calls()), 1)
        self.assertEqual(self.news(), [])

    def test_how_resolves_auto(self):
        self.assertEqual(notify.how("auto"), "notification")
        for setting in ("badge", "notification", "both"):
            self.assertEqual(notify.how(setting), setting)


class Clock:
    """Stands in for notify.clocks: one boot of the viewer, with the seconds
    it has been awake and asleep, or no clocks to read (unreadable)."""

    def __init__(self):
        self.now = notify.Clocks("2f6c1b9e-5d0a-4c3e-9b7a-0d1e2f3a4b5c", 1000.0, 0.0)
        self.unreadable = False

    def __call__(self):
        return None if self.unreadable else self.now

    def wait(self, seconds):
        """Awake for this long."""
        self.now = dataclasses.replace(self.now, awake=self.now.awake + seconds)

    def sleep(self, seconds):
        """Suspended for this long: boot time grows, awake time does not."""
        self.now = dataclasses.replace(self.now, asleep=self.now.asleep + seconds)

    def reboot(self):
        self.now = notify.Clocks("7a8b9c0d-1e2f-4a3b-8c4d-5e6f7a8b9c0d", 20.0, 0.0)


class UnreachableTest(ViewerTest):
    """The main machine cannot be reached: said once it has stayed so for
    5 minutes of the viewer being awake (ticket 063). The timer runs in this
    process, so the clock it reads is a Clock."""

    HELD = ("cannot reach anvil: ssh: connect to host anvil port 22: No route to host; "
            "says so if it still cannot in 5 minutes")
    NOTIFIED = "notified: cannot reach anvil: ssh: connect to host anvil port 22: No route to host"

    def setUp(self):
        super().setUp()
        self.clock = Clock()

    def timer(self, home="bench"):
        env = {"HOME": str(self.fleet.home(home)), **self.notifier.env()}
        with mock.patch.dict(os.environ, env), mock.patch.object(notify, "clocks", self.clock), \
                mock.patch.object(socket, "gethostname", return_value=home):
            return self.main("news", "--notify")

    def cannot_reach(self):
        return [c for c in self.notifier.calls() if c[2] == "Fleet doctor: cannot reach anvil"]

    def note(self):
        return notify.read_note(self.said())

    def assertHeld(self, run):
        code, out, err = run
        self.assertEqual(code, 1, err)
        self.assertIn(self.HELD, err)
        self.assertNotIn("notified", out)

    def test_the_first_run_holds_it_back(self):
        self.check()
        self.fleet.unreachable("anvil")
        self.assertHeld(self.timer())
        self.assertEqual(self.notifier.calls(), [])
        note = self.note()
        self.assertEqual((note.said, note.since), (None, self.clock.now))
        self.assertTrue(note.since_at)

    def test_once_per_outage(self):
        self.check()
        self.fleet.unreachable("anvil")
        self.assertHeld(self.timer())
        self.clock.wait(300)
        code, out, err = self.timer()
        self.assertEqual(code, 1, err)
        [call] = self.notifier.calls()
        self.assertEqual(call[:3], ["--app-name=Fleet doctor", "--",
                                    "Fleet doctor: cannot reach anvil"])
        self.assertIn("No route to host", call[3])
        self.assertEqual(out, self.NOTIFIED + "\n")
        self.assertEqual(self.note().said, notify.UNREACHABLE)
        for _ in range(2):
            self.clock.wait(600)
            code, out, err = self.timer()
            self.assertEqual((code, out), (1, ""))
            self.assertIn("cannot reach anvil, said so already", err)
        self.assertEqual(len(self.notifier.calls()), 1)

        # It answers: the note goes. Then it goes away again: said again,
        # 5 minutes on.
        self.fleet.back("anvil")
        self.assertEqual(self.timer()[0], 0)
        self.assertFalse(self.said().exists())
        self.fleet.unreachable("anvil")
        self.assertHeld(self.timer())
        self.clock.wait(300)
        self.assertEqual(self.timer()[0], 1)
        self.assertEqual(len(self.cannot_reach()), 2)

    def test_under_5_minutes_raises_nothing(self):
        self.fleet.unreachable("anvil")
        self.assertHeld(self.timer())
        self.clock.wait(299)
        self.assertHeld(self.timer())
        self.assertEqual(self.notifier.calls(), [])
        self.clock.wait(1)
        self.assertIn(self.NOTIFIED, self.timer()[1])
        self.assertEqual(len(self.cannot_reach()), 1)

    def test_a_sleep_makes_the_next_run_the_first(self):
        self.fleet.unreachable("anvil")
        self.assertHeld(self.timer())
        self.clock.wait(600)
        self.clock.sleep(3600)
        self.assertHeld(self.timer())
        self.assertEqual(self.note().since, self.clock.now)
        self.clock.wait(300)
        self.assertIn(self.NOTIFIED, self.timer()[1])
        self.assertEqual(len(self.cannot_reach()), 1)

    def test_a_second_of_rounding_is_not_a_sleep(self):
        self.fleet.unreachable("anvil")
        self.assertHeld(self.timer())
        self.clock.wait(300)
        self.clock.sleep(1)
        self.assertIn(self.NOTIFIED, self.timer()[1])

    def test_a_reboot_makes_the_next_run_the_first(self):
        self.fleet.unreachable("anvil")
        self.assertHeld(self.timer())
        self.clock.reboot()
        self.clock.wait(600)
        self.assertHeld(self.timer())
        self.assertEqual(self.note().since, self.clock.now)
        self.clock.wait(300)
        self.assertIn(self.NOTIFIED, self.timer()[1])

    def test_clocks_that_do_not_read_say_it_at_once(self):
        # Held back on every run, it would never be said (rule 1).
        self.check()
        self.fleet.unreachable("anvil")
        self.clock.unreadable = True
        code, out, err = self.timer()
        self.assertEqual(code, 1, err)
        self.assertEqual(out, self.NOTIFIED + " (this machine's clocks do not read, so it is "
                         "said without waiting)\n")
        self.assertNotIn("says so if", err)
        self.assertEqual(len(self.cannot_reach()), 1)
        self.assertEqual(self.note().said, notify.UNREACHABLE)
        self.clock.wait(600)
        code, out, err = self.timer()
        self.assertEqual((code, out), (1, ""))
        self.assertIn("cannot reach anvil, said so already", err)
        self.assertEqual(len(self.cannot_reach()), 1)

    def test_clocks_that_stop_reading_mid_outage_say_it_at_once(self):
        self.fleet.unreachable("anvil")
        self.assertHeld(self.timer())
        self.clock.unreadable = True
        self.assertIn("clocks do not read", self.timer()[1])
        self.assertEqual(len(self.cannot_reach()), 1)

    def test_news_after_a_held_back_run_ends_the_outage(self):
        self.check()
        self.fleet.unreachable("anvil")
        self.assertHeld(self.timer())
        self.fleet.back("anvil")
        self.clock.wait(300)
        self.assertEqual(self.timer()[0], 0)
        self.assertFalse(self.said().exists())
        self.assertEqual(self.cannot_reach(), [])
        # A new outage counts from its own start.
        self.fleet.unreachable("anvil")
        self.assertHeld(self.timer())
        self.assertEqual(self.cannot_reach(), [])

    def test_an_offline_run_leaves_the_start(self):
        self.fleet.unreachable("anvil")
        self.assertHeld(self.timer())
        before = self.said().read_text()
        self.clock.wait(150)
        self.fleet.offline("ssh: connect to host anvil port 22: Network is unreachable")
        self.assertIn("this machine is offline", self.timer()[2])
        self.assertEqual(self.said().read_text(), before)
        self.fleet.online()
        self.clock.wait(150)
        self.assertIn(self.NOTIFIED, self.timer()[1])
        self.assertEqual(len(self.cannot_reach()), 1)

    def test_a_notification_that_did_not_go_out_is_tried_again(self):
        self.fleet.unreachable("anvil")
        self.assertHeld(self.timer())
        self.clock.wait(300)
        self.notifier.fail(1)
        code, out, err = self.timer()
        self.assertEqual((code, out), (1, ""))
        # The journal says it did not go out, not that it was said.
        self.assertIn("cannot reach anvil: ssh: connect to host anvil port 22: No route to "
                      "host; the notification did not go out, so it is tried again at the "
                      "next run", err)
        self.assertNotIn("said so already", err)
        self.assertIsNone(self.note().said)
        code, out, err = self.timer()
        self.assertEqual(code, 1)
        self.assertIn(self.NOTIFIED, out)
        self.assertNotIn("did not go out", err)
        self.assertEqual(self.note().said, notify.UNREACHABLE)
        self.assertEqual(len(self.cannot_reach()), 2)
        self.assertIn("cannot reach anvil, said so already", self.timer()[2])

    def test_nothing_is_said_while_this_machine_is_offline(self):
        self.check()
        for error in ("ssh: connect to host anvil port 22: Network is unreachable",
                      "ssh: Could not resolve hostname anvil: Temporary failure in name "
                      "resolution"):
            self.fleet.offline(error)
            code, _, err = self.timer()
            self.assertEqual(code, 1, err)
            self.assertIn("cannot reach anvil, this machine is offline", err)
        self.assertEqual(self.notifier.calls(), [])
        self.assertFalse(self.said().exists())

        # The command itself still never reads as clean.
        code, out, err = self.view()
        self.assertEqual((code, out), (2, ""))
        self.assertIn("cannot reach the main machine, anvil", err)

        self.fleet.online()
        self.assertEqual(self.timer()[0], 0)

    def test_an_outage_said_before_going_offline_is_not_said_again(self):
        self.check()
        self.fleet.unreachable("anvil")
        self.assertHeld(self.timer())
        self.clock.wait(300)
        self.assertEqual(self.timer()[0], 1)
        self.fleet.offline("ssh: connect to host anvil port 22: Network is unreachable")
        self.assertEqual(self.timer()[0], 1)
        self.assertTrue(self.said().exists())
        self.fleet.online()
        self.assertEqual(self.timer()[0], 1)
        self.assertEqual(len(self.cannot_reach()), 1)

    def test_unreachable_then_no_news_is_said_once_each(self):
        self.check()
        self.fleet.unreachable("anvil")
        self.assertHeld(self.timer())
        self.clock.wait(300)
        for _ in range(2):
            self.assertEqual(self.timer()[0], 1)
        self.fleet.back("anvil")
        self.fleet.path("anvil", ".local/bin/fleetdoctor").unlink()
        for _ in range(2):
            self.assertEqual(self.timer()[0], 2)
        self.assertEqual([c[2] for c in self.notifier.calls()],
                         ["Fleet doctor: cannot reach anvil", "Fleet doctor: no news from anvil"])

        # News that reads removes the note: the next outage is said again.
        self.fleet.link("anvil", ".local/bin/fleetdoctor", COMMAND)
        self.assertEqual(self.timer()[0], 0)
        self.assertFalse(self.said().exists())
        self.fleet.unreachable("anvil")
        self.assertHeld(self.timer())
        self.clock.wait(300)
        self.assertEqual(self.timer()[0], 1)
        self.assertEqual(len(self.cannot_reach()), 2)

    def test_no_news_said_then_an_outage(self):
        self.check()
        self.fleet.path("anvil", ".local/bin/fleetdoctor").unlink()
        self.assertEqual(self.timer()[0], 2)
        self.fleet.unreachable("anvil")
        self.assertHeld(self.timer())
        note = self.note()
        self.assertEqual((note.said, note.since), (notify.NO_NEWS, self.clock.now))
        # The main machine answers, still without news: not said again.
        self.fleet.back("anvil")
        code, out, _ = self.timer()
        self.assertEqual((code, out), (2, ""))
        self.assertEqual(self.note().said, notify.NO_NEWS)
        self.assertEqual([c[2] for c in self.notifier.calls()],
                         ["Fleet doctor: no news from anvil"])
        # Gone again, 5 minutes of being awake after the outage began.
        self.fleet.unreachable("anvil")
        self.clock.wait(300)
        self.assertIn(self.NOTIFIED, self.timer()[1])
        self.assertEqual([c[2] for c in self.notifier.calls()],
                         ["Fleet doctor: no news from anvil", "Fleet doctor: cannot reach anvil"])

    def test_the_real_command_and_clocks_hold_it_back(self):
        self.fleet.unreachable("anvil")
        code, out, err = self.view("news", "--notify")
        self.assertHeld((code, out, err))
        here = notify.clocks()
        if here is not None:
            self.assertEqual(self.note().since.boot, here.boot)
            self.assertLessEqual(self.note().since.awake, here.awake)


class NoteTest(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp(prefix="fleetdoctor-test-"))
        self.addCleanup(shutil.rmtree, self.dir)
        self.path = self.dir / "state" / notify.SAID

    def test_it_reads_back_what_was_written(self):
        since = notify.Clocks("2f6c1b9e-5d0a-4c3e-9b7a-0d1e2f3a4b5c", 1234.5678, 0.25)
        for note in (notify.Note(notify.NO_NEWS, "2026-12-01T12:19:00Z"),
                     notify.Note(since=since, since_at="2026-12-01T12:20:00Z"),
                     notify.Note(notify.NO_NEWS, "2026-12-01T12:19:00Z", since,
                                 "2026-12-01T12:20:00Z")):
            notify.write_note(self.path, note)
            self.assertEqual(notify.read_note(self.path), note)
        notify.write_note(self.path, notify.Note())
        self.assertFalse(self.path.exists())
        self.assertEqual(notify.read_note(self.path), notify.Note())

    def test_a_note_from_before_reads(self):
        self.path.parent.mkdir()
        self.path.write_text("unreachable\n2026-12-01T12:19:00Z\n")
        self.assertEqual(notify.read_note(self.path),
                         notify.Note(notify.UNREACHABLE, "2026-12-01T12:19:00Z"))

    def test_a_note_that_does_not_read_is_no_note(self):
        self.path.parent.mkdir()
        for text in ("cannot reach\n", "unreachable\n", "unreachable\nyesterday\n",
                     "outage 2f6c b c 2026-12-01T12:20:00Z\n",
                     "outage 2f6c 1 nan 2026-12-01T12:20:00Z\n",
                     "outage 2f6c 1 2\n", "outage $(x) 1 2 2026-12-01T12:20:00Z\n",
                     "no news\n2026-12-01T12:19:00Z\nsomething else\n",
                     "outage 2f6c 1 2 2026-12-01T12:20:00Z\nmore\n"):
            self.path.write_text(text)
            self.assertEqual(notify.read_note(self.path), notify.Note(), text)
        self.path.write_bytes(b"\xff\xfe")
        self.assertEqual(notify.read_note(self.path), notify.Note())


class NoNewsTest(ViewerTest):
    """The main machine answers, but without news: said once, exit 2."""

    def no_news(self):
        return [c for c in self.notifier.calls() if c[2] == "Fleet doctor: no news from anvil"]

    def assertSaidOnce(self, *said):
        for n in range(2):
            code, out, err = self.timer()
            self.assertEqual(code, 2, err)
            for text in said:
                self.assertIn(html.unescape(text), err)
            if n == 0:
                # The journal line, once, naming the main machine once.
                [line] = out.splitlines()
                self.assertTrue(line.startswith("notified: no news from anvil: "), line)
                self.assertEqual(line.count("no news from"), 1, line)
                for text in said:
                    self.assertIn(html.unescape(text), line)
            else:
                self.assertEqual(out, "")
        [call] = self.no_news()
        self.assertEqual(call[:2], ["--app-name=Fleet doctor", "--"])
        for text in said:
            self.assertIn(text, call[3])
        self.assertEqual(len(self.notifier.calls()), 1)
        self.assertTrue(self.said().exists())

    def fake_main(self, script):
        """main_command on the viewer names this script on the main machine."""
        self.fleet.write("anvil", "fake-fd", "#!/usr/bin/env bash\n" + script, mode=0o755)
        self.viewer_config("bench", 'main_command = "~/fake-fd"\n')

    def test_an_error_there(self):
        self.check()
        self.fleet.write("anvil", ".local/state/fleet/doctor/shown.json", "{not json")
        self.assertSaidOnce("shown.json: cannot read it")

    def test_no_fleetdoctor_at_main_command(self):
        self.check()
        self.fleet.path("anvil", ".local/bin/fleetdoctor").unlink()
        self.assertSaidOnce("fleetdoctor did not run on anvil", "exited 127")

    def test_news_that_does_not_read(self):
        self.fake_main("echo 'not json'\n")
        self.assertSaidOnce("the news from anvil does not read")

    def test_markup_in_the_error_is_escaped(self):
        self.fake_main("echo '<b>broken</b> & more' >&2; exit 2\n")
        self.assertSaidOnce("&lt;b&gt;broken&lt;/b&gt; &amp; more")

    def test_no_answer_in_time(self):
        self.fake_main("sleep 2\n")
        env = {"HOME": str(self.fleet.home("bench")), **self.notifier.env()}
        with mock.patch.dict(os.environ, env), mock.patch.object(viewer, "_ASK_TIMEOUT", 0.3):
            for _ in range(2):
                code, _, err = self.main("news", "--notify")
                self.assertEqual(code, 2)
                self.assertIn("the main machine, anvil, gave no answer in 0.3s", err)
        [call] = self.no_news()
        self.assertIn("gave no answer in 0.3s", call[3])

    def test_one_that_did_not_go_out_is_tried_again(self):
        self.check()
        self.fleet.path("anvil", ".local/bin/fleetdoctor").unlink()
        self.notifier.fail(1)
        self.assertEqual(self.timer()[0], 2)
        self.assertFalse(self.said().exists())
        self.assertEqual(self.timer()[0], 2)
        self.assertTrue(self.said().exists())
        self.assertEqual(len(self.no_news()), 2)
        self.assertEqual(self.timer()[0], 2)
        self.assertEqual(len(self.no_news()), 2)

    def test_a_call_that_cannot_be_made_from_here_is_not_no_news(self):
        self.check()
        env = {"HOME": str(self.fleet.home("bench")), **self.notifier.env()}
        with mock.patch.dict(os.environ, env), \
                mock.patch.object(viewer.key, "_MAX_COMMAND", 10):
            code, _, err = self.main("news", "--notify")
        self.assertEqual(code, 2)
        self.assertIn("the command does not fit in one call", err)
        self.assertEqual(self.notifier.calls(), [])
        self.assertFalse(self.said().exists())


class BatchesTest(unittest.TestCase):
    def test_keys_split_into_calls_in_order(self):
        keys = [f"finding sha256:{n} user.x:crate:k{n}" for n in range(10)]
        size = len(shlex.quote(keys[0])) + 1  # as each travels
        with mock.patch.object(notify, "_MARK_BYTES", 3 * size):
            batches = list(notify._batches(keys))
        self.assertEqual([len(b) for b in batches], [3, 3, 3, 1])
        self.assertEqual([k for b in batches for k in b], keys)

    def test_a_key_over_the_limit_goes_alone(self):
        keys = ["finding a x", "finding " + "b" * 100, "finding c y"]
        with mock.patch.object(notify, "_MARK_BYTES", 30):
            self.assertEqual(list(notify._batches(keys)), [[k] for k in keys])
        self.assertEqual(list(notify._batches([])), [])


class NotifyTimerTest(ViewerTest):
    """The notification timer on a viewer, with a fake systemd."""

    def setUp(self):
        super().setUp()
        self.systemd = FakeSystemd(self.fleet)
        self.enterContext(self.systemd.patch)
        self.units = self.fleet.home("bench") / ".config" / "systemd" / "user"

    def on_viewer(self, *argv, home="bench"):
        """The command in this process, on that machine. The fake systemctl
        reads XDG_CONFIG_HOME."""
        with mock.patch.dict(os.environ, {
                "HOME": str(self.fleet.home(home)),
                "XDG_CONFIG_HOME": str(self.fleet.home(home) / ".config")}):
            return self.main(*argv)

    def test_install_writes_the_notification_timer(self):
        code, out, err = self.on_viewer("timers", "install", "--notify")
        self.assertEqual(code, 0, err)
        self.assertEqual({p.name for p in self.units.iterdir()},
                         {"fleetdoctor-notify.service", "fleetdoctor-notify.timer"})
        self.assertEqual(self.systemd.calls("systemctl"), [
            "--user daemon-reload", "--user enable --now fleetdoctor-notify.timer"])
        self.assertIn("installed fleetdoctor-notify.timer: the notification timer, "
                      "fleetdoctor news --notify", out)
        self.assertNotIn("linger", out)
        self.assertEqual(self.systemd.calls("loginctl"), [])

        [t] = timers.NOTIFY
        self.assertIn("\n[Timer]\nOnCalendar=*:03/10\n", (self.units / t.timer).read_text())
        lines = service((self.units / t.service).read_text())
        self.assertEqual(values(lines, "ExecStart")[0].split()[-2:], ["news", "--notify"])
        self.assertEqual(values(lines, "SuccessExitStatus"), ["1"])
        self.assertEqual(values(lines, "Nice"), ["10"])

        code, out, _ = self.on_viewer("timers", "status", "--notify")
        self.assertEqual(code, 0, out)
        self.assertEqual(out, "fleetdoctor-notify.timer (the notification timer): "
                         "installed, enabled, active\n")

        code, out, _ = self.on_viewer("timers", "remove", "--notify")
        self.assertEqual(code, 0)
        self.assertFalse(self.units.joinpath(t.timer).exists())
        self.assertNotIn("linger", out)
        self.assertEqual(self.on_viewer("timers", "status", "--notify")[0], 1)

    def test_the_service_runs_the_timer(self):
        self.drift("a", "a is here")
        self.check()
        self.assertEqual(self.on_viewer("timers", "install", "--notify")[0], 0)
        [t] = timers.NOTIFY
        lines = service((self.units / t.service).read_text())
        argv = values(lines, "ExecStart")[0].split()
        env = dict(v.split("=", 1) for v in values(lines, "Environment"))
        done = subprocess.run(argv, capture_output=True, text=True, timeout=60,
                              env={**os.environ, **self.notifier.env(), **env})
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(len(self.notifier.calls()), 1)

    def test_not_on_the_main_machine(self):
        code, _, err = self.on_viewer("timers", "install", "--notify", home="anvil")
        self.assertEqual(code, 2)
        self.assertIn("the notification timer is for a viewer", err)
        self.assertEqual(self.systemd.calls("systemctl"), [])


class StandInTest(ViewerTest):
    def test_without_a_fake_it_reaches_only_the_stand_in(self):
        self.drift("a", "a is here")
        self.check()
        self.notifier.bin.joinpath("notify-send").unlink()
        code, _, err = self.timer()
        self.assertEqual(code, 1)
        self.assertIn("a test reached the real notify-send", err)
        self.assertEqual(len(self.news()), 1)

    def test_it_is_the_stand_in(self):
        self.assertEqual(shutil.which("notify-send"), str(BIN / "notify-send"))
