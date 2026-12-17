"""The show, check and edit commands, and the --json contract (ticket 005).

The golden file tests/golden/show.json holds the --json output for a fleet
with every machine state, times replaced by <time>. After a deliberate
change to the output, write it again with:

    FD_UPDATE_GOLDEN=1 ./tests/run
"""

import contextlib
import dataclasses
import datetime
import io
import json
import os
import re
import subprocess
from pathlib import Path
from unittest import mock

from fleetdoctor import cli, diff, fix, news, results, show
from fleetdoctor.checks import Check, shown
from fleetdoctor.checks import user as user_check
from fleetdoctor.config import Check as Rule
from fleetdoctor.findings import Finding, Fix, Judgement, compare
from fleetdoctor.results import MachineResult, Results
from tests.fleet import FleetTest

ROOT = Path(__file__).resolve().parent.parent
COMMAND = ROOT / "bin" / "fleetdoctor"
GOLDEN = Path(__file__).resolve().parent / "golden" / "show.json"
TIME = re.compile(r'"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ"')
# Every control character but the line breaks the text output is made of.
CONTROL = re.compile(r"[\x00-\x09\x0b-\x1f\x7f-\x9f]")

CONFIG = """\
[[approve]]
fix = "file.copy"
machines = ["bench"]
"""


def nothing(facts):
    return Judgement()


def value_check():
    """Prints ~/value; machines are compared with each other, fix file.copy
    from the reference's first machine, as its source says."""
    def judge(facts):
        sources = {}

        def fix(machine, value, ref):
            sources[machine] = ref.machines[0]
            return Fix("file.copy", "normal", f"copy ~/value from {ref.machines[0]}")

        verdict = compare("value", "~/value", {m: lines[0] for m, lines in facts.items()},
                          fix=fix)
        verdict.findings[:] = [
            dataclasses.replace(f, facts={**f.facts, "source": sources[f.machine]})
            if f.machine in sources else f
            for f in verdict.findings]
        return verdict
    return Check("value", "cat ~/value", judge=judge)


class CommandTest(FleetTest):
    names = ("anvil", "bench", "crate", "dock")

    def setUp(self):
        super().setUp()
        self.config_dir = self.fleet.root / "config"
        self.state = self.fleet.root / "state" / "fleet" / "doctor"
        self.enterContext(mock.patch.dict(os.environ, {
            "XDG_CONFIG_HOME": str(self.config_dir),
            "XDG_STATE_HOME": str(self.state.parent.parent),
        }))
        self.write_config()
        for name in self.names:
            self.fleet.write(name, "value", "same\n")
        self.checks = [value_check()]
        self.enterContext(mock.patch("fleetdoctor.checks.for_config",
                                     lambda cfg: self.checks))

    def write_config(self, names=None, text=None):
        """The config, and a hosts file listing names (every machine by default)."""
        names = self.names if names is None else names
        hosts = self.config_dir / "fleet" / "hosts"
        hosts.parent.mkdir(parents=True, exist_ok=True)
        hosts.write_text("".join(f"{n} {'local' if n == 'anvil' else n}\n" for n in names))
        path = self.config_dir / "fleet" / "doctor" / "config.toml"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(CONFIG if text is None else text)
        path.chmod(0o600)
        return path

    def main(self, *argv):
        """(exit code, stdout, stderr) of the command, run in this process."""
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = cli.main(list(argv))
        return code, out.getvalue(), err.getvalue()

    def json(self, *argv):
        code, out, err = self.main(*argv, "--json")
        return code, json.loads(out)

    def stored(self):
        return results.load(self.state / results.FILE)


