"""First run on the main machine (ticket 020) and on a viewer (ticket 021).

Each command test runs fleetdoctor init from a fixture home on anvil, the
main machine, with no config, answering its questions through stdin. The
other machines are fixture homes reached through the fake ssh.

In the fleet below, every machine has the same ~/dotfiles and stows bash
and fleetdrop; only bench stows starship. anvil and bench have a fleetdrop
command in ~/.local/bin, crate has none.
"""

import contextlib
import io
import json
import os
import shlex
import shutil
import stat
import subprocess
import tomllib
from pathlib import Path
from unittest import mock

from fleetdoctor import cli, config, first_run
from tests.fleet import BIN, FleetTest
from tests.test_stow import DOTFILES
from tests.test_timers import FakeSystemd
from tests.test_viewer import ViewerTest

SSH_CONFIG = """\
# Fixture ssh config: only concrete Host entries are machines.
Host *
    ServerAliveInterval 30

Host bench crate
    User someone

Host github.com
    HostName github.com

Host *.example !dock

Match host crate exec "true"
    ForwardX11 no

Host=dock
"""

FLEETWATCH = """\
# label  target  [hostname]
anvil    local
bench    bench
edge     someone@edge
"""

# Picked from: 1) bench 2) crate 3) github.com 4) dock 5) edge
PICK = "1 2"


def snapshot(root: Path) -> dict[str, tuple]:
    """Every path under root, with what it is and holds."""
    seen = {}
    for dirpath, dirnames, filenames in os.walk(root):
        for name in dirnames + filenames:
            path = Path(dirpath, name)
            st = path.lstat()
            if path.is_symlink():
                what = ("link", os.readlink(path))
            elif path.is_dir():
                what = ("dir",)
            else:
                what = ("file", path.read_bytes())
            seen[str(path.relative_to(root))] = (*what, stat.S_IMODE(st.st_mode))
    return seen


class InitTest(FleetTest):
    def setUp(self):
        super().setUp()
        # No ~/.local/bin of the person running the tests, where a fleetdrop
        # may be: commands are looked for on the PATH too.
        self.enterContext(mock.patch.dict(os.environ, {
            "PATH": os.pathsep.join([str(BIN), "/usr/local/bin", "/usr/bin", "/bin"])}))
        self.config = self.fleet.path("anvil", ".config/fleetdoctor/config.toml")
        self.fleet.write("anvil", ".ssh/config", SSH_CONFIG)
        self.fleet.write("anvil", ".config/fleetwatch/hosts", FLEETWATCH)
        for name in self.names:
            for package, files in DOTFILES.items():
                for rel, text in files.items():
                    self.fleet.write(name, f"dotfiles/{package}/{rel}", text)
            self.stow(name, "bash")
            self.stow(name, "fleetdrop")
        self.stow("bench", "starship")
        for name in ("anvil", "bench"):
            self.fleet.write(name, "Projects/fleetdrop/fleetdrop", "#!/bin/sh\n", mode=0o755)
            self.fleet.link(name, ".local/bin/fleetdrop", "../../Projects/fleetdrop/fleetdrop")
        subprocess.run(["git", "init", "-q", str(self.fleet.path("anvil", "dotfiles"))],
                       check=True)

    def stow(self, machine, package):
        """Link a package's files as stow does, one relative link per file."""
        top = self.fleet.path(machine, f"dotfiles/{package}")
        for f in sorted(top.rglob("*")):
            rel = str(f.relative_to(top))
            if f.is_dir() or rel == "README.md":
                continue
            link = self.fleet.path(machine, rel)
            link.parent.mkdir(parents=True, exist_ok=True)
            link.symlink_to(os.path.relpath(f, link.parent))

    def init(self, *answers):
        """(exit code, stdout, stderr) of fleetdoctor init, given these lines."""
        out, err = io.StringIO(), io.StringIO()
        typed = "".join(f"{a}\n" for a in answers)
        with mock.patch("sys.stdin", io.StringIO(typed)), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = cli.main(["init"])
        return code, out.getvalue(), err.getvalue()

    def answers(self, starship="o", fleetdrop="", write="y", timers="n"):
        """The main machine, the name, the machines, the dotfiles, the check,
        the two questions, writing and the timers."""
        return ("m", "", PICK, "", "y", starship, fleetdrop, write, timers)


