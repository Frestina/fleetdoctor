"""The README's examples load, and it names every command and flag (ticket 038).

The examples are read out of README.md itself, so the README and what
Fleet doctor accepts cannot drift apart.
"""

import argparse
import contextlib
import io
import os
import re
import shutil
import tempfile
import textwrap
import unittest
from pathlib import Path
from unittest import mock

from fleetdoctor import cli, config, first_run

ROOT = Path(__file__).resolve().parent.parent
README = (ROOT / "README.md").read_text()


def section(title: str) -> str:
    """The text under a "## " heading, up to the next one."""
    parts = re.split(r"^## (.+)\n", README, flags=re.M)
    found = [body for head, body in zip(parts[1::2], parts[2::2]) if head == title]
    if len(found) != 1:
        raise AssertionError(f"README has {len(found)} sections called {title!r}")
    return found[0]


def blocks(text: str, lang: str = "") -> list[str]:
    """The fenced code blocks in text with that language, dedented when the
    block sits in a list item."""
    pattern = rf"^( *)```{lang}\n(.*?)^\1```$"
    return [textwrap.dedent(m.group(2)) for m in re.finditer(pattern, text, re.M | re.S)]


def hosts_example() -> str:
    [text] = blocks(section("The hosts file"))
    return text


def config_example() -> str:
    [text] = blocks(section("Config reference"), "toml")
    return text


class ExamplesTest(unittest.TestCase):
    """The hosts example and the config reference, in a throwaway home."""

    def setUp(self):
        home = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, home)
        self.enterContext(mock.patch.dict(os.environ, {
            "HOME": str(home), "XDG_CONFIG_HOME": str(home / ".config")}))
        hosts = config.hosts_path()
        hosts.parent.mkdir(parents=True)
        hosts.write_text(hosts_example())
        hosts.chmod(0o644)

    def on(self, hostname):
        return mock.patch("socket.gethostname", return_value=hostname)

    def test_the_hosts_example_is_the_three_machines(self):
        self.assertNotIn("local", hosts_example())
        with self.on("anvil"):
            machines = config.hosts()
        self.assertEqual([(m.name, m.ssh_target) for m in machines],
                         [("anvil", "anvil"), ("bench", "bench.lan"),
                          ("crate", "me@192.0.2.30")])

    def test_the_hosts_example_has_what_the_format_says_is_skipped(self):
        lines = hosts_example().splitlines()
        self.assertTrue(lines[0].startswith("#"), "a comment line")
        self.assertIn("", lines, "a blank line")
        self.assertTrue(any("#" in line and not line.startswith("#") for line in lines),
                        "a comment after a machine")

    def test_the_first_run_points_to_the_format(self):
        self.assertIn("[The hosts file](#the-hosts-file)",
                      section("First run on the main machine"))
        self.assertIn("HOSTS.md", section("The hosts file"))

    def test_on_the_main_machine_anvil_is_this_machine(self):
        for hostname in ("anvil", "anvil.example.org"):
            with self.subTest(hostname=hostname), self.on(hostname):
                self.assertEqual([m.name for m in config.hosts() if m.local], ["anvil"])

    def test_copied_to_a_viewer_bench_is_this_machine(self):
        with self.on("bench"):
            self.assertEqual([m.name for m in config.hosts() if m.local], ["bench"])

    def test_copied_to_a_viewer_anvil_is_offered_as_the_main_machine(self):
        out = io.StringIO()
        with self.on("bench"), mock.patch("sys.stdin", io.StringIO("1\n")), \
                contextlib.redirect_stdout(out):
            self.assertEqual(first_run._main_label(), "anvil")
        self.assertIn("  1) anvil\n  2) crate\n", out.getvalue())
        self.assertNotIn("bench", out.getvalue().split("Machines in", 1)[1])

    def test_the_config_reference_loads_beside_it(self):
        path = config.config_path()
        path.parent.mkdir(parents=True)
        path.write_text(config_example())
        path.chmod(0o600)
        for hostname in ("anvil", "bench"):
            with self.subTest(hostname=hostname), self.on(hostname):
                cfg = config.load(path)
                self.assertFalse(cfg.is_viewer)
                self.assertEqual(cfg.machine_names, ("anvil", "bench", "crate"))
                self.assertEqual([c.name for c in cfg.checks],
                                 ["neovim version", "no leftover build dirs"])


def _subcommands(parser: argparse.ArgumentParser) -> dict[str, argparse.ArgumentParser]:
    [action] = [a for a in parser._actions if isinstance(a, argparse._SubParsersAction)]
    listed = {c.dest for c in action._choices_actions}  # those --help shows
    return {name: p for name, p in action.choices.items() if name in listed}


def _flags(parser: argparse.ArgumentParser) -> list[str]:
    return [s for a in parser._actions if a.help != argparse.SUPPRESS
            for s in a.option_strings if s.startswith("--") and s != "--help"]


class CommandsTest(unittest.TestCase):
    """What --help lists, and what the README says of it."""

    parser = cli.build_parser()

    def assertSays(self, pattern):
        """The README matches pattern; on a miss, says the pattern only."""
        if not re.search(pattern, README):
            self.fail(f"README does not say {pattern!r}")

    def test_every_command_and_flag_is_in_the_readme(self):
        for flag in _flags(self.parser):
            with self.subTest(flag=flag):
                self.assertSays(rf"fleetdoctor {re.escape(flag)}\b")
        for name, sub in _subcommands(self.parser).items():
            with self.subTest(command=name):
                self.assertSays(rf"fleetdoctor {name}\b")
            for flag in _flags(sub):
                with self.subTest(command=name, flag=flag):
                    self.assertSays(rf"fleetdoctor {name}\b[^\n`]*{flag}\b")
            for action in sub._actions:
                for choice in action.choices or () if not action.option_strings else ():
                    with self.subTest(command=name, choice=choice):
                        self.assertSays(rf"fleetdoctor {name} {choice}\b")

    def test_json_only_where_it_works(self):
        takes = {name for name, sub in _subcommands(self.parser).items()
                 if "--json" in _flags(sub)}
        self.assertEqual(takes, {"check", "news"})
        said = re.findall(r"fleetdoctor((?: [^\s`-]\S*)*)(?: [^\s`]+)* --json", README)
        self.assertTrue(said)
        for words in said:
            command = words.split()[0] if words.split() else None
            with self.subTest(command=command):
                self.assertTrue(command is None or command in takes)
        self.assertNotIn("any of the above", README)

    def test_the_viewer_forms_of_timers(self):
        text = section("Install") + section("Everyday use")
        for form in ("fleetdoctor timers remove --notify", "fleetdoctor timers remove`",
                     "fleetdoctor timers install --notify", "./install.sh` again"):
            with self.subTest(form=form):
                self.assertIn(form, text)

    def test_the_main_machines_python3(self):
        text = section("Requirements")
        self.assertIn("`ssh <main> python3 --version`", text)
        self.assertIn("`main_command`", text)


class RemovalTest(unittest.TestCase):
    def test_the_manual_steps_reload_systemd_and_warn_of_a_stow_link(self):
        text = section("Removing it")
        rm_units = text.index("rm ~/.config/systemd/user/")
        self.assertGreater(text.index("systemctl --user daemon-reload"), rm_units)
        self.assertIn("stow link into your", text)


if __name__ == "__main__":
    unittest.main()
