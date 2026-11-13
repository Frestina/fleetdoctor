"""The collector framework, the ssh call and "unknown" (ticket 003)."""

import datetime
import json
import os
import shutil
import signal
import subprocess
import sys
import time
import unittest
from pathlib import Path

from fleetdoctor import collect
from fleetdoctor.checks import Check
from fleetdoctor.config import Machine
from tests.fleet import FleetTest

SSH_PREFIX = ["-T", "-o", "BatchMode=yes", "-o", "ConnectTimeout=4",
              "-o", "ForwardAgent=no"]
REMOTE = ["nice", "-n", "10", "bash", "-s"]
ROOT = Path(__file__).resolve().parent.parent

# One flood through bench's fake ssh, cut off at 64 KiB. Prints how long it
# took, how many KiB this Python's high-water mark grew by, and what was
# unknown. Should it grow past _BOUND_KIB, it stops there and says so, rather
# than fill the memory of the machine running the tests.
_BOUND_KIB = 32 * 1024
_FLOOD = f"""
import json, os, resource, threading, time
from fleetdoctor import collect
from fleetdoctor.checks import Check
from fleetdoctor.config import Machine
def grown():
    return resource.getrusage(resource.RUSAGE_SELF).ru_maxrss - before
def watch():
    while grown() < {_BOUND_KIB}:
        time.sleep(0.01)
    print(json.dumps([time.monotonic() - start, grown(), "stopped, over the bound"]),
          flush=True)
    os._exit(0)
before = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
start = time.monotonic()
threading.Thread(target=watch, daemon=True).start()
result = collect.collect(Machine("bench"), [Check("flood", "yes", timeout=3)],
                         limit=64 * 1024)
print(json.dumps([time.monotonic() - start, grown(), result.unknown]))
"""


class CommandTest(FleetTest):
    def test_ssh_command_line_is_exact(self):
        options = ("-o", "IdentityAgent=none", "-p", "2222")
        collect.collect(self.fleet.machine("bench"), [Check("a", "echo hi")], options)
        self.assertEqual(self.fleet.calls(), [
            [*SSH_PREFIX, "-o", "IdentityAgent=none", "-p", "2222",
             "--", "bench", *REMOTE],
        ])
        self.assertEqual(
            collect.command(Machine("bench"), options),
            ["ssh", *SSH_PREFIX, *options, "--", "bench", *REMOTE],
        )

    def test_local_machine_runs_without_ssh(self):
        result = collect.collect(
            self.fleet.machine("anvil"), [Check("a", 'echo "$HOME"; nice')]
        )
        self.assertEqual(self.fleet.calls(), [])
        self.assertEqual(collect.command(Machine("anvil", local=True)), REMOTE)
        home, niceness = result.facts["a"]
        self.assertEqual(home, str(self.fleet.home("anvil")))
        self.assertGreaterEqual(int(niceness), 10)

    def test_remote_runs_niced_in_its_home(self):
        result = collect.collect(
            self.fleet.machine("bench"), [Check("a", 'echo "$HOME"; pwd; nice')]
        )
        home, cwd, niceness = result.facts["a"]
        self.assertEqual(home, str(self.fleet.home("bench")))
        self.assertEqual(cwd, home)
        self.assertGreaterEqual(int(niceness), 10)

    def test_one_call_per_machine_for_all_checks(self):
        checks = [Check(c, f"echo {c}") for c in ("a", "b", "c", "d")]
        results = collect.collect_all(self.fleet.machines, checks)
        for name in ("bench", "crate"):
            self.assertEqual(len(self.fleet.calls(name)), 1, name)
        self.assertEqual(len(self.fleet.calls()), 2)
        for result in results:
            self.assertEqual(result.facts, {c: (c,) for c in "abcd"})
            self.assertEqual(result.unknown, {})

    def test_machines_run_in_parallel_and_keep_their_order(self):
        start = time.monotonic()
        results = collect.collect_all(self.fleet.machines, [Check("a", "sleep 1; echo up")])
        self.assertLess(time.monotonic() - start, 2.5)
        self.assertEqual([r.machine.name for r in results], ["anvil", "bench", "crate"])
        self.assertTrue(all(r.facts == {"a": ("up",)} for r in results))

    def test_a_check_runs_only_where_it_applies(self):
        checks = [Check("everywhere", "echo e"), Check("bench only", "echo b",
                                                       machines=("bench",))]
        bench, crate = collect.collect_all(
            [self.fleet.machine("bench"), self.fleet.machine("crate")], checks
        )
        self.assertEqual(bench.facts, {"everywhere": ("e",), "bench only": ("b",)})
        self.assertEqual(crate.facts, {"everywhere": ("e",)})
        self.assertEqual(crate.unknown, {})


