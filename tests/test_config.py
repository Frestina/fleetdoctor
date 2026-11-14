"""Config loading and validation (ticket 002)."""

import datetime
import os
import shlex
import shutil
import tempfile
import textwrap
import unittest
from pathlib import Path
from unittest import mock

from fleetdoctor import collect, config
from fleetdoctor.checks import user as user_check
from fleetdoctor.config import ConfigError

ROOT = Path(__file__).resolve().parent.parent

# The machines are the hosts file's (ConfigTest writes one); a main
# machine's config needs nothing more.
MACHINES = ""
HOSTS = "anvil local  # this one\nbench bench\ncrate crate\n"

# The spec's config example, with fictional machines and paths.
FULL = """
mode = "auto"
unattended = true
notify = "both"
stale_after = "90m"
ssh_options = "-o IdentityAgent=none -p 2222"

[stow]
dir = "~/dotfiles"
packages = ["shell", "prompt"]
only.prompt = ["bench"]
scan_depth = 6

[[repo]]
path = "~/dotfiles"
reference = "anvil"
fetch = true
local_work = false

[[file]]
path = "~/.config/example/hosts"

[[file]]
path = "~/.config/example/monitors.conf"
machines = ["crate"]
same = false

[[tool]]
name = "watcher"
command = "watcher"
path = "~/.config/plugins/example.watcher"
version_file = "VERSION"
process = "watcher"
machines = ["bench"]

[[tool]]
name = "dropper"
command = "dropper"

[[check]]
name = "editor version"
run = "pacman -Q neovim | cut -d' ' -f2"
compare = true

[[check]]
name = "no leftover build dirs"
run = '''
echo ok
'''
machines = ["anvil", "bench"]
fix = 'rm -rf -- "$FD_SUBJECT"'
fix_class = "destructive"

[[approve]]
fix = "stow.link"
machines = ["bench"]

[[approve]]
fix = "user.no leftover build dirs"
machines = ["anvil"]

[[leave]]
finding = "file:crate:~/.config/example/monitors.conf"
scope = "as-is"
fingerprint = "sha256:abc"
note = "crate has its own monitor layout"
added = 2026-10-15

[[leave]]
finding = "stow:*:prompt"
scope = "always"
"""


class ConfigTest(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.dir)
        self.path = self.dir / "config.toml"
        # The hosts file in here, never the real one.
        self.enterContext(mock.patch.dict(os.environ, {"XDG_CONFIG_HOME": str(self.dir)}))
        self.hosts(HOSTS)

    def hosts(self, text, mode=0o644):
        path = self.dir / "fleet" / "hosts"
        path.parent.mkdir(exist_ok=True)
        path.write_text(text)
        path.chmod(mode)
        return path

    def write(self, text, mode=0o600):
        self.path.write_text(textwrap.dedent(text))
        self.path.chmod(mode)
        return self.path

    def load(self, text):
        return config.load(self.write(text))

    def assertError(self, text, *parts):
        with self.assertRaises(ConfigError) as caught:
            self.load(text)
        message = str(caught.exception)
        self.assertNotIn("\n", message)
        for part in parts:
            self.assertIn(part, message)
        return message


