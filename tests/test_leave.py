"""Leave it (ticket 012): rules in the config, the left state, and content in
the stow and repo fingerprints.

The command tests run cli.main against the stow check on fixture homes.
Matching on repo findings goes through run.run, with rules made from the
findings as they stand.
"""

import datetime
import json
import os
import subprocess
import tomllib
from unittest import mock

from fleetdoctor import cli, config, results, run
from fleetdoctor.checks import repo as repo_check
from fleetdoctor.checks import stow as stow_check
from fleetdoctor.config import Leave, Repo, Stow
from fleetdoctor.findings import Finding, covering, leave
from tests.test_repo import RepoTest
from tests.test_show import CommandTest
from tests.test_stow import DOTFILES, HOSTS, StowTest

CONFIG = """\
# Fleet doctor, by hand.
[machines]
anvil = { local = true }   # this one
bench = {}
crate = {}

[stow]
dir = "~/dotfiles"   # where the packages are
# the end, with no newline"""


class LeaveCommandTest(CommandTest):
    names = ("anvil", "bench", "crate")

    def setUp(self):
        super().setUp()
        self.config = self.write_config(text=CONFIG)
        self.checks[:] = [stow_check.check(Stow("~/dotfiles"))]
        for name in self.names:
            for package, files in DOTFILES.items():
                for rel, text in files.items():
                    self.fleet.write(name, f"dotfiles/{package}/{rel}", text)
                    if package != "starship" and rel != "README.md":
                        self.link(name, package, rel)
        # starship is stowed on bench only, on purpose.
        self.link("bench", "starship", ".config/starship.toml")

    def link(self, machine, package, rel):
        target = self.fleet.path(machine, f"dotfiles/{package}/{rel}")
        link = self.fleet.path(machine, rel)
        link.parent.mkdir(parents=True, exist_ok=True)
        link.symlink_to(os.path.relpath(target, link.parent))

    def ids(self, *argv):
        """Finding id to state, from --json."""
        _, data = self.json(*argv)
        return {f["id"]: f["state"] for f in data["findings"]}

    def rules(self):
        with self.config.open("rb") as f:
            return tomllib.load(f).get("leave", [])


