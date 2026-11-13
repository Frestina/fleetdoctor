"""The fix engine and normal fixes (ticket 013).

The command tests run cli.main against fixture homes with the real checks
from each test's config, answering the prompts through stdin. anvil is the
main machine. Where stow is installed, the stow.link and stow.unlink tests use
the real thing.
"""

import io
import os
import shutil
import stat
import unittest
from pathlib import Path
from unittest import mock

from fleetdoctor import collect, config, fix, locks, results
from fleetdoctor.checks import Check, for_config
from fleetdoctor.findings import Finding, Fix
from tests.fleet import BIN
from tests.test_show import CommandTest
from tests.test_stow import DOTFILES, HOSTS

STOW = """\
[stow]
dir = "~/dotfiles"
"""

# bash and starship were removed from bench's dotfiles; their links stayed.
GONE = (".bashrc", ".profile", ".config/starship.toml")


class FixTest(CommandTest):
    names = ("anvil", "bench", "crate")
    config_text = STOW

    def setUp(self):
        super().setUp()
        self.use(self.config_text)
        for name in self.names:
            for package, files in DOTFILES.items():
                for rel, text in files.items():
                    self.fleet.write(name, f"dotfiles/{package}/{rel}", text)
                    if rel != "README.md":
                        self.link(name, package, rel)

    def use(self, text):
        """Write the config and check with the checks it asks for."""
        self.config = self.write_config(text=text)
        self.checks[:] = for_config(config.load(self.config))

    def link(self, machine, package, rel):
        target = self.fleet.path(machine, f"dotfiles/{package}/{rel}")
        link = self.fleet.path(machine, rel)
        link.parent.mkdir(parents=True, exist_ok=True)
        link.symlink_to(os.path.relpath(target, link.parent))

    def fix(self, *ids, answers=None):
        """(exit code, stdout, stderr) of fleetdoctor fix, answering yes to all
        unless told otherwise."""
        answers = "y\n" * len(ids) if answers is None else answers
        with mock.patch("sys.stdin", io.StringIO(answers)):
            return self.main("fix", *ids)

    def outcomes(self, out):
        """The lines after the prompts: the fixed and failed ones."""
        return out.rpartition("[y/N] ")[2].splitlines()

    def states(self):
        """Finding id to state, and machine to state, from --json."""
        _, data = self.json()
        return ({f["id"]: f["state"] for f in data["findings"]},
                {m["name"]: m["state"] for m in data["machines"]})

    def log(self):
        path = self.state / fix.LOG
        if not path.exists():
            return []
        return [line.split("\t") for line in path.read_text().splitlines()]

    def add_finding(self, finding):
        """Put a finding into the results, as a run that found it would."""
        stored = self.stored()
        stored.findings.append(finding)
        results.save(stored, self.state / results.FILE)

    def remove_packages(self, machine, *packages):
        for package in packages:
            shutil.rmtree(self.fleet.path(machine, f"dotfiles/{package}"))