class ShapeTest(ConfigTest):
    def test_main_shape(self):
        cfg = self.load(MACHINES)
        self.assertFalse(cfg.is_viewer)
        self.assertIsNone(cfg.main)
        self.assertEqual(cfg.machine_names, ("anvil", "bench", "crate"))
        self.assertEqual(
            cfg.machines,
            (
                config.Machine("anvil", local=True),
                config.Machine("bench"),
                config.Machine("crate"),
            ),
        )
        self.assertEqual(cfg.hosts, cfg.machines)
        self.assertEqual(cfg.path, self.path)

    def test_viewer_shape(self):
        cfg = self.load('main = "anvil"\n')
        self.assertTrue(cfg.is_viewer)
        self.assertEqual(cfg.main, "anvil")
        self.assertEqual(cfg.main_command, "~/.local/bin/fleetdoctor")
        self.assertEqual(cfg.machines, ())

    def test_viewer_with_main_command(self):
        cfg = self.load('main = "anvil"\nmain_command = "~/src/fleetdoctor/bin/fleetdoctor"\n')
        self.assertEqual(cfg.main_command, "~/src/fleetdoctor/bin/fleetdoctor")

    def test_viewer_with_ssh_options(self):
        cfg = self.load('main = "anvil"\nssh_options = "-o IdentityAgent=none -p 2222"\n')
        self.assertEqual(cfg.ssh_options, ("-o", "IdentityAgent=none", "-p", "2222"))
        self.assertEqual(self.load('main = "anvil"\n').ssh_options, ())

    def test_a_viewer_is_the_hosts_files_line_for_this_machine(self):
        self.hosts("anvil anvil\nbench local\n")
        cfg = self.load('main = "anvil"\n')
        self.assertEqual(cfg.machine, "bench")
        self.assertEqual(cfg.target("anvil"), "anvil")
        self.assertEqual(cfg.target("bench"), "bench")  # local: ssh is given the label
        self.assertIsNone(cfg.target("crate"))
        self.hosts("anvil anvil\nbench bench\n")
        self.assertIsNone(self.load('main = "anvil"\n').machine)

    def test_a_viewers_main_machine_is_in_the_hosts_file(self):
        self.hosts("anvil me@192.0.2.10\nbench local\n")
        self.assertEqual(self.load('main = "anvil"\n').target("anvil"), "me@192.0.2.10")
        self.assertError('main = "nowhere"\n', "main: 'nowhere' is not a machine in",
                         str(self.dir / "fleet" / "hosts"))

    def test_machine_is_gone(self):
        for text in ('main = "anvil"\nmachine = "bench"\n', 'machine = "bench"\n'):
            with self.subTest(text=text):
                self.assertError(text, "machine: is gone", "hostname")

    def test_viewer_ssh_options_follow_the_main_machines_rules(self):
        for options, message in (
            ("-A", "-A is never allowed"),
            ("-4A", "-A is never allowed"),
            ("-o ForwardAgent=yes", "ForwardAgent is never allowed"),
            ("-oforwardagent yes", "ForwardAgent is never allowed"),
            ("-N", "-N is never allowed"),
            ("anvil", "'anvil' is not an ssh option"),
        ):
            with self.subTest(options=options):
                self.assertError(f'main = "anvil"\nssh_options = "{options}"\n',
                                 "ssh_options:", message)

    def test_machines_is_gone(self):
        for text in ("[machines]\nanvil = { local = true }\n", 'main = "anvil"\n[machines]\n'):
            with self.subTest(text=text):
                self.assertError(text, "machines: is gone", "the machines are the hosts file",
                                 str(self.dir / "fleet" / "hosts"), "skip = [...]")

    def test_an_empty_config_checks_every_machine(self):
        self.assertEqual(self.load("").machine_names, ("anvil", "bench", "crate"))

    def test_main_machine_key_in_a_viewer_config(self):
        self.assertError('main = "anvil"\nmode = "auto"\n', "mode:", "viewer")

    def test_main_command_in_a_main_config(self):
        self.assertError('main_command = "~/x"\n' + MACHINES, "main_command:")

    def test_unattended_only_in_auto_mode(self):
        for mode in ("", 'mode = "manual"\n'):
            with self.subTest(mode=mode):
                self.assertError(mode + "unattended = true\n" + MACHINES,
                                 'unattended: only goes with mode = "auto"')
        self.assertFalse(self.load('mode = "manual"\nunattended = false\n' + MACHINES)
                         .unattended)

    def test_toml_syntax_error(self):
        self.assertError("[machines\n", str(self.path))

    def test_full_example(self):
        cfg = self.load(FULL)
        self.assertEqual(cfg.mode, "auto")
        self.assertTrue(cfg.unattended)
        self.assertEqual(cfg.notify, "both")
        self.assertEqual(cfg.stale_after, datetime.timedelta(minutes=90))
        self.assertEqual(cfg.ssh_options, ("-o", "IdentityAgent=none", "-p", "2222"))
        self.assertEqual(
            cfg.stow,
            config.Stow(
                dir="~/dotfiles",
                packages=("shell", "prompt"),
                only={"prompt": ("bench",)},
                scan_depth=6,
            ),
        )
        self.assertEqual(cfg.repos, (config.Repo("~/dotfiles", "anvil", True, local_work=False),))
        self.assertEqual(
            cfg.files[1],
            config.File("~/.config/example/monitors.conf", ("crate",), same=False),
        )
        self.assertEqual(
            cfg.tools[0],
            config.Tool(
                "watcher", "watcher", "~/.config/plugins/example.watcher",
                "VERSION", "watcher", ("bench",),
            ),
        )
        self.assertEqual(cfg.checks[1].machines, ("anvil", "bench"))
        self.assertEqual(cfg.checks[1].fix_class, "destructive")
        self.assertEqual(
            cfg.approvals[1],
            config.Approve("user.no leftover build dirs", ("anvil",)),
        )
        self.assertEqual(
            cfg.leaves[0],
            config.Leave(
                "file:crate:~/.config/example/monitors.conf", "as-is", "sha256:abc",
                "crate has its own monitor layout", datetime.date(2026, 10, 15),
            ),
        )