class WriteTest(LeaveCommandTest):
    def test_the_config_before_is_an_exact_prefix_of_the_config_after(self):
        self.main("check")
        before = self.config.read_bytes()
        code, out, err = self.main("leave", "stow:anvil:starship", "--note", 'mine "only"')
        self.assertEqual(code, 0, err)
        self.assertEqual(out, f"left stow:anvil:starship until it changes; the rule is "
                              f"at the end of {self.config}\n")
        after = self.config.read_bytes()
        self.assertTrue(after.startswith(before))
        fingerprint = self.stored().findings[0].fingerprint
        self.assertEqual(after[len(before):].decode(), (
            "\n\n[[leave]]\n"
            'finding = "stow:anvil:starship"\n'
            'scope = "as-is"\n'
            f'fingerprint = "{fingerprint}"\n'
            'note = "mine \\"only\\""\n'
            f"added = {datetime.date.today().isoformat()}\n"
        ))

        # A second rule goes after the first, and the file stays the owner's.
        before = after
        self.assertEqual(self.main("leave", "stow:crate:starship", "--always")[0], 0)
        after = self.config.read_bytes()
        self.assertTrue(after.startswith(before + b"\n[[leave]]\n"))
        self.assertEqual(self.rules()[1], {
            "finding": "stow:crate:starship", "scope": "always",
            "added": datetime.date.today()})
        self.assertEqual(self.config.stat().st_mode & 0o777, 0o600)

    def test_odd_text_is_escaped_and_reads_back(self):
        self.main("check")
        note = 'tab\there, line\nbreak, back\\slash, "quotes", \x7f and é'
        self.assertEqual(self.main("leave", "stow:anvil:starship", "--note", note)[0], 0)
        self.assertEqual(self.rules()[0]["note"], note)
        self.assertEqual(config.load(self.config).leaves[0].note, note)

    def test_an_unknown_id_is_an_error_and_the_config_is_untouched(self):
        self.main("check")
        before = self.config.read_bytes()
        for wrong in ("stow:anvil:nothing", "stow:dock:starship", "nonsense", ""):
            code, out, err = self.main("leave", wrong)
            self.assertEqual((code, out), (2, ""), wrong)
            self.assertIn("is not a current finding", err)
        self.assertEqual(self.config.read_bytes(), before)

        # Before any run there are no findings at all.
        (self.state / results.FILE).unlink()
        self.assertEqual(self.main("leave", "stow:anvil:starship")[0], 2)
        self.assertEqual(self.config.read_bytes(), before)

    def test_a_config_that_does_not_load_after_is_put_back(self):
        self.main("check")
        # An empty static array loads, but no [[leave]] table can follow it.
        self.config.write_text("leave = []\n" + CONFIG)
        before = self.config.read_bytes()
        code, out, err = self.main("leave", "stow:anvil:starship")
        self.assertEqual((code, out), (2, ""))
        self.assertIn("the rule was taken out again", err)
        self.assertEqual(self.config.read_bytes(), before)

    def test_a_config_that_does_not_load_before_is_not_written(self):
        self.main("check")
        self.config.write_text("mode = 3\n" + CONFIG)
        before = self.config.read_bytes()
        code, _, err = self.main("leave", "stow:anvil:starship")
        self.assertEqual(code, 2)
        self.assertIn("mode: must be a string", err)
        self.assertEqual(self.config.read_bytes(), before)

    def test_an_unsafe_config_is_not_written(self):
        self.main("check")
        before = self.config.read_bytes()
        self.config.chmod(0o620)
        code, _, err = self.main("leave", "stow:anvil:starship")
        self.assertEqual(code, 2)
        self.assertIn("writable by group or others", err)
        self.assertEqual(self.config.read_bytes(), before)

    def test_a_config_replaced_while_waiting_for_the_lock_is_opened_again(self):
        self.main("check")
        real_flock = config.fcntl.flock
        replaced = []

        def flock(fd, op):
            if not replaced:  # an editor saves over it, by rename, meanwhile
                replaced.append(True)
                new = self.config.with_name("new.toml")
                new.write_text(CONFIG + "\n# saved by an editor\n")
                new.chmod(0o600)
                new.replace(self.config)
            return real_flock(fd, op)

        with mock.patch.object(config.fcntl, "flock", flock):
            self.assertEqual(self.main("leave", "stow:anvil:starship")[0], 0)
        text = self.config.read_text()
        self.assertTrue(text.startswith(CONFIG + "\n# saved by an editor\n\n[[leave]]\n"))

    def test_already_left(self):
        self.main("check")
        self.main("leave", "stow:anvil:starship")
        before = self.config.read_bytes()
        code, out, _ = self.main("leave", "stow:anvil:starship")
        self.assertEqual(code, 0)
        self.assertIn("already left by a rule (as-is, added ", out)
        self.assertEqual(self.config.read_bytes(), before)
        # Always is broader than as it stands, so it is written.
        self.assertEqual(self.main("leave", "stow:anvil:starship", "--always")[0], 0)
        self.assertEqual([r["scope"] for r in self.rules()], ["as-is", "always"])
        self.main("leave", "stow:anvil:starship", "--always")
        self.assertEqual(len(self.rules()), 2)

    def test_a_viewer_config(self):
        # The command goes to the main machine (ticket 018), here without
        # fleetdoctor; the viewer's config is never written.
        self.write_config(text='main = "anvil"\n')
        before = self.config.read_bytes()
        code, _, err = self.main("leave", "stow:anvil:starship")
        self.assertEqual(code, 2)
        self.assertIn("fleetdoctor did not run on anvil", err)
        self.assertEqual(self.config.read_bytes(), before)
        with self.assertRaisesRegex(config.ConfigError, "viewer's config"):
            config.add_leave(config.Leave("stow:anvil:starship", "always"), self.config)
        self.assertEqual(self.config.read_bytes(), before)


