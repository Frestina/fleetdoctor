"""The stow links check (ticket 006).

Each test builds throwaway fixture homes with a ~/dotfiles stow dir, links
packages the way stow does, and runs the check through the fake fleet. Where
stow is installed, one test also stows with the real thing.
"""

import hashlib
import os
import shlex
import shutil
import subprocess
import unittest
from pathlib import Path
from unittest import mock

from fleetdoctor import collect, run
from fleetdoctor.checks import for_config
from fleetdoctor.checks import stow as stow_check
from fleetdoctor.checks.stow import judge
from fleetdoctor.config import Config, File, Stow
from tests.fleet import FleetTest, machine_states

HOSTS = "192.0.2.10 anvil\n192.0.2.11 bench\n192.0.2.12 crate\n"


def sha256(text):
    return "sha256:" + hashlib.sha256(text.encode()).hexdigest()


DOTFILES = {
    "bash": {".bashrc": "alias ll='ls -l'\n", ".profile": "umask 022\n",
             "README.md": "stow ignores this\n"},
    "starship": {".config/starship.toml": "add_newline = false\n"},
    "fleetdrop": {".config/fleetdrop/hosts": HOSTS},
}


class StowTest(FleetTest):
    def setUp(self):
        super().setUp()
        self.state = self.fleet.root / "state"
        for name in self.names:
            self.dotfiles(name)

    def dotfiles(self, machine, packages=DOTFILES):
        for package, files in packages.items():
            for rel, text in files.items():
                self.fleet.write(machine, f"dotfiles/{package}/{rel}", text)

    def stow(self, machine, package, *only):
        """Link a package's files as stow does, one relative link per file."""
        top = self.fleet.path(machine, f"dotfiles/{package}")
        for f in sorted(top.rglob("*")):
            rel = str(f.relative_to(top))
            if f.is_dir() or rel == "README.md" or only and rel not in only:
                continue
            link = self.fleet.path(machine, rel)
            link.parent.mkdir(parents=True, exist_ok=True)
            self.fleet.link(machine, rel, os.path.relpath(f, link.parent))

    def stow_all(self, *machines):
        for machine in machines or self.names:
            for package in DOTFILES:
                self.stow(machine, package)

    def run_(self, **stow):
        check = stow_check.check(Stow("~/dotfiles", **stow))
        return run.run(self.fleet.machines, [check], state_dir=self.state)

    def found(self, r):
        """Finding id to its fix kinds."""
        return {f.id: [fix.kind for fix in f.fixes] for f in r.findings}