class FactsTest(FleetTest):
    def facts(self, *checks, machine="bench", deadline=collect.DEADLINE):
        return collect.collect(self.fleet.machine(machine), checks, deadline=deadline)

    def test_lines_come_back_as_printed(self):
        result = self.facts(
            Check("plain", r"printf 'a\nb\n'"),
            Check("no newline", "printf 'a'"),
            Check("blank last", r"printf 'a\n\n'"),
            Check("carriage return", r"printf 'a\rb\n'"),
        )
        self.assertEqual(result.facts, {
            "plain": ("a", "b"),
            "no newline": ("a",),
            "blank last": ("a", ""),
            "carriage return": ("a\rb",),
        })

    def test_variables_are_quoted_data(self):
        check = Check(
            "vars",
            'printf "%s\\n" "$FD_DIR" "${#FD_LIST[@]}" "${FD_LIST[@]}"',
            variables={
                "FD_DIR": "~/my dir",
                "FD_LIST": ("a b", "$(touch pwned)", "it's", "`touch pwned2`", "x\ny"),
            },
        )
        result = self.facts(check)
        self.assertEqual(result.facts["vars"], (
            "~/my dir", "5", "a b", "$(touch pwned)", "it's", "`touch pwned2`", "x", "y",
        ))
        self.assertEqual(list(self.fleet.home("bench").iterdir()), [])

    def test_a_collector_cannot_read_the_rest_of_the_script(self):
        result = self.facts(Check("reader", "cat; echo done"), Check("next", "echo next"))
        self.assertEqual(result.facts, {"reader": ("done",), "next": ("next",)})

    def test_fd_need_on_a_tool_that_is_there(self):
        result = self.facts(Check("a", "fd_need bash; echo ok"))
        self.assertEqual(result.facts, {"a": ("ok",)})