class DefaultsTest(ConfigTest):
    def test_top_level_defaults(self):
        cfg = self.load(MACHINES)
        self.assertEqual(cfg.mode, "manual")
        self.assertFalse(cfg.unattended)
        self.assertEqual(cfg.notify, "auto")
        self.assertEqual(cfg.stale_after, datetime.timedelta(hours=2))
        self.assertEqual(cfg.ssh_options, ())
        self.assertIsNone(cfg.stow)
        for rules in (cfg.repos, cfg.files, cfg.tools, cfg.checks, cfg.approvals,
                      cfg.leaves):
            self.assertEqual(rules, ())

    def test_no_line_is_this_machine(self):
        self.hosts("bench bench\n")
        self.assertEqual(self.load("").machines,
                         (config.Machine("bench"),))

    def test_stow_defaults(self):
        cfg = self.load(MACHINES + '[stow]\ndir = "~/dotfiles"\n')
        self.assertEqual(
            cfg.stow,
            config.Stow(dir="~/dotfiles", packages="all", only={}, scan_depth=4),
        )

    def test_rule_defaults(self):
        cfg = self.load(MACHINES + """
            [[repo]]
            path = "~/dotfiles"
            [[file]]
            path = "~/.config/example/hosts"
            [[tool]]
            name = "dropper"
            command = "dropper"
            [[check]]
            name = "kernel"
            run = "uname -r"
            [[leave]]
            finding = "stow:*:prompt"
            fingerprint = "sha256:abc"
            """)
        self.assertEqual(cfg.repos, (config.Repo("~/dotfiles", "upstream", False, local_work=True),))
        self.assertEqual(
            cfg.files,
            (config.File("~/.config/example/hosts", ("anvil", "bench", "crate"), True),),
        )
        self.assertEqual(
            cfg.tools,
            (config.Tool("dropper", "dropper", None, None, None,
                         ("anvil", "bench", "crate")),),
        )
        self.assertEqual(
            cfg.checks,
            (config.Check("kernel", "uname -r", ("anvil", "bench", "crate"),
                          compare=False, fix=None, fix_class=None),),
        )
        self.assertEqual(
            cfg.leaves,
            (config.Leave("stow:*:prompt", "as-is", "sha256:abc", "", None),),
        )

    def test_viewer_defaults(self):
        cfg = self.load('main = "anvil"\n')
        self.assertEqual(cfg.mode, "manual")
        self.assertFalse(cfg.unattended)
        self.assertEqual(cfg.stale_after, datetime.timedelta(hours=2))

    def test_paths_stay_as_written(self):
        cfg = self.load(MACHINES + '[stow]\ndir = "~/dotfiles"\n')
        self.assertEqual(cfg.stow.dir, "~/dotfiles")


