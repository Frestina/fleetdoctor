"""Bash inside Python strings gets bash -n and shellcheck (ticket 049).

./tests/run checks the .sh files and tests/bin. This checks the bash that
lives in Python strings instead, as it runs on the user's machines or stands
in for what does.

Every place in fleetdoctor/ and bin/fleetdoctor that runs bash is found in
the source: "bash" then "-c" or "-s" in a list or tuple, or "bash -c" or
"bash -s" in a string that is not a docstring. RUNS must list each of them,
by its file and the function or constant it is in, with the bash it runs,
which SCRIPTS holds and which is checked here. A new place fails the test
until it is listed, and its bash checked.

Most places run what collect.prepared makes: sh/helpers.sh, the variables,
then a collector or fix from checks/*/*.sh. Those files are checked by
./tests/run already, so only what prepared adds to them, the variable lines,
is checked here; prepared strips helpers.sh's comments, and its shellcheck
directives with them, so it cannot be checked whole.

The tests' own stand-ins kept as module constants that start with a bash #!
line, such as the fake systemctl and loginctl, are checked too.

shellcheck reads each script on stdin from the repository root, so it reads
.shellcheckrc as it does for the files.
"""

import ast
import itertools
import re
import shutil
import subprocess
import unittest
from pathlib import Path

from fleetdoctor import collect, key
from fleetdoctor.checks import Check

ROOT = Path(__file__).resolve().parent.parent

# Each place that runs bash, (file, function or constant), to what it runs.
RUNS = {
    ("fleetdoctor/collect.py", "RUN"): "collect.build_script",
    ("fleetdoctor/collect.py", "build_script"): "collect.build_script",
    ("fleetdoctor/key.py", "_WINDOW"): "key._WINDOW",  # its bash -c "$then"
    ("fleetdoctor/key.py", "command"): "collect.prepared",
    ("fleetdoctor/key.py", "packed"): "key.UNPACK",
    ("fleetdoctor/key.py", "run"): "collect.prepared",
    ("fleetdoctor/key.py", "_in_window"): "key._WINDOW",
    ("fleetdoctor/viewer.py", "_run"): "collect.prepared",
}

# shellcheck codes left out for a script, and why.
EXCLUDE = {
    # Each check's code goes to fd_run single-quoted, to run there, never to
    # expand in the frame.
    "collect.build_script": ("SC2016",),
}

_RUN_TEXT = re.compile(r"\bbash -[cs]\b")
_BASH = re.compile(r"#!(/usr/bin/env bash|/bin/bash)\n")


def scripts() -> dict[str, str]:
    """The bash each name in RUNS stands for."""
    prepared = collect.prepared(Check(
        "x", 'printf "%s\\n" "$FD_ONE" "${FD_MANY[@]}"',
        {"FD_ONE": "a b", "FD_MANY": ("c d", "")}))
    helpers = collect._helpers() + "\n"
    if not prepared.startswith(helpers):
        raise AssertionError("collect.prepared no longer starts with sh/helpers.sh")
    return {
        "key.UNPACK": key.UNPACK,
        "key._WINDOW": key._WINDOW,
        "collect.build_script": collect.build_script(
            [Check("a", "echo a"), Check("b", 'echo "$HOME"', timeout=5)], "n0nce"),
        "collect.prepared": prepared.removeprefix(helpers),
    }


def sources() -> list[Path]:
    return [*sorted((ROOT / "fleetdoctor").rglob("*.py")), ROOT / "bin" / "fleetdoctor"]


def places(source: str, name: str) -> set[tuple[str, str]]:
    """(name, the function or constant it is in) for each place in source
    that runs bash."""
    tree = ast.parse(source, name)
    docs = {
        id(n.body[0].value) for n in ast.walk(tree)
        if isinstance(n, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef))
        and n.body and isinstance(n.body[0], ast.Expr)
        and isinstance(n.body[0].value, ast.Constant)
    }
    found = set()

    def runs(node: ast.AST) -> bool:
        if isinstance(node, (ast.List, ast.Tuple)):
            return any(isinstance(a, ast.Constant) and a.value == "bash"
                       and isinstance(b, ast.Constant) and b.value in ("-c", "-s")
                       for a, b in itertools.pairwise(node.elts))
        return (isinstance(node, ast.Constant) and isinstance(node.value, str)
                and id(node) not in docs and bool(_RUN_TEXT.search(node.value)))

    def walk(node: ast.AST, scope: str | None) -> None:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            scope = node.name
        elif isinstance(node, (ast.Assign, ast.AnnAssign)) and scope is None:
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            scope = ",".join(t.id for t in targets if isinstance(t, ast.Name)) or None
        if runs(node):
            found.add((name, scope or "<module>"))
        for child in ast.iter_child_nodes(node):
            walk(child, scope)

    walk(tree, None)
    return found


def fakes() -> dict[str, str]:
    """"tests/<file>:<NAME>" to each module constant in the tests that is a
    bash script."""
    out = {}
    for path in sorted((ROOT / "tests").glob("*.py")):
        for node in ast.parse(path.read_text(), str(path)).body:
            if (isinstance(node, ast.Assign) and isinstance(node.value, ast.Constant)
                    and isinstance(node.value.value, str)
                    and _BASH.match(node.value.value)):
                for t in node.targets:
                    if isinstance(t, ast.Name):
                        out[f"tests/{path.name}:{t.id}"] = node.value.value
    return out


class PlacesTest(unittest.TestCase):
    def test_every_place_that_runs_bash_is_listed(self):
        found = set()
        for path in sources():
            found |= places(path.read_text(), str(path.relative_to(ROOT)))
        self.assertEqual(sorted(found - set(RUNS)), [],
                         "runs bash but is not in RUNS, with the bash it runs")
        self.assertEqual(sorted(set(RUNS) - found), [], "in RUNS but runs no bash now")

    def test_each_listed_bash_is_in_the_scripts(self):
        self.assertEqual(set(RUNS.values()), set(scripts()))

    def test_it_finds_a_run_and_not_a_docstring(self):
        source = ('"""Runs bash -c."""\n'
                  'X = ("nice", "bash", "-s")\n'
                  'def f(s):\n'
                  '    """With bash -c."""\n'
                  '    return [*s, "bash", "-c", s]\n'
                  'def g(s):\n'
                  '    return f"bash -c {s}"\n'
                  'def h(s):\n'
                  '    return ["bash", s]\n')
        self.assertEqual(places(source, "m.py"),
                         {("m.py", "X"), ("m.py", "f"), ("m.py", "g")})

    def test_the_fake_systemd_scripts_are_found(self):
        self.assertLessEqual({"tests/test_timers.py:SYSTEMCTL",
                              "tests/test_timers.py:LOGINCTL"}, set(fakes()))


class CheckedTest(unittest.TestCase):
    def all(self) -> dict[str, str]:
        return {**scripts(), **fakes()}

    def test_bash_reads_each(self):
        for name, text in self.all().items():
            with self.subTest(name):
                done = subprocess.run(["bash", "-n"], input=text, capture_output=True,
                                      text=True, timeout=30)
                self.assertEqual(done.returncode, 0, done.stderr)

    def test_shellcheck_passes_on_each(self):
        if shutil.which("shellcheck") is None:
            self.skipTest("shellcheck is not installed")
        for name, text in self.all().items():
            with self.subTest(name):
                exclude = [f"--exclude={c}" for c in EXCLUDE.get(name, ())]
                done = subprocess.run(["shellcheck", "-s", "bash", *exclude, "-"],
                                      input=text, cwd=ROOT, capture_output=True,
                                      text=True, timeout=60)
                self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
