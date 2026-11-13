"""A run: locks, judging, and what the results store keeps (ticket 004)."""

import datetime
import threading
import time
import unittest
from unittest import mock

from fleetdoctor import locks, results, run
from fleetdoctor.checks import Check
from fleetdoctor.collect import MachineFacts
from fleetdoctor.config import Machine
from fleetdoctor.results import Results
from fleetdoctor.findings import Judgement, compare
from tests.fleet import FleetTest
from tests.test_show import CommandTest

def nothing(facts):
    return Judgement()


def value_check(id="value", reference=None, **kwargs):
    """Prints ~/value, or "missing"; machines are compared with each other."""
    return Check(
        id, 'cat ~/value 2>/dev/null || echo missing',
        judge=lambda facts: compare("value", "~/value",
                                    {m: lines[0] for m, lines in facts.items()},
                                    reference),
        **kwargs,
    )


class RunTest(FleetTest):
    def setUp(self):
        super().setUp()
        self.state = self.fleet.root / "state"
        for name in self.names:
            self.fleet.write(name, "value", "same\n")

    def run_(self, checks=None, only=None, **kwargs):
        checks = [value_check()] if checks is None else checks
        return run.run(self.fleet.machines, checks, only, state_dir=self.state, **kwargs)

    def stored(self):
        return results.load(self.state / results.FILE)

    def states(self, r):
        return {n: m.state for n, m in r.machines.items()}


class JudgeTest(RunTest):
    def test_clean_fleet(self):
        r = self.run_()
        self.assertEqual(self.states(r), {"anvil": "clean", "bench": "clean", "crate": "clean"})
        self.assertEqual(r.findings, [])
        # The run started before its calls.
        self.assertLess(r.last_full_run, min(m.last_checked for m in r.machines.values()))
        self.assertEqual(self.stored(), r)

    def test_drift_on_the_odd_one_out(self):
        self.fleet.write("crate", "value", "other\n")
        r = self.run_()
        self.assertEqual(self.states(r), {"anvil": "clean", "bench": "clean", "crate": "drift"})
        [f] = r.findings
        self.assertEqual(f.id, "value:crate:~/value")
        self.assertEqual(f.first_seen, r.last_full_run)

    def test_one_check_unknown_and_nothing_found_is_unknown(self):
        r = self.run_([value_check(), Check("broken", "exit 3", machines=("bench",),
                                            judge=nothing)])
        self.assertEqual(self.states(r), {"anvil": "clean", "bench": "unknown", "crate": "clean"})
        self.assertEqual(r.machines["bench"].unknown, {"broken": "exit 3"})

    def test_a_judge_that_fails_is_unknown(self):
        def boom(facts):
            raise KeyError("x")
        r = self.run_([Check("a", "echo a", judge=boom), value_check()])
        self.assertEqual(set(self.states(r).values()), {"unknown"})
        self.assertEqual(r.machines["anvil"].unknown, {"a": "judge failed: KeyError: 'x'"})

    def test_a_check_without_a_judge_is_unknown(self):
        r = self.run_([Check("a", "echo a")])
        self.assertEqual(set(self.states(r).values()), {"unknown"})
        self.assertEqual(r.machines["bench"].unknown, {"a": "has no judge"})

    def test_a_judge_saying_unknown(self):
        r = self.run_([value_check(reference="nowhere")])
        self.assertEqual(r.machines["bench"].unknown,
                         {"value": "reference machine nowhere has no result"})
        self.assertEqual(r.machines["bench"].state, "unknown")

    def test_three_different_values_drift_everywhere(self):
        self.fleet.write("bench", "value", "b\n")
        self.fleet.write("crate", "value", "c\n")
        r = self.run_()
        self.assertEqual(set(self.states(r).values()), {"drift"})
        self.assertEqual([f.id for f in r.findings], ["value:*:~/value"])