class ScriptedTest(InitTest):
    def test_from_an_empty_home_to_an_accepted_config(self):
        homes = self.fleet.root / "homes"
        before = snapshot(homes)
        code, out, err = self.init(*self.answers())
        self.assertEqual(code, 0, err)
        self.assertEqual(err, "")

        cfg = config.load(self.config)
        self.assertEqual([(m.name, m.local) for m in cfg.machines],
                         [("anvil", True), ("bench", False), ("crate", False)])
        self.assertEqual(cfg.stow.dir, "~/dotfiles")
        self.assertEqual(cfg.stow.packages, "all")
        self.assertEqual(cfg.stow.only, {"starship": ("bench",)})
        self.assertEqual([r.path for r in cfg.repos], ["~/dotfiles"])
        [tool] = cfg.tools
        self.assertEqual((tool.name, tool.command, tool.path), ("fleetdrop", "fleetdrop", None))
        self.assertEqual(tool.machines, cfg.machine_names)  # shared
        self.assertIn("command = \"fleetdrop\"  # here: ~/Projects/fleetdrop/fleetdrop",
                      self.config.read_text())
        self.assertEqual(stat.S_IMODE(self.config.stat().st_mode), 0o600)
        self.assertIn("Not installed; fleetdoctor timers install installs them later.", out)

        # Only the config was written, on anvil, and nothing on any machine.
        after = snapshot(homes)
        made = {k for k in after if k not in before or after[k] != before[k]}
        self.assertEqual(made, {"anvil/.config/fleetdoctor",
                                "anvil/.config/fleetdoctor/config.toml"})
        self.assertEqual(set(before) - set(after), set())

        # One call to each other machine: the read-only check.
        self.assertEqual(len(self.fleet.calls("bench")), 1)
        self.assertEqual(len(self.fleet.calls("crate")), 1)
        self.assertEqual(self.fleet.calls("dock"), [])

    def test_only_writes_the_only_rule_and_the_check_then_agrees(self):
        code, out, err = self.init(*self.answers())
        self.assertEqual(code, 0, err)
        self.assertIn("starship is stowed on bench, not on anvil, crate.", out)
        self.assertIn('o) only on bench: only.starship = ["bench"]', out)
        self.assertIn('only.starship = ["bench"]\n', self.config.read_text())
        with contextlib.redirect_stdout(io.StringIO()) as shown:
            cli.main(["check", "--json"])
        self.assertNotIn("stow:anvil:starship", shown.getvalue())
        self.assertNotIn("stow:crate:starship", shown.getvalue())

    def test_shared_promises_a_finding_only_where_the_check_gives_one(self):
        # Under packages = "all" crate is judged on its own ~/dotfiles, which
        # has no starship: no finding there until it does.
        shutil.rmtree(self.fleet.path("crate", "dotfiles/starship"))
        code, out, err = self.init(*self.answers(starship="s"))
        self.assertEqual(code, 0, err)
        self.assertIn("starship is stowed on bench, not on anvil; "
                      "not in crate's ~/dotfiles.", out)
        self.assertIn("s) shared: anvil gets a finding until it is there too; crate "
                      "gets one only once its ~/dotfiles holds it and it is not stowed",
                      out)
        with contextlib.redirect_stdout(io.StringIO()) as shown:
            cli.main(["check", "--json"])
        ids = {f["id"] for f in json.loads(shown.getvalue())["findings"]}
        self.assertIn("stow:anvil:starship", ids)
        self.assertNotIn("stow:crate:starship", ids)

    def test_only_on_machines_without_the_package_is_asked_too(self):
        for name in ("anvil", "crate"):
            shutil.rmtree(self.fleet.path(name, "dotfiles/starship"))
        code, out, err = self.init(*self.answers())
        self.assertEqual(code, 0, err)
        self.assertIn("starship is stowed on bench, not in anvil's and crate's "
                      "~/dotfiles.", out)
        self.assertIn("s) shared: anvil, crate get one only once their ~/dotfiles "
                      "holds it and it is not stowed", out)
        self.assertEqual(config.load(self.config).stow.only, {"starship": ("bench",)})

    def test_shared_writes_no_only_rule(self):
        code, out, err = self.init(*self.answers(starship="s"))
        self.assertEqual(code, 0, err)
        self.assertEqual(config.load(self.config).stow.only, {})

    def test_only_on_a_tool_writes_its_machines(self):
        code, out, err = self.init(*self.answers(fleetdrop="o"))
        self.assertEqual(code, 0, err)
        self.assertIn("fleetdrop is there on anvil, bench, not on crate.", out)
        [tool] = config.load(self.config).tools
        self.assertEqual(tool.machines, ("anvil", "bench"))

    def test_the_proposal_is_shown_before_it_is_written(self):
        code, out, err = self.init(*self.answers())
        self.assertEqual(code, 0, err)
        shown, _, asked = out.partition("Write it to")
        self.assertIn(self.config.read_text(), shown)

    def test_no_check_without_permission(self):
        code, out, err = self.init("", "", PICK, "", "n", "y", "n")
        self.assertEqual(code, 0, err)
        self.assertEqual(self.fleet.calls(), [])
        self.assertNotIn("Shared or only?", out)
        self.assertEqual(config.load(self.config).stow.only, {})

    def test_an_unreachable_machine_is_not_known_and_not_clean(self):
        self.fleet.unreachable("crate")
        # crate cannot say whether it has fleetdrop, so it is not asked about.
        code, out, err = self.init("", "", PICK, "", "y", "o", "y", "n")
        self.assertEqual(code, 0, err)
        self.assertIn("crate: unreachable: ", out)
        self.assertIn("starship is stowed on bench, not on anvil; not known on crate.", out)
        self.assertIn("1 machine unreachable", out)
        self.assertEqual(config.load(self.config).stow.only, {"starship": ("bench",)})

    def test_timers_are_offered_after_the_config_is_written(self):
        self.enterContext(mock.patch.dict(os.environ, {
            "XDG_CONFIG_HOME": str(self.fleet.path("anvil", ".config"))}))
        systemd = FakeSystemd(self.fleet, linger="no")
        self.enterContext(systemd.patch)
        code, out, err = self.init(*self.answers(timers="y"), "y")
        self.assertEqual(code, 0, err)
        self.assertIn("installed fleetdoctor-check.timer", out)
        self.assertIn("Turn lingering on now", out)
        self.assertEqual(systemd.linger(), "yes")
        self.assertLess(out.index("Written to"), out.index("Install the timers"))