class TypeTest(ConfigTest):
    def test_bad_types(self):
        cases = [
            ('mode = 1\n' + MACHINES, "mode: must be a string, not a whole number"),
            ('unattended = "yes"\n' + MACHINES,
             "unattended: must be true or false, not a string"),
            ('stale_after = 2\n' + MACHINES, "stale_after: must be a string"),
            ('ssh_options = ["-4"]\n' + MACHINES, "ssh_options: must be a string"),
            ('skip = "bench"\n', "skip: must be a list, not a string"),
            (MACHINES + '[stow]\ndir = "~/d"\nscan_depth = true\n',
             "stow.scan_depth: must be a whole number, not true or false"),
            (MACHINES + '[stow]\ndir = "~/d"\nscan_depth = 4.5\n',
             "stow.scan_depth: must be a whole number, not a number"),
            (MACHINES + '[stow]\ndir = "~/d"\npackages = 3\n',
             "stow.packages: must be a string or a list"),
            (MACHINES + '[stow]\ndir = "~/d"\npackages = ["a", 2]\n',
             "stow.packages[2]: must be a string"),
            (MACHINES + '[stow]\ndir = "~/d"\nonly.prompt = "bench"\n',
             "stow.only.prompt: must be a list of machines, not a string"),
            (MACHINES + '[[file]]\npath = "~/f"\nmachines = "bench"\n',
             "file[1].machines: must be a list, not a string"),
            (MACHINES + '[[file]]\npath = "~/f"\nmachines = [1]\n',
             "file[1].machines[1]: must be a string, not a whole number"),
            (MACHINES + '[[repo]]\npath = "~/d"\nfetch = "no"\n',
             "repo[1].fetch: must be true or false"),
            (MACHINES + '[[repo]]\npath = "~/d"\nlocal_work = "no"\n',
             "repo[1].local_work: must be true or false, not a string"),
            (MACHINES + '[[check]]\nname = "x"\nrun = "true"\ncompare = 1\n',
             "check[1].compare: must be true or false, not a whole number"),
            (MACHINES + '[[leave]]\nfinding = "a:b:c"\nscope = "always"\n'
             'added = "2026-10-15"\n',
             "leave[1].added: must be a date, not a string"),
            (MACHINES + '[[leave]]\nfinding = "a:b:c"\nscope = "always"\n'
             "added = 2026-10-15T10:00:00\n",
             "leave[1].added: must be a date such as"),
            (MACHINES + '[stow]\ndir = "~/d"\n[stow.x]\n', "stow.x: unknown key"),
            (MACHINES + '[repo]\npath = "~/d"\n', "repo: must be tables, each written [[repo]]"),
            (MACHINES + 'stow = "~/d"\n', "stow: must be a table"),
            ('main = 1\n', "main: must be a string"),
        ]
        for text, expected in cases:
            with self.subTest(expected=expected):
                self.assertError(text, expected, str(self.path))

    def test_bad_values(self):
        cases = [
            ('mode = "sometimes"\n' + MACHINES, 'mode: must be "manual" or "auto"'),
            ('notify = "email"\n' + MACHINES, "notify: must be"),
            ('skip = ["nowhere"]\n', "skip[1]: 'nowhere' is not a machine in"),
            ('skip = ["anvil", "bench", "crate"]\n', "skip: leaves none of the machines"),
            ('main = "a b"\n', "main: 'a b' is not an ssh alias"),
            ('main = "anvil"\nmain_command = "fleetdoctor"\n',
             "main_command: must start with ~/ or /"),
            (MACHINES + '[stow]\npackages = "all"\n', "stow.dir: is required"),
            (MACHINES + '[stow]\ndir = "dotfiles"\n', "stow.dir: must start with ~/ or /"),
            (MACHINES + '[stow]\ndir = "~/d"\npackages = "some"\n',
             'stow.packages: must be "all" or a list'),
            (MACHINES + '[stow]\ndir = "~/d"\npackages = ["../x"]\n',
             "stow.packages[1]: '../x' is not a stow package name"),
            (MACHINES + '[stow]\ndir = "~/d"\npackages = ["a"]\nonly.b = ["bench"]\n',
             "stow.only.b: 'b' is not in stow.packages"),
            (MACHINES + '[stow]\ndir = "~/d"\nonly.prompt = ["nowhere"]\n',
             "stow.only.prompt[1]: 'nowhere' is not a machine Fleet doctor checks"),
            (MACHINES + '[stow]\ndir = "~/d"\nscan_depth = 0\n',
             "stow.scan_depth: must be 1 or more"),
            (MACHINES + "[[repo]]\nfetch = true\n", "repo[1].path: is required"),
            (MACHINES + '[[repo]]\npath = "~/d"\nreference = "nowhere"\n',
             'repo[1].reference: must be "upstream" or a machine'),
            (MACHINES + '[[repo]]\npath = "~/d"\n[[repo]]\npath = "~/d"\n',
             "repo[2].path: '~/d' is listed twice"),
            (MACHINES + '[[file]]\npath = "~/f"\nmachines = []\n',
             "file[1].machines: is empty"),
            (MACHINES + '[[file]]\npath = "~/f\\nx"\n', "file[1].path: must be non-empty, on one line"),
            (MACHINES + '[[tool]]\nname = "t"\n',
             "tool[1]: needs at least one of command, path, process"),
            (MACHINES + '[[tool]]\nname = "t"\ncommand = "t"\nversion_file = "V"\n',
             "tool[1].version_file: needs path"),
            (MACHINES + '[[tool]]\nname = "a:b"\ncommand = "t"\n',
             "tool[1].name: may not contain ':'"),
            (MACHINES + '[[tool]]\nname = "t"\ncommand = "~/bin/t"\n',
             "tool[1].command: must be a file name"),
            (MACHINES + '[[tool]]\nname = "t"\nprocess = ".."\n',
             "tool[1].process: must be a file name"),
            (MACHINES + '[[tool]]\nname = "t"\npath = "~/t"\nversion_file = "../V"\n',
             "tool[1].version_file: must be a path inside path"),
            (MACHINES + '[[tool]]\nname = "t"\npath = "~/t"\nversion_file = "/V"\n',
             "tool[1].version_file: must be a path inside path"),
            (MACHINES + '[[tool]]\nname = "t"\ncommand = "t"\nmachines = ["nowhere"]\n',
             "tool[1].machines[1]: 'nowhere' is not a machine Fleet doctor checks"),
            (MACHINES + '[[tool]]\nname = "t"\ncommand = "t"\nmachines = []\n',
             "tool[1].machines: is empty"),
            (MACHINES + '[[check]]\nname = "x"\nrun = "  "\n', "check[1].run: is empty"),
            (MACHINES + '[[check]]\nname = "x"\nrun = "true"\nfix = "rm x"\n',
             "check[1].fix_class: is required with fix"),
            (MACHINES + '[[check]]\nname = "x"\nrun = "true"\nfix_class = "normal"\n',
             "check[1].fix_class: there is no fix to class"),
            (MACHINES + '[[check]]\nname = "x"\nrun = "true"\nfix = "rm x"\n'
             'fix_class = "safe"\n', "check[1].fix_class: must be"),
            (MACHINES + '[[check]]\nname = "x"\nrun = "true"\n'
             '[[check]]\nname = "x"\nrun = "false"\n', "check[2].name: 'x' is listed twice"),
            (MACHINES + '[[approve]]\nfix = "stow.lnik"\nmachines = ["bench"]\n',
             "approve[1].fix: 'stow.lnik' is not a fix kind"),
            (MACHINES + '[[check]]\nname = "x"\nrun = "true"\n'
             '[[approve]]\nfix = "user.x"\nmachines = ["bench"]\n',
             "approve[1].fix: 'user.x' is not a fix kind"),
            (MACHINES + '[[approve]]\nfix = "stow.link"\n',
             "approve[1].machines: is required"),
            (MACHINES + '[[approve]]\nfix = "stow.link"\nmachines = ["nowhere"]\n',
             "approve[1].machines[1]: 'nowhere' is not a machine Fleet doctor checks"),
            (MACHINES + '[[leave]]\nfinding = "stow-prompt"\nscope = "always"\n',
             "leave[1].finding: must be <check>:<machine>:<subject>"),
            (MACHINES + '[[leave]]\nfinding = "a:b:c"\nscope = "forever"\n',
             'leave[1].scope: must be "as-is" or "always"'),
            (MACHINES + '[[leave]]\nfinding = "a:b:c"\n',
             'leave[1].fingerprint: is required with scope = "as-is"'),
            (MACHINES + '[[leave]]\nfinding = "a:b:c"\nscope = "always"\n'
             'fingerprint = "sha256:abc"\n',
             'leave[1].fingerprint: only goes with scope = "as-is"'),
        ]
        for text, expected in cases:
            with self.subTest(expected=expected):
                self.assertError(text, expected)

    def test_a_run_snippet_over_the_limit_is_refused(self):
        def text(size):
            return MACHINES + f'[[check]]\nname = "huge"\nrun = "{"#" * size}"\n'
        self.assertEqual(len(self.load(text(config.MAX_RUN)).checks[0].run),
                         config.MAX_RUN)
        self.assertError(text(config.MAX_RUN + 1),
                         f"check[1].run: check 'huge' is {config.MAX_RUN + 1} bytes",
                         "over the limit of 65536 bytes (64 KiB)")

    def test_a_fix_snippet_over_the_limit_is_refused(self):
        def text(size):
            return (MACHINES + '[[check]]\nname = "huge fix"\nrun = "echo ok"\n'
                    f'fix = "{"#" * size}"\nfix_class = "normal"\n')
        self.assertEqual(len(self.load(text(config.MAX_RUN)).checks[0].fix),
                         config.MAX_RUN)
        self.assertError(text(config.MAX_RUN + 1),
                         f"check[1].fix: check 'huge fix' is {config.MAX_RUN + 1} bytes",
                         "over the limit of 65536 bytes (64 KiB)")

    def test_the_limit_leaves_room_in_the_call(self):
        # The longest snippet, with the helpers before it, still fits.
        rule = config.Check(name="huge", run="#" * config.MAX_RUN, machines=("bench",))
        collect.build_script([user_check.check(rule)], "nonce")

    def test_finding_subject_may_contain_colons(self):
        cfg = self.load(MACHINES + '[[leave]]\nfinding = "user.x:bench:a:b"\n'
                        'scope = "always"\n')
        self.assertEqual(cfg.leaves[0].finding, "user.x:bench:a:b")

    def test_machine_alias_with_dots(self):
        self.hosts("box.example box.example\n")
        self.assertEqual(self.load("").machine_names, ("box.example",))