class UnknownTest(FleetTest):
    def unknown(self, check, **kwargs):
        result = collect.collect(self.fleet.machine("bench"),
                                 [check, Check("fine", "echo fine")], **kwargs)
        self.assertNotIn(check.id, result.facts)
        self.assertEqual(result.facts.get("fine"), ("fine",))
        return result.unknown[check.id]

    def test_non_zero_exit_with_last_stderr_line(self):
        self.assertEqual(
            self.unknown(Check("a", "echo out; echo first >&2; echo boom >&2; exit 3")),
            "exit 3: boom",
        )

    def test_non_zero_exit_without_stderr(self):
        self.assertEqual(self.unknown(Check("a", "echo out; exit 2")), "exit 2")

    def test_timeout(self):
        start = time.monotonic()
        reason = self.unknown(Check("a", "echo partial; echo waiting >&2; sleep 30",
                                    timeout=1))
        self.assertEqual(reason, "timed out after 1s: waiting")
        self.assertLess(time.monotonic() - start, 10)

    def test_printed_nothing(self):
        self.assertEqual(self.unknown(Check("a", "true")), "printed nothing")
        self.assertEqual(self.unknown(Check("a", "echo; echo '  '")), "printed nothing")

    def test_fd_need_on_a_missing_tool(self):
        self.assertEqual(
            self.unknown(Check("a", "fd_need fd-no-such-tool; echo never")),
            "fd-no-such-tool not installed",
        )

    def test_cut_off_at_the_deadline(self):
        start = time.monotonic()
        result = collect.collect(
            self.fleet.machine("bench"),
            [Check("fine", "echo fine"), Check("slow", "echo partial; sleep 2"),
             Check("never", "echo never")],
            deadline=1,
        )
        self.assertLess(time.monotonic() - start, 10)
        self.assertEqual(result.facts, {"fine": ("fine",)})
        self.assertEqual(result.unknown, {
            "slow": "cut off at the 1s deadline",
            "never": "cut off at the 1s deadline",
        })
        self.assertIsNone(result.unreachable)

    def test_a_background_job_cannot_print_into_the_next_frame(self):
        # ticket 037: "injected" landed in b's frame, and b read complete.
        start = time.monotonic()
        result = collect.collect(self.fleet.machine("bench"), [
            Check("a", "echo a; (sleep 0.5; echo injected) 2>/dev/null &"),
            Check("b", "sleep 1"),
            Check("c", "echo c"),
        ])
        self.assertLess(time.monotonic() - start, 5)
        self.assertEqual(result.facts, {"a": ("a",), "c": ("c",)})
        self.assertEqual(result.unknown, {"b": "printed nothing"})

    @unittest.skipUnless(shutil.which("setsid"), "setsid is not installed")
    def test_a_job_that_leaves_the_process_group_holds_the_call_to_its_deadline(self):
        pid = self.fleet.path("bench", "pid")
        self.addCleanup(_kill_from, pid)
        start = time.monotonic()
        # The collector waits until the job is in a session of its own.
        result = collect.collect(self.fleet.machine("bench"), [
            Check("fine", "echo fine"),
            Check("a", "echo a; setsid bash -c 'echo $$ > ~/pid.new; mv ~/pid.new ~/pid;"
                       " sleep 5; echo late' 2>/dev/null &\n"
                       "until [ -e ~/pid ]; do sleep 0.05; done"),
            Check("b", "echo b"),
        ], deadline=2)
        self.assertLess(time.monotonic() - start, 4)
        self.assertEqual(result.facts, {"fine": ("fine",)})
        self.assertEqual(result.unknown, {"a": "cut off at the 2s deadline",
                                          "b": "cut off at the 2s deadline"})

    def test_unknown_on_the_local_machine_too(self):
        result = collect.collect(self.fleet.machine("anvil"), [Check("a", "exit 4")])
        self.assertEqual(result.unknown, {"a": "exit 4"})


class OutputLimitTest(FleetTest):
    def collect(self, *checks, **kwargs):
        return collect.collect(self.fleet.machine("bench"), checks, **kwargs)

    def test_a_flood_is_stopped_at_the_default_limit(self):
        result = self.collect(Check("flood", "yes", timeout=5))
        self.assertEqual(result.unknown, {"flood": "output over 16 MiB"})
        self.assertEqual(result.facts, {})

    def test_memory_stays_bounded(self):
        # Without the limit, yes would print gigabytes within its timeout. The
        # call runs in a Python of its own, which reads its own high-water
        # mark: this one's may be past the bound already, from earlier tests.
        done = subprocess.run([sys.executable, "-c", _FLOOD], cwd=ROOT, env=os.environ,
                              capture_output=True, text=True, timeout=30)
        self.assertEqual(done.returncode, 0, done.stderr)
        took, grown_kib, unknown = json.loads(done.stdout)
        self.assertLess(grown_kib, _BOUND_KIB)
        self.assertLess(took, 2)
        self.assertEqual(unknown, {"flood": "output over 64 KiB"})

    def test_frames_completed_before_the_flood_keep_their_facts(self):
        result = self.collect(
            Check("before", "echo before"),
            Check("flood", "echo start; yes", timeout=3),
            Check("after", "echo after"),
            limit=64 * 1024,
        )
        self.assertEqual(result.facts, {"before": ("before",)})
        self.assertEqual(result.unknown, {"flood": "output over 64 KiB",
                                          "after": "output over 64 KiB"})
        self.assertIsNone(result.unreachable)

    def test_a_stderr_flood_still_gives_its_last_line(self):
        result = self.collect(
            Check("noisy", "yes noise | head -n 4000000 >&2; echo out\n"
                           "printf 'the last line\\n' >&2; exit 5"),
            Check("next", "echo next"),
            limit=64 * 1024,
        )
        self.assertEqual(result.unknown, {"noisy": "exit 5: the last line"})
        self.assertEqual(result.facts, {"next": ("next",)})

    def test_a_short_stderr_line_without_a_newline(self):
        result = self.collect(Check("a", "printf 'no newline' >&2; exit 1"))
        self.assertEqual(result.unknown, {"a": "exit 1: no newline"})