class AcrossRunsTest(RunTest):
    def test_ids_and_first_seen_kept_and_fingerprint_follows_the_facts(self):
        self.fleet.write("crate", "value", "other\n")
        [first] = self.run_().findings
        [again] = self.run_().findings
        self.assertEqual(again.id, first.id)
        self.assertEqual(again.fingerprint, first.fingerprint)
        self.assertEqual(again.first_seen, first.first_seen)

        self.fleet.write("crate", "value", "changed\n")
        [changed] = self.run_().findings
        self.assertEqual(changed.id, first.id)
        self.assertNotEqual(changed.fingerprint, first.fingerprint)
        self.assertEqual(changed.first_seen, first.first_seen)

    def test_drift_that_goes_and_comes_back_is_seen_again(self):
        self.fleet.write("crate", "value", "other\n")
        [first] = self.run_().findings
        self.fleet.write("crate", "value", "same\n")
        self.assertEqual(self.run_().findings, [])
        self.fleet.write("crate", "value", "other\n")
        r = self.run_()
        [f] = r.findings
        self.assertGreater(f.first_seen, first.first_seen)
        self.assertEqual(f.first_seen, r.last_full_run)

    def test_a_run_for_some_machines_updates_only_those(self):
        full = self.run_()
        self.fleet.write("bench", "value", "other\n")
        self.fleet.write("crate", "value", "also other\n")
        r = self.run_(only=["bench"])
        # bench is compared with the others' last facts, and drifts from them.
        self.assertEqual([f.id for f in r.findings], ["value:bench:~/value"])
        self.assertEqual(self.states(r), {"anvil": "clean", "bench": "drift", "crate": "clean"})
        self.assertEqual(r.machines["crate"], full.machines["crate"])
        self.assertGreater(r.machines["bench"].last_checked,
                           full.machines["bench"].last_checked)
        self.assertEqual(self.stored(), r)
        self.assertEqual(r.last_full_run, full.last_full_run)
        self.assertEqual(len(self.fleet.calls("crate")), 1)
        self.assertEqual(len(self.fleet.calls("bench")), 2)

    def test_naming_every_machine_is_a_full_run(self):
        r = self.run_(only=["crate", "anvil", "bench"])
        self.assertIsNotNone(r.last_full_run)
        self.assertEqual(self.run_(only=["crate", "anvil"]).last_full_run, r.last_full_run)

    def test_unknown_machine_names_are_refused(self):
        with self.assertRaises(ValueError):
            self.run_(only=["nowhere"])

    def test_unreachable_keeps_last_checked_and_findings(self):
        self.fleet.write("crate", "value", "other\n")
        first = self.run_()
        self.fleet.unreachable("crate")
        r = self.run_()
        crate = r.machines["crate"]
        self.assertEqual(crate.state, "unreachable")
        self.assertEqual(crate.error, "ssh: connect to host crate port 22: No route to host")
        self.assertEqual(crate.last_checked, first.machines["crate"].last_checked)
        self.assertEqual(r.findings, first.findings)
        self.assertGreater(r.last_full_run, first.last_full_run)

    def test_never_reached_has_no_last_checked(self):
        self.fleet.unreachable("crate")
        crate = self.run_().machines["crate"]
        self.assertEqual(crate.state, "unreachable")
        self.assertIsNone(crate.last_checked)

    def test_a_new_check_reads_unknown_until_it_has_run_there(self):
        self.run_()
        r = self.run_([value_check(), value_check("value2")], only=["bench"])
        self.assertEqual(self.states(r), {"anvil": "unknown", "bench": "clean",
                                          "crate": "unknown"})

    def test_machines_gone_from_the_config_go(self):
        self.fleet.write("crate", "value", "other\n")
        self.run_()
        self.fleet.machines = self.fleet.machines[:2]
        r = self.run_(only=["bench"])
        self.assertEqual(set(r.machines), {"anvil", "bench"})
        self.assertEqual(r.findings, [])


class LockTest(RunTest):
    SLOW = 'echo "start $(date +%s.%N)" >>~/runs; sleep 1; echo "end $(date +%s.%N)" >>~/runs; echo ok'

    def in_thread(self, **kwargs):
        out = {}
        thread = threading.Thread(target=lambda: out.update(r=self.run_(**kwargs)))
        thread.start()
        return thread, out

    def test_overlapping_runs_take_turns_on_a_machine(self):
        check = Check("slow", self.SLOW, judge=nothing)
        threads = [self.in_thread(checks=[check], only=["bench"]) for _ in range(2)]
        for thread, _ in threads:
            thread.join()
        lines = (self.fleet.home("bench") / "runs").read_text().split()
        self.assertEqual(lines[0::2], ["start", "end", "start", "end"])
        times = [float(t) for t in lines[1::2]]
        self.assertEqual(times, sorted(times))
        for _, out in threads:
            self.assertEqual(out["r"].machines["bench"].state, "clean")

    def test_waiting_run_records_unknown_after_the_deadline(self):
        slow = Check("value", "sleep 3; echo same",
                     judge=value_check().judge)
        holder, held = self.in_thread(checks=[slow], only=["bench"], deadline=10)
        while not self.fleet.calls("bench"):
            time.sleep(0.02)

        start = time.monotonic()
        r = self.run_(only=["bench"], deadline=1)
        self.assertLess(time.monotonic() - start, 2.5)
        bench = r.machines["bench"]
        busy = "busy: another run or fix held the machine past the 1s deadline"
        self.assertEqual(bench.state, "unknown")
        self.assertEqual(bench.error, busy)
        self.assertEqual(bench.unknown, {"value": busy})
        self.assertEqual(len(self.fleet.calls("bench")), 1)

        holder.join()
        self.assertEqual(held["r"].machines["bench"].state, "clean")
        self.assertEqual(self.stored().machines["bench"].state, "clean")

    def test_busy_keeps_what_was_known(self):
        self.fleet.write("bench", "value", "other\n")
        first = self.run_()
        slow = Check("value", "sleep 3; echo other", judge=value_check().judge)
        holder, _ = self.in_thread(checks=[slow], only=["bench"], deadline=10)
        while len(self.fleet.calls("bench")) < 2:
            time.sleep(0.02)
        r = self.run_(only=["bench"], deadline=0.5)
        holder.join()
        self.assertEqual(r.machines["bench"].state, "unknown")
        self.assertEqual(r.machines["bench"].last_checked,
                         first.machines["bench"].last_checked)
        self.assertEqual([f.id for f in r.findings], ["value:bench:~/value"])