class UnknownKeyTest(ConfigTest):
    def test_unknown_keys_name_their_full_path(self):
        cases = [
            ('mdoe = "auto"\n' + MACHINES, "mdoe: unknown key"),
            (MACHINES + '[stow]\ndir = "~/d"\nonyl.prompt = ["bench"]\n',
             "stow.onyl: unknown key"),
            (MACHINES + '[[repo]]\npath = "~/d"\n[[repo]]\npath = "~/e"\nfech = true\n',
             "repo[2].fech: unknown key"),
            (MACHINES + '[[file]]\npath = "~/f"\nsmae = false\n', "file[1].smae: unknown key"),
            (MACHINES + '[[tool]]\nname = "t"\ncommand = "t"\nproces = "t"\n',
             "tool[1].proces: unknown key"),
            (MACHINES + '[[check]]\nname = "x"\nrun = "true"\ncomapre = true\n',
             "check[1].comapre: unknown key"),
            (MACHINES + '[[approve]]\nfix = "stow.link"\nmachines = ["bench"]\nall = true\n',
             "approve[1].all: unknown key"),
            (MACHINES + '[[leave]]\nfinding = "a:b:c"\nscope = "always"\nnotes = ""\n',
             "leave[1].notes: unknown key"),
            ('main = "anvil"\nmain_comand = "~/x"\n', "main_comand: unknown key"),
        ]
        for text, expected in cases:
            with self.subTest(expected=expected):
                self.assertError(text, expected)