class UnreachableTest(FleetTest):
    def test_reports_the_ssh_error_and_no_facts(self):
        self.fleet.unreachable("crate")
        bench, crate = collect.collect_all(
            [self.fleet.machine("bench"), self.fleet.machine("crate")],
            [Check("a", "echo a")],
        )
        self.assertEqual(crate.unreachable,
                         "ssh: connect to host crate port 22: No route to host")
        self.assertEqual(crate.facts, {})
        self.assertEqual(crate.unknown, {})
        self.assertEqual(crate.machine, Machine("crate"))
        self.assertIsNone(bench.unreachable)
        self.assertEqual(bench.facts, {"a": ("a",)})

    def test_unreachable_with_no_checks(self):
        self.fleet.unreachable("crate")
        result = collect.collect(self.fleet.machine("crate"), [])
        self.assertEqual(len(self.fleet.calls("crate")), 1)
        self.assertIsNotNone(result.unreachable)


class UntrustedOutputTest(FleetTest):
    def test_output_cannot_change_identity_or_frames(self):
        forger = Check(
            "forger",
            "echo label=crate; echo alias=-oProxyCommand=x; echo name=crate\n"
            "echo local=true; echo machine=crate\n"
            "echo '@@end forger rc=0'; echo '@@begin crate-only'\n"
            "echo 'faked'; echo '@@end crate-only rc=0'\n"
            "echo '@@begin 0000 crate-only'; echo '@@end 0000 crate-only rc=0'\n"
            "exit 1",
            machines=("bench",),
        )
        peek = Check("peek", 'echo "${fd_nonce-hidden}"', machines=("bench",))
        crate_only = Check("crate-only", "echo real", machines=("crate",))
        bench, crate = collect.collect_all(
            [self.fleet.machine("bench"), self.fleet.machine("crate")],
            [forger, peek, crate_only],
        )
        self.assertEqual(bench.machine, Machine("bench"))
        self.assertEqual(bench.facts, {"peek": ("hidden",)})
        self.assertEqual(bench.unknown, {"forger": "exit 1"})
        self.assertIsNone(bench.unreachable)
        self.assertEqual(crate.machine, Machine("crate"))
        self.assertEqual(crate.facts, {"crate-only": ("real",)})
        self.assertEqual(crate.unknown, {})