class JsonContractTest(CommandTest):
    names = ("anvil", "bench", "crate", "dock", "edge")

    def test_golden(self):
        # anvil clean, bench drift, crate unknown, dock unreachable after a
        # first run reached it, edge added to the config since.
        self.write_config(self.names[:4])
        self.checks.append(Check("broken", "echo half; echo 'no such thing' >&2; exit 3",
                                 machines=("crate",), judge=nothing))
        self.fleet.write("bench", "value", "other\n")
        self.assertEqual(self.main("check")[0], 1)
        self.fleet.unreachable("dock")
        self.write_config()
        code, out, err = self.main("check", "anvil", "bench", "crate", "dock", "--json")
        self.assertEqual(code, 1, err)
        got = TIME.sub('"<time>"', out)
        if os.environ.get("FD_UPDATE_GOLDEN"):
            GOLDEN.parent.mkdir(exist_ok=True)
            GOLDEN.write_text(got)
        self.assertEqual(got, GOLDEN.read_text())

        # The same results, shown without running.
        code, again, _ = self.main("--json")
        self.assertEqual(code, 1)
        self.assertEqual(TIME.sub('"<time>"', again), got)

    def test_exactly_the_spec_fields(self):
        self.fleet.write("bench", "value", "other\n")
        _, data = self.json("check")
        self.assertEqual(list(data), ["schema", "generated_at", "stale", "last_full_run",
                                      "machines", "findings", "unknowns"])
        self.assertEqual(data["schema"], 1)
        self.assertEqual(list(data["machines"][0]),
                         ["name", "state", "last_checked", "error"])
        [f] = data["findings"]
        self.assertEqual(list(f), ["id", "check", "machine", "machines", "subject",
                                   "summary", "state", "first_seen", "fingerprint", "fix",
                                   "alternatives"])
        self.assertEqual(list(f["fix"]), ["kind", "class", "approved", "description"])
        self.assertEqual(f["alternatives"], [])

    def test_a_finding_on_one_machine_names_only_it(self):
        self.fleet.write("bench", "value", "other\n")
        _, data = self.json("check")
        [f] = data["findings"]
        self.assertEqual((f["machine"], f["machines"]), ("bench", ["bench"]))

    def test_a_finding_across_machines_names_them_all(self):
        # Three machines, three values of a compare-form user check: no
        # majority, so one finding across machines lists the groups.
        self.write_config(("anvil", "bench", "crate"))
        self.checks[:] = [user_check.check(Rule("tool version", "cat ~/tool",
                                                ("anvil", "bench", "crate"),
                                                compare=True))]
        for machine, version in (("anvil", "1.2"), ("bench", "1.3"), ("crate", "1.1")):
            self.fleet.write(machine, "tool", f"{version}\n")
        code, data = self.json("check")
        self.assertEqual(code, 1)
        [f] = data["findings"]
        self.assertEqual(f["machine"], "*")
        self.assertEqual(f["machines"], ["anvil", "bench", "crate"])
        # In the order of the groups the summary lists.
        listed = re.search(r"\((.*)\)$", f["summary"])[1]
        self.assertEqual([g.split(": ")[0] for g in listed.split("; ")], f["machines"])
        # The same from the stored results, as a later show reads them.
        self.assertEqual(self.json()[1]["findings"][0]["machines"], f["machines"])

    def test_json_before_or_after_the_command(self):
        self.assertEqual(self.json("check")[0], 0)
        code, out, _ = self.main("--json", "check")
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(out)["schema"], 1)

    def test_json_with_a_command_that_has_none_runs_nothing(self):
        self.fleet.write("bench", "value", "other\n")
        self.main("check")
        [fid] = [f["id"] for f in self.json()[1]["findings"]]
        before = (self.config_dir / "fleet" / "doctor" / "config.toml").read_bytes()
        calls = len(self.fleet.calls())
        refused = mock.Mock(side_effect=AssertionError("ran"))
        for argv, command in ((["fix", fid], "fix"), (["leave", fid], "leave"),
                              (["timers"], "timers"), (["timers", "install"], "timers")):
            with self.subTest(argv=argv), \
                    mock.patch("sys.stdin", io.StringIO("y\n")), \
                    mock.patch.multiple("fleetdoctor.timers", status=refused,
                                        install=refused, remove=refused):
                code, out, err = self.main("--json", *argv)
                self.assertEqual((code, out), (2, ""))
                self.assertEqual(err, "fleetdoctor: --json works with the results, "
                                 f"check and news, not with {command}\n")
        self.assertEqual(len(self.fleet.calls()), calls)
        self.assertEqual(self.fleet.path("bench", "value").read_text(), "other\n")
        self.assertEqual((self.config_dir / "fleet" / "doctor" / "config.toml").read_bytes(),
                         before)
        self.assertFalse((self.state / fix.LOG).exists())
        # The commands that print results take it as before.
        for argv in (["--json"], ["--json", "check"], ["check", "--json"],
                     ["--json", "news"], ["news", "--json"]):
            with self.subTest(argv=argv):
                code, out, err = self.main(*argv)
                self.assertIn(code, (0, 1), err)
                self.assertEqual(json.loads(out)["schema"], 1)