class DurationTest(ConfigTest):
    def test_good_durations(self):
        cases = {
            "2h": datetime.timedelta(hours=2),
            "90m": datetime.timedelta(minutes=90),
            "1h30m": datetime.timedelta(minutes=90),
            "45s": datetime.timedelta(seconds=45),
            "1d": datetime.timedelta(days=1),
        }
        for text, expected in cases.items():
            with self.subTest(text=text):
                cfg = self.load(f'stale_after = "{text}"\n' + MACHINES)
                self.assertEqual(cfg.stale_after, expected)

    def test_bad_durations(self):
        for text in ("2 hours", "2", "h", "", "-1h", "1.5h", "2H", "2h "):
            with self.subTest(text=text):
                self.assertError(f'stale_after = "{text}"\n' + MACHINES,
                                 "stale_after: must be a duration such as")

    def test_zero_duration(self):
        self.assertError('stale_after = "0h"\n' + MACHINES,
                         "stale_after: must be longer than zero")


class SshOptionsTest(ConfigTest):
    def options(self, text):
        return self.load(f"ssh_options = {text!r}\n" + MACHINES).ssh_options

    def test_split_like_a_shell(self):
        self.assertEqual(
            self.options("-o 'IdentityAgent none' -4 -i ~/.ssh/k -oConnectTimeout=9"),
            ("-o", "IdentityAgent none", "-4", "-i", "~/.ssh/k", "-oConnectTimeout=9"),
        )

    def test_refused(self):
        cases = [
            ("-A", "-A is never allowed"),
            ("-4A", "-A is never allowed"),
            ("-o ForwardAgent=yes", "ForwardAgent is never allowed"),
            ("-oforwardagent yes", "ForwardAgent is never allowed"),
            ("-o 'ForwardAgent yes'", "ForwardAgent is never allowed"),
            ("evil.example", "'evil.example' is not an ssh option"),
            ("-o IdentityAgent=none other", "'other' is not an ssh option"),
            ("--", "'--' is not an ssh option"),
            ("-Z", "-Z is not an ssh option"),
            ("-o", "-o needs a value"),
            ("-o 'unclosed", "ssh_options: No closing quotation"),
        ]
        for text, expected in cases:
            with self.subTest(text=text):
                self.assertError(f"ssh_options = {text!r}\n" + MACHINES,
                                 "ssh_options: ", expected)

    def test_whether_they_set_an_option(self):
        """IdentityAgent in any spelling ssh takes (ticket 035)."""
        cases = [
            ("-o IdentityAgent=none", True),
            ("-oidentityagent=/run/x", True),
            ("-o 'IdentityAgent none'", True),
            ("-o ' IDENTITYAGENT = none'", True),
            ("-4o IdentityAgent=none", True),
            ("-p 2222 -o IdentityAgent=none", True),
            ("", False),
            ("-o IdentityFile=~/.ssh/k", False),
            ("-o IdentitiesOnly=yes", False),
            ("-i IdentityAgent", False),
            ("-o ConnectTimeout=10", False),
        ]
        for text, sets in cases:
            with self.subTest(text=text):
                self.assertIs(config.sets_option(self.options(text), "IdentityAgent"), sets)

    def test_options_that_stop_the_remote_command_are_refused(self):
        cases = [
            ("-N", "N"), ("-n", "n"), ("-f", "f"), ("-G", "G"), ("-V", "V"),
            ("-W host:22", "W"), ("-s", "s"), ("-O check", "O"), ("-Q cipher", "Q"),
            ("-4N", "N"), ("-o IdentityAgent=none -Wlocalhost:22", "W"),
        ]
        for text, letter in cases:
            with self.subTest(text=text):
                self.assertError(f"ssh_options = {text!r}\n" + MACHINES,
                                 f"ssh_options: -{letter} is never allowed",
                                 "does not run the checks")

    def test_the_o_spellings_that_stop_the_remote_command_are_refused(self):
        """Ticket 054: on the main machine's config and a viewer's."""
        settings = [
            ("SessionType", "none"), ("SessionType", "subsystem"),
            ("StdinNull", "yes"), ("StdinNull", "true"),
            ("ForkAfterAuthentication", "yes"), ("ForkAfterAuthentication", "True"),
            ("RemoteCommand", "uptime"), ("RemoteCommand", "None"),
        ]
        spellings = [
            lambda k, v: f"-o{k}={v}",
            lambda k, v: f"-o {k}={v}",
            lambda k, v: f"-o '{k} {v}'",
            lambda k, v: f"-o '{k.upper()} = {v}'",
            lambda k, v: f"-4o {k.lower()}={v}",
            lambda k, v: f"-o IdentityAgent=none -o{k}={v}",
        ]
        configs = [("main", MACHINES), ("viewer", 'main = "anvil"\n')]
        for key, value in settings:
            for spell in spellings:
                text = spell(key, value)
                for kind, rest in configs:
                    with self.subTest(text=text, config=kind):
                        self.assertError(f"ssh_options = {text!r}\n" + rest,
                                         f"ssh_options: -o {key}={value} is never allowed",
                                         "ssh does not run the checks")

    def test_the_o_spellings_that_leave_the_remote_command_load(self):
        cases = [
            "-o SessionType=default", "-o 'sessiontype Default'",
            "-o StdinNull=no", "-oStdinNull=false",
            "-o ForkAfterAuthentication=no",
            "-o RemoteCommand=none", "-o 'RemoteCommand none'",
            "-o IdentityAgent=none",
        ]
        for text in cases:
            for rest in (MACHINES, 'main = "anvil"\n'):
                with self.subTest(text=text, config=rest):
                    self.assertEqual(
                        self.load(f"ssh_options = {text!r}\n" + rest).ssh_options,
                        tuple(shlex.split(text)))