class ScenarioFiveTest(LeaveCommandTest):
    """starship stowed only on bench, left by rules on the other machines."""

    def test_left_findings_are_hidden_and_the_machines_clean(self):
        self.assertEqual(self.ids("check"), {"stow:anvil:starship": "open",
                                             "stow:crate:starship": "open"})
        self.main("leave", "stow:anvil:starship")
        self.main("leave", "stow:crate:starship", "--always")

        # At once, before any run, and after one.
        for argv in ((), ("check",)):
            code, out, _ = self.main(*argv)
            self.assertEqual(code, 0, out)
            self.assertEqual(out, "anvil  clean\nbench  clean\ncrate  clean\n"
                                  "2 findings left on purpose are hidden; "
                                  "fleetdoctor --all shows them.\n")
            self.assertEqual(self.ids(*argv), {"stow:anvil:starship": "left",
                                               "stow:crate:starship": "left"})
        self.assertEqual({f.state for f in self.stored().findings}, {"left"})
        self.assertEqual({m.state for m in self.stored().machines.values()}, {"clean"})

        code, out, _ = self.main("--all")
        self.assertEqual(code, 0)
        self.assertIn("anvil  clean\n  stow:anvil:starship (left)\n"
                      "    starship is not stowed here\n", out)
        self.assertNotIn("hidden", out)

    def test_as_is_reports_again_when_the_links_change(self):
        """Scenario 5, second half."""
        self.main("check")
        self.main("leave", "stow:anvil:starship")
        self.assertIn("anvil  clean\n", self.main("check")[1])
        # starship grows a file, and anvil links it: its links have changed.
        for name in self.names:
            self.fleet.write(name, "dotfiles/starship/.config/starship/extra.toml", "x\n")
        self.link("anvil", "starship", ".config/starship/extra.toml")
        code, out, _ = self.main("check")
        self.assertEqual(code, 1)
        self.assertIn("anvil  drift\n  stow:anvil:starship\n"
                      "    starship is partly stowed here: 1 of 2 files not linked\n", out)
        self.assertEqual(self.ids()["stow:anvil:starship"], "open")

    def test_always_is_not_reported_again_after_a_change(self):
        self.main("check")
        self.main("leave", "stow:anvil:starship", "--always")
        for name in self.names:
            self.fleet.write(name, "dotfiles/starship/.config/starship/extra.toml", "x\n")
        self.link("anvil", "starship", ".config/starship/extra.toml")
        code, out, _ = self.main("check")
        self.assertEqual(code, 1)  # crate's starship is still open
        self.assertIn("anvil  clean\n", out)
        self.assertEqual(self.ids()["stow:anvil:starship"], "left")

    def test_a_rule_removed_by_hand_reports_it_again(self):
        self.main("check")
        before = self.config.read_bytes()
        self.main("leave", "stow:anvil:starship")
        self.assertEqual(self.ids()["stow:anvil:starship"], "left")
        self.config.write_bytes(before)
        code, out, _ = self.main()
        self.assertEqual(code, 1)
        self.assertIn("anvil  drift\n  stow:anvil:starship\n", out)

    def test_a_plain_file_in_the_way_reports_again_when_edited(self):
        self.main("check")
        hosts = self.fleet.path("crate", ".config/fleetdrop/hosts")
        hosts.unlink()
        hosts.write_text(HOSTS)
        self.main("check")
        subject = "stow:crate:~/.config/fleetdrop/hosts"
        self.assertEqual(self.main("leave", subject)[0], 0)
        self.assertEqual(self.ids("check")[subject], "left")
        hosts.write_text(HOSTS + "192.0.2.13 dock\n")
        self.assertEqual(self.ids("check")[subject], "open")