class DeclineTest(InitTest):
    def test_declining_at_the_end_writes_nothing(self):
        before = snapshot(self.fleet.root / "homes")
        code, out, err = self.init(*self.answers(write="n"))
        self.assertEqual(code, 0, err)
        self.assertIn("Nothing written.", out)
        self.assertNotIn("Install the timers", out)
        self.assertEqual(snapshot(self.fleet.root / "homes"), before)
        self.assertFalse(self.config.parent.exists())

    def test_no_answers_at_all_write_nothing(self):
        before = snapshot(self.fleet.root / "homes")
        code, out, err = self.init()
        self.assertEqual(code, 0, err)
        self.assertIn("Nothing written.", out)
        self.assertEqual(snapshot(self.fleet.root / "homes"), before)
        self.assertEqual(self.fleet.calls(), [])


class ExistingConfigTest(InitTest):
    def test_an_existing_config_is_never_replaced(self):
        self.fleet.write("anvil", ".config/fleetdoctor/config.toml", "# mine\n", mode=0o600)
        code, out, err = self.init(*self.answers())
        self.assertEqual(code, 2)
        self.assertIn("never replaces one", err)
        self.assertEqual(self.config.read_text(), "# mine\n")
        self.assertEqual(self.fleet.calls(), [])

    def test_a_link_to_nothing_there_is_not_replaced_either(self):
        self.fleet.link("anvil", ".config/fleetdoctor/config.toml", "elsewhere.toml")
        code, out, err = self.init(*self.answers())
        self.assertEqual(code, 2)
        self.assertIn("never replaces one", err)
        self.assertFalse(self.fleet.path("anvil", ".config/fleetdoctor/elsewhere.toml").exists())

    def test_a_config_made_while_init_asked_is_not_replaced(self):
        # Made after init looked, before it wrote: create refuses it.
        self.fleet.write("anvil", ".config/fleetdoctor/config.toml", "# mine\n", mode=0o600)
        with self.assertRaisesRegex(config.ConfigError, "is there already"):
            config.create("[machines]\nanvil = { local = true }\n", self.config)
        self.assertEqual(self.config.read_text(), "# mine\n")

    def test_create_writes_only_a_config_that_loads(self):
        with self.assertRaises(config.ConfigError):
            config.create("[machines]\n", self.config)
        self.assertFalse(self.config.exists())