class ResultsLockTest(CommandTest):
    """A run that hangs holding the results lock (a judge that never ends)
    does not keep every later run waiting with it."""

    def test_a_check_waits_up_to_the_deadline_then_stops_writing_nothing(self):
        self.assertEqual(self.main("check")[0], 0)
        before = (self.state / results.FILE).read_bytes()
        real = run.run

        def short(*args, **kwargs):
            return real(*args, **{**kwargs, "deadline": 0.5})

        with locks.held(self.state / results.LOCK), \
                mock.patch("fleetdoctor.run.run", short):
            start = time.monotonic()
            code, out, err = self.main("check")
            took = time.monotonic() - start
        self.assertEqual(code, 2, out + err)
        self.assertEqual(err, "fleetdoctor: another run is still writing the results, "
                         "after 0.5s of waiting; nothing was written\n")
        self.assertEqual(out, "")
        self.assertGreaterEqual(took, 0.5)
        self.assertLess(took, 10)
        self.assertEqual((self.state / results.FILE).read_bytes(), before)


class OverlappingRecordsTest(unittest.TestCase):
    """Two runs that overlap record in the opposite order from their calls."""

    MACHINES = (Machine("anvil", local=True), Machine("bench"), Machine("crate"))
    CHECKS = [value_check()]

    def at(self, minute, second=0, microsecond=0):
        return datetime.datetime(2026, 10, 15, 12, minute, second, microsecond,
                                 tzinfo=datetime.timezone.utc)

    def reached(self, name, at, value):
        return MachineFacts(Machine(name), at, facts={"value": (value,)})

    def record(self, old, visits, now):
        return run.record(old, self.MACHINES, self.CHECKS, visits, "busy",
                          full=False, now=now)

    def setUp(self):
        start = self.at(0) - datetime.timedelta(hours=1)
        self.before = run.record(
            Results(), self.MACHINES, self.CHECKS,
            {n: self.reached(n, start, "same") for n in ("anvil", "bench", "crate")},
            "busy", full=True, now=start,
        )

    def test_an_older_view_does_not_undo_newer_drift(self):
        # A checks bench at 12:00:00, then waits for crate's lock, held by B.
        # B checks bench at 12:00:30, finds drift and records first.
        b = self.record(self.before, {"bench": self.reached("bench", self.at(0, 30), "other")},
                        self.at(0, 30))
        self.assertEqual(b.machines["bench"].state, "drift")
        a = self.record(b, {"bench": self.reached("bench", self.at(0), "same"),
                            "crate": self.reached("crate", self.at(1), "same")},
                        self.at(0))
        self.assertEqual(a.machines["bench"], b.machines["bench"])
        self.assertEqual(a.machines["bench"].last_checked, self.at(0, 30))
        self.assertEqual([(f.id, f.first_seen) for f in a.findings],
                         [("value:bench:~/value", self.at(0, 30))])
        self.assertEqual(a.machines["crate"].last_checked, self.at(1))

    def test_an_older_view_within_the_same_second(self):
        # The machine lock makes B's call start right after A's ends, and a
        # local call takes well under a second.
        b = self.record(self.before,
                        {"bench": self.reached("bench", self.at(0, 0, 600_000), "other")},
                        self.at(0, 0, 550_000))
        a = self.record(b, {"bench": self.reached("bench", self.at(0, 0, 100_000), "same")},
                        self.at(0, 0, 50_000))
        self.assertEqual(a.machines["bench"].state, "drift")
        self.assertEqual(a.machines["bench"].last_checked, self.at(0, 0, 600_000))
        self.assertEqual([f.id for f in a.findings], ["value:bench:~/value"])

    def test_an_older_run_does_not_undo_a_newer_reach(self):
        # The retry reaches crate at 12:05 and records before a run that
        # started at 12:00 and found crate unreachable or busy.
        retry = self.record(self.before, {"crate": self.reached("crate", self.at(5), "other")},
                            self.at(5))
        down = MachineFacts(Machine("crate"), self.at(0), unreachable="ssh: no route")
        for visit in (down, None):
            with self.subTest(visit=visit):
                late = self.record(retry, {"crate": visit}, self.at(0))
                self.assertEqual(late.machines["crate"], retry.machines["crate"])
                self.assertEqual(late.findings, retry.findings)

    def test_a_newer_visit_still_records(self):
        r = self.record(self.before, {"bench": self.reached("bench", self.at(0), "other")},
                        self.at(0))
        self.assertEqual(r.machines["bench"].state, "drift")
        down = MachineFacts(Machine("bench"), self.at(1), unreachable="ssh: no route")
        r = self.record(r, {"bench": down}, self.at(1))
        self.assertEqual(r.machines["bench"].state, "unreachable")
        r = self.record(r, {"bench": None}, self.at(2))
        self.assertEqual(r.machines["bench"].state, "unknown")
        self.assertEqual(r.machines["bench"].last_checked, self.at(0))
