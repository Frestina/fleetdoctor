"""Machine states and the results store (ticket 004)."""

import datetime
import json
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from fleetdoctor import results
from fleetdoctor.findings import ACROSS, Finding, Fix
from fleetdoctor.results import MachineResult, Results, machine_state

ROOT = Path(__file__).resolve().parent.parent
T = datetime.datetime(2026, 10, 15, 13, 0, 4, tzinfo=datetime.timezone.utc)


def finding(machine="bench", **kwargs):
    return Finding(**{"check": "file", "machine": machine, "subject": "~/a",
                      "summary": "differs", "facts": {"value": "x"}, **kwargs})


class MachineStateTest(unittest.TestCase):
    CHECKS = ("a", "b")

    def state(self, facts=("a", "b"), unknown=None, findings=()):
        return machine_state("bench", self.CHECKS, dict.fromkeys(facts, ("x",)),
                             unknown or {}, findings)

    def test_clean_when_every_check_completed_and_nothing_found(self):
        self.assertEqual(self.state(), "clean")

    def test_one_check_unknown_and_nothing_found_is_unknown(self):
        self.assertEqual(self.state(facts=("a",), unknown={"b": "exit 1"}), "unknown")

    def test_judge_unknown_with_facts_is_unknown(self):
        self.assertEqual(self.state(unknown={"b": "judge failed"}), "unknown")

    def test_a_check_with_neither_facts_nor_reason_is_unknown(self):
        self.assertEqual(self.state(facts=("a",)), "unknown")

    def test_open_finding_is_drift_even_with_unknowns(self):
        self.assertEqual(self.state(findings=[finding()]), "drift")
        self.assertEqual(
            self.state(facts=("a",), unknown={"b": "x"}, findings=[finding()]), "drift"
        )

    def test_finding_across_machines_is_drift_for_each_it_names(self):
        f = finding(machine=ACROSS, machines=("anvil", "bench"))
        self.assertEqual(self.state(findings=[f]), "drift")
        self.assertEqual(machine_state("crate", (), {}, {}, [f]), "clean")

    def test_another_machines_finding_does_not_count(self):
        self.assertEqual(self.state(findings=[finding(machine="crate")]), "clean")

    def test_no_checks_apply(self):
        self.assertEqual(machine_state("bench", (), {}, {}, []), "clean")


class StaleTest(unittest.TestCase):
    def test_stale_after(self):
        r = Results(last_full_run=T)
        two = datetime.timedelta(hours=2)
        self.assertFalse(r.stale(two, T + datetime.timedelta(hours=1)))
        self.assertFalse(r.stale(two, T + two))
        self.assertTrue(r.stale(two, T + datetime.timedelta(hours=2, seconds=1)))
        self.assertTrue(Results().stale(two, T))