class SshConfigTest(InitTest):
    def hosts(self, text, **extra):
        for rel, more in extra.items():
            self.fleet.write("anvil", rel, more)
        path = self.fleet.write("anvil", ".ssh/config", text)
        return first_run.ssh_hosts(path, self.fleet.home("anvil"))

    def test_wildcards_and_match_blocks_are_skipped(self):
        self.assertEqual(self.hosts(SSH_CONFIG), ["bench", "crate", "github.com", "dock"])

    def test_includes_are_followed_relative_to_dot_ssh(self):
        got = self.hosts("Include config.d/*\nHost bench\n",
                         **{".ssh/config.d/a": "Host crate\nMatch all\n",
                            ".ssh/config.d/b": "Host = dock *.lan\n"})
        self.assertEqual(got, ["crate", "dock", "bench"])

    def test_no_ssh_config_proposes_no_machines(self):
        self.assertEqual(first_run.ssh_hosts(self.fleet.path("anvil", "none"),
                                             self.fleet.home("anvil")), [])


class LookingAroundTest(InitTest):
    def home(self):
        return self.fleet.home("anvil")

    def test_the_dotfiles_dir_is_where_links_lead(self):
        # ~/.bashrc and ~/.profile; ~/.config/fleetdrop/hosts is deeper.
        self.assertEqual(first_run.dotfiles(self.home()), ("~/dotfiles", 2))

    def test_a_dotfiles_dir_by_another_name_is_found_by_its_links(self):
        self.fleet.path("anvil", "dotfiles").rename(self.fleet.path("anvil", "Projects/dots"))
        for rel in (".bashrc", ".profile"):
            self.fleet.path("anvil", rel).unlink()
            self.fleet.link("anvil", rel, f"Projects/dots/bash/{rel}")
        self.assertEqual(first_run.dotfiles(self.home()), ("~/Projects/dots", 2))

    def test_without_links_the_usual_names_are_tried(self):
        # The links into ~/dotfiles now lead nowhere, so name no stow dir.
        self.fleet.path("anvil", "dotfiles").rename(self.fleet.path("anvil", ".dotfiles"))
        self.assertEqual(first_run.dotfiles(self.home()), ("~/.dotfiles", 0))

    def test_plugins_and_links_become_tool_rules(self):
        plugin = ".config/omarchy/plugins/io.example.fleetwatch"
        self.fleet.write("anvil", f"{plugin}/VERSION", "1.0\n")
        self.fleet.write("anvil", f"{plugin}/bin/fleetwatch", "#!/bin/sh\n")
        self.fleet.link("anvil", ".local/bin/fleetwatch",
                        self.fleet.path("anvil", f"{plugin}/bin/fleetwatch"))
        self.fleet.write("anvil", "Projects/dev-plugin/x", "")
        self.fleet.link("anvil", ".config/omarchy/plugins/io.example.dev",
                        self.fleet.path("anvil", "Projects/dev-plugin"))
        self.fleet.write("anvil", ".local/bin/plain", "#!/bin/sh\n")  # not a link
        rules = {r.name: r for r in first_run.tools(self.home())}
        self.assertEqual(sorted(rules), ["fleetdrop", "fleetwatch", "io.example.dev"])
        fw = rules["fleetwatch"]
        self.assertEqual((fw.command, fw.path, fw.version_file),
                         ("fleetwatch", f"~/{plugin}", "VERSION"))
        self.assertEqual(fw.command_here, f"~/{plugin}/bin/fleetwatch")
        self.assertEqual(rules["io.example.dev"].path_here, "~/Projects/dev-plugin")
        self.assertIsNone(rules["io.example.dev"].command)
        self.assertEqual(rules["fleetdrop"].command_here, "~/Projects/fleetdrop/fleetdrop")

    def test_a_proposal_with_awkward_names_still_loads(self):
        p = first_run.Proposal("old.laptop", ["x-1"], "~/dotfiles", ["a b", "c.d"],
                               only={"c.d": ["x-1"]},
                               tools=[first_run.ToolRule("t", command="t",
                                                         command_here="~/odd\nplace")])
        cfg = p.config()
        self.assertEqual(cfg.machine_names, ("old.laptop", "x-1"))
        self.assertEqual(cfg.stow.only, {"c.d": ("x-1",)})
        self.assertIn("# here: ~/odd\\x0aplace", p.text())