class StowedTest(StowTest):
    def test_fully_stowed_is_clean(self):
        self.stow_all()
        r = self.run_()
        self.assertEqual(self.found(r), {})
        self.assertEqual(set(machine_states(r).values()), {"clean"})
        for name in ("bench", "crate"):
            self.assertEqual(len(self.fleet.calls(name)), 1)

    def test_partly_stowed_and_not_stowed(self):
        self.stow_all("anvil", "crate")
        self.stow("bench", "bash", ".bashrc")
        self.stow("bench", "fleetdrop")
        r = self.run_()
        self.assertEqual(self.found(r), {
            "stow:bench:bash": ["stow.link"],
            "stow:bench:starship": ["stow.link"],
        })
        self.assertEqual(machine_states(r), {"anvil": "clean", "bench": "drift",
                                          "crate": "clean"})
        by_id = {f.id: f for f in r.findings}
        bash = by_id["stow:bench:bash"]
        self.assertEqual(bash.summary, "bash is partly stowed here: 1 of 2 files not linked")
        self.assertEqual(bash.facts, {"package": "bash", "linked": [".bashrc"],
                                      "missing": [".profile"]})
        self.assertEqual(bash.fix.fix_class, "normal")
        self.assertEqual(by_id["stow:bench:starship"].summary,
                         "starship is not stowed here")

    def test_a_folded_directory_counts_as_linked(self):
        self.stow_all()
        self.dotfiles("anvil", {"nvim": {".config/nvim/init.lua": "-- init\n",
                                         ".config/nvim/lua/keys.lua": "-- keys\n"}})
        self.fleet.link("anvil", ".config/nvim", "../dotfiles/nvim/.config/nvim")
        # A link inside the package, seen through the folded directory, is the
        # dotfiles' own and never a stale link in $HOME.
        self.fleet.link("anvil", "dotfiles/nvim/.config/nvim/lua/gone.lua",
                        "../../../../bash/gone")
        self.assertEqual(self.found(self.run_()), {})

    def test_paths_asked_one_by_one_give_the_same_answers(self):
        """When readlink does not answer for a whole package at once."""
        self.stow_all("anvil", "bench")
        self.stow("crate", "bash", ".bashrc")
        os.remove(self.fleet.path("bench", ".config/fleetdrop/hosts"))
        self.fleet.write("bench", ".config/fleetdrop/hosts", HOSTS)
        want = {
            "stow:bench:~/.config/fleetdrop/hosts": ["stow.replace", "stow.adopt"],
            "stow:crate:bash": ["stow.link"], "stow:crate:fleetdrop": ["stow.link"],
            "stow:crate:starship": ["stow.link"],
        }
        states = {"anvil": "clean", "bench": "drift", "crate": "drift"}

        def same(r):
            why = {n: m.unknown for n, m in r.machines.items() if m.unknown}
            self.assertEqual(machine_states(r), states, why)
            self.assertEqual(self.found(r), want)

        same(self.run_())
        # A readlink that refuses -z, the batched call. It looks only at the
        # options before --: it once matched "-z" anywhere in its arguments,
        # so a fixture root from mkdtemp starting "fleetdoctor-test-z" (one in
        # 37) failed every readlink -f, and every machine read unknown with
        # "exit 1" (ticket 036).
        bin_ = self.fleet.mkdir("anvil", "bin")
        (bin_ / "readlink").write_text(
            "#!/bin/bash\n"
            'for a; do [[ $a == -- ]] && break; [[ $a == -z ]] && exit 1; done\n'
            f'exec {shutil.which("readlink")} "$@"\n')
        (bin_ / "readlink").chmod(0o700)
        for args, rc in ((["-m", "-z", "--", str(bin_)], 1), (["-f", "--", "-z"], 0)):
            self.assertEqual(subprocess.run([bin_ / "readlink", *args],
                                            capture_output=True).returncode, rc, args)
        with mock.patch.dict(os.environ, {"PATH": f"{bin_}:{os.environ['PATH']}"}):
            same(self.run_())

    def test_a_package_directory_that_is_a_link(self):
        self.stow_all()
        self.fleet.write("crate", "Projects/vim/.vimrc", "set number\n")
        self.fleet.write("crate", "Projects/vim/.config/vim/colors.vim", "dark\n")
        self.fleet.link("crate", "dotfiles/vim", "../Projects/vim")
        r = self.run_()
        self.assertEqual(self.found(r), {"stow:crate:vim": ["stow.link"]})
        self.assertEqual(r.findings[0].summary, "vim is not stowed here")

        self.fleet.link("crate", ".vimrc", "dotfiles/vim/.vimrc")
        self.fleet.link("crate", ".config/vim", "../dotfiles/vim/.config/vim")
        self.assertEqual(self.found(self.run_()), {})

        # Where the package really is counts as the stow dir: a stale link
        # into it, and its folded directory seen from another package.
        self.fleet.link("crate", ".vim-old", "dotfiles/vim/.vim-old")
        self.fleet.write("crate", "dotfiles/extra/.config/vim/extra.vim", "x\n")
        self.assertEqual(self.found(self.run_()), {
            "stow:crate:extra": ["stow.link"],
            "stow:crate:~/.vim-old": ["stow.remove-stale-link"],
        })

    def test_with_the_real_stow(self):
        if shutil.which("stow") is None:
            self.skipTest("stow not installed")
        home = self.fleet.home("anvil")
        for package in DOTFILES:
            subprocess.run(["stow", "-d", home / "dotfiles", "-t", home, package],
                           check=True, capture_output=True)
        # The first package under ~/.config gets the folded directory, and
        # stow unfolds it for the second.
        self.assertEqual(self.found(self.run_()), {
            "stow:bench:bash": ["stow.link"], "stow:bench:fleetdrop": ["stow.link"],
            "stow:bench:starship": ["stow.link"], "stow:crate:bash": ["stow.link"],
            "stow:crate:fleetdrop": ["stow.link"], "stow:crate:starship": ["stow.link"],
        })
        subprocess.run(["stow", "-d", home / "dotfiles", "-t", home, "-D", "starship"],
                       check=True, capture_output=True)
        self.assertIn("stow:anvil:starship", self.found(self.run_()))

        # A package directory that is a link to elsewhere.
        self.fleet.write("anvil", "Projects/vim/.config/vim/colors.vim", "dark\n")
        self.fleet.link("anvil", "dotfiles/vim", "../Projects/vim")
        self.assertIn("stow:anvil:vim", self.found(self.run_()))
        subprocess.run(["stow", "-d", home / "dotfiles", "-t", home, "starship", "vim"],
                       check=True, capture_output=True)
        self.assertNotIn("anvil", {f.machine for f in self.run_().findings})


class HomeLinkTest(StowTest):
    """A package directory that links to $HOME or above (ticket 052): all of
    $HOME would be stow's, so every check that reads what stow owns is
    unknown there, never clean."""

    def setUp(self):
        super().setUp()
        self.stow_all()
        # The stale link went unreported with all of crate's $HOME stow's.
        # The copy that differs and the dangling command give the file and
        # bin checks something to say, so unknown is not mistaken for clean.
        self.fleet.link("crate", ".vim-old", "dotfiles/bash/.vim-old")
        self.fleet.link("crate", ".local/bin/old-tool", "../../dotfiles/bash/old-tool")
        os.remove(self.fleet.path("crate", ".bashrc"))
        self.fleet.write("crate", ".bashrc", "alias ll='ls -la'\n")

    def run_all(self):
        config = Config(path=Path("x"), stow=Stow("~/dotfiles"),
                        files=(File("~/.bashrc", self.names),))
        return run.run(self.fleet.machines, for_config(config), state_dir=self.state)

    def unknown_on_crate(self, where):
        r = self.run_all()
        self.assertEqual(machine_states(r), {"anvil": "clean", "bench": "clean",
                                          "crate": "unknown"})
        self.assertEqual({f.machine for f in r.findings}, set())
        reason = f"all in ~/dotfiles links to {where}, which holds all of ~"
        unknown = r.machines["crate"].unknown
        self.assertEqual(set(unknown), {"stow", "file:~/.bashrc", "bin"})
        for check, why in unknown.items():
            self.assertIn(reason, why, check)

    def test_a_package_linked_to_home(self):
        self.fleet.link("crate", "dotfiles/all", "..")
        self.unknown_on_crate("~")

    def test_a_package_linked_above_home(self):
        self.fleet.link("crate", "dotfiles/all", "../..")
        self.unknown_on_crate(self.fleet.home("crate").parent.resolve())

    def test_a_package_linked_into_home_reads_as_before(self):
        self.fleet.mkdir("crate", "Projects/all")
        self.fleet.link("crate", "dotfiles/all", "../Projects/all")
        r = self.run_all()
        self.assertEqual(machine_states(r)["crate"], "drift")
        self.assertEqual(r.machines["crate"].unknown, {})
        # The plain ~/.bashrc in bash's way and the stale command are the
        # stow check's, so the file and bin checks leave them to it.
        self.assertEqual({f.id for f in r.findings}, {
            "stow:crate:~/.vim-old", "stow:crate:~/.bashrc",
            "stow:crate:~/.local/bin/old-tool"})
        # Into the package: a broken link there is a stale stow link.
        self.fleet.link("crate", ".all-old", "Projects/all/.gone")
        self.assertIn("stow:crate:~/.all-old",
                      {f.id for f in self.run_all().findings})


