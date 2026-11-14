"""First run on the main machine (ticket 020) and on a viewer (ticket 021).

Each command test runs fleetdoctor init from a fixture home on anvil, the
main machine, with no config, answering its questions through stdin. The
machines are anvil's hosts file's: anvil itself, and bench and crate,
fixture homes reached through the fake ssh.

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
import unittest
from unittest import mock

from fleetdoctor import cli, config, first_run, judging
from fleetdoctor.config import Machine
from tests.fleet import BIN, FleetTest, snapshot
from tests.test_judging import SLOW_IGNORE, SLOW_NAME
from tests.test_stow import DOTFILES
from tests.test_timers import FakeSystemd
from tests.test_viewer import ViewerTest


class InitTest(FleetTest):
    def setUp(self):
        super().setUp()
        # No ~/.local/bin of the person running the tests, where a fleetdrop
        # may be: commands are looked for on the PATH too.
        self.enterContext(mock.patch.dict(os.environ, {
            "PATH": os.pathsep.join([str(BIN), "/usr/local/bin", "/usr/bin", "/bin"])}))
        self.config = self.fleet.path("anvil", ".config/fleet/doctor/config.toml")
        self.hosts = self.fleet.path("anvil", ".config/fleet/hosts")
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

    def answers(self, starship="o", fleetdrop="", write="y", timers="n", skip="",
                options="", keep=""):
        """The main machine, skip, the dotfiles, ssh options, the check, the
        two questions, keeping IdentityAgent=none, writing and the timers."""
        return ("m", skip, "", options, "y", starship, fleetdrop, keep, write, timers)


class ScriptedTest(InitTest):
    def test_from_an_empty_home_to_an_accepted_config(self):
        homes = self.fleet.root / "homes"
        before = snapshot(homes)
        code, out, err = self.init(*self.answers())
        self.assertEqual(code, 0, err)
        self.assertEqual(err, "")

        self.assertIn(f"The machines are those in {self.hosts}, which every Fleet tool "
                      "shares: anvil (this machine), bench, crate.", out)
        cfg = config.load(self.config)
        self.assertEqual([(m.name, m.local) for m in cfg.machines],
                         [("anvil", True), ("bench", False), ("crate", False)])
        self.assertNotIn("[machines]", self.config.read_text())
        self.assertEqual(cfg.stow.dir, "~/dotfiles")
        self.assertEqual(cfg.stow.packages, "all")
        self.assertEqual(cfg.stow.only, {"starship": ("bench",)})
        self.assertEqual([(r.path, r.local_work) for r in cfg.repos], [("~/dotfiles", True)])
        self.assertIn('local_work = true  # false leaves uncommitted and unpushed work to '
                      'fleetlog\n', self.config.read_text())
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
        self.assertEqual(made, {"anvil/.config/fleet/doctor",
                                "anvil/.config/fleet/doctor/config.toml"})
        self.assertEqual(set(before) - set(after), set())

        # Two calls to each other machine: the read-only check, then true
        # without the agent, whose option was kept.
        for name in ("bench", "crate"):
            bare, check = sorted(self.fleet.calls(name), key=len)
            self.assertEqual(check[check.index("--") + 1:], [name, "nice", "-n", "10",
                                                              "bash", "-s"])
            self.assertEqual(bare[bare.index("--") - 2:], ["-o", "IdentityAgent=none", "--",
                                                            name, "true"])
        self.assertEqual(cfg.ssh_options, ("-o", "IdentityAgent=none"))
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
        code, out, err = self.init("", "", "", "", "n", "y", "n")
        self.assertEqual(code, 0, err)
        self.assertEqual(self.fleet.calls(), [])
        self.assertNotIn("without your ssh agent", out)
        self.assertNotIn("Shared or only?", out)
        self.assertEqual(config.load(self.config).stow.only, {})

    def test_an_unreachable_machine_is_not_known_and_not_clean(self):
        self.fleet.unreachable("crate")
        # crate cannot say whether it has fleetdrop, so it is not asked about.
        code, out, err = self.init("", "", "", "", "y", "o", "", "y", "n")
        self.assertEqual(code, 0, err)
        self.assertIn("crate: unreachable: ", out)
        self.assertIn("calling bench again, without your ssh agent", out)
        self.assertIn("starship is stowed on bench, not on anvil; "
                      "not known on crate (unreachable).", out)
        self.assertIn("1 machine unreachable", out)
        self.assertEqual(config.load(self.config).stow.only, {"starship": ("bench",)})

    @unittest.skipIf(os.geteuid() == 0, "root reads every directory")
    def test_a_machine_the_stow_check_could_not_tell_is_named_with_why(self):
        locked = self.fleet.mkdir("crate", ".config/locked")
        locked.chmod(0)
        self.addCleanup(locked.chmod, 0o700)
        code, out, err = self.init(*self.answers())
        self.assertEqual(code, 0, err)
        self.assertRegex(out, r"starship is stowed on bench, not on anvil; not known on "
                              r"crate \(exit 1: find: .*locked.*: Permission denied\)\.")
        self.assertEqual(config.load(self.config).stow.only, {"starship": ("bench",)})

    def test_a_stow_judge_past_its_limit_asks_nothing_and_init_goes_on(self):
        """Ticket 056: the stow packages are not asked about, and init says why."""
        self.fleet.write("bench", "dotfiles/bash/.stow-local-ignore", SLOW_IGNORE)
        self.fleet.write("bench", f"dotfiles/bash/{SLOW_NAME}", "\n")
        # No starship question: fleetdrop, keeping the option, writing, the timers.
        with mock.patch.object(judging, "LIMIT", 1):
            code, out, err = self.init("m", "", "", "", "y", "", "", "y", "n")
        self.assertEqual(code, 0, err)
        self.assertIn("  the stow packages were not asked about: not known on anvil, bench, "
                      "crate (judging took over 1s)\n", out)
        self.assertNotIn("starship is stowed", out)
        self.assertIn("fleetdrop is there on anvil, bench, not on crate.", out)
        self.assertIn("Written to", out)
        cfg = config.load(self.config)
        self.assertEqual((cfg.stow.dir, cfg.stow.only), ("~/dotfiles", {}))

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


class HostsFileTest(InitTest):
    def test_skip_in_the_config_leaves_a_machine_out(self):
        self.fleet.hosts("anvil local\nbench bench\ncrate crate\n")
        code, out, err = self.init(*self.answers())
        self.assertEqual(code, 0, err)
        self.assertIn("Leave any of them out, so they are never checked (skip)?", out)
        self.assertIn("skip = [\"<label>\"] leaves some out", self.config.read_text())

    def test_without_one_this_machine_alone_and_it_is_written_with_the_config(self):
        self.hosts.unlink()
        with mock.patch("socket.gethostname", return_value="anvil.example.org"):
            code, out, err = self.init("m", "", "y", "n")
            self.assertEqual(code, 0, err)
            self.assertIn(f"There is no list of machines yet, {self.hosts}", out)
            self.assertIn(f"and the list of machines to {self.hosts}?", out)
            self.assertEqual(self.hosts.read_text(), config.HOSTS_TEMPLATE.format(
                short="anvil", name="anvil.example.org"))
            self.assertEqual(config.load(self.config).machines, (Machine("anvil", local=True),))
        self.assertEqual(self.fleet.calls(), [])  # one machine: nothing to compare

    def test_without_one_declining_writes_neither(self):
        self.hosts.unlink()
        before = snapshot(self.fleet.root / "homes")
        with mock.patch("socket.gethostname", return_value="anvil"):
            code, out, err = self.init("m", "", "n")
        self.assertEqual(code, 0, err)
        self.assertIn("Nothing written.", out)
        self.assertEqual(snapshot(self.fleet.root / "homes"), before)

    def test_when_none_of_them_is_this_machine_it_says_so(self):
        self.fleet.hosts("bench bench\ncrate crate\n")
        code, out, err = self.init("m", "", "", "", "n", "y", "n")
        self.assertEqual(code, 0, err)
        self.assertIn("None of them is this machine", out)
        self.assertEqual(config.load(self.config).machine_names, ("bench", "crate"))

    def test_one_that_does_not_read_stops_it(self):
        self.fleet.hosts("anvil local\nbench\n")
        code, out, err = self.init("m")
        self.assertEqual(code, 2)
        self.assertIn("line 2: 'bench' has no ssh target; nothing written", err)
        self.assertFalse(self.config.exists())


class SkipAndOptionsTest(InitTest):
    """init on the main machine asks which machines to leave out and which
    ssh options the calls need, and tries the machines without the agent
    (ticket 055)."""

    KEEP = "Keep -o IdentityAgent=none in the config? [Y/n]"

    def ssh(self, script):
        """A fake ssh first on the PATH: script, with no_agent set when
        IdentityAgent=none is passed and alias the machine called, then the
        fleet's fake ssh."""
        bin_ = self.fleet.root / "agent-bin"
        bin_.mkdir(exist_ok=True)
        (bin_ / "ssh").write_text(
            "#!/usr/bin/env bash\n"
            "no_agent= alias= next=\n"
            "for a; do\n"
            "  [[ $next ]] && { alias=$a; next=; }\n"
            "  [[ $a == -- && ! $alias ]] && next=1\n"
            "  [[ $a == IdentityAgent=none ]] && no_agent=1\n"
            "done\n"
            + script
            + f'exec {shlex.quote(str(BIN / "ssh"))} "$@"\n')
        (bin_ / "ssh").chmod(0o755)
        self.enterContext(mock.patch.dict(os.environ, {
            "PATH": f"{bin_}{os.pathsep}{os.environ['PATH']}"}))

    def test_a_machine_skipped_at_the_question_is_never_called(self):
        code, out, err = self.init("m", "dock", "anvil bench crate", "crate", "", "", "y",
                                   "o", "", "y", "n")
        self.assertEqual(code, 0, err)
        self.assertIn("  not in the hosts file: dock; the labels are anvil, bench, crate\n",
                      out)
        self.assertIn("  that leaves none to check\n", out)
        self.assertIn("Check anvil, bench once now", out)
        self.assertIn("The calls to bench use your ssh config.", out)
        self.assertEqual(self.fleet.calls("crate"), [])
        self.assertEqual(len(self.fleet.calls("bench")), 2)  # the check, then true
        self.assertIn('skip = ["crate"]\n', self.config.read_text())
        cfg = config.load(self.config)
        self.assertEqual(cfg.machine_names, ("anvil", "bench"))
        # Shared, as it is on anvil and bench: crate's lack is not asked about.
        self.assertNotIn("fleetdrop is there", out)

    def test_several_can_be_skipped_with_commas(self):
        code, out, err = self.init("m", "bench,crate", "", "y", "n")
        self.assertEqual(code, 0, err)
        self.assertNotIn("once now", out)  # one machine left: nothing to compare
        self.assertNotIn("ssh options", out)  # and it is this one, called without ssh
        self.assertEqual(self.fleet.calls(), [])
        self.assertEqual(config.load(self.config).machine_names, ("anvil",))

    def test_options_reach_a_machine_that_needs_them(self):
        # crate lets in only calls with IdentityAgent=none, as with an agent
        # that asks before each use of a key.
        self.ssh('[[ $alias == crate && ! $no_agent ]] && '
                 '{ echo "someone@crate: Permission denied (publickey)." >&2; exit 255; }\n')
        code, out, err = self.init("m", "", "", "", "y", "o", "n", "n")
        self.assertEqual(code, 0, err)
        self.assertIn("crate: unreachable: someone@crate: Permission denied (publickey).", out)
        self.assertNotIn("fleetdrop is there", out)  # not known on crate
        self.assertIn("Nothing written.", out)

        code, out, err = self.init("m", "", "", "-A", "-o IdentityAgent=none", "y", "o", "",
                                   "y", "n")
        self.assertEqual(code, 0, err)
        self.assertIn("ssh_options: -A is never allowed", out)
        self.assertIn("fleetdrop is there on anvil, bench, not on crate.", out)
        self.assertNotIn("without your ssh agent", out)  # the options set it already
        self.assertNotIn(self.KEEP, out)
        self.assertIn('ssh_options = "-o IdentityAgent=none"\n', self.config.read_text())
        self.assertEqual(config.load(self.config).ssh_options, ("-o", "IdentityAgent=none"))

    def test_every_machine_answering_without_the_agent_offers_the_option(self):
        code, out, err = self.init(*self.answers(options="-o ConnectTimeout=9"))
        self.assertEqual(code, 0, err)
        self.assertIn("calling bench, crate again, without your ssh agent "
                      "(-o IdentityAgent=none)...\n", out)
        self.assertIn("bench, crate answer without your ssh agent too.", out)
        self.assertIn("would ask every hour", out)
        self.assertIn(self.KEEP, out)
        self.assertEqual(config.load(self.config).ssh_options,
                         ("-o", "ConnectTimeout=9", "-o", "IdentityAgent=none"))
        for name in ("bench", "crate"):
            bare, check = sorted(self.fleet.calls(name), key=len)
            self.assertIn("ConnectTimeout=9", check)
            self.assertNotIn("IdentityAgent=none", check)
            self.assertEqual(bare[bare.index("--") - 4:],
                             ["-o", "ConnectTimeout=9", "-o", "IdentityAgent=none", "--",
                              name, "true"])

    def test_declining_it_keeps_no_option(self):
        code, out, err = self.init(*self.answers(keep="n"))
        self.assertEqual(code, 0, err)
        self.assertIn("Not kept.", out)
        self.assertNotIn("ssh_options", self.config.read_text())

    def test_a_machine_that_needs_the_agent_is_named_and_no_option_kept(self):
        self.ssh('[[ $alias == crate && $no_agent ]] && '
                 '{ echo "someone@crate: Permission denied (publickey)." >&2; exit 255; }\n')
        code, out, err = self.init("m", "", "", "", "y", "o", "", "y", "n")
        self.assertEqual(code, 0, err)
        self.assertIn("Without your ssh agent this machine does not answer, so its calls "
                      "need it:\n  crate: someone@crate: Permission denied (publickey).\n",
                      out)
        self.assertIn("The timers have your agent only if your user manager does", out)
        self.assertIn("No -o IdentityAgent=none is kept", out)
        self.assertNotIn("Keep -o", out)
        self.assertNotIn("ssh_options", self.config.read_text())

    def test_a_call_that_cannot_run_never_stops_init(self):
        with mock.patch.object(first_run, "_bare_call", return_value="cannot run ssh: x"):
            code, out, err = self.init("m", "", "", "", "y", "o", "", "y", "n")
        self.assertEqual((code, err), (0, ""))
        self.assertIn("  bench: cannot run ssh: x\n  crate: cannot run ssh: x\n", out)
        self.assertIn("these machines do not answer, so their calls need it", out)
        self.assertTrue(self.config.exists())

    def test_with_the_check_declined_no_call_is_made(self):
        code, out, err = self.init("m", "", "", "-o ConnectTimeout=9", "n", "y", "n")
        self.assertEqual(code, 0, err)
        self.assertEqual(self.fleet.calls(), [])
        self.assertNotIn("without your ssh agent", out)
        self.assertEqual(config.load(self.config).ssh_options, ("-o", "ConnectTimeout=9"))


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
        self.fleet.write("anvil", ".config/fleet/doctor/config.toml", "# mine\n", mode=0o600)
        code, out, err = self.init(*self.answers())
        self.assertEqual(code, 2)
        self.assertIn("never replaces one", err)
        self.assertEqual(self.config.read_text(), "# mine\n")
        self.assertEqual(self.fleet.calls(), [])

    def test_a_link_to_nothing_there_is_not_replaced_either(self):
        self.fleet.link("anvil", ".config/fleet/doctor/config.toml", "elsewhere.toml")
        code, out, err = self.init(*self.answers())
        self.assertEqual(code, 2)
        self.assertIn("never replaces one", err)
        self.assertFalse(self.fleet.path("anvil", ".config/fleet/doctor/elsewhere.toml").exists())

    def test_a_config_made_while_init_asked_is_not_replaced(self):
        # Made after init looked, before it wrote: create refuses it.
        self.fleet.write("anvil", ".config/fleet/doctor/config.toml", "# mine\n", mode=0o600)
        with self.assertRaisesRegex(config.ConfigError, "is there already"):
            config.create('mode = "manual"\n', self.config)
        self.assertEqual(self.config.read_text(), "# mine\n")

    def test_create_writes_only_a_config_that_loads(self):
        with self.assertRaises(config.ConfigError):
            config.create("mode = 1\n", self.config)
        self.assertFalse(self.config.exists())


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
        p = first_run.Proposal((Machine("old.laptop", local=True), Machine("x-1")),
                               "~/dotfiles", ["a b", "c.d"],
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
        self.config = self.fleet.path("bench", ".config/fleet/doctor/config.toml")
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

    def test_the_main_machine_is_picked_from_the_hosts_file(self):
        self.fleet.hosts("anvil anvil\nbench local\ncrate crate\n", "bench")
        code, out, err = self.init("v", "1", "n", "y", "n")
        self.assertEqual(code, 0, out + err)
        self.assertIn("  1) anvil\n  2) crate\n", out)  # not bench, this machine
        self.assertIn("anvil answers: fleetdoctor ", out)
        self.assertIn("This machine is bench in the hosts file", out)
        self.assertEqual(self.written(), {"main": "anvil"})
        self.assertEqual(stat.S_IMODE(self.config.stat().st_mode), 0o600)
        bench = {"XDG_CONFIG_HOME": str(self.fleet.path("bench", ".config"))}
        with mock.patch.dict(os.environ, bench):
            cfg = config.load(self.config)
        self.assertEqual((cfg.main, cfg.machine, cfg.ssh_options), ("anvil", "bench", ()))
        # --version only, as any viewer's call, then again without the agent.
        call, again = sorted(self.fleet.calls("anvil"), key=len)
        self.assertTrue(call[:2] == ["-T", "-o"] and "ForwardAgent=no" in call)
        self.assertNotIn("IdentityAgent=none", call)
        self.assertEqual(again[:again.index("--")],
                         [*call[:call.index("--")], "-o", "IdentityAgent=none"])

    def test_without_a_line_for_this_machine_main_only(self):
        code, out, err = self.init("v", "1", "n", "y", "n")
        self.assertEqual(code, 0, out + err)
        self.assertNotIn("This machine is", out)
        self.assertEqual(self.written(), {"main": "anvil"})

    def test_without_a_hosts_file_nothing_is_written(self):
        self.fleet.path("bench", ".config/fleet/hosts").unlink()
        code, out, err = self.init("v")
        self.assertEqual(code, 2)
        self.assertIn("no list of machines at", err)
        self.assertIn("copy the main machine's hosts file here", err)
        self.assertFalse(self.config.exists())
        self.assertFalse(self.fleet.path("bench", ".config/fleet/hosts").exists())

    def test_with_only_this_machine_listed_nothing_is_written(self):
        self.fleet.hosts("bench local\n", "bench")
        code, out, err = self.init("v")
        self.assertEqual(code, 2)
        self.assertIn("lists no machine but this one", err)
        self.assertFalse(self.config.exists())

    def test_a_main_machine_that_does_not_answer_writes_nothing(self):
        self.fleet.hosts("nowhere nowhere\nbench bench\n", "bench")
        before = snapshot(self.fleet.root / "homes")
        code, out, err = self.init("v", "1", "-o IdentityAgent=none", "")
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
        code, out, err = self.init("v", "1", "-A", "-o ConnectTimeout=9",
                                   "-o IdentityAgent=none", "y", "n", env=env)
        self.assertEqual(code, 0, out + err)
        self.assertIn("cannot reach anvil: someone@anvil: Permission denied (publickey).",
                      out)
        self.assertIn("ssh_options: -A is never allowed", out)
        self.assertEqual(out.count("cannot reach anvil"), 2)
        self.assertNotIn("without your ssh agent", out)  # the options set it already
        self.assertEqual(self.written(),
                         {"main": "anvil", "ssh_options": "-o IdentityAgent=none"})

    def test_a_main_machine_without_fleet_doctor_writes_nothing(self):
        self.fleet.path("anvil", ".local/bin/fleetdoctor").unlink()
        code, out, err = self.init("v", "1", "y", "n")
        self.assertEqual(code, 2)
        self.assertIn("Fleet doctor is not installed on anvil: nothing answered as "
                      "fleetdoctor at ~/.local/bin/fleetdoctor (", err)
        self.assertIn("nothing written", err)
        self.assertFalse(self.config.exists())
        self.assertEqual(len(self.fleet.calls("anvil")), 1)

    def test_declining_writes_nothing(self):
        for answers in (("v", "1", "n"), ("v", "1"), ("v",)):
            with self.subTest(answers=answers):
                code, out, err = self.init(*answers)
                self.assertFalse(self.config.exists())
                self.assertEqual(self.systemd.calls("systemctl"), [])

    def test_the_notification_timer_defaults_to_yes(self):
        code, out, err = self.init("v", "1", "", "y", "")
        self.assertEqual(code, 0, out + err)
        self.assertIn("every 10 minutes? [Y/n]", out)
        self.assertIn("installed fleetdoctor-notify.timer", out)
        self.assertEqual(self.systemd.calls("systemctl")[-1],
                         "--user enable --now fleetdoctor-notify.timer")

    def test_with_fleetwatch_it_defaults_to_yes_too(self):
        self.fleet.mkdir("bench", ".config/omarchy/plugins/io.github.frestina.fleetwatch")
        code, out, err = self.init("v", "1", "", "y", "")
        self.assertEqual(code, 0, out + err)
        self.assertNotIn("badge", out)
        self.assertIn("every 10 minutes? [Y/n]", out)
        self.assertIn("installed fleetdoctor-notify.timer", out)


class ViewerWithoutAgentTest(ViewerInitTest):
    """init on a viewer tries the main machine without the agent (ticket 035)."""

    KEEP = "Keep -o IdentityAgent=none in the config? [Y/n]"
    NEEDS = "The notification timer will use it if your user manager has it"

    def ssh(self, script):
        """A fake ssh first on the PATH: script, with no_agent set when
        IdentityAgent=none is passed, then the fleet's fake ssh. The env
        for init."""
        bin_ = self.fleet.root / "agent-bin"
        bin_.mkdir(exist_ok=True)
        (bin_ / "ssh").write_text(
            "#!/usr/bin/env bash\n"
            "no_agent=\n"
            "for a; do [[ $a == IdentityAgent=none ]] && no_agent=1; done\n"
            + script
            + f'exec {shlex.quote(str(BIN / "ssh"))} "$@"\n')
        (bin_ / "ssh").chmod(0o755)
        return {"PATH": f"{bin_}{os.pathsep}{os.environ['PATH']}"}

    def loads(self):
        bench = {"XDG_CONFIG_HOME": str(self.fleet.path("bench", ".config"))}
        with mock.patch.dict(os.environ, bench):
            return config.load(self.config)

    def test_an_answer_without_it_offers_the_option(self):
        for keep in ("", "y"):
            with self.subTest(keep=keep):
                if self.config.exists():
                    self.config.unlink()
                code, out, err = self.init("v", "1", keep, "y", "n")
                self.assertEqual(code, 0, out + err)
                self.assertIn("anvil answers without your ssh agent too.", out)
                self.assertIn("would ask every 10 minutes", out)
                self.assertIn(self.KEEP, out)
                shown = out[out.index("The config for"):out.index("Write it to")]
                self.assertIn('ssh_options = "-o IdentityAgent=none"\n', shown)
                self.assertEqual(self.written(),
                                 {"main": "anvil", "ssh_options": "-o IdentityAgent=none"})
                self.assertEqual(self.loads().ssh_options, ("-o", "IdentityAgent=none"))

    def test_declining_it_keeps_no_option(self):
        code, out, err = self.init("v", "1", "n", "y", "n")
        self.assertEqual(code, 0, out + err)
        self.assertIn(self.KEEP, out)
        self.assertIn("Not kept.", out)
        self.assertNotIn("ssh_options", out[out.index("The config for"):])
        self.assertEqual(self.written(), {"main": "anvil"})

    def test_options_typed_before_are_kept_with_it_after_them(self):
        env = self.ssh('[[ " $* " == *" ConnectTimeout=10 "* ]] || '
                       '{ echo "ssh: connect to host anvil: timed out" >&2; exit 255; }\n')
        code, out, err = self.init("v", "1", "-o ConnectTimeout=10", "", "y", "n", env=env)
        self.assertEqual(code, 0, out + err)
        self.assertIn("cannot reach anvil: ssh: connect to host anvil: timed out", out)
        self.assertIn(self.KEEP, out)
        self.assertEqual(self.written(), {
            "main": "anvil", "ssh_options": "-o ConnectTimeout=10 -o IdentityAgent=none"})

    def test_an_answer_only_with_the_agent_writes_no_option(self):
        env = self.ssh('[[ $no_agent ]] && '
                       '{ echo "someone@anvil: Permission denied (publickey)." >&2; '
                       'exit 255; }\n')
        code, out, err = self.init("v", "1", "y", "n", env=env)
        self.assertEqual(code, 0, out + err)
        self.assertIn("Without your ssh agent anvil does not answer (someone@anvil: "
                      "Permission denied (publickey).), so the calls need it.", out)
        self.assertIn(self.NEEDS, out)
        self.assertIn('"The timers and your ssh agent" in the README', out)
        self.assertNotIn("Keep -o", out)
        self.assertIn("The config for", out)
        self.assertEqual(self.written(), {"main": "anvil"})

    def test_another_answer_without_it_is_never_an_error(self):
        env = self.ssh('[[ $no_agent ]] && { echo "hello there"; exit 0; }\n')
        code, out, err = self.init("v", "1", "y", "n", env=env)
        self.assertEqual(code, 0, out + err)
        self.assertIn("Without your ssh agent anvil does not answer (it answered, but not "
                      "as fleetdoctor: it exited 0), so the calls need it.", out)
        self.assertNotIn("Keep -o", out)
        self.assertEqual(err, "")
        self.assertEqual(self.written(), {"main": "anvil"})

    def test_no_answer_in_time_without_it_is_never_an_error(self):
        env = {**self.ssh("[[ $no_agent ]] && sleep 5\n"),
               "HOME": str(self.fleet.home("bench")),
               "XDG_CONFIG_HOME": str(self.fleet.path("bench", ".config"))}
        out, err = io.StringIO(), io.StringIO()
        # The first call, with the agent, answers at once and has the usual
        # limit, so a slow start under load cannot run it out. Only the
        # second, without the agent, gets 0.5s.
        version = first_run._version

        def limited(cfg):
            if not config.sets_option(cfg.ssh_options, "IdentityAgent"):
                return version(cfg)
            with mock.patch.object(first_run, "_REACH_TIMEOUT", 0.5):
                return version(cfg)

        with mock.patch.dict(os.environ, env), \
                mock.patch.object(first_run, "_version", limited), \
                mock.patch("sys.stdin", io.StringIO("v\n1\ny\nn\n")), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = cli.main(["init"])
        out = out.getvalue()
        self.assertEqual(code, 0, out + err.getvalue())
        self.assertIn("anvil answers: fleetdoctor ", out)
        self.assertIn("Without your ssh agent anvil does not answer (no answer in 0.5s)",
                      out)
        self.assertNotIn("Keep -o", out)
        self.assertEqual(self.written(), {"main": "anvil"})

    def test_options_that_set_it_already_make_no_second_call(self):
        env = self.ssh('[[ ${*,,} == *identityagent* ]] || '
                       '{ echo "someone@anvil: Permission denied (publickey)." >&2; '
                       'exit 255; }\n')
        for options in ("-o IdentityAgent=none", "-oidentityagent=/run/x",
                        "-o 'IdentityAgent /run/x'"):
            with self.subTest(options=options):
                if self.config.exists():
                    self.config.unlink()
                before = len(self.fleet.calls("anvil"))
                code, out, err = self.init("v", "1", options, "y", "n", env=env)
                self.assertEqual(code, 0, out + err)
                self.assertEqual(len(self.fleet.calls("anvil")), before + 1)
                self.assertNotIn("without your ssh agent", out)
                self.assertEqual(self.written(), {"main": "anvil", "ssh_options": options})

    def test_a_closed_stdin_at_the_question_is_no_and_writes_nothing(self):
        # Enter keeps the option ([Y/n]); the end of input is No (ticket 041).
        before = snapshot(self.fleet.root / "homes")
        code, out, err = self.init("v", "1")
        self.assertEqual(code, 0, out + err)
        self.assertIn(self.KEEP, out)
        self.assertIn("Not kept.", out)
        self.assertNotIn("ssh_options", out)
        self.assertIn("Nothing written.", out)
        self.assertFalse(self.config.exists())
        self.assertEqual(snapshot(self.fleet.root / "homes"), before)