class FileTest(ConfigTest):
    def test_missing_file_points_at_init(self):
        missing = self.dir / "nowhere" / "config.toml"
        with self.assertRaises(ConfigError) as caught:
            config.load(missing)
        self.assertEqual(
            str(caught.exception),
            f"no config at {missing}; run fleetdoctor init to make one",
        )

    def test_group_writable_is_refused(self):
        self.write(MACHINES, mode=0o620)
        with self.assertRaises(ConfigError) as caught:
            config.load(self.path)
        message = str(caught.exception)
        self.assertIn("refusing to run", message)
        self.assertIn("writable by group or others (mode 620)", message)
        self.assertIn("holds code that runs on every machine", message)
        self.assertIn(f"chmod go-w {self.path}", message)

    def test_other_writable_is_refused(self):
        self.write(MACHINES, mode=0o602)
        with self.assertRaisesRegex(ConfigError, "writable by group or others"):
            config.load(self.path)

    def test_readable_by_others_is_fine(self):
        self.write(MACHINES, mode=0o644)
        self.assertEqual(config.load(self.path).machine_names, ("anvil", "bench", "crate"))

    def test_not_owned_by_the_user_is_refused(self):
        self.write(MACHINES)
        with mock.patch("os.getuid", return_value=os.getuid() + 1):
            with self.assertRaisesRegex(ConfigError, "refusing to run: .* is owned by uid"):
                config.load(self.path)

    def test_safety_is_checked_on_the_link_target(self):
        target = self.write(MACHINES, mode=0o664)
        link = self.dir / "linked.toml"
        link.symlink_to(target)
        with self.assertRaisesRegex(ConfigError, "writable by group or others"):
            config.load(link)

    def test_a_directory_is_refused(self):
        with self.assertRaises(ConfigError):
            config.load(self.dir)


class PathTest(unittest.TestCase):
    def test_xdg_config_home(self):
        with mock.patch.dict(os.environ, {"XDG_CONFIG_HOME": "/srv/conf"}):
            self.assertEqual(config.config_path(),
                             Path("/srv/conf/fleet/doctor/config.toml"))
            self.assertEqual(config.hosts_path(), Path("/srv/conf/fleet/hosts"))

    def test_falls_back_to_dot_config(self):
        for xdg in ("", "relative/conf"):
            with self.subTest(xdg=xdg):
                with mock.patch.dict(os.environ, {"XDG_CONFIG_HOME": xdg,
                                                  "HOME": "/home/someone"}):
                    self.assertEqual(
                        config.config_path(),
                        Path("/home/someone/.config/fleet/doctor/config.toml"),
                    )

    def test_load_reads_the_default_path(self):
        home = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, home)
        path = home / "fleet" / "doctor" / "config.toml"
        path.parent.mkdir(parents=True)
        path.write_text('main = "anvil"\n')
        (home / "fleet" / "hosts").write_text("anvil anvil\n")
        path.chmod(0o600)
        with mock.patch.dict(os.environ, {"XDG_CONFIG_HOME": str(home)}):
            self.assertEqual(config.load().main, "anvil")