class OnlyTest(StowTest):
    def test_only_on_one_machine(self):
        """Scenario 5, first half, with bench in xps's place."""
        self.stow_all()
        os.remove(self.fleet.path("anvil", ".config/starship.toml"))
        r = self.run_(only={"starship": ("bench",)})
        self.assertEqual(self.found(r), {"stow:crate:starship": ["stow.unlink"]})
        [f] = r.findings
        self.assertEqual(f.summary, "starship is stowed here but only bench should have it")
        self.assertEqual(f.fix.description, "remove starship's links")
        self.assertEqual(machine_states(r), {"anvil": "clean", "bench": "clean",
                                          "crate": "drift"})

    def test_only_on_no_machine(self):
        self.stow_all()
        r = self.run_(only={"starship": ()})
        self.assertEqual(len(r.findings), 3)
        self.assertEqual(r.findings[0].summary,
                         "starship is stowed here but no machine should have it")

    def test_a_package_list(self):
        self.stow("anvil", "bash")
        r = self.run_(packages=("bash", "nvim"))
        self.assertEqual(self.found(r), {
            "stow:anvil:nvim": [], "stow:bench:bash": ["stow.link"],
            "stow:bench:nvim": [], "stow:crate:bash": ["stow.link"],
            "stow:crate:nvim": [],
        })
        self.assertEqual(r.findings[0].summary, "nvim is not in ~/dotfiles here")