class ExitCodeTest(CommandTest):
    def test_clean(self):
        code, out, err = self.main("check")
        self.assertEqual(code, 0, err)
        self.assertEqual(out, "anvil  clean\nbench  clean\ncrate  clean\ndock   clean\n")
        self.assertEqual(self.main()[0], 0)

    def test_drift(self):
        self.fleet.write("bench", "value", "other\n")
        code, out, _ = self.main("check")
        self.assertEqual(code, 1)
        self.assertIn(
            "bench  drift\n"
            "  value:bench:~/value\n"
            "    ~/value is other here and same on anvil, crate, dock\n"
            "    fix: copy ~/value from anvil (file.copy, normal, approved)\n", out)

    def test_drift_across_machines(self):
        self.write_config(("anvil", "bench", "crate"))
        self.fleet.write("bench", "value", "b\n")
        self.fleet.write("crate", "value", "c\n")
        code, out, _ = self.main("check")
        self.assertEqual(code, 1)
        self.assertIn("across anvil, bench, crate\n  value:*:~/value\n", out)

    def test_unknown(self):
        self.checks.append(Check("broken", "exit 3", machines=("crate",), judge=nothing))
        code, out, _ = self.main("check")
        self.assertEqual(code, 1)
        self.assertIn("crate  unknown\n  unknown broken: exit 3\n", out)

    def test_a_check_that_times_out_or_prints_nothing_is_unknown(self):
        # Scenario 6: the machine reads unknown, never clean.
        for check, why in (
            (Check("slow", "echo partial; sleep 30", timeout=1, judge=nothing),
             "timed out after 1s"),
            (Check("silent", "true", judge=nothing), "printed nothing"),
        ):
            with self.subTest(why=why):
                self.checks[:] = [value_check(),
                                  dataclasses.replace(check, machines=("crate",))]
                code, out, _ = self.main("check")
                self.assertEqual(code, 1)
                self.assertIn(f"crate  unknown\n  unknown {check.id}: {why}\n", out)
                code, data = self.json()
                self.assertEqual(code, 1)
                self.assertEqual({m["name"]: m["state"] for m in data["machines"]},
                                 {"anvil": "clean", "bench": "clean", "crate": "unknown",
                                  "dock": "clean"})

    def test_unreachable(self):
        self.main("check")
        last = self.stored().machines["dock"].last_checked
        self.fleet.unreachable("dock")
        code, out, _ = self.main("check")
        self.assertEqual(code, 1)
        when = last.astimezone().strftime("%Y-%m-%d %H:%M")
        self.assertIn(f"dock   unreachable, last checked {when}\n"
                      "  ssh: connect to host dock port 22: No route to host\n", out)

    def test_never_reached(self):
        self.fleet.unreachable("dock")
        code, out, _ = self.main("check")
        self.assertEqual(code, 1)
        self.assertIn("dock   unreachable, last checked never\n", out)

    def test_busy(self):
        self.main("check")
        r = self.stored()
        busy = "busy: another run or fix held the machine past the 60s deadline"
        r.machines["dock"] = MachineResult("unknown", r.machines["dock"].last_checked,
                                           busy, r.machines["dock"].facts, {"value": busy})
        results.save(r, self.state / results.FILE)
        code, out, _ = self.main()
        self.assertEqual(code, 1)
        # The reason once, not again for every check.
        self.assertIn(f"dock   unknown\n  {busy}\n", out)
        self.assertEqual(out.count(busy), 1)

    def test_stale(self):
        self.main("check")
        r = self.stored()
        r.last_full_run -= datetime.timedelta(hours=3)
        results.save(r, self.state / results.FILE)
        code, out, _ = self.main()
        self.assertEqual(code, 1)
        when = r.last_full_run.astimezone().strftime("%Y-%m-%d %H:%M")
        self.assertTrue(out.startswith(f"Fleet doctor hasn't run since {when}.\n\n"
                                       "anvil  clean\n"), out)
        code, data = self.json()
        self.assertEqual(code, 1)
        self.assertIs(data["stale"], True)

    def test_a_run_for_some_machines_is_not_a_full_run(self):
        code, out, _ = self.main("check", "bench")
        self.assertEqual(code, 1)
        self.assertTrue(out.startswith("Fleet doctor hasn't made a full run yet.\n"))
        _, data = self.json()
        self.assertIsNone(data["last_full_run"])
        self.assertIs(data["stale"], True)
        self.main("check")
        _, data = self.json()
        self.assertEqual(data["last_full_run"], results.stamp(self.stored().last_full_run))

    def test_errors(self):
        code, out, err = self.main("check", "bench", "nowhere")
        self.assertEqual((code, out), (2, ""))
        self.assertIn("not a machine Fleet doctor checks: nowhere", err)
        self.assertEqual(self.fleet.calls(), [])
        self.assertFalse((self.state / results.FILE).exists())

        (self.state / results.FILE).parent.mkdir(parents=True)
        (self.state / results.FILE).write_text("{not json")
        code, out, err = self.main()
        self.assertEqual((code, out), (2, ""))
        self.assertIn("run fleetdoctor check to write it again", err)

        self.write_config(text="[machines]\nanvil = {}\n")
        code, out, err = self.main("--json")
        self.assertEqual((code, out), (2, ""))
        self.assertIn("machines: is gone", err)

        # A viewer whose main machine has no fleetdoctor (ticket 018).
        self.write_config(text='main = "anvil"\n')
        code, out, err = self.main()
        self.assertEqual((code, out), (2, ""))
        self.assertIn("fleetdoctor did not run on anvil", err)

        (self.config_dir / "fleet" / "doctor" / "config.toml").unlink()
        code, out, err = self.main()
        self.assertEqual((code, out), (2, ""))
        self.assertIn("run fleetdoctor init", err)

    def test_a_run_snippet_over_the_limit_is_an_error(self):
        path = self.write_config()
        path.write_text(path.read_text()
                        + f'[[check]]\nname = "huge"\nrun = "{"#" * 70_000}"\n')
        code, out, err = self.main("check", "--json")
        self.assertEqual((code, out), (2, ""))
        self.assertIn("check 'huge' is 70000 bytes, over the limit", err)
        self.assertEqual(self.fleet.calls(), [])

    def test_an_unexpected_error_is_exit_2_and_never_drift(self):
        with mock.patch("fleetdoctor.run.run", side_effect=ValueError("broke")):
            code, out, err = self.main("check", "--json")
        self.assertEqual((code, out), (2, ""))
        self.assertEqual(err, "fleetdoctor: internal error: ValueError: broke\n")

    def test_bad_arguments(self):
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as e:
            cli.main(["nonsense"])
        self.assertEqual(e.exception.code, 2)