class LeftStateTest(LeaveCommandTest):
    def test_the_json_has_left_findings_with_their_state(self):
        self.main("check")
        self.main("leave", "stow:anvil:starship")
        code, data = self.json()
        self.assertEqual(code, 1)
        [anvil] = [f for f in data["findings"] if f["machine"] == "anvil"]
        self.assertEqual(anvil["state"], "left")
        self.assertEqual(anvil["fingerprint"], self.rules()[0]["fingerprint"])
        self.assertEqual([m["state"] for m in data["machines"]], ["clean", "clean", "drift"])

    def test_one_left_finding(self):
        self.main("check")
        self.main("leave", "stow:anvil:starship")
        _, out, _ = self.main()
        self.assertTrue(out.endswith(
            "1 finding left on purpose is hidden; fleetdoctor --all shows it.\n"), out)

    def test_a_machine_with_left_and_unknown_is_unknown(self):
        self.main("check")
        self.main("leave", "stow:anvil:starship")
        locked = self.fleet.mkdir("anvil", ".config/locked")
        locked.chmod(0)
        self.addCleanup(locked.chmod, 0o700)
        code, out, _ = self.main("check")
        self.assertEqual(code, 1)
        self.assertIn("anvil  unknown\n", out)


class MatchTest(CommandTest):
    def test_covering(self):
        f = Finding("stow", "bench", "starship", "not stowed", {"missing": ["a"]})
        changed = Finding("stow", "bench", "starship", "not stowed", {"missing": ["b"]})
        as_is = Leave(f.id, "as-is", f.fingerprint)
        always = Leave(f.id, "always")
        other = Leave("stow:crate:starship", "always")
        self.assertIs(covering(f, [other, as_is]), as_is)
        self.assertIsNone(covering(changed, [other, as_is]))
        self.assertIs(covering(changed, [as_is, always]), always)
        self.assertIs(covering(f, [as_is, always]), always)
        self.assertEqual([x.state for x in leave([f, changed], [as_is])], ["left", "open"])
        self.assertEqual([x.state for x in leave(leave([f], [as_is]), [])], ["open"])