class PackageLinkTest(StowTest):
    """A package file that is a link to an absolute path outside the stow dir."""

    REL = ".config/nvim/lua/theme.lua"

    def setUp(self):
        super().setUp()
        self.stow_all()
        for name in self.names:
            self.fleet.write(name, "themes/current.lua", "dark\n")
            self.dotfiles(name, {"nvim": {".config/nvim/init.lua": "-- init\n"}})
            self.fleet.link(name, f"dotfiles/nvim/{self.REL}", self.theme(name))

    def theme(self, machine):
        return self.fleet.path(machine, "themes/current.lua")

    def test_a_stow_link_to_it_is_stowed(self):
        for name in self.names:
            self.stow(name, "nvim")
        self.assertEqual(self.found(self.run_()), {})

    def test_inside_a_folded_directory_it_is_stowed(self):
        for name in self.names:
            self.fleet.link(name, ".config/nvim", "../dotfiles/nvim/.config/nvim")
        self.assertEqual(self.found(self.run_()), {})
        self.assertEqual(self.found(self.run_(only={"nvim": ("anvil", "bench")})),
                         {"stow:crate:nvim": ["stow.unlink"]})

    def test_an_own_link_to_the_same_target_is_not_stowed(self):
        self.stow("anvil", "nvim")
        self.stow("bench", "nvim")
        self.fleet.link("crate", self.REL, self.theme("crate"))
        r = self.run_()
        self.assertEqual(self.found(r), {
            "stow:crate:nvim": [],
            f"stow:crate:~/{self.REL}": [],
        })
        by_id = {f.id: f for f in r.findings}
        self.assertEqual(by_id["stow:crate:nvim"].facts["linked"], [])
        self.assertIn("is a link to", by_id[f"stow:crate:~/{self.REL}"].summary)

    def test_not_linked_it_gets_no_fix_that_links(self):
        self.stow("anvil", "nvim")
        self.stow("bench", "nvim")
        r = self.run_()
        self.assertEqual(self.found(r), {"stow:crate:nvim": []})
        self.assertEqual(r.findings[0].summary,
                         "nvim is not stowed here, and stow will not link it: "
                         f"{self.REL} is an absolute link")
        self.assertEqual(r.findings[0].facts["absolute"], [self.REL])

    def test_partly_stowed_around_it_gets_no_fix_that_links(self):
        self.stow("anvil", "nvim")
        self.stow("bench", "nvim")
        self.stow("crate", "nvim", ".config/nvim/init.lua")
        r = self.run_()
        self.assertEqual(self.found(r), {"stow:crate:nvim": []})
        self.assertEqual(r.findings[0].summary,
                         "nvim is partly stowed here: 1 of 2 files not linked, and stow "
                         f"will not link it: {self.REL} is an absolute link")

    def test_something_in_the_way_of_it_gets_no_fix_that_links(self):
        self.stow("anvil", "nvim")
        self.stow("bench", "nvim")
        self.stow("crate", "nvim", ".config/nvim/init.lua")
        self.fleet.write("crate", self.REL, "mine\n")
        r = self.run_()
        self.assertEqual(self.found(r), {f"stow:crate:~/{self.REL}": []})
        self.assertIn(f"stow will not link it: {self.REL} is an absolute link",
                      r.findings[0].summary)

    def test_something_in_the_way_of_a_plain_file_beside_it(self):
        self.stow("anvil", "nvim")
        self.stow("bench", "nvim")
        self.fleet.write("crate", ".config/nvim/init.lua", "-- my own\n")
        r = self.run_()
        here = "stow:crate:~/.config/nvim/init.lua"
        self.assertEqual(self.found(r), {"stow:crate:nvim": [], here: []})
        by_id = {f.id: f for f in r.findings}
        self.assertIn(f"stow will not link it: {self.REL} is an absolute link",
                      by_id[here].summary)
        self.assertEqual(by_id[here].facts["absolute"], [self.REL])

    def test_one_of_two_packages_in_the_way_stops_stow_replace(self):
        self.fleet.link("crate", "dotfiles/mine/.config/shared/a", self.theme("crate"))
        self.dotfiles("crate", {"extra": {".config/shared/b": "x\n"}})
        self.fleet.write("crate", ".config/shared", "in the way\n")
        packages = {"only": {"mine": ("crate",), "extra": ("crate",)}}
        r = self.run_(packages=("mine", "extra"), **packages)
        self.assertEqual(self.found(r), {"stow:crate:~/.config/shared": []})
        self.assertEqual(r.findings[0].facts["absolute"], [".config/shared/a"])
        r = self.run_(packages=("extra",), **packages)
        self.assertEqual(self.found(r), {"stow:crate:~/.config/shared": ["stow.replace"]})

    def test_one_stow_ignores_does_not_count(self):
        self.stow("anvil", "nvim")
        self.stow("bench", "nvim")
        self.fleet.write("crate", "dotfiles/nvim/.stow-local-ignore", r"theme\.lua" + "\n")
        r = self.run_()
        self.assertEqual(self.found(r), {"stow:crate:nvim": ["stow.link"]})
        self.assertNotIn("absolute", r.findings[0].facts)

    def test_a_relative_link_keeps_its_fix(self):
        self.fleet.link("crate", "dotfiles/rel/.config/rel.lua", "../../../themes/current.lua")
        r = self.run_(packages=("rel",), only={"rel": ("crate",)})
        self.assertEqual(self.found(r), {"stow:crate:rel": ["stow.link"]})

    def test_the_real_stow_refuses_it(self):
        if shutil.which("stow") is None:
            self.skipTest("stow not installed")
        home = self.fleet.home("crate")
        done = subprocess.run(["stow", "--no-folding", "-d", home / "dotfiles", "-t", home,
                               "nvim"], capture_output=True, text=True)
        self.assertEqual(done.returncode, 1)
        self.assertIn("absolute symlink", done.stderr)
        self.assertFalse(os.path.lexists(self.fleet.path("crate", ".config/nvim")))

    def test_an_own_link_where_the_package_does_not_belong_is_nothing(self):
        """The case 023's live run found: stowed, it said, and stow.unlink could not."""
        self.stow("anvil", "nvim")
        self.fleet.link("crate", self.REL, self.theme("crate"))
        self.fleet.write("crate", ".config/nvim/init.lua", "-- my own\n")
        self.assertEqual(self.found(self.run_(only={"nvim": ("anvil",)})), {})

    def test_a_stow_link_where_the_package_does_not_belong_is_reported(self):
        self.stow("anvil", "nvim")
        self.stow("crate", "nvim", self.REL)
        r = self.run_(only={"nvim": ("anvil",)})
        self.assertEqual(self.found(r), {"stow:crate:nvim": ["stow.unlink"]})
        self.assertEqual(r.findings[0].facts["linked"], [self.REL])

    def test_a_link_to_a_stow_link_leads_to_the_entry(self):
        self.stow("anvil", "nvim")
        self.stow("bench", "nvim")
        self.stow("crate", "nvim", ".config/nvim/init.lua")
        self.fleet.link("crate", ".config/nvim/hop.lua",
                        f"../../dotfiles/nvim/{self.REL}")
        self.fleet.link("crate", self.REL, "../hop.lua")
        self.assertEqual(self.found(self.run_()), {})

    def test_another_packages_link_to_the_same_target(self):
        self.stow("anvil", "nvim")
        self.stow("bench", "nvim")
        self.stow("crate", "nvim", ".config/nvim/init.lua")
        self.fleet.link("crate", f"dotfiles/mine/{self.REL}", self.theme("crate"))
        self.fleet.link("crate", self.REL, f"../../../dotfiles/mine/{self.REL}")
        r = self.run_(packages=("nvim", "mine"), only={"mine": ("crate",)})
        self.assertEqual(self.found(r), {f"stow:crate:~/{self.REL}": []})
        self.assertIn("another package's file", r.findings[0].summary)

    def test_another_packages_link_to_a_directory_is_not_in_the_way(self):
        self.fleet.mkdir("crate", "themes/shared")
        self.fleet.link("crate", "dotfiles/mine/.config/shared",
                        self.fleet.path("crate", "themes/shared"))
        self.fleet.link("crate", ".config/shared", "../dotfiles/mine/.config/shared")
        self.dotfiles("crate", {"extra": {".config/shared/extra.conf": "x\n"}})
        r = self.run_(packages=("mine", "extra"), only={"mine": ("crate",),
                                                        "extra": ("crate",)})
        self.assertEqual(self.found(r), {"stow:crate:extra": ["stow.link"]})

    def test_a_dangling_link_in_a_package_leaves_no_stale_link(self):
        self.fleet.link("crate", "dotfiles/mine/.old", "../gone/.old")
        self.fleet.link("crate", ".old", "dotfiles/mine/.old")
        self.fleet.link("crate", ".gone", "dotfiles/gone/.gone")
        r = self.run_(packages=("mine",), only={"mine": ("crate",)})
        self.assertEqual(self.found(r), {"stow:crate:~/.gone": ["stow.remove-stale-link"]})

    def test_with_the_real_stow(self):
        """Relative, since stow refuses an absolute link it would have to link."""
        if shutil.which("stow") is None:
            self.skipTest("stow not installed")
        home = self.fleet.home("anvil")
        stow = ["stow", "-d", home / "dotfiles", "-t", home]
        self.fleet.link("anvil", "dotfiles/rel/.config/rel.lua", "../../../themes/current.lua")
        subprocess.run([*stow, "rel"], check=True, capture_output=True)
        self.assertEqual(self.found(self.run_(packages=("rel",), only={"rel": ("anvil",)})), {})
        self.assertEqual(self.found(self.run_(packages=("rel",), only={"rel": ()})),
                         {"stow:anvil:rel": ["stow.unlink"]})
        subprocess.run([*stow, "-D", "rel"], check=True, capture_output=True)
        self.assertFalse(self.fleet.path("anvil", ".config/rel.lua").is_symlink())

        self.fleet.link("anvil", ".config/rel.lua", self.theme("anvil"))
        self.assertEqual(self.found(self.run_(packages=("rel",), only={"rel": ()})), {})