class NotCheckedYetTest(CommandTest):
    def test_no_results_at_all(self):
        code, out, _ = self.main()
        self.assertEqual(code, 1)
        self.assertEqual(out, "Fleet doctor hasn't made a full run yet.\n\n"
                              "anvil  unknown, not checked yet\n"
                              "bench  unknown, not checked yet\n"
                              "crate  unknown, not checked yet\n"
                              "dock   unknown, not checked yet\n")

    def test_machine_added_to_the_config(self):
        self.write_config(("anvil", "bench", "crate"))
        self.assertEqual(self.main("check")[0], 0)
        self.write_config()
        code, out, _ = self.main()
        self.assertEqual(code, 1)
        self.assertIn("dock   unknown, not checked yet\n", out)
        code, data = self.json()
        self.assertEqual(code, 1)
        self.assertEqual(data["machines"][3], {"name": "dock", "state": "unknown",
                                               "last_checked": None,
                                               "error": "not checked yet"})

    def test_results_file_removed(self):
        self.main("check")
        (self.state / results.FILE).unlink()
        _, data = self.json()
        self.assertEqual([(m["name"], m["state"], m["error"]) for m in data["machines"]],
                         [(n, "unknown", "not checked yet") for n in self.names])

    def test_check_added_to_the_config(self):
        self.assertEqual(self.main("check")[0], 0)
        self.checks.append(Check("more", "echo more", judge=nothing))
        code, out, _ = self.main()
        self.assertEqual(code, 1)
        self.assertIn("anvil  unknown\n  unknown more: not checked yet\n", out)
        _, data = self.json()
        self.assertIn({"check": "more", "machine": "bench", "reason": "not checked yet"},
                      data["unknowns"])