class ViewerInitTest(ViewerTest):
    """First run on a viewer (ticket 021): bench, with anvil as the main
    machine, set up as in viewer mode's tests but with no config on bench."""

    def setUp(self):
        super().setUp()
        self.config = self.fleet.path("bench", ".config/fleetdoctor/config.toml")
        self.config.unlink()
        self.systemd = FakeSystemd(self.fleet)
        self.enterContext(self.systemd.patch)

    def init(self, *answers, env=None):
        """(exit code, stdout, stderr) of fleetdoctor init on bench. The fake
        systemctl reads XDG_CONFIG_HOME."""
        return self.view("init", input="".join(f"{a}\n" for a in answers), env={
            "XDG_CONFIG_HOME": str(self.fleet.path("bench", ".config")), **(env or {})})

    def written(self):
        return tomllib.loads(self.config.read_text())

    def test_naming_this_machine_writes_main_and_machine(self):
        code, out, err = self.init("v", "anvil", "1", "y", "n")
        self.assertEqual(code, 0, out + err)
        self.assertIn("anvil answers: fleetdoctor ", out)
        self.assertIn("  1) bench\n  2) crate\n", out)  # not anvil, the main machine
        self.assertEqual(self.written(), {"main": "anvil", "machine": "bench"})
        self.assertEqual(stat.S_IMODE(self.config.stat().st_mode), 0o600)
        cfg = config.load(self.config)
        self.assertEqual((cfg.main, cfg.machine, cfg.ssh_options), ("anvil", "bench", ()))
        # --version, then the machine list: two calls, both as any viewer's.
        calls = self.fleet.calls("anvil")
        self.assertEqual(len(calls), 2)
        self.assertTrue(all(c[:2] == ["-T", "-o"] and "ForwardAgent=no" in c for c in calls))

    def test_naming_none_writes_main_only(self):
        code, out, err = self.init("v", "anvil", "", "y", "n")
        self.assertEqual(code, 0, out + err)
        self.assertEqual(self.written(), {"main": "anvil"})

    def test_a_main_machine_that_does_not_answer_writes_nothing(self):
        before = snapshot(self.fleet.root / "homes")
        code, out, err = self.init("v", "nowhere", "-o IdentityAgent=none", "")
        self.assertEqual(code, 2)
        self.assertEqual(out.count("cannot reach nowhere: ssh: connect to host nowhere "
                                   "port 22: No route to host\n"), 2)
        self.assertIn("nowhere did not answer; nothing written", err)
        self.assertEqual(snapshot(self.fleet.root / "homes"), before)
        self.assertFalse(self.config.exists())

    def test_ssh_options_that_make_it_answer_are_kept(self):
        # anvil answers only with IdentityAgent=none, as with an agent that
        # asks before each use of a key.
        bin_ = self.fleet.root / "agent-bin"
        bin_.mkdir()
        (bin_ / "ssh").write_text(
            "#!/usr/bin/env bash\n"
            'for a; do [[ $a == IdentityAgent=none ]] && exec '
            f'{shlex.quote(str(BIN / "ssh"))} "$@"; done\n'
            'echo "someone@anvil: Permission denied (publickey)." >&2\nexit 255\n')
        (bin_ / "ssh").chmod(0o755)
        env = {"PATH": f"{bin_}{os.pathsep}{os.environ['PATH']}"}
        code, out, err = self.init("v", "anvil", "-A", "-o ConnectTimeout=9",
                                   "-o IdentityAgent=none", "", "y", "n", env=env)
        self.assertEqual(code, 0, out + err)
        self.assertIn("cannot reach anvil: someone@anvil: Permission denied (publickey).",
                      out)
        self.assertIn("ssh_options: -A is never allowed", out)
        self.assertEqual(out.count("cannot reach anvil"), 2)
        self.assertEqual(self.written(),
                         {"main": "anvil", "ssh_options": "-o IdentityAgent=none"})

    def test_a_main_machine_without_fleet_doctor_writes_nothing(self):
        self.fleet.path("anvil", ".local/bin/fleetdoctor").unlink()
        code, out, err = self.init("v", "anvil", "1", "y", "n")
        self.assertEqual(code, 2)
        self.assertIn("Fleet doctor is not installed on anvil: nothing answered as "
                      "fleetdoctor at ~/.local/bin/fleetdoctor (", err)
        self.assertIn("nothing written", err)
        self.assertFalse(self.config.exists())
        self.assertEqual(len(self.fleet.calls("anvil")), 1)

    def test_a_main_machine_without_its_config_gives_no_list(self):
        self.fleet.path("anvil", ".config/fleetdoctor/config.toml").unlink()
        code, out, err = self.init("v", "anvil", "y", "n")
        self.assertEqual(code, 0, out + err)
        self.assertIn("anvil gave no machine list (fleetdoctor: no config at ", out)
        self.assertEqual(self.written(), {"main": "anvil"})

    def test_declining_writes_nothing(self):
        for answers in (("v", "anvil", "1", "n"), ("v", "anvil", "1"), ("v",)):
            with self.subTest(answers=answers):
                code, out, err = self.init(*answers)
                self.assertFalse(self.config.exists())
                self.assertEqual(self.systemd.calls("systemctl"), [])

    def test_the_notification_timer_defaults_to_yes_without_fleetwatch(self):
        code, out, err = self.init("v", "anvil", "", "y", "")
        self.assertEqual(code, 0, out + err)
        self.assertIn("every 10 minutes? [Y/n]", out)
        self.assertIn("installed fleetdoctor-notify.timer", out)
        self.assertEqual(self.systemd.calls("systemctl")[-1],
                         "--user enable --now fleetdoctor-notify.timer")

    def test_with_fleetwatch_it_defaults_to_no(self):
        self.fleet.mkdir("bench", ".config/omarchy/plugins/io.github.frestina.fleetwatch")
        code, out, err = self.init("v", "anvil", "", "y", "")
        self.assertEqual(code, 0, out + err)
        self.assertIn("shows it in its badge already. [y/N]", out)
        self.assertIn("Not installed; fleetdoctor timers install --notify installs it "
                      "later.", out)
        self.assertEqual(self.systemd.calls("systemctl"), [])