class StaleTest(StowTest):
    def test_a_removed_package_leaves_one_finding_per_link(self):
        """Scenario 2, detection."""
        self.stow_all()
        self.dotfiles("crate", {"tmux": {".tmux.conf": "set -g mouse on\n",
                                         ".config/tmux/theme.conf": "dark\n",
                                         ".local/share/tmux/plugins.conf": "x\n"}})
        self.stow("crate", "tmux")
        shutil.rmtree(self.fleet.path("crate", "dotfiles/tmux"))
        r = self.run_()
        self.assertEqual(self.found(r), {
            "stow:crate:~/.config/tmux/theme.conf": ["stow.remove-stale-link"],
            "stow:crate:~/.local/share/tmux/plugins.conf": ["stow.remove-stale-link"],
            "stow:crate:~/.tmux.conf": ["stow.remove-stale-link"],
        })
        f = r.findings[-1]
        self.assertEqual(f.summary,
                         "~/.tmux.conf is a stale link: dotfiles/tmux/.tmux.conf no "
                         "longer exists")
        self.assertEqual(f.facts, {"target": "dotfiles/tmux/.tmux.conf"})

    def test_the_scan_stops_at_scan_depth(self):
        self.stow_all()
        self.fleet.link("crate", ".config/a/b/c/d/deep", "../../../../../dotfiles/x")
        self.fleet.link("crate", ".config/a/b/c/near", "../../../../dotfiles/x")
        self.assertEqual(list(self.found(self.run_(scan_depth=4))),
                         ["stow:crate:~/.config/a/b/c/near"])
        self.assertEqual(len(self.run_(scan_depth=5).findings), 2)

    def test_next_to_paths_a_package_manages(self):
        self.stow_all()
        self.fleet.link("crate", "Projects/deep/down/old.conf", "../../../dotfiles/x")
        self.dotfiles("crate", {"proj": {"Projects/deep/down/new.conf": "x\n"}})
        self.stow("crate", "proj")
        self.assertEqual(self.found(self.run_()),
                         {"stow:crate:~/Projects/deep/down/old.conf":
                          ["stow.remove-stale-link"]})

    def test_links_elsewhere_or_still_there_are_not_stale(self):
        self.stow_all()
        self.fleet.link("crate", ".config/elsewhere", "../nowhere/x")
        self.fleet.link("crate", ".config/fine", "../dotfiles/bash/.bashrc")
        self.assertEqual(self.found(self.run_()), {})

    def test_a_stale_link_where_a_package_file_goes_is_not_in_the_way(self):
        self.stow_all()
        os.remove(self.fleet.path("crate", ".profile"))
        self.fleet.link("crate", ".profile", "dotfiles/oldbash/.profile")
        self.assertEqual(self.found(self.run_()), {
            "stow:crate:bash": ["stow.link"],
            "stow:crate:~/.profile": ["stow.remove-stale-link"],
        })