class HostsTest(ConfigTest):
    """The hosts file, read as HOSTS.md in the Fleet repo says."""

    def test_comments_blank_lines_and_extra_columns(self):
        self.hosts("# mine\n\nanvil local\t# here\nbench  me@bench.lan  bench  later  fields\n")
        cfg = self.load("")
        self.assertEqual(cfg.machines, (config.Machine("anvil", local=True),
                                        config.Machine("bench", target="me@bench.lan")))

    def test_this_machine_by_hostname_in_full_or_short(self):
        # The line's hostname against this one's in full, or up to the first dot.
        with mock.patch("socket.gethostname", return_value="anvil.example.org"):
            for hostname in ("anvil.example.org", "anvil"):
                with self.subTest(hostname=hostname):
                    self.hosts(f"anvil anvil.lan {hostname}\nbench bench bench\n")
                    self.assertEqual(self.load("").machines[0],
                                     config.Machine("anvil", local=True, target="anvil.lan"))
                    self.assertFalse(self.load("").machines[1].local)
        with mock.patch("socket.gethostname", return_value="anvil"):
            self.hosts("anvil anvil.lan anvil.example.org\n")
            self.assertFalse(self.load("").machines[0].local)

    def test_skip_leaves_machines_out(self):
        cfg = self.load('skip = ["crate"]\n')
        self.assertEqual(cfg.machine_names, ("anvil", "bench"))
        self.assertEqual(len(cfg.hosts), 3)
        self.assertError('skip = ["crate"]\n[[file]]\npath = "~/f"\nmachines = ["crate"]\n',
                         "file[1].machines[1]: 'crate' is not a machine Fleet doctor checks")

    def test_errors_name_the_line(self):
        hosts = str(self.dir / "fleet" / "hosts")
        for text, expected in (
            ("anvil local\nbench\n", "line 2: 'bench' has no ssh target"),
            ("anvil local\nbench bench\nbench crate\n", "line 3: bench is listed twice"),
            ("a:b a\n", "line 1: 'a:b' cannot be a machine's name in Fleet doctor"),
            ("-x a\n", "line 1: '-x' cannot be a machine's name"),
            ("bench -oProxyCommand=x\n", "line 1: '-oProxyCommand=x' is not an ssh target"),
            ("bench be\x1bnch\n", "is not an ssh target"),
            ("anvil local\nbench local\n", "anvil, bench are each this machine"),
        ):
            with self.subTest(expected=expected):
                self.hosts(text)
                message = self.assertError("", expected, hosts)
                self.assertNotIn(str(self.path), message)

    def test_a_hosts_file_without_machines(self):
        self.hosts("# none yet\n")
        self.assertError("", "fleet/hosts lists no machines")

    def test_no_hosts_file(self):
        (self.dir / "fleet" / "hosts").unlink()
        self.assertError("", "no list of machines at", "fleetdoctor init writes one")

    def test_a_hosts_file_others_can_write_is_refused(self):
        self.hosts(HOSTS, mode=0o664)
        self.assertError("", "is writable by group or others",
                         "it says where checks and fixes run")

    def test_a_linked_hosts_file_is_read(self):
        real = self.dir / "dotfiles-hosts"
        real.write_text(HOSTS)
        (self.dir / "fleet" / "hosts").unlink()
        (self.dir / "fleet" / "hosts").symlink_to(real)
        self.assertEqual(self.load("").machine_names, ("anvil", "bench", "crate"))

    def test_ensure_hosts_writes_this_machine_once(self):
        (self.dir / "fleet" / "hosts").unlink()
        (self.dir / "fleet").rmdir()
        with mock.patch("socket.gethostname", return_value="anvil.example.org"):
            self.assertTrue(config.ensure_hosts())
            text = (self.dir / "fleet" / "hosts").read_text()
            self.assertEqual(text, config.HOSTS_TEMPLATE.format(
                short="anvil", name="anvil.example.org"))
            self.assertTrue(text.endswith("\nanvil  anvil  anvil.example.org\n"))
            self.assertFalse(config.ensure_hosts())
            self.assertEqual(self.load("").machines,
                             (config.Machine("anvil", local=True),))
        (self.dir / "fleet" / "hosts").unlink()
        (self.dir / "fleet" / "hosts").symlink_to(self.dir / "nothing")
        self.assertFalse(config.ensure_hosts())  # a link to nothing is not replaced
        self.assertFalse((self.dir / "nothing").exists())


class OnlyReaderTest(unittest.TestCase):
    def test_nothing_else_imports_tomllib(self):
        readers = [
            p.relative_to(ROOT).as_posix()
            for p in sorted((ROOT / "fleetdoctor").rglob("*.py"))
            if "tomllib" in p.read_text()
        ]
        self.assertEqual(readers, ["fleetdoctor/config.py"])


if __name__ == "__main__":
    unittest.main()