class RepoLeaveTest(RepoTest):
    def run_(self, leaves=()):
        check = repo_check.check(Repo("~/dotfiles"), main="anvil")
        return run.run(self.fleet.machines, [check], state_dir=self.state, leaves=leaves)

    def left_as_is(self):
        """Run, leave bench's uncommitted changes as they stand, and run again."""
        [f] = self.run_().findings
        self.assertEqual(f.id, "repo:bench:uncommitted:~/dotfiles")
        rules = [Leave(f.id, "as-is", f.fingerprint)]
        r = self.run_(rules)
        self.assertEqual([x.state for x in r.findings], ["left"])
        self.assertEqual(r.machines["bench"].state, "clean")
        return rules

    def test_editing_a_changed_file_again_reports_it_again(self):
        bashrc = self.repo("bench") / ".bashrc"
        bashrc.write_text("changed\n")
        rules = self.left_as_is()
        bashrc.write_text("changed again\n")  # same name, same status, new content
        r = self.run_(rules)
        self.assertEqual([x.state for x in r.findings], ["open"])
        self.assertEqual(r.machines["bench"].state, "drift")

    def test_binary_files_count(self):
        blob = self.repo("bench") / "blob"
        blob.write_bytes(b"\x00\x01\x02")
        self.git("bench", "add", "blob")
        self.git("bench", "commit", "-q", "-m", "blob")
        self.git("bench", "push", "-q")
        for name in ("anvil", "crate"):
            self.git(name, "pull", "-q")
        blob.write_bytes(b"\x00\x01\x03")
        rules = self.left_as_is()
        blob.write_bytes(b"\x00\x01\x04")
        self.assertEqual([x.state for x in self.run_(rules).findings], ["open"])

    def test_untracked_files_count_by_name_only(self):
        notes = self.repo("bench") / "notes"
        notes.write_text("one\n")
        rules = self.left_as_is()
        notes.write_text("two\n")
        self.assertEqual([x.state for x in self.run_(rules).findings], ["left"])
        (self.repo("bench") / "more").write_text("x\n")
        self.assertEqual([x.state for x in self.run_(rules).findings], ["open"])

    def test_no_diff_program_runs_and_nothing_is_written(self):
        bashrc = self.repo("bench") / ".bashrc"
        bashrc.write_text("changed\n")
        marker = self.fleet.root / "ran"
        program = self.fleet.root / "differ"
        program.write_text(f"#!/bin/sh\ntouch {marker}\n")
        program.chmod(0o700)
        (self.repo("bench") / ".gitattributes").write_text("* diff=mine\n")
        self.git("bench", "config", "diff.external", str(program))
        self.git("bench", "config", "diff.mine.textconv", str(program))
        self.git("bench", "config", "diff.mine.command", str(program))
        index = self.repo("bench") / ".git" / "index"
        before = index.read_bytes()
        os.utime(self.repo("bench") / ".bashrc", (1, 1))
        [f] = [f for f in self.run_().findings if f.machine == "bench"]
        self.assertTrue(f.facts["diff"].startswith("sha256:"))
        self.assertFalse(marker.exists())
        self.assertEqual(index.read_bytes(), before)

    def test_a_diff_that_cannot_be_taken_is_unknown(self):
        if os.geteuid() == 0:
            self.skipTest("root reads every file")
        bashrc = self.repo("bench") / ".bashrc"
        bashrc.write_text("changed, and longer than before\n")
        bashrc.chmod(0)
        self.addCleanup(bashrc.chmod, 0o600)
        r = self.run_()
        self.assertEqual(r.findings, [])
        self.assertEqual(r.machines["bench"].state, "unknown")
        self.assertIn("cannot hash .bashrc", r.machines["bench"].unknown["repo:~/dotfiles"])

    def test_before_the_first_commit(self):
        fresh = self.fleet.path("crate", "fresh")
        fresh.mkdir()
        subprocess.run(["git", "init", "-q", "-b", "main", fresh], check=True)
        (fresh / "a").write_text("a\n")
        subprocess.run(["git", "add", "a"], cwd=fresh, check=True)
        check = repo_check.check(Repo("~/fresh"), main="anvil")
        r = run.run([self.fleet.machine("crate")], [check], state_dir=self.state)
        by_id = {f.id: f for f in r.findings}
        self.assertTrue(by_id["repo:crate:uncommitted:~/fresh"].facts["diff"]
                        .startswith("sha256:"))
        self.assertEqual(r.machines["crate"].unknown, {})


class StowContentTest(StowTest):
    def test_an_unreadable_plain_file_in_the_way_is_unknown(self):
        if os.geteuid() == 0:
            self.skipTest("root reads every file")
        self.stow_all()
        hosts = self.fleet.path("crate", ".config/fleetdrop/hosts")
        hosts.unlink()
        hosts.write_text(HOSTS)
        hosts.chmod(0)
        self.addCleanup(hosts.chmod, 0o600)
        r = self.run_()
        self.assertEqual(r.machines["crate"].state, "unknown")
        self.assertIn("cannot read ~/.config/fleetdrop/hosts",
                      r.machines["crate"].unknown["stow"])

    def test_a_plain_file_parent_in_the_way_is_hashed_once(self):
        self.stow_all("anvil", "bench")
        self.stow("crate", "bash")
        self.fleet.write("crate", ".config", "not a directory\n")
        r = self.run_()
        [f] = r.findings
        self.assertEqual(f.id, "stow:crate:~/.config")
        self.assertTrue(f.facts["sha256"].startswith("sha256:"))
        facts = r.machines["crate"].facts["stow"]
        self.assertEqual(sum(line.startswith("content\t") for line in facts), 1)

    def test_a_directory_in_the_way_stays_by_kind_only(self):
        self.stow_all()
        os.remove(self.fleet.path("crate", ".profile"))
        self.fleet.mkdir("crate", ".profile")
        [f] = self.run_().findings
        self.assertEqual(f.facts, {"packages": ["bash"], "state": "dir", "target": ""})