class InTheWayTest(StowTest):
    def test_a_plain_copy_and_a_missing_hosts_file(self):
        """Scenario 4, detection."""
        self.stow_all()
        os.remove(self.fleet.path("bench", ".config/fleetdrop/hosts"))
        os.remove(self.fleet.path("crate", ".config/fleetdrop/hosts"))
        self.fleet.write("crate", ".config/fleetdrop/hosts", HOSTS)
        r = self.run_()
        self.assertEqual(self.found(r), {
            "stow:bench:fleetdrop": ["stow.link"],
            "stow:crate:~/.config/fleetdrop/hosts": ["stow.replace", "stow.adopt"],
        })
        f = r.findings[1]
        self.assertEqual(f.summary, "~/.config/fleetdrop/hosts is a plain file where "
                                    "fleetdrop's stow link should be")
        self.assertEqual([fix.fix_class for fix in f.fixes], ["destructive", "destructive"])
        self.assertEqual(f.facts, {"packages": ["fleetdrop"], "state": "file",
                                   "target": "", "sha256": sha256(HOSTS)})

    def test_a_link_elsewhere_and_a_directory(self):
        self.stow_all()
        os.remove(self.fleet.path("crate", ".bashrc"))
        self.fleet.link("crate", ".bashrc", "Projects/old-dotfiles/.bashrc")
        os.remove(self.fleet.path("crate", ".profile"))
        self.fleet.mkdir("crate", ".profile")
        r = self.run_()
        self.assertEqual(self.found(r), {
            "stow:crate:~/.bashrc": ["stow.replace"],
            "stow:crate:~/.profile": ["stow.replace"],
        })
        self.assertEqual(r.findings[0].summary,
                         "~/.bashrc is a link to Projects/old-dotfiles/.bashrc where "
                         "bash's stow link should be")

    def test_a_loop_of_links_in_the_way(self):
        self.stow_all()
        self.dotfiles("crate", {"bash": {".a": "a\n", ".z": "z\n"}})
        self.stow("crate", "bash", ".a", ".z")
        os.remove(self.fleet.path("crate", ".profile"))
        self.fleet.link("crate", ".profile", ".profile")
        r = self.run_()
        self.assertEqual(self.found(r), {"stow:crate:~/.profile": ["stow.replace"]})
        self.assertEqual(r.machines["crate"].unknown, {})

    def test_a_parent_directory_in_the_way_is_one_finding(self):
        self.stow_all("anvil", "bench")
        self.stow("crate", "bash")
        self.fleet.link("crate", ".config", "old-config")
        r = self.run_()
        self.assertEqual(self.found(r), {"stow:crate:~/.config": ["stow.replace"]})
        self.assertEqual(r.findings[0].facts["packages"], ["fleetdrop", "starship"])

    def test_another_packages_file(self):
        self.stow_all()
        self.dotfiles("crate", {"bash2": {".bashrc": "other\n"}})
        r = self.run_()
        self.assertEqual(self.found(r), {"stow:crate:~/.bashrc": []})
        self.assertIn("another package's file", r.findings[0].summary)


class DirTest(StowTest):
    def test_a_missing_stow_dir_is_a_finding_and_not_unknown(self):
        self.stow_all()
        shutil.rmtree(self.fleet.path("crate", "dotfiles"))
        r = self.run_()
        # Its links all point at nothing now, but the dir is what is missing.
        self.assertEqual(self.found(r), {"stow:crate:~/dotfiles": []})
        self.assertEqual(r.findings[0].summary, "~/dotfiles is missing here")
        self.assertEqual(machine_states(r)["crate"], "drift")
        self.assertEqual(r.machines["crate"].unknown, {})

    def test_a_stow_dir_that_is_a_file(self):
        shutil.rmtree(self.fleet.path("crate", "dotfiles"))
        self.fleet.write("crate", "dotfiles", "")
        self.assertEqual(self.run_().findings[-1].summary,
                         "~/dotfiles is not a directory here")


class IgnoreTest(StowTest):
    def test_git_is_skipped_only_where_stow_skips_it(self):
        self.stow_all()
        self.fleet.write("crate", "dotfiles/bash/.git/config", "[core]\n")
        self.assertEqual(self.found(self.run_()), {})
        self.fleet.write("crate", "dotfiles/bash/.stow-local-ignore", "README.*\n")
        r = self.run_()
        self.assertEqual(r.findings[0].facts["missing"], [".git/config"])

    def test_a_local_ignore_list_replaces_the_default(self):
        self.stow_all()
        self.fleet.write("crate", "dotfiles/bash/.stow-local-ignore", "\\.profile\n")
        os.remove(self.fleet.path("crate", ".profile"))
        r = self.run_()
        # README.md is no longer ignored there, and .profile is.
        self.assertEqual(r.findings[0].facts["missing"], ["README.md"])

    def test_a_global_ignore_list(self):
        self.stow_all()
        self.fleet.write("crate", ".stow-global-ignore", "# none\n^/\\.profile\n")
        os.remove(self.fleet.path("crate", ".profile"))
        self.assertEqual(self.run_().findings[0].facts["missing"], ["README.md"])

    def test_ignore_lists_as_stow_reads_them(self):
        default = judge._ignorer(tuple(judge.DEFAULT_IGNORE))
        self.assertTrue(default("README.md"))
        self.assertFalse(default("docs/README.md"))
        self.assertTrue(default(".config/x/.git/config"))
        self.assertTrue(default("notes~"))
        self.assertTrue(default(".#lock"))
        self.assertFalse(default(".config/nvim/init.lua"))
        ours = judge._ignorer(("  build  # comments go", "^/\\.config/skip", "a\\#b"))
        self.assertTrue(ours("x/build/y"))
        self.assertTrue(ours(".config/skip/deep/file"))
        self.assertFalse(ours(".config/skipped"))
        self.assertTrue(ours("a#b"))
        self.assertTrue(ours(".stow-local-ignore"))
        self.assertFalse(ours("README.md"))