class FarSideTextTest(CommandTest):
    ESC = "\x1b]0;owned\x07\x1b[2J\u009b31m"

    def test_escape_sequences_never_reach_the_terminal(self):
        def judge(facts):
            return Judgement(findings=[Finding("odd", m, "thing", f"saw {lines[0]}", {})
                                       for m, lines in facts.items() if m == "bench"])
        self.checks.append(Check("odd", "cat ~/odd", judge=judge))
        self.checks.append(Check("loud", "cat ~/odd >&2; exit 1", judge=nothing))
        for name in self.names:
            self.fleet.write(name, "odd", self.ESC + "\n")
        code, out, _ = self.main("check")
        self.assertEqual(code, 1)
        self.assertIn("saw ]0;owned[2J31m", out)
        # Escaped where it came in, so it reads as it was, and shows nothing.
        self.assertIn("unknown loud: exit 1: \\x1b]0;owned\\x07\\x1b[2J\\x9b31m", out)
        self.assertIsNone(CONTROL.search(out), repr(out))

        code, out, _ = self.main("--json")
        self.assertTrue(out.isascii())
        self.assertIsNone(CONTROL.search(out), repr(out))
        self.assertIn(f"saw {self.ESC}", [f["summary"] for f in json.loads(out)["findings"]])

    def test_plain(self):
        self.assertEqual(show.plain("a\tb\r\nc\x00\x1b[1m\x7f\u0085d"), "a b c[1md")

    def test_format_characters_are_written_out(self):
        # Bidi override and isolate, zero-width space and joiner, a tag
        # character; letters beyond ASCII stay as they are.
        text = "ab\u202edc\u2066x\u200b\u200d\U000e0041 é ø"
        out = "ab\\u{202e}dc\\u{2066}x\\u{200b}\\u{200d}\\u{e0041} é ø"
        self.assertEqual(show.plain(text), out)
        self.assertEqual(diff.safe(text + "\t\x1b"), out + "\t\\x1b")
        self.assertEqual(shown(text + "\x1b"), out + "\\x1b")
        # So the notification text, made by plain, too.
        self.assertEqual(news.line({"kind": "finding", "id": "a:b:c", "summary": text}),
                         f"a:b:c: {out}")


class ApprovedTest(CommandTest):
    def report(self, fix, machine="bench"):
        stored = Results(findings=[Finding("value", machine, "~/value", "differs",
                                           {"source": "anvil"}, fix=fix)])
        cfg = cli.config.load()
        return show.report(cfg, stored, [], datetime.datetime.now(datetime.timezone.utc))

    def test_only_normal_fixes_on_the_approved_machine(self):
        self.assertEqual(self.report(Fix("file.copy", "normal", "copy")).approved,
                         {("value:bench:~/value", "file.copy")})
        self.assertEqual(self.report(Fix("file.copy", "normal", "copy"), "crate").approved,
                         set())
        self.assertEqual(self.report(Fix("file.copy", "destructive", "copy")).approved,
                         set())
        self.assertEqual(self.report(Fix("stow.link", "normal", "link")).approved, set())

    def test_a_copy_only_from_the_main_machine(self):
        # anvil is the main machine.
        for facts, approved in (({"source": "anvil"}, True), ({"source": "crate"}, False),
                                ({}, False)):
            with self.subTest(facts=facts):
                f = Finding("value", "bench", "~/value", "differs", facts,
                            fix=Fix("file.copy", "normal", "copy"))
                rep = show.report(cli.config.load(), Results(findings=[f]), [],
                                  datetime.datetime.now(datetime.timezone.utc))
                self.assertEqual(bool(rep.approved), approved)

    def test_alternatives_are_approved_and_shown_each_on_its_own(self):
        f = Finding("value", "bench", "~/value", "differs", {"source": "anvil"},
                    fix=Fix("stow.replace", "destructive", "replace it"),
                    alternatives=(Fix("file.copy", "normal", "copy it"),))
        rep = show.report(cli.config.load(), Results(findings=[f]), [],
                          datetime.datetime.now(datetime.timezone.utc))
        self.assertEqual(rep.approved, {("value:bench:~/value", "file.copy")})
        self.assertIn("    fix: replace it (stow.replace, destructive)\n"
                      "    or: copy it (file.copy, normal, approved)\n", show.to_text(rep))
        [data] = json.loads(show.to_json(rep))["findings"]
        self.assertFalse(data["fix"]["approved"])
        self.assertEqual(data["alternatives"], [{
            "kind": "file.copy", "class": "normal", "approved": True,
            "description": "copy it",
        }])