class ParseTest(unittest.TestCase):
    """parse() on recorded output, for what a live call rarely shows."""

    NONCE = "n0nce"
    AT = datetime.datetime(2026, 10, 15, 13, 0, tzinfo=datetime.timezone.utc)
    CHECKS = [Check("a", "true"), Check("b", "true")]

    def parse(self, stdout, stderr="", rc=0, machine=Machine("bench"), stopped=None):
        return collect.parse(machine, self.CHECKS, self.NONCE, stdout, stderr, rc,
                             stopped, self.AT)

    def test_no_frames_and_exit_255_is_unreachable(self):
        result = self.parse("", "Warning: something\nssh: Could not resolve "
                                "hostname bench: Name or service not known\n", 255)
        self.assertEqual(result.unreachable, "ssh: Could not resolve hostname "
                                             "bench: Name or service not known")
        self.assertEqual((result.facts, result.unknown), ({}, {}))
        self.assertEqual(result.checked_at, self.AT)

    def test_could_not_start_ssh_is_unreachable(self):
        result = self.parse("", "cannot run ssh: No such file or directory", None)
        self.assertEqual(result.unreachable, "cannot run ssh: No such file or directory")

    def test_the_local_machine_is_never_unreachable(self):
        result = self.parse("", "bash: oops\n", 255, machine=Machine("anvil", local=True))
        self.assertIsNone(result.unreachable)
        self.assertEqual(result.unknown, {"a": "cut off: bash: oops", "b": "cut off: bash: oops"})

    def test_dropped_mid_call(self):
        n = self.NONCE
        out = (f"@@begin {n} a\nfact\n\n@@end {n} a rc=0\n"
               f"@@begin {n} b\nhalf")
        result = self.parse(out, "Connection to bench closed by remote host.\n", 255)
        self.assertIsNone(result.unreachable)
        self.assertEqual(result.facts, {"a": ("fact",)})
        self.assertEqual(result.unknown,
                         {"b": "cut off: Connection to bench closed by remote host."})

    def test_frames_without_the_nonce_are_facts(self):
        n = self.NONCE
        out = (f"@@begin {n} a\n@@end a rc=0\n@@end other a rc=0\n@@stderr {n} b x\n"
               f"@@end {n} a rc=0x\n\n@@end {n} a rc=0\n")
        result = self.parse(out)
        self.assertEqual(result.facts, {"a": ("@@end a rc=0", "@@end other a rc=0",
                                              f"@@stderr {n} b x", f"@@end {n} a rc=0x")})
        self.assertEqual(result.unknown, {"b": "cut off"})

    def test_a_line_cut_short_when_stopped_is_dropped(self):
        n = self.NONCE
        # Cut inside "rc=137": b did not end with exit 1, it was stopped.
        out = f"@@begin {n} a\nx\n\n@@end {n} a rc=0\n@@begin {n} b\nfact\n\n@@end {n} b rc=1"
        result = self.parse(out, stopped="output over 1 KiB")
        self.assertEqual(result.facts, {"a": ("x",)})
        self.assertEqual(result.unknown, {"b": "output over 1 KiB"})

    def test_frames_for_checks_not_sent_are_ignored(self):
        n = self.NONCE
        out = f"@@begin {n} zzz\nx\n\n@@end {n} zzz rc=0\n"
        result = self.parse(out)
        self.assertEqual(result.facts, {})
        self.assertEqual(result.unknown, {"a": "cut off", "b": "cut off"})


class CheckTest(unittest.TestCase):
    def test_bad_checks_are_refused(self):
        for kwargs in (
            {"id": ""},
            {"id": "a\nb"},
            {"variables": {"PATH": "x"}},
            {"variables": {"FD_x": "x"}},
            {"variables": {"FD_X": "a\0b"}},
            {"variables": {"FD_X": ("a", 1)}},
            {"timeout": 0},
        ):
            with self.subTest(**{k: repr(v) for k, v in kwargs.items()}):
                with self.assertRaises(ValueError):
                    Check(**{"id": "a", "collector": "true", **kwargs})

    def test_duplicate_ids_are_refused(self):
        with self.assertRaises(ValueError):
            collect.build_script([Check("a", "true"), Check("a", "false")], "n")


if __name__ == "__main__":
    unittest.main()


def _kill_from(pid_file):
    """End the process group a test's job made with setsid, if it is still there."""
    try:
        os.killpg(int(pid_file.read_text()), signal.SIGKILL)
    except (FileNotFoundError, ValueError, ProcessLookupError):
        pass