class UnknownTest(StowTest):
    def test_a_directory_the_scan_cannot_read_is_unknown(self):
        if os.geteuid() == 0:
            self.skipTest("root reads every directory")
        self.stow_all()
        locked = self.fleet.mkdir("crate", ".config/locked")
        locked.chmod(0)
        self.addCleanup(locked.chmod, 0o700)
        r = self.run_()
        self.assertEqual(machine_states(r)["crate"], "unknown")
        self.assertIn("Permission denied", r.machines["crate"].unknown["stow"])

    def unsearchable(self, rel, mode=0o600):
        """The directory at rel on crate made mode 600: its names can be
        listed, but nothing in it can be looked at (ticket 059). At 300 it
        can be searched, but its names cannot be listed (ticket 060)."""
        if os.geteuid() == 0:
            self.skipTest("root searches and reads every directory")
        d = self.fleet.path("crate", rel)
        self.addCleanup(d.chmod, d.stat().st_mode)
        d.chmod(mode)

    def assert_unknown_not_stale(self, r):
        self.assertEqual(self.found(r), {})
        self.assertEqual(machine_states(r), {"anvil": "clean", "bench": "clean",
                                          "crate": "unknown"})
        self.assertIn("Permission denied", r.machines["crate"].unknown["stow"])

    def test_a_stow_dir_it_cannot_search_is_unknown_not_stale(self):
        # Before 059 every working link into it was a stale link, each with a
        # stow.remove-stale-link fix.
        self.stow_all()
        self.unsearchable("dotfiles")
        self.assert_unknown_not_stale(self.run_())

    def test_a_package_it_cannot_search_is_unknown(self):
        # Before 059 the package was not listed, and its links were stale.
        self.stow_all()
        self.unsearchable("dotfiles/bash")
        self.assert_unknown_not_stale(self.run_())

    def test_a_directory_in_the_stow_dir_it_cannot_search_is_unknown_not_stale(self):
        """No package: the link scan itself must not read it as gone."""
        self.stow_all()
        self.fleet.write("crate", "dotfiles/.old/vimrc", "set number\n")
        self.fleet.link("crate", ".vimrc", "dotfiles/.old/vimrc")
        self.unsearchable("dotfiles/.old")
        r = self.run_()
        self.assert_unknown_not_stale(r)
        self.assertEqual(r.machines["crate"].unknown["stow"],
                         "exit 1: cannot look at where ~/.vimrc leads: Permission denied")

    def test_a_stow_dir_it_cannot_read_is_unknown_not_clean(self):
        """Mode 300: every link into it still resolves, but no package can be
        listed. Before 060 the check read clean on crate without having looked
        at anything."""
        self.stow_all()
        self.unsearchable("dotfiles", 0o300)
        r = self.run_()
        self.assertEqual(self.found(r), {})
        self.assertEqual(machine_states(r), {"anvil": "clean", "bench": "clean",
                                          "crate": "unknown"})
        self.assertEqual(r.machines["crate"].unknown["stow"],
                         "exit 1: cannot read ~/dotfiles")

    def test_a_directory_in_home_it_cannot_search_is_unknown_not_unstowed(self):
        """~/a at mode 600 with ~/a/b/c a working stow link: before 060 the
        walk down from $HOME read ~/a/b as missing, and the package was "not
        stowed" with a stow.link fix (stow would fail there too)."""
        self.stow_all()
        self.dotfiles("crate", {"deep": {"a/b/c": "deep\n"}})
        self.stow("crate", "deep")
        self.unsearchable("a")
        r = self.run_()
        self.assertEqual(self.found(r), {})
        self.assertEqual(machine_states(r), {"anvil": "clean", "bench": "clean",
                                          "crate": "unknown"})
        self.assertRegex(r.machines["crate"].unknown["stow"],
                         r"^exit 1: stat: .*/a/b/c'?: Permission denied$")

    def test_a_readlink_that_fails_names_the_path(self):
        """GNU readlink fails without a word, so the collector names what it
        could not resolve (ticket 056). Each readlink here comes after a test
        (-d, -L, a */ glob) that a directory it cannot search on the way fails
        first, so only a change in between makes it fail: the wrapper fails as
        readlink then does, exit 1 and nothing on stderr, for one path."""
        self.stow_all()
        self.dotfiles("crate", {"my vim": {".vimrc": "set number\n"}})
        self.fleet.link("crate", "dotfiles/bash/.inputrc", ".profile")
        home = self.fleet.home("crate")
        bin_ = self.fleet.root / "bin"
        bin_.mkdir()
        wrapper = bin_ / "readlink"
        cases = {
            # fd_stow_roots, then the collector's own, for a package
            f"{home}/dotfiles/my vim/": "cannot resolve ~/dotfiles/my\\ vim",
            f"{home}/dotfiles/my vim": "cannot resolve ~/dotfiles/my\\ vim",
            # a file in a package that is a link
            f"{home}/dotfiles/bash/.inputrc": "cannot read the link ~/dotfiles/bash/.inputrc",
        }
        for path, why in cases.items():
            with self.subTest(path):
                wrapper.write_text(
                    "#!/bin/bash\n"
                    f"for a; do [[ $a == {shlex.quote(path)} ]] && exit 1; done\n"
                    f'exec {shutil.which("readlink")} "$@"\n')
                wrapper.chmod(0o700)
                with mock.patch.dict(os.environ, {"PATH": f"{bin_}:{os.environ['PATH']}"}):
                    r = self.run_()
                self.assertEqual(machine_states(r), {"anvil": "clean", "bench": "clean",
                                                  "crate": "unknown"})
                self.assertEqual(r.machines["crate"].unknown, {"stow": f"exit 1: {why}"})

    def test_facts_that_do_not_read_right_are_unknown(self):
        good =["dir\tok\t/home/x/dotfiles", "package\tbash",
                "file\tbash\t.bashrc\tlinked\t.bashrc\t"]
        bad = {
            "empty": [],
            "first line": ["package\tbash"],
            "unknown line": [*good, "nonsense"],
            "state": [*good, "file\tbash\t.x\tweird\t.x\t"],
            "package first": ["dir\tok\t/d", "file\tbash\t.x\tlinked\t.x\t"],
            "dot dot": [*good, "stale\t../outside\tx"],
            "absolute": [*good, "stale\t/etc/passwd\tx"],
            "control": [*good, "stale\ta\x1bb\tx"],
            "escape": [*good, "stale\ta\\qb\tx"],
            "at": [*good, "file\tbash\t.a/b\tfile\t.c\t"],
            "no content": [*good, "file\tbash\t.x\tfile\t.x\t"],
            "content after": [*good, "file\tbash\t.x\tfile\t.x\t",
                              f"content\t.x\t{'a' * 64}"],
            "sha256": [*good, "content\t.x\tnot-a-hash", "file\tbash\t.x\tfile\t.x\t"],
            "content path": [*good, f"content\t../x\t{'a' * 64}"],
            "absolute before its package": ["dir\tok\t/d", "absolute\tbash\t.x"],
            "absolute dot dot": [*good, "absolute\tbash\t../x"],
            "pattern": ["dir\tok\t/d", "global-ignore", "global-ignore-line\t(",
                        "package\tbash", "file\tbash\t.bashrc\tlinked\t.bashrc\t"],
        }
        verdict = judge.judge(Stow("~/dotfiles"), {"good": good, **bad})
        self.assertEqual(verdict.findings, [])
        self.assertEqual(set(verdict.unknown), set(bad))
        for reason in verdict.unknown.values():
            self.assertTrue(reason.startswith("unreadable facts: "), reason)

    def test_odd_names_travel_escaped_and_stay_inert(self):
        odd = "back\\slash \\t 'quote' $(touch pwned)"
        self.dotfiles("anvil", {"odd": {f".config/{odd}": "x\n"}})
        self.stow_all()
        self.stow("anvil", "odd")
        r = self.run_()
        self.assertEqual(self.found(r), {})
        self.assertEqual(set(machine_states(r).values()), {"clean"})
        os.remove(self.fleet.path("anvil", f".config/{odd}"))
        self.assertEqual(self.run_().findings[0].facts["missing"], [f".config/{odd}"])
        self.assertEqual(list(self.fleet.root.rglob("pwned")), [])

    def test_link_targets_are_kept_but_never_shown_raw(self):
        """Summaries reach notifications, not only plain()."""
        self.stow_all()
        stale = "dotfiles/gone\n\x1b[31mred\u0085"
        elsewhere = "old\x1b]0;title\x07"
        self.fleet.link("crate", ".config/stale", f"../{stale}")
        os.remove(self.fleet.path("crate", ".bashrc"))
        self.fleet.link("crate", ".bashrc", elsewhere)
        r = self.run_()
        self.assertEqual(machine_states(r)["crate"], "drift")
        found = {f.subject: f for f in r.findings}
        self.assertEqual(found["~/.config/stale"].facts["target"], f"../{stale}")
        self.assertEqual(found["~/.config/stale"].summary,
                         "~/.config/stale is a stale link: ../dotfiles/gone\\x0a"
                         "\\x1b[31mred\\x85 no longer exists")
        self.assertEqual(found["~/.bashrc"].facts["target"], elsewhere)
        self.assertIn("a link to old\\x1b]0;title\\x07 where", found["~/.bashrc"].summary)

    def test_a_newline_or_tab_in_a_name_is_unknown(self):
        """A finding's subject is one line, so such a path cannot be one."""
        self.dotfiles("anvil", {"odd": {".config/two\nlines": "x\n"}})
        self.dotfiles("bench", {"odd": {".config/a\ttab\u0085": "x\n"}})
        r = self.run_()
        self.assertEqual(machine_states(r), {"anvil": "unknown", "bench": "unknown",
                                          "crate": "drift"})
        for name in ("anvil", "bench"):
            self.assertIn("control character", r.machines[name].unknown["stow"])