class EditTest(CommandTest):
    def editor(self, script):
        path = self.fleet.root / "editor"
        path.write_text("#!/bin/sh\n" + script)
        path.chmod(0o700)
        return mock.patch.dict(os.environ, {"EDITOR": f"{path} --wait"})

    def test_opens_the_config(self):
        config = self.config_dir / "fleet" / "doctor" / "config.toml"
        with self.editor('[ "$1" = --wait ] && echo "# $2" >>"$2"\n'):
            self.assertEqual(self.main("edit"), (0, "", ""))
        self.assertTrue(config.read_text().endswith(f"# {config}\n"))

    def test_says_when_the_config_no_longer_loads(self):
        with self.editor('sed -i "1i mode = 3" "$2"\n'):
            code, _, err = self.main("edit")
        self.assertEqual(code, 2)
        self.assertIn("mode: must be a string", err)

    def test_editor_failing(self):
        with self.editor("exit 4\n"):
            code, _, err = self.main("edit")
        self.assertEqual(code, 2)
        self.assertIn("exited with 4", err)

    def test_visual_wins_over_editor(self):
        visual = self.fleet.root / "visual"
        visual.write_text('#!/bin/sh\necho "# visual" >>"$1"\n')
        visual.chmod(0o700)
        config = self.config_dir / "fleet" / "doctor" / "config.toml"
        with self.editor("exit 4\n"), mock.patch.dict(os.environ, {"VISUAL": str(visual)}):
            self.assertEqual(self.main("edit"), (0, "", ""))
        self.assertTrue(config.read_text().endswith("# visual\n"))

    def test_empty_variables_count_as_unset(self):
        visual = self.fleet.root / "visual"
        visual.write_text('#!/bin/sh\necho "# visual" >>"$1"\n')
        visual.chmod(0o700)
        with self.editor("exit 4\n"), mock.patch.dict(os.environ, {"VISUAL": ""}):
            self.assertIn("exited with 4", self.main("edit")[2])
        with mock.patch.dict(os.environ, {"VISUAL": str(visual), "EDITOR": ""}):
            self.assertEqual(self.main("edit")[0], 0)
        with mock.patch.dict(os.environ, {"VISUAL": "  "}):
            code, _, err = self.main("edit")
        self.assertEqual((code, err), (2, "fleetdoctor: VISUAL is set but empty\n"))

    def only_on_path(self, *names):
        """Neither variable set, and a PATH holding only fakes of these."""
        path = self.fleet.root / "path"
        path.mkdir()
        for name in names:
            (path / name).write_text(f'#!/bin/sh\necho "# {name} $#" >>"$1"\n')
            (path / name).chmod(0o700)
        env = mock.patch.dict(os.environ, {"PATH": str(path)})
        env.start()
        self.addCleanup(env.stop)
        for name in ("VISUAL", "EDITOR"):
            os.environ.pop(name, None)  # the patch puts them back when it stops

    def test_neither_set_takes_a_usual_editor_from_the_path(self):
        self.only_on_path("nano", "vi")
        config = self.config_dir / "fleet" / "doctor" / "config.toml"
        self.assertEqual(self.main("edit"), (0, "", ""))
        self.assertTrue(config.read_text().endswith("# nano 1\n"))

    def test_the_order_of_the_usual_editors(self):
        self.only_on_path("vi", "nano", "vim", "nvim")
        config = self.config_dir / "fleet" / "doctor" / "config.toml"
        self.assertEqual(self.main("edit")[0], 0)
        self.assertTrue(config.read_text().endswith("# nvim 1\n"))

    def test_no_editor_at_all(self):
        config = self.config_dir / "fleet" / "doctor" / "config.toml"
        config.unlink()
        config.parent.rmdir()
        self.only_on_path()
        with mock.patch.object(cli.socket, "gethostname", return_value="anvil"):
            self.assertEqual(self.main("edit"), (
                2, "", "fleetdoctor: no editor found on anvil: set EDITOR there "
                       "(nvim, vim, nano and vi are not on the PATH)\n"))
        self.assertFalse(config.parent.exists())

    def test_works_on_a_broken_or_missing_config(self):
        config = self.write_config(text="[stow\n")
        with self.editor("printf 'mode = \"manual\"\\n' >\"$2\"\n"):
            self.assertEqual(self.main("edit")[0], 0)
        config.unlink()
        config.parent.rmdir()
        with self.editor("printf 'mode = \"manual\"\\n' >\"$2\"\n"):
            self.assertEqual(self.main("edit")[0], 0)
        self.assertEqual(config.read_text(), 'mode = "manual"\n')


class CommandLineTest(CommandTest):
    """Through bin/fleetdoctor, with the built-in checks (none yet)."""

    def test_check_then_show(self):
        def run(*args):
            return subprocess.run([COMMAND, *args], capture_output=True, text=True)
        result = run("check")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout,
                         "anvil  clean\nbench  clean\ncrate  clean\ndock   clean\n")
        self.assertEqual(len(self.fleet.calls()), 3)  # one each, anvil checks itself
        result = run("--json")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIs(json.loads(result.stdout)["stale"], False)