class StoreTest(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp(prefix="fleetdoctor-test-"))
        self.addCleanup(shutil.rmtree, self.dir)
        self.path = self.dir / "state" / "results.json"

    def sample(self, value="x"):
        return Results(
            last_full_run=T,
            machines={
                "bench": MachineResult("drift", T, None, {"file": ("a b", "\x1b[1m")},
                                       {"stow": "exit 1"}),
                "crate": MachineResult("unreachable", None, "ssh: no route", {}, {}),
            },
            findings=[
                finding(facts={"value": value}, first_seen=T,
                        fix=Fix("file.copy", "destructive", "copy it"),
                        alternatives=(Fix("stow.adopt", "destructive", "adopt it"),)),
                finding(machine=ACROSS, machines=("bench", "crate"), first_seen=T),
            ],
        )

    def test_missing_is_no_results(self):
        self.assertEqual(results.load(self.path), Results())

    def test_round_trip(self):
        results.save(self.sample(), self.path)
        self.assertEqual(results.load(self.path), self.sample())
        self.assertEqual(stat_mode(self.path.parent), 0o700)
        self.assertEqual([p.name for p in self.path.parent.iterdir()], ["results.json"])

    def test_times_shown_are_utc_to_the_second(self):
        cet = datetime.timezone(datetime.timedelta(hours=2))
        self.assertEqual(results.stamp(datetime.datetime(2026, 10, 15, 15, 0, 4, 999, cet)),
                         "2026-10-15T13:00:04Z")

    def test_times_stored_are_utc_to_the_microsecond(self):
        cet = datetime.timezone(datetime.timedelta(hours=2))
        t = datetime.datetime(2026, 10, 15, 15, 0, 4, 120_034, cet)
        r = Results(last_full_run=t, machines={"bench": MachineResult("clean", t)})
        results.save(r, self.path)
        self.assertIn('"last_full_run": "2026-10-15T13:00:04.120034Z"', self.path.read_text())
        loaded = results.load(self.path)
        self.assertEqual(loaded, r)
        self.assertEqual(loaded.machines["bench"].last_checked.microsecond, 120_034)

    def test_times_to_the_second_still_read(self):
        self.path.parent.mkdir(parents=True)
        self.path.write_text(
            '{"version": 1, "last_full_run": "2026-10-15T13:00:04Z", "machines": '
            '{"bench": {"state": "clean", "last_checked": "2026-10-15T13:00:04Z", '
            '"error": null, "unknown": {}, "facts": {}}}, "findings": []}'
        )
        loaded = results.load(self.path)
        self.assertEqual(loaded.last_full_run, T)
        self.assertEqual(loaded.machines["bench"].last_checked, T)

    def test_findings_from_before_alternatives_still_read(self):
        results.save(self.sample(), self.path)
        data = json.loads(self.path.read_text())
        for f in data["findings"]:
            del f["alternatives"]
        self.path.write_text(json.dumps(data))
        self.assertEqual(results.load(self.path).findings[0].alternatives, ())

    def test_unreadable_file_says_so(self):
        self.path.parent.mkdir(parents=True)
        for text in ("{", "[]", '{"version": 1}', '{"version": 99}',
                     '{"version": 1, "last_full_run": null, "machines": '
                     '{"x": {"state": "fine"}}, "findings": []}'):
            with self.subTest(text=text):
                self.path.write_text(text)
                with self.assertRaises(results.ResultsError) as e:
                    results.load(self.path)
                self.assertIn(str(self.path), str(e.exception))

    def test_failed_write_leaves_the_previous_results(self):
        results.save(self.sample("old"), self.path)
        for target in ("os.replace", "os.fsync"):
            with self.subTest(target=target):
                with mock.patch(target, side_effect=OSError(28, "No space left")):
                    with self.assertRaises(OSError):
                        results.save(self.sample("new"), self.path)
                self.assertEqual(results.load(self.path), self.sample("old"))
                self.assertEqual([p.name for p in self.path.parent.iterdir()],
                                 ["results.json"])

    def test_temp_files_left_by_a_dead_writer_are_removed(self):
        results.save(self.sample(), self.path)
        left = self.path.parent / ".results-abc123.tmp"
        left.write_text("{half")
        results.save(self.sample(), self.path)
        self.assertFalse(left.exists())

    def test_killed_mid_write_leaves_readable_results(self):
        # A writer saving big results over and over, killed at a random point.
        writer = (
            "import sys\n"
            f"sys.path.insert(0, {str(ROOT)!r})\n"
            "from pathlib import Path\n"
            "from fleetdoctor import results\n"
            "from fleetdoctor.results import MachineResult, Results\n"
            "path = Path(sys.argv[1])\n"
            "big = {f'c{i}': tuple('x' * 100 for _ in range(200)) for i in range(50)}\n"
            "versions = [Results(machines={'bench': MachineResult(s, facts=big)})\n"
            "            for s in ('clean', 'drift')]\n"
            "results.save(versions[0], path)\n"
            "print('ready', flush=True)\n"
            "i = 0\n"
            "while True:\n"
            "    i += 1\n"
            "    results.save(versions[i % 2], path)\n"
        )
        for delay in (0.05, 0.13, 0.31):
            with self.subTest(delay=delay):
                proc = subprocess.Popen([sys.executable, "-c", writer, str(self.path)],
                                        stdout=subprocess.PIPE, text=True)
                self.assertEqual(proc.stdout.readline(), "ready\n")
                time.sleep(delay)
                proc.send_signal(signal.SIGKILL)
                proc.wait()
                proc.stdout.close()
                loaded = results.load(self.path)
                self.assertIn(loaded.machines["bench"].state, ("clean", "drift"))
                self.assertEqual(len(loaded.machines["bench"].facts), 50)


def stat_mode(path: Path) -> int:
    return os.stat(path).st_mode & 0o777


if __name__ == "__main__":
    unittest.main()