class WithoutStowTest(StowTest):
    def test_runs_without_stow_installed(self):
        """Only what the frame and the collector use is on the PATH."""
        bin_ = self.fleet.root / "bin"
        bin_.mkdir()
        for tool in ("bash", "nice", "timeout", "tail", "cat", "find", "xargs", "readlink",
                     "stat", "sha256sum"):
            (bin_ / tool).symlink_to(shutil.which(tool))
        self.stow_all()
        os.remove(self.fleet.path("anvil", ".profile"))
        check = stow_check.check(Stow("~/dotfiles"))
        with mock.patch.dict(os.environ, {"PATH": str(bin_)}):
            self.assertIsNone(shutil.which("stow"))
            facts = collect.collect(self.fleet.machine("anvil"), [check])
        self.assertEqual(facts.unknown, {})
        verdict = check.judge({"anvil": facts.facts["stow"]})
        self.assertEqual([f.id for f in verdict.findings], ["stow:anvil:bash"])


class ForConfigTest(unittest.TestCase):
    def test_the_check_comes_with_a_stow_table(self):
        self.assertEqual([c.id for c in for_config(Config(path=Path("x")))], ["bin"])
        [check, _] = for_config(Config(path=Path("x"), stow=Stow("~/dots", scan_depth=2)))
        self.assertEqual(check.id, "stow")
        self.assertEqual(check.variables, {"FD_DIR": "~/dots", "FD_DEPTH": "2"})
        self.assertIsNone(check.machines)