class StaleLinkTest(FixTest):
    """Scenario 2: a package removed from the dotfiles, its links still there."""

    def setUp(self):
        super().setUp()
        self.remove_packages("bench", "bash", "starship")
        self.ids = [f"stow:bench:~/{rel}" for rel in GONE]

    def test_stale_links_are_removed_and_checked_clean(self):
        self.assertEqual(self.main("check")[0], 1)
        found, machines = self.states()
        self.assertEqual(found, dict.fromkeys(self.ids, "open"))
        self.assertEqual(machines["bench"], "drift")

        calls = len(self.fleet.calls("bench"))
        code, out, err = self.fix(*self.ids)
        self.assertEqual(code, 0, err)
        self.assertEqual(self.outcomes(out), [f"fixed {i}" for i in self.ids])
        # Three fixes and their re-check, in one call.
        self.assertEqual(len(self.fleet.calls("bench")), calls + 1)
        for rel in GONE:
            self.assertFalse(os.path.lexists(self.fleet.path("bench", rel)), rel)
        # Nothing else went: the links to packages still there stay.
        self.assertTrue(self.fleet.path("bench", ".config/fleetdrop/hosts").is_symlink())

        found, machines = self.states()
        self.assertEqual(found, dict.fromkeys(self.ids, "fixed"))
        self.assertEqual(machines, {"anvil": "clean", "bench": "clean", "crate": "clean"})
        self.assertEqual(self.main()[0], 0)
        self.assertIn(f"{self.ids[0]} (fixed)", self.main("--all")[1])
        self.assertNotIn("fixed", self.main()[1])

        # The next run judges bench again, and the fixed findings go.
        self.assertEqual(self.main("check")[0], 0)
        self.assertEqual(self.states()[0], {})

    def test_every_attempt_is_logged(self):
        self.main("check")
        # One is gone and one is a plain file by the time the fix runs.
        self.fleet.path("bench", GONE[0]).unlink()
        self.fleet.path("bench", GONE[1]).unlink()
        self.fleet.write("bench", GONE[1], "mine now\n")
        code, out, _ = self.fix(*self.ids)
        self.assertEqual(code, 1)
        self.assertIn(f"failed {self.ids[1]}: exit 1: ~/.profile is no longer a link; "
                      "left alone", out)
        self.assertEqual(self.fleet.path("bench", GONE[1]).read_text(), "mine now\n")

        log = self.log()
        self.assertEqual([line[1:] for line in log], [
            ["bench", "stow.remove-stale-link", f"~/{GONE[0]}", "anvil", "fixed"],
            ["bench", "stow.remove-stale-link", f"~/{GONE[1]}", "anvil",
             "failed: exit 1: ~/.profile is no longer a link; left alone"],
            ["bench", "stow.remove-stale-link", f"~/{GONE[2]}", "anvil", "fixed"],
        ])
        self.assertRegex(log[0][0], r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ$")
        self.assertEqual(stat.S_IMODE((self.state / fix.LOG).stat().st_mode), 0o600)

        # The plain file is in the way of nothing now, so the next run drops it.
        found, machines = self.states()
        self.assertEqual(found[self.ids[1]], "failed")
        self.assertEqual(machines["bench"], "drift")
        self.assertIn(f"{self.ids[1]} (fix failed)", self.main()[1])

        # Another attempt adds to the log.
        self.fix(self.ids[1])
        self.assertEqual(len(self.log()), 4)

    def test_empty_input_does_nothing(self):
        self.main("check")
        before = self.stored()
        calls = len(self.fleet.calls())
        for answers in ("\n", "", "n\n", "\n\n\n", "no\ny\n"):
            with self.subTest(answers=answers):
                code, out, _ = self.fix(*self.ids[:1], answers=answers)
                self.assertEqual(code, 0)
                self.assertIn("? [y/N] ", out)
                self.assertTrue(out.endswith("nothing fixed\n"))
        self.assertEqual(len(self.fleet.calls()), calls)
        for rel in GONE:
            self.assertTrue(self.fleet.path("bench", rel).is_symlink())
        self.assertEqual(self.log(), [])
        self.assertEqual(self.stored(), before)

    def test_only_the_fixes_said_yes_to_run(self):
        self.main("check")
        code, out, _ = self.fix(*self.ids, answers="n\nyes\nN\n")
        self.assertEqual(code, 0)
        self.assertEqual(self.outcomes(out), [f"fixed {self.ids[1]}"])
        self.assertTrue(self.fleet.path("bench", GONE[0]).is_symlink())
        self.assertFalse(os.path.lexists(self.fleet.path("bench", GONE[1])))
        self.assertTrue(self.fleet.path("bench", GONE[2]).is_symlink())
        self.assertEqual(self.states()[0], {self.ids[0]: "open", self.ids[1]: "fixed",
                                            self.ids[2]: "open"})

    def test_an_unknown_or_unfixable_id_runs_nothing(self):
        self.main("check")
        self.add_finding(Finding("stow", "bench", "~/x", "a plain file in the way",
                                 {}, fix=Fix("stow.replace", "destructive", "delete it")))
        self.add_finding(Finding("stow", "crate", "~/y", "no fix", {}))
        calls = len(self.fleet.calls())
        for ids, why in (
            (["stow:bench:~/nothing"], "is not a current finding"),
            ([self.ids[0], "stow:bench:~/x"],
             "stow:bench:~/x: its fix is destructive, and there is no terminal to "
             "ask on; nothing was run"),
            (["stow:crate:~/y"], "has no fix"),
        ):
            with self.subTest(ids=ids):
                code, out, err = self.fix(*ids)
                self.assertEqual((code, out), (2, ""))
                self.assertIn(why, err)
        self.assertEqual(len(self.fleet.calls()), calls)
        self.assertTrue(self.fleet.path("bench", GONE[0]).is_symlink())
        self.assertEqual(self.log(), [])

        self.fix(self.ids[0])
        code, _, err = self.fix(self.ids[0])
        self.assertEqual(code, 2)
        self.assertIn("is fixed already", err)

    def test_an_unreachable_machine_fails_its_fixes(self):
        self.main("check")
        self.fleet.unreachable("bench")
        code, out, _ = self.fix(self.ids[0])
        self.assertEqual(code, 1)
        self.assertIn(f"failed {self.ids[0]}: unreachable: ssh: connect to host bench", out)
        found, machines = self.states()
        self.assertEqual(found[self.ids[0]], "failed")
        self.assertEqual(machines["bench"], "unreachable")

    def test_a_busy_machine_runs_nothing(self):
        self.main("check")
        cfg = config.load(self.config)
        finding = next(f for f in self.stored().findings if f.id == self.ids[0])
        with locks.held(self.state / "locks" / "bench.lock"):
            [o] = fix.apply(cfg, self.checks, [(finding, finding.fix)], deadline=0.2)
        self.assertFalse(o.fixed)
        self.assertIn("busy", o.reason)
        self.assertTrue(self.fleet.path("bench", GONE[0]).is_symlink())
        self.assertEqual(self.states()[0][self.ids[0]], "failed")

    def test_results_held_past_the_deadline_stop_it_writing_nothing(self):
        self.main("check")
        cfg = config.load(self.config)
        finding = next(f for f in self.stored().findings if f.id == self.ids[0])
        before = (self.state / results.FILE).read_bytes()
        with locks.held(self.state / results.LOCK), \
                self.assertRaisesRegex(results.ResultsError,
                                       "another run is still writing the results"):
            fix.apply(cfg, self.checks, [(finding, finding.fix)], deadline=0.3)
        self.assertEqual((self.state / results.FILE).read_bytes(), before)
        # The fix ran, so the log has the attempt, though not its outcome.
        self.assertIn("could not be recorded", self.log()[-1][-1])


class PathTest(FixTest):
    """Paths with .., outside $HOME, or holding $(touch pwned)."""

    def pwned(self):
        return [p for p in self.fleet.root.rglob("*") if p.name == "pwned"]

    def test_a_dotdot_subject_is_refused_before_any_call(self):
        self.main("check")
        for subject in ("~/../outside", "~/.config/../../outside", "/etc/passwd",
                        "~/.config//x", "~"):
            self.add_finding(Finding(
                "stow", "bench", subject, "stale", {},
                fix=Fix("stow.remove-stale-link", "normal", "remove the link")))
        calls = len(self.fleet.calls())
        ids = [f.id for f in self.stored().findings]
        code, out, _ = self.fix(*ids)
        self.assertEqual(code, 1)
        self.assertEqual(len(self.fleet.calls()), calls)
        self.assertEqual(out.count(" is not a plain path in ~ "), 3)
        self.assertEqual(out.count(" is not a path in ~"), 2)
        self.assertEqual(len(self.log()), 5)

    def test_a_link_outside_home_once_links_are_followed_stays(self):
        outside = self.fleet.root / "outside"
        outside.mkdir()
        gone = self.fleet.path("bench", "dotfiles/gone/x")
        (outside / "link").symlink_to(gone)
        self.fleet.link("bench", ".config/out", outside)
        self.main("check")
        self.add_finding(Finding(
            "stow", "bench", "~/.config/out/link", "stale", {},
            fix=Fix("stow.remove-stale-link", "normal", "remove the link")))
        code, out, _ = self.fix("stow:bench:~/.config/out/link")
        self.assertEqual(code, 1)
        self.assertIn("is outside $HOME once links are followed", out)
        self.assertTrue((outside / "link").is_symlink())

    def test_a_link_reaching_a_link_in_the_stow_dir_is_not_stale_and_stays(self):
        self.fleet.link("bench", "dotfiles/extra/.old", "../gone/.old")
        link = self.fleet.link("bench", ".config/old", "../dotfiles/extra/.old")
        self.main("check")
        self.add_finding(Finding(
            "stow", "bench", "~/.config/old", "stale", {},
            fix=Fix("stow.remove-stale-link", "normal", "remove the link")))
        code, out, _ = self.fix("stow:bench:~/.config/old")
        self.assertEqual(code, 1)
        self.assertIn("leads to a link in ~/dotfiles, so it is not stale", out)
        self.assertTrue(link.is_symlink())

    def test_a_link_named_like_a_command_is_removed_and_runs_nothing(self):
        self.fleet.link("bench", ".config/$(touch pwned)", "../dotfiles/gone/x")
        self.fleet.link("bench", ".config/`touch pwned`", "../dotfiles/gone/y")
        self.main("check")
        ids = ["stow:bench:~/.config/$(touch pwned)", "stow:bench:~/.config/`touch pwned`"]
        self.assertEqual(self.states()[0], dict.fromkeys(ids, "open"))
        code, out, err = self.fix(*ids)
        self.assertEqual(code, 0, out + err)
        self.assertEqual(sorted(os.listdir(self.fleet.path("bench", ".config"))),
                         ["fleetdrop", "starship.toml"])
        self.assertEqual(self.pwned(), [])

    def test_a_subject_is_passed_to_a_user_fix_as_written(self):
        self.use(STOW + r"""
[[check]]
name = "odd"
machines = ["bench"]
run = '''[ -e ~/got ] && echo ok || printf 'finding\t%s\tbad\n' '$(touch pwned) `touch pwned` "; touch pwned''''
fix = 'printf "%s\n" "$FD_SUBJECT" > ~/got; sh -c "printf %s \"\$FD_SUBJECT\"" > ~/env'
fix_class = "normal"
""")
        self.main("check")
        subject = '$(touch pwned) `touch pwned` "; touch pwned'
        code, out, err = self.fix(f"user.odd:bench:{subject}")
        self.assertEqual(code, 0, out + err)
        self.assertEqual(self.fleet.path("bench", "got").read_text(), subject + "\n")
        # Exported, so a script the fix runs sees it too.
        self.assertEqual(self.fleet.path("bench", "env").read_text(), subject)
        self.assertEqual(self.pwned(), [])

    def test_a_file_rule_with_dotdot_is_refused(self):
        self.use(STOW + '\n[[file]]\npath = "~/a/../hosts"\n')
        for name in ("anvil", "crate"):
            self.fleet.mkdir(name, "a")
            self.fleet.write(name, "hosts", HOSTS)
        self.main("check")
        calls = len(self.fleet.calls("bench"))
        # Refused already by the read behind the diff shown before asking.
        code, _, err = self.fix("file:bench:~/a/../hosts")
        self.assertEqual(code, 2)
        self.assertIn("is not a plain path in ~", err)
        self.assertIn("nothing was run", err)
        self.assertEqual(len(self.fleet.calls("bench")), calls)
        self.assertFalse(self.fleet.path("bench", "a").exists())
        self.assertFalse(self.fleet.path("bench", "hosts").exists())


class UserFixTest(FixTest):
    def setUp(self):
        super().setUp()
        self.use(STOW + """
[[check]]
name = "marker"
machines = ["bench"]
run = '[ -e ~/broken ] && exit 3; [ -e ~/marker ] && echo ok || printf "finding\\tmarker\\tno marker\\n"'
fix = '{fix}'
fix_class = "normal"
""")

    def with_fix(self, snippet):
        self.use(self.config.read_text().replace("{fix}", snippet))

    def test_a_fix_that_works(self):
        self.with_fix("touch ~/marker")
        self.main("check")
        code, out, _ = self.fix("user.marker:bench:marker")
        self.assertEqual(code, 0)
        self.assertIn("fixed user.marker:bench:marker", out)

    def test_a_fix_whose_recheck_still_finds_it_failed(self):
        self.with_fix("true")
        self.main("check")
        code, out, _ = self.fix("user.marker:bench:marker")
        self.assertEqual(code, 1)
        self.assertIn("failed user.marker:bench:marker: the re-check still finds it", out)
        found, machines = self.states()
        self.assertEqual(found["user.marker:bench:marker"], "failed")
        self.assertEqual(machines["bench"], "drift")
        self.assertEqual(self.log()[0][-1], "failed: the re-check still finds it")

    def test_a_fix_that_exits_non_zero_failed_whatever_the_recheck(self):
        self.with_fix("touch ~/marker; echo half done >&2; exit 4")
        self.main("check")
        code, out, _ = self.fix("user.marker:bench:marker")
        self.assertEqual(code, 1)
        self.assertIn("failed user.marker:bench:marker: exit 4: half done", out)

    def test_a_recheck_that_is_unknown_failed(self):
        self.with_fix("touch ~/marker ~/broken")
        self.main("check")
        code, out, _ = self.fix("user.marker:bench:marker")
        self.assertEqual(code, 1)
        self.assertIn("failed user.marker:bench:marker: the re-check is unknown: exit 3", out)
        found, machines = self.states()
        self.assertEqual(found["user.marker:bench:marker"], "failed")
        self.assertEqual(machines["bench"], "drift")

    def test_a_fix_s_background_job_does_not_print_into_the_recheck(self):
        # ticket 037: the job's "ok" landed in the re-check's frame, which then
        # read fixed, though the re-check itself printed nothing.
        self.use(self.config.read_text().replace(
            "run = '", "run = '[ -e ~/half ] && { sleep 1; exit 0; }; ").replace(
            "{fix}", "touch ~/half; (sleep 0.3; echo ok) 2>/dev/null &"))
        self.main("check")
        code, out, _ = self.fix("user.marker:bench:marker")
        self.assertEqual(code, 1)
        self.assertIn("failed user.marker:bench:marker: the re-check is unknown: "
                      "printed nothing", out)

    def test_a_fix_no_longer_normal_in_the_config_is_refused(self):
        self.with_fix("touch ~/marker")
        self.main("check")
        self.use(self.config.read_text().replace('fix_class = "normal"',
                                                 'fix_class = "destructive"'))
        code, out, _ = self.fix("user.marker:bench:marker")
        self.assertEqual(code, 1)
        self.assertIn("is destructive in the config now", out)
        self.assertFalse(self.fleet.path("bench", "marker").exists())

    def test_fixes_too_large_for_one_call_run_nothing(self):
        self.with_fix("#" * config.MAX_RUN)
        big = "x" * 40_000
        self.use(self.config.read_text().replace(
            'printf "finding\\tmarker\\tno marker\\n"',
            f'printf "finding\\t{big}\\tno marker\\n"'))
        self.main("check")
        calls = len(self.fleet.calls())
        code, out, err = self.fix(f"user.marker:bench:{big}")
        self.assertEqual(code, 2)
        self.assertIn("the fixes for bench do not fit in one call", err)
        self.assertIn("nothing was run", err)
        self.assertEqual(len(self.fleet.calls()), calls)
        self.assertEqual(self.log(), [])

    def test_the_longest_fix_snippet_fits(self):
        rule = config.Check(name="huge", run="echo ok", machines=("bench",),
                            fix="#" * config.MAX_RUN, fix_class="normal")
        finding = Finding("user.huge", "bench", "s" * 200, "x", {},
                          fix=Fix("user.huge", "normal", "fix"))
        cfg = config.Config(path=Path("x"), machines=self.fleet.machines, checks=(rule,))
        s = fix.step(finding, finding.fix, cfg)
        collect.build_script([Check("fix:0", s.code, s.variables)], "nonce")


@unittest.skipUnless(shutil.which("stow"), "stow is not installed")
class StowFixTest(FixTest):
    config_text = STOW + 'only.starship = ["anvil"]\n'

    def test_link_and_unlink(self):
        # bench lacks bash's links; starship belongs on anvil only.
        for rel in (".bashrc", ".profile"):
            self.fleet.path("bench", rel).unlink()
        self.main("check")
        found = self.states()[0]
        self.assertEqual(found, {"stow:bench:bash": "open", "stow:bench:starship": "open",
                                 "stow:crate:starship": "open"})
        code, out, err = self.fix("stow:bench:bash", "stow:bench:starship",
                                  "stow:crate:starship")
        self.assertEqual(code, 0, out + err)
        self.assertTrue(self.fleet.path("bench", ".bashrc").is_symlink())
        self.assertFalse(os.path.lexists(self.fleet.path("bench", ".config/starship.toml")))
        self.assertFalse(os.path.lexists(self.fleet.path("crate", ".config/starship.toml")))
        # The package's own file stays.
        self.assertTrue(self.fleet.path("crate", "dotfiles/starship/.config/starship.toml")
                        .is_file())
        self.assertEqual(self.states()[1],
                         {"anvil": "clean", "bench": "clean", "crate": "clean"})

    def test_a_missing_directory_is_made_real(self):
        self.fleet.write("bench", "dotfiles/app/.config/fleet/hosts", HOSTS)
        self.fleet.write("bench", "dotfiles/app/.local/share/app/data", "x\n")
        self.main("check")
        code, out, err = self.fix("stow:bench:app")
        self.assertEqual(code, 0, out + err)
        for rel in (".config/fleet", ".local", ".local/share", ".local/share/app"):
            self.assertFalse(self.fleet.path("bench", rel).is_symlink(), rel)
        for rel in (".config/fleet/hosts", ".local/share/app/data"):
            self.assertTrue(self.fleet.path("bench", rel).is_symlink(), rel)
        self.assertEqual(self.states()[0]["stow:bench:app"], "fixed")

    def fold_app(self):
        """app on bench: .config/app folded by hand, .local/share/app missing."""
        self.fleet.write("bench", "dotfiles/app/.config/app/a.conf", "a\n")
        self.fleet.write("bench", "dotfiles/app/.local/share/app/data", "x\n")
        self.fleet.link("bench", ".config/app", "../dotfiles/app/.config/app")

    def assert_fold_stayed(self):
        self.assertEqual(os.readlink(self.fleet.path("bench", ".config/app")),
                         "../dotfiles/app/.config/app")
        for rel in (".local", ".local/share", ".local/share/app"):
            self.assertFalse(self.fleet.path("bench", rel).is_symlink(), rel)
        self.assertTrue(self.fleet.path("bench", ".local/share/app/data").is_symlink())

    def test_a_folded_directory_stays_and_a_missing_one_is_made_real(self):
        self.fold_app()
        self.main("check")
        code, out, err = self.fix("stow:bench:app")
        self.assertEqual(code, 0, out + err)
        self.assert_fold_stayed()
        self.assertEqual(self.states()[0]["stow:bench:app"], "fixed")

    def test_an_absolute_link_inside_a_folded_directory_keeps_the_fix(self):
        self.fold_app()
        self.fleet.write("bench", "themes/current", "dark\n")
        self.fleet.link("bench", "dotfiles/app/.config/app/theme",
                        self.fleet.path("bench", "themes/current"))
        self.main("check")
        code, out, err = self.fix("stow:bench:app")
        self.assertEqual(code, 0, out + err)
        self.assert_fold_stayed()
        self.assertEqual(self.states()[0]["stow:bench:app"], "fixed")

    def test_an_absolute_link_stow_ignores_keeps_the_fix(self):
        self.fleet.write("bench", "dotfiles/app/.config/app/a.conf", "a\n")
        self.fleet.write("bench", "themes/current", "dark\n")
        self.fleet.link("bench", "dotfiles/app/.config/app/theme",
                        self.fleet.path("bench", "themes/current"))
        self.fleet.write("bench", "dotfiles/app/.stow-local-ignore", "theme\n")
        self.main("check")
        code, out, err = self.fix("stow:bench:app")
        self.assertEqual(code, 0, out + err)
        self.assertFalse(self.fleet.path("bench", ".config/app").is_symlink())
        self.assertTrue(self.fleet.path("bench", ".config/app/a.conf").is_symlink())
        self.assertFalse(os.path.lexists(self.fleet.path("bench", ".config/app/theme")))
        self.assertEqual(self.states()[0]["stow:bench:app"], "fixed")

    def test_an_absolute_link_not_yet_linked_offers_no_fix(self):
        self.fleet.write("bench", "dotfiles/app/.config/app/a.conf", "a\n")
        self.fleet.write("bench", "themes/current", "dark\n")
        self.fleet.link("bench", "dotfiles/app/.config/app/theme",
                        self.fleet.path("bench", "themes/current"))
        self.main("check")
        calls = len(self.fleet.calls("bench"))
        code, out, err = self.fix("stow:bench:app")
        self.assertEqual((code, out), (2, ""))
        self.assertIn("stow:bench:app has no fix", err)
        self.assertEqual(len(self.fleet.calls("bench")), calls)
        self.assertFalse(os.path.lexists(self.fleet.path("bench", ".config/app")))

    def test_unlink_folds_nothing_it_leaves_behind(self):
        # keep and drop share ~/.local/share/x; only drop is in ~/.local/share/emptied.
        for package, rel in (("keep", ".local/share/x/one"),
                             ("drop", ".local/share/x/two"),
                             ("drop", ".local/share/emptied/three")):
            self.fleet.write("bench", f"dotfiles/{package}/{rel}", "x\n")
            self.link("bench", package, rel)
        self.use(self.config_text + 'only.drop = ["anvil"]\n')
        self.main("check")
        code, out, err = self.fix("stow:bench:drop", "stow:bench:starship")
        self.assertEqual(code, 0, out + err)
        for rel in (".local", ".local/share", ".local/share/x", ".local/share/emptied"):
            self.assertFalse(self.fleet.path("bench", rel).is_symlink(), rel)
        self.assertTrue(self.fleet.path("bench", ".local/share/x/one").is_symlink())
        self.assertFalse(os.path.lexists(self.fleet.path("bench", ".local/share/x/two")))
        self.assertEqual(os.listdir(self.fleet.path("bench", ".local/share/emptied")), [])
        self.main("check")
        self.assertEqual(self.states()[1]["bench"], "clean")

    def test_a_conflict_fails_and_changes_nothing(self):
        self.fleet.path("bench", ".bashrc").unlink()
        self.fleet.path("bench", ".profile").unlink()
        self.fleet.write("bench", ".profile", "mine\n")
        self.main("check")
        code, out, _ = self.fix("stow:bench:bash")
        self.assertEqual(code, 1)
        self.assertIn("failed stow:bench:bash: exit 1: stow failed: ", out)
        self.assertIn(".profile", out)
        self.assertEqual(self.fleet.path("bench", ".profile").read_text(), "mine\n")
        self.assertFalse(os.path.lexists(self.fleet.path("bench", ".bashrc")))

    def test_a_stowrc_stops_stow_before_it_runs(self):
        # Scenario from review: --adopt would move the local edit over the
        # package's file, more than the stow.link that was approved.
        self.fleet.write("bench", "dotfiles/app/.config/app/a.conf", "package version\n")
        self.fleet.write("bench", "dotfiles/app/.config/app/b.conf", "pkg-b\n")
        self.fleet.write("bench", ".config/app/a.conf", "LOCAL EDIT\n")
        self.fleet.write("bench", ".stowrc", "--adopt\n")
        self.main("check")
        code, out, _ = self.fix("stow:bench:app")
        self.assertEqual(code, 1)
        self.assertIn("failed stow:bench:app: exit 1: ~/.stowrc may change what stow "
                      "does, and Fleet doctor does not read it; stow was not run", out)
        self.assertEqual(self.fleet.path("bench", "dotfiles/app/.config/app/a.conf")
                         .read_text(), "package version\n")
        self.assertEqual(self.fleet.path("bench", ".config/app/a.conf").read_text(),
                         "LOCAL EDIT\n")
        self.assertFalse(os.path.lexists(self.fleet.path("bench", ".config/app/b.conf")))

        # Unlinking is stopped the same way.
        self.main("check")
        code, out, _ = self.fix("stow:crate:starship")
        self.assertEqual(code, 0)  # crate has no .stowrc
        self.fleet.path("bench", ".stowrc").unlink()
        self.fleet.link("bench", ".stowrc", "nowhere")
        code, out, _ = self.fix("stow:bench:starship")
        self.assertEqual(code, 1)
        self.assertIn("~/.stowrc may change what stow does", out)
        self.assertTrue(self.fleet.path("bench", ".config/starship.toml").is_symlink())

    def test_stow_missing_on_the_machine_fails(self):
        self.fleet.path("bench", ".bashrc").unlink()
        self.main("check")
        tools = self.fleet.root / "tools"
        tools.mkdir()
        for d in os.environ["PATH"].split(os.pathsep):
            if not os.path.isdir(d) or d == str(BIN):
                continue
            for name in os.listdir(d):
                # lexists: a dangling link in two PATH dirs is linked once.
                if name != "stow" and not os.path.lexists(tools / name):
                    (tools / name).symlink_to(os.path.join(d, name))
        with mock.patch.dict(os.environ, {"PATH": f"{BIN}{os.pathsep}{tools}"}):
            code, out, _ = self.fix("stow:bench:bash")
        self.assertEqual(code, 1)
        self.assertIn("failed stow:bench:bash: stow not installed", out)
        self.assertEqual(self.log()[0][-1], "failed: stow not installed")


class _Answer(io.StringIO):
    """stdin whose first line is read only after `first` has run."""

    def __init__(self, text: str, first):
        super().__init__(text)
        self.first = first

    def readline(self, *args):
        if self.first is not None:
            self.first, first = None, self.first
            first()
        return super().readline(*args)


class FileCopyTest(FixTest):
    PATH = ".config/app/hosts"

    def setUp(self):
        super().setUp()
        self.use(STOW + f'\n[[file]]\npath = "~/{self.PATH}"\n')
        for name in ("anvil", "crate"):
            self.fleet.write(name, self.PATH, HOSTS)
        self.id = f"file:bench:~/{self.PATH}"

    def test_a_missing_file_is_copied_from_the_main_machine(self):
        self.main("check")
        calls = len(self.fleet.calls())
        code, out, err = self.fix(self.id)
        self.assertEqual(code, 0, out + err)
        copied = self.fleet.path("bench", self.PATH)
        self.assertEqual(copied.read_text(), HOSTS)
        self.assertFalse(copied.is_symlink())
        self.assertEqual(stat.S_IMODE(copied.stat().st_mode), 0o666 & ~_umask())
        self.assertEqual(os.listdir(copied.parent), ["hosts"])  # no temp file left
        # Read on anvil without ssh, written on bench in one call.
        self.assertEqual(len(self.fleet.calls()), calls + 1)
        self.assertEqual(self.states()[0], {self.id: "fixed"})

    def test_what_is_copied_is_shown_before_the_question(self):
        # Only crate has it, so crate's file would be put on bench.
        self.fleet.path("anvil", self.PATH).unlink()
        self.fleet.write("crate", self.PATH, "192.0.2.12 crate\n\x1b[2J\n")
        self.main("check")
        calls = len(self.fleet.calls("bench"))
        code, out, err = self.fix(self.id, answers="n\n")
        self.assertEqual(code, 0, out + err)
        self.assertEqual(out, "\n".join([
            self.id,
            f"  ~/{self.PATH} is missing here; crate has it",
            f"--- ~/{self.PATH} on bench, missing",
            f"+++ ~/{self.PATH} on crate",
            "@@ -0,0 +1,2 @@",
            "+192.0.2.12 crate",
            "+\\x1b[2J",
            "file.copy creates it with crate's copy",
            f"fix: copy ~/{self.PATH} from crate (file.copy, normal)? [y/N] nothing fixed",
            "",
        ]))
        self.assertFalse(self.fleet.path("bench", self.PATH).exists())
        # Read on crate only; nothing went to bench.
        self.assertEqual(len(self.fleet.calls("bench")), calls)
        self.assertEqual(self.log(), [])

        code, out, err = self.fix(self.id)
        self.assertEqual(code, 0, out + err)
        self.assertLess(out.index("+192.0.2.12 crate"), out.index("[y/N]"))
        self.assertEqual(self.fleet.path("bench", self.PATH).read_text(),
                         "192.0.2.12 crate\n\x1b[2J\n")

    def test_a_copy_is_never_more_readable_than_its_source(self):
        for mode in (0o600, 0o640, 0o755, 0o400):
            with self.subTest(mode=f"{mode:o}"):
                self.fleet.path("bench", self.PATH).unlink(missing_ok=True)
                self.fleet.path("anvil", self.PATH).chmod(mode)
                self.main("check")
                code, out, err = self.fix(self.id)
                self.assertEqual(code, 0, out + err)
                got = stat.S_IMODE(self.fleet.path("bench", self.PATH).stat().st_mode)
                self.assertEqual(got, mode & 0o666 & ~_umask())

    def test_a_file_that_appeared_meanwhile_is_never_overwritten(self):
        self.main("check")
        self.fleet.write("bench", self.PATH, "mine\n")
        code, out, _ = self.fix(self.id)
        self.assertEqual(code, 1)
        self.assertIn("is there now; not overwritten", out)
        self.assertEqual(self.fleet.path("bench", self.PATH).read_text(), "mine\n")

    def test_a_dangling_link_that_appeared_is_never_followed(self):
        self.main("check")
        target = self.fleet.root / "elsewhere"
        self.fleet.link("bench", self.PATH, target)
        code, out, _ = self.fix(self.id)
        self.assertEqual(code, 1)
        self.assertIn("is there now; not overwritten", out)
        self.assertFalse(target.exists())

    def test_a_source_changed_since_the_check_is_not_copied(self):
        self.main("check")
        # Changed before the question: what would be shown is refused.
        self.fleet.write("anvil", self.PATH, HOSTS + "192.0.2.13 dock\n")
        code, _, err = self.fix(self.id)
        self.assertEqual(code, 2)
        self.assertIn("no longer what the check found; check again first", err)
        self.assertFalse(self.fleet.path("bench", self.PATH).exists())

        # Changed after it was shown, while the question waits: not copied.
        self.fleet.write("anvil", self.PATH, HOSTS)
        self.main("check")
        changed = _Answer("y\n", lambda: self.fleet.write(
            "anvil", self.PATH, HOSTS + "192.0.2.13 dock\n"))
        with mock.patch("sys.stdin", changed):
            code, out, _ = self.main("fix", self.id)
        self.assertEqual(code, 1)
        self.assertIn("cannot copy it from anvil: it has changed since the check", out)
        self.assertFalse(self.fleet.path("bench", self.PATH).exists())

    def test_a_parent_linked_outside_home_is_refused(self):
        self.main("check")
        outside = self.fleet.root / "outside"
        outside.mkdir()
        self.fleet.link("bench", ".config/app", outside)
        code, out, _ = self.fix(self.id)
        self.assertEqual(code, 1)
        self.assertIn("is outside $HOME once links are followed", out)
        self.assertEqual(os.listdir(outside), [])

    def test_a_copy_over_a_file_needs_a_terminal(self):
        # The copy over a file itself is in test_destructive (ticket 014).
        self.fleet.write("bench", self.PATH, "different\n")
        self.main("check")
        code, _, err = self.fix(self.id)
        self.assertEqual(code, 2)
        self.assertIn("its fix is destructive, and there is no terminal to ask on", err)
        self.assertEqual(self.fleet.path("bench", self.PATH).read_text(), "different\n")


def _umask():
    mask = os.umask(0)
    os.umask(mask)
    return mask
