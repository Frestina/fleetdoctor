"""The git repos check (ticket 007).

Each test clones a local bare repo, the remote, into every machine's fixture
home as ~/dotfiles, then commits, pushes, fetches or changes files there and
runs the check through the fake fleet. anvil is the main machine, so its
clone is the one that places commits across machines.
"""

import hashlib
import json
import os
import shutil
import subprocess
import unittest
from pathlib import Path
from unittest import mock

from fleetdoctor import collect, run
from fleetdoctor.checks import for_config
from fleetdoctor.checks import repo as repo_check
from fleetdoctor.checks.repo import judge
from fleetdoctor.config import Config, Machine, Repo
from tests.fleet import FleetTest

# No global or system git config: the user's own (signing, hooks, default
# branch) must not change what the fixtures do. Tests read git's messages in
# English, so git speaks no other language.
GIT_ENV = {
    "LC_ALL": "C",
    "GIT_CONFIG_GLOBAL": os.devnull,
    "GIT_CONFIG_NOSYSTEM": "1",
    "GIT_AUTHOR_NAME": "Test", "GIT_AUTHOR_EMAIL": "test@example.com",
    "GIT_COMMITTER_NAME": "Test", "GIT_COMMITTER_EMAIL": "test@example.com",
}


def git(cwd, *args):
    return subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True,
                          text=True).stdout.strip()


class RepoTest(FleetTest):
    def setUp(self):
        super().setUp()
        self.enterContext(mock.patch.dict(os.environ, GIT_ENV))
        self.state = self.fleet.root / "state"
        self.remote = self.fleet.root / "remote.git"
        git(self.fleet.root, "init", "-q", "--bare", "-b", "main", self.remote)
        seed = self.fleet.root / "seed"
        git(self.fleet.root, "clone", "-q", self.remote, seed)
        (seed / ".bashrc").write_text("alias ll='ls -l'\n")
        git(seed, "add", ".")
        git(seed, "commit", "-q", "-m", "first")
        git(seed, "push", "-q", "origin", "main")
        for name in self.names:
            git(self.fleet.root, "clone", "-q", self.remote, self.repo(name))

    def repo(self, machine) -> Path:
        return self.fleet.path(machine, "dotfiles")

    def git(self, machine, *args):
        return git(self.repo(machine), *args)

    def commit(self, machine, n=1, push=False):
        for _ in range(n):
            f = self.repo(machine) / "log"
            with f.open("a") as out:
                out.write(f"{machine}\n")
            self.git(machine, "add", "log")
            self.git(machine, "commit", "-q", "-m", f"on {machine}")
        if push:
            self.git(machine, "push", "-q")

    def diff(self, machine):
        """sha256 of git diff --binary HEAD, as the uncommitted finding's facts hold it."""
        patch = subprocess.run(["git", "diff", "--binary", "HEAD"], cwd=self.repo(machine),
                               check=True, capture_output=True).stdout
        return "sha256:" + hashlib.sha256(patch).hexdigest()

    def run_(self, **repo):
        check = repo_check.check(Repo("~/dotfiles", **repo), main="anvil")
        return run.run(self.fleet.machines, [check], state_dir=self.state)

    def found(self, r):
        """Finding id to its fix kinds."""
        return {f.id: [fix.kind for fix in f.fixes] for f in r.findings}

    def states(self, r):
        return {n: m.state for n, m in r.machines.items()}

    def by_id(self, r):
        return {f.id: f for f in r.findings}


class StatesTest(RepoTest):
    def test_clean(self):
        r = self.run_()
        self.assertEqual(self.found(r), {})
        self.assertEqual(set(self.states(r).values()), {"clean"})
        for name in ("bench", "crate"):
            self.assertEqual(len(self.fleet.calls(name)), 1)

    def test_dirty(self):
        (self.repo("bench") / ".bashrc").write_text("changed\n")
        (self.repo("bench") / "notes").write_text("new\n")
        self.fleet.write("bench", "dotfiles/nvim/init.lua", "-- new\n")
        r = self.run_()
        self.assertEqual(self.found(r), {"repo:bench:uncommitted:~/dotfiles": []})
        [f] = r.findings
        self.assertEqual(f.summary, "~/dotfiles has uncommitted changes here: "
                                    "1 changed file and 2 untracked files")
        self.assertEqual(f.facts, {"changed": [[" M", ".bashrc"]], "changed_count": 1,
                                   "diff": self.diff("bench"),
                                   "untracked": ["notes", "nvim/"], "untracked_count": 2})
        self.assertEqual(self.states(r)["bench"], "drift")

    def test_ahead(self):
        self.commit("bench", 2)
        r = self.run_()
        self.assertEqual(self.found(r), {"repo:bench:~/dotfiles": ["git.push"]})
        [f] = r.findings
        self.assertEqual(f.summary, "~/dotfiles has 2 unpushed commits here")
        self.assertEqual(f.fix.fix_class, "needs_key")
        self.assertEqual(f.fix.description, "push main to origin/main")
        self.assertEqual(self.states(r), {"anvil": "clean", "bench": "drift",
                                          "crate": "clean"})

    def test_behind(self):
        """Against its upstream as it last fetched it. The commits came from
        no machine in the fleet, so there is none to name."""
        seed = self.fleet.root / "seed"
        for n in range(2):
            (seed / "log").write_text(f"{n}\n")
            git(seed, "add", "log")
            git(seed, "commit", "-q", "-m", "elsewhere")
        git(seed, "push", "-q", "origin", "main")
        self.git("crate", "fetch", "-q")
        r = self.run_()
        self.assertEqual(self.found(r), {"repo:crate:~/dotfiles": ["git.pull-ff"]})
        [f] = r.findings
        self.assertEqual(f.summary,
                         "~/dotfiles is 2 commits behind its upstream origin/main here")
        # The remote is a local path: no key needed.
        self.assertEqual(f.fix.fix_class, "normal")
        self.assertEqual(f.fix.description, "pull origin/main into main, fast-forward only")
        self.assertEqual(f.facts["behind"], {"upstream": 2, "machines": {}})

    def test_diverged(self):
        self.commit("bench", 2, push=True)
        self.commit("crate")
        self.git("crate", "fetch", "-q")
        r = self.run_()
        f = self.by_id(r)["repo:crate:~/dotfiles"]
        self.assertEqual(f.summary,
                         "~/dotfiles has diverged from origin/main here: 1 ahead, 2 behind")
        self.assertEqual(f.fixes, ())

    def test_detached(self):
        head = self.git("bench", "rev-parse", "HEAD")
        self.git("bench", "checkout", "-q", "--detach")
        r = self.run_()
        self.assertEqual(self.found(r), {"repo:bench:~/dotfiles": []})
        self.assertEqual(r.findings[0].summary,
                         f"~/dotfiles has a detached HEAD here, at {head[:7]}")
        self.assertEqual(r.findings[0].facts, {"state": "detached", "head": head})

    def test_no_upstream(self):
        self.git("bench", "checkout", "-q", "-b", "local-only")
        self.git("crate", "branch", "-q", "--unset-upstream")
        r = self.run_()
        self.assertEqual(self.found(r), {"repo:bench:~/dotfiles": [],
                                         "repo:crate:~/dotfiles": []})
        self.assertEqual(r.findings[0].summary,
                         "~/dotfiles is on local-only here, which has no upstream")

    def test_an_upstream_that_is_gone(self):
        self.git("bench", "checkout", "-q", "-b", "topic")
        self.git("bench", "push", "-q", "-u", "origin", "topic")
        self.git("bench", "push", "-q", "origin", "--delete", "topic")
        r = self.run_()
        self.assertEqual(self.found(r), {"repo:bench:~/dotfiles": []})
        self.assertEqual(r.findings[0].summary,
                         "~/dotfiles is on topic here, whose upstream origin/topic is gone")

    def test_no_commits_yet(self):
        shutil.rmtree(self.repo("crate"))
        git(self.fleet.home("crate"), "init", "-q", "-b", "main", "dotfiles")
        r = self.run_()
        self.assertEqual(self.found(r), {"repo:crate:~/dotfiles": []})
        self.assertEqual(r.findings[0].summary, "~/dotfiles has no commits here")

    def test_missing_and_not_a_repo(self):
        shutil.rmtree(self.repo("crate"))
        shutil.rmtree(self.repo("bench"))
        # A plain directory inside another repo, $HOME itself here.
        git(self.fleet.home("bench"), "init", "-q")
        self.fleet.write("bench", "dotfiles/.bashrc", "x\n")
        r = self.run_()
        self.assertEqual(self.found(r), {"repo:bench:~/dotfiles": [],
                                         "repo:crate:~/dotfiles": []})
        found = self.by_id(r)
        self.assertEqual(found["repo:crate:~/dotfiles"].summary, "~/dotfiles is missing here")
        self.assertEqual(found["repo:bench:~/dotfiles"].summary,
                         "~/dotfiles is not a git repo here")
        self.assertEqual(self.states(r), {"anvil": "clean", "bench": "drift",
                                          "crate": "drift"})
        self.assertEqual(r.machines["crate"].unknown, {})

    def test_an_ssh_remote_needs_the_key_to_pull(self):
        self.commit("bench", 1, push=True)
        self.git("crate", "fetch", "-q")
        for url in ("ssh://192.0.2.20/srv/dotfiles.git", "192.0.2.20:dotfiles.git"):
            self.git("crate", "remote", "set-url", "origin", url)
            f = self.by_id(self.run_())["repo:crate:~/dotfiles"]
            self.assertEqual(f.fix.kind, "git.pull-ff")
            self.assertEqual(f.fix.fix_class, "needs_key", url)

    def test_file_names_are_capped_with_a_count(self):
        for i in range(25):
            (self.repo("crate") / f"new{i:02}").write_text("x\n")
        [f] = self.run_().findings
        self.assertEqual(f.facts["untracked_count"], 25)
        self.assertEqual(f.facts["untracked"], [f"new{i:02}" for i in range(20)])

    def test_odd_names_travel_escaped_and_stay_inert(self):
        odd = "back\\slash\ttab\nline $(touch pwned)"
        (self.repo("crate") / odd).write_text("x\n")
        r = self.run_()
        [f] = r.findings
        self.assertEqual(f.facts["untracked"], [odd])
        self.assertEqual(list(self.fleet.root.rglob("pwned")), [])

    def test_checking_changes_nothing(self):
        """git status would refresh the index; the check must not."""
        index = self.repo("crate") / ".git" / "index"
        before = index.read_bytes()
        os.utime(self.repo("crate") / ".bashrc", (1, 1))
        self.assertEqual(self.found(self.run_()), {})
        self.assertEqual(index.read_bytes(), before)


class AcrossMachinesTest(RepoTest):
    def test_desktop_two_commits_behind_xps(self):
        """Scenario 1, detection, with bench as xps and crate as desktop.

        crate has not fetched, so by its own counts it is up to date. The main
        machine (anvil) has fetched xps's commits and places crate behind.
        """
        self.commit("bench", 2, push=True)
        self.git("anvil", "fetch", "-q")
        r = self.run_()
        f = self.by_id(r)["repo:crate:~/dotfiles"]
        self.assertEqual(f.summary, "~/dotfiles is 2 commits behind bench here")
        self.assertEqual(f.fix.kind, "git.pull-ff")
        self.assertEqual(f.facts["behind"], {"upstream": 0, "machines": {"bench": 2}})
        self.assertEqual(self.states(r)["bench"], "clean")

    def test_against_a_reference_machine(self):
        self.commit("bench", 2, push=True)
        self.git("anvil", "fetch", "-q")
        r = self.run_(reference="bench")
        self.assertEqual(self.found(r), {"repo:anvil:~/dotfiles": ["git.pull-ff"],
                                         "repo:crate:~/dotfiles": ["git.pull-ff"]})
        self.assertEqual(self.by_id(r)["repo:crate:~/dotfiles"].summary,
                         "~/dotfiles is 2 commits behind bench (the reference) here")

    def test_ahead_of_and_diverged_from_the_reference(self):
        self.commit("bench", 1, push=True)
        self.git("anvil", "pull", "-q")
        r = self.run_(reference="crate")
        self.assertEqual(self.found(r), {"repo:anvil:~/dotfiles": [],
                                         "repo:bench:~/dotfiles": []})
        self.assertEqual(self.by_id(r)["repo:bench:~/dotfiles"].summary,
                         "~/dotfiles is 1 commit ahead of crate (the reference) here")

        self.commit("crate", 1)
        self.git("crate", "push", "-q", "origin", "HEAD:side")
        self.git("anvil", "fetch", "-q")
        r = self.run_(reference="crate")
        found = self.by_id(r)
        self.assertEqual(found["repo:anvil:~/dotfiles"].summary,
                         "~/dotfiles has diverged from crate (the reference) here: "
                         "1 ahead, 1 behind")
        self.assertEqual(found["repo:anvil:~/dotfiles"].fixes, ())
        self.assertEqual(found["repo:crate:~/dotfiles"].fix.kind, "git.push")

    def test_unpushed_commits_elsewhere_are_not_there_to_pull(self):
        self.commit("bench", 1, push=True)
        self.commit("bench", 2)
        self.git("anvil", "fetch", "-q")
        self.git("anvil", "fetch", "-q", self.repo("bench"), "main")
        r = self.run_()
        found = self.by_id(r)
        self.assertEqual(found["repo:bench:~/dotfiles"].fix.kind, "git.push")
        self.assertEqual(found["repo:crate:~/dotfiles"].summary,
                         "~/dotfiles is 1 commit behind bench here")

    def test_a_commit_the_main_clone_lacks(self):
        """Scenario 1 with the main machine's clone behind: bench (xps) pushes
        two commits, and neither crate (desktop) nor anvil has fetched."""
        self.commit("bench", 2, push=True)
        r = self.run_()
        self.assertEqual(self.found(r), {"repo:anvil:~/dotfiles": ["git.pull-ff"],
                                         "repo:crate:~/dotfiles": ["git.pull-ff"]})
        self.assertEqual(self.states(r), {"anvil": "drift", "bench": "clean",
                                          "crate": "drift"})
        for name in ("anvil", "crate"):
            self.assertEqual(self.by_id(r)[f"repo:{name}:~/dotfiles"].summary,
                             "~/dotfiles is 2 commits behind bench here")
            self.assertEqual(r.machines[name].unknown, {})

    def test_what_the_main_clone_lacks_and_is_not_pushed_is_not_counted(self):
        self.commit("bench", 2, push=True)
        self.commit("bench", 1)
        r = self.run_()
        self.assertEqual(self.found(r), {"repo:anvil:~/dotfiles": ["git.pull-ff"],
                                         "repo:bench:~/dotfiles": ["git.push"],
                                         "repo:crate:~/dotfiles": ["git.pull-ff"]})
        self.assertEqual(self.by_id(r)["repo:crate:~/dotfiles"].summary,
                         "~/dotfiles is 2 commits behind bench here")

    def test_diverged_with_the_main_clone_lacking_both_stays_unknown(self):
        self.commit("bench", 1, push=True)
        self.git("crate", "pull", "-q", "--ff-only")
        self.commit("bench", 1, push=True)
        self.commit("crate", 1)
        r = self.run_()
        self.assertIn("cannot compare with bench: anvil's ~/dotfiles lacks ",
                      r.machines["crate"].unknown["repo:~/dotfiles"])
        self.assertEqual(self.states(r)["crate"], "drift")  # its unpushed commit

    def test_further_apart_than_the_list_stays_unknown(self):
        self.commit("bench", 200, push=True)
        new = self.git("bench", "rev-parse", "--short=7", "HEAD")
        lacks = f"anvil's ~/dotfiles lacks {new}; pull there or set fetch = true"
        r = self.run_()
        self.assertEqual(self.found(r), {})
        self.assertEqual(r.machines["crate"].unknown["repo:~/dotfiles"],
                         f"cannot compare with bench: {lacks}")
        self.assertEqual(set(self.states(r).values()), {"unknown"})

    def test_a_commit_merged_in_is_not_placed_by_the_list(self):
        """Off the first-parent line, it may have diverged: unknown, not behind."""
        (self.repo("crate") / "other").write_text("crate\n")
        self.git("crate", "add", "other")
        self.git("crate", "commit", "-q", "-m", "on crate")
        self.git("crate", "push", "-q")
        self.commit("bench", 1)
        self.git("bench", "pull", "-q", "--no-rebase", "--no-edit")
        self.git("bench", "push", "-q")
        r = self.run_()
        self.assertNotIn("repo:crate:~/dotfiles", self.found(r))
        self.assertIn("cannot compare with bench", r.machines["crate"].unknown["repo:~/dotfiles"])

    def test_off_with_facts_that_do_not_read(self):
        """Stored from before recent existed, say. crate is behind bench, and
        with bench's facts unread nothing says so: not known is not clean."""
        self.commit("bench", 1, push=True)
        self.git("anvil", "fetch", "-q")
        self.assertEqual(self.states(self.run_())["crate"], "drift")
        path = self.state / "results.json"
        data = json.loads(path.read_text())
        facts = data["machines"]["bench"]["facts"]
        for check, lines in facts.items():
            if check.startswith("repo"):
                facts[check] = [x for x in lines if not x.startswith("recent")]
        path.write_text(json.dumps(data))
        self.fleet.unreachable("bench")
        r = self.run_()
        self.assertEqual(self.states(r)["crate"], "unknown")
        self.assertEqual(r.machines["crate"].unknown["repo:~/dotfiles"],
                         "cannot compare with bench: its facts do not read")

    def test_no_main_clone_at_all(self):
        self.commit("bench", 1, push=True)
        self.commit("crate", 1)
        shutil.rmtree(self.repo("anvil"))
        r = self.run_()
        self.assertEqual(r.machines["crate"].unknown["repo:~/dotfiles"],
                         "cannot compare with bench: anvil's ~/dotfiles is not there")

    def test_unpushed_commits_the_main_clone_lacks(self):
        """What a machine has pushed is enough to place it, here as even."""
        self.commit("bench", 2)
        r = self.run_()
        self.assertEqual(self.found(r), {"repo:bench:~/dotfiles": ["git.push"]})
        for name in self.names:
            self.assertEqual(r.machines[name].unknown, {}, name)

    def test_against_a_reference_the_main_clone_cannot_place(self):
        """The lists place it, as the clone would."""
        self.commit("bench", 2, push=True)
        r = self.run_(reference="bench")
        self.assertEqual(self.found(r), {"repo:anvil:~/dotfiles": ["git.pull-ff"],
                                         "repo:crate:~/dotfiles": ["git.pull-ff"]})
        self.assertEqual(self.by_id(r)["repo:crate:~/dotfiles"].summary,
                         "~/dotfiles is 2 commits behind bench (the reference) here")

    def test_against_a_reference_nothing_can_place(self):
        """A HEAD that differs from the reference is drift all the same."""
        self.commit("crate", 1, push=True)
        self.commit("bench", 1)
        r = self.run_(reference="bench")
        self.assertEqual(self.found(r)["repo:crate:~/dotfiles"], [])
        self.assertIn("the main machine's clone cannot place them",
                      self.by_id(r)["repo:crate:~/dotfiles"].summary)

    def test_a_reference_machine_without_the_repo(self):
        shutil.rmtree(self.repo("bench"))
        r = self.run_(reference="bench")
        self.assertEqual(self.found(r), {"repo:bench:~/dotfiles": []})
        self.assertEqual(self.states(r), {"anvil": "unknown", "bench": "drift",
                                          "crate": "unknown"})
        self.assertEqual(r.machines["crate"].unknown["repo:~/dotfiles"],
                         "~/dotfiles is missing on reference machine bench")

    def test_branches_with_other_upstreams_are_not_compared(self):
        self.git("bench", "checkout", "-q", "-b", "topic")
        self.commit("bench", 1)
        self.git("bench", "push", "-q", "-u", "origin", "topic")
        self.git("anvil", "fetch", "-q")
        self.assertEqual(self.found(self.run_()), {})


class LocalWorkTest(RepoTest):
    """local_work = false (ticket 033): where work was left is fleetlog's."""

    def branch(self, r):
        """The where-the-branch-stands findings: id to (summary, fix kinds)."""
        return {f.id: (f.summary, [x.kind for x in f.fixes]) for f in r.findings
                if judge.UNCOMMITTED not in f.id}

    def unknown(self, r):
        return {n: m.unknown for n, m in r.machines.items() if m.unknown}

    def same_either_way(self, **repo):
        """The branch findings and unknowns, the same with local_work on and off."""
        on, off = self.run_(**repo), self.run_(local_work=False, **repo)
        self.assertEqual(self.branch(off), self.branch(on))
        self.assertEqual(self.unknown(off), self.unknown(on))
        return off

    def test_uncommitted_and_untracked_files_are_not_reported(self):
        (self.repo("bench") / ".bashrc").write_text("changed\n")
        (self.repo("bench") / "notes").write_text("new\n")
        self.assertIn("repo:bench:uncommitted:~/dotfiles", self.found(self.run_()))
        r = self.run_(local_work=False)
        self.assertEqual(self.found(r), {})
        self.assertEqual(set(self.states(r).values()), {"clean"})

    def test_only_unpushed_commits_read_clean(self):
        self.commit("bench", 2)
        self.commit("anvil", 1)  # the main machine, whose clone holds its own
        r = self.run_(local_work=False)
        self.assertEqual(self.found(r), {})
        self.assertEqual(set(self.states(r).values()), {"clean"})

    def test_behind_its_upstream(self):
        seed = self.fleet.root / "seed"
        (seed / "log").write_text("elsewhere\n")
        git(seed, "add", "log")
        git(seed, "commit", "-q", "-m", "elsewhere")
        git(seed, "push", "-q", "origin", "main")
        self.git("crate", "fetch", "-q")
        r = self.same_either_way()
        self.assertEqual(self.found(r), {"repo:crate:~/dotfiles": ["git.pull-ff"]})

    def test_behind_another_machine(self):
        self.commit("bench", 2, push=True)
        self.git("anvil", "fetch", "-q")
        r = self.same_either_way()
        self.assertEqual(self.by_id(r)["repo:crate:~/dotfiles"].summary,
                         "~/dotfiles is 2 commits behind bench here")
        self.assertEqual(self.found(r)["repo:crate:~/dotfiles"], ["git.pull-ff"])

    def test_behind_another_machine_with_unpushed_commits_there(self):
        self.commit("bench", 1, push=True)
        self.commit("bench", 2)
        self.git("anvil", "fetch", "-q")
        r = self.run_(local_work=False)
        self.assertEqual(self.found(r), {"repo:anvil:~/dotfiles": ["git.pull-ff"],
                                         "repo:crate:~/dotfiles": ["git.pull-ff"]})
        self.assertEqual(self.by_id(r)["repo:crate:~/dotfiles"].summary,
                         "~/dotfiles is 1 commit behind bench here")
        self.assertEqual(self.states(r)["bench"], "clean")

    def test_diverged_from_its_upstream(self):
        self.commit("bench", 2, push=True)
        self.commit("crate")
        self.git("crate", "fetch", "-q")
        r = self.same_either_way()
        self.assertEqual(self.by_id(r)["repo:crate:~/dotfiles"].summary,
                         "~/dotfiles has diverged from origin/main here: 1 ahead, 2 behind")

    def test_detached_and_no_upstream(self):
        self.git("bench", "checkout", "-q", "--detach")
        self.git("crate", "checkout", "-q", "-b", "topic")
        r = self.same_either_way()
        self.assertEqual(self.found(r), {"repo:bench:~/dotfiles": [],
                                         "repo:crate:~/dotfiles": []})

    def test_unpushed_while_another_machine_pushed_is_never_clean(self):
        """Rule 1, three ways: the main clone holds both HEADs, only what
        crate pushed, or neither."""
        self.commit("anvil", 1)
        self.commit("crate", 1)
        self.commit("bench", 1, push=True)
        self.git("anvil", "fetch", "-q", self.repo("bench"), "main")  # not origin/main
        r = self.run_(local_work=False)
        self.assertEqual(self.by_id(r)["repo:anvil:~/dotfiles"].summary,
                         "~/dotfiles has diverged from bench here: 1 ahead, 1 behind")
        self.assertEqual(self.by_id(r)["repo:anvil:~/dotfiles"].fixes, ())
        self.assertIn("cannot compare with bench", self.unknown(r)["crate"]["repo:~/dotfiles"])
        self.assertEqual(self.states(r), {"anvil": "drift", "bench": "clean",
                                          "crate": "unknown"})

        self.git("anvil", "reset", "-q", "--hard", "origin/main")
        r = self.run_(local_work=False)
        self.assertIn("cannot compare with bench", self.unknown(r)["crate"]["repo:~/dotfiles"])
        self.assertEqual(self.states(r)["crate"], "unknown")

    def test_ahead_of_the_reference(self):
        self.commit("bench", 1)
        r = self.run_(reference="crate", local_work=False)
        self.assertEqual(self.found(r), {"repo:bench:~/dotfiles": []})
        self.assertEqual(self.by_id(r)["repo:bench:~/dotfiles"].summary,
                         "~/dotfiles is 1 commit ahead of crate (the reference) here")

    def test_the_reference_itself_with_unpushed_commits(self):
        self.commit("crate", 1)
        self.git("anvil", "fetch", "-q", self.repo("crate"), "main")
        r = self.run_(reference="crate", local_work=False)
        self.assertEqual(self.found(r), {"repo:anvil:~/dotfiles": ["git.pull-ff"],
                                         "repo:bench:~/dotfiles": ["git.pull-ff"]})
        self.assertEqual(self.states(r)["crate"], "clean")

    def test_stored_results_read_under_either_setting(self):
        """bench's stored facts, from a run under one setting, place the others
        under the other while it is off, and judge as that setting says."""
        self.commit("bench", 1, push=True)
        self.commit("bench", 1)
        (self.repo("bench") / "notes").write_text("new\n")
        self.git("anvil", "fetch", "-q")
        behind = {"repo:anvil:~/dotfiles": ["git.pull-ff"],
                  "repo:crate:~/dotfiles": ["git.pull-ff"]}
        for first, then in ((True, False), (False, True)):
            with self.subTest(first=first, then=then):
                self.run_(local_work=first)
                self.fleet.unreachable("bench")
                r = self.run_(local_work=then)
                self.fleet.back("bench")
                self.assertEqual(self.unknown(r), {})
                self.assertEqual(self.states(r)["bench"], "unreachable")
                self.assertEqual({k: v for k, v in self.found(r).items()
                                  if ":bench:" not in k}, behind)

                stored = json.loads((self.state / "results.json").read_text())
                facts = {m: stored["machines"][m]["facts"]["repo:~/dotfiles"]
                         for m in self.names}
                verdict = judge.judge(Repo("~/dotfiles", local_work=then),
                                      judge.Clone(str(self.repo("anvil"))), facts)
                self.assertEqual(verdict.unknown, {})
                ids = {f"{f.machine}:{f.subject}" for f in verdict.findings}
                self.assertEqual("bench:~/dotfiles" in ids, then)
                self.assertEqual("bench:uncommitted:~/dotfiles" in ids, then)


class UnknownTest(RepoTest):
    def test_git_missing_is_unknown(self):
        bin_ = self.fleet.root / "bin"
        bin_.mkdir()
        for tool in ("bash", "nice", "timeout", "tail", "cat", "mktemp"):
            (bin_ / tool).symlink_to(shutil.which(tool))
        path = f"{Path(__file__).resolve().parent / 'bin'}:{bin_}"
        with mock.patch.dict(os.environ, {"PATH": path}):
            r = self.run_()
        self.assertEqual(set(self.states(r).values()), {"unknown"})
        for name in self.names:
            self.assertEqual(r.machines[name].unknown, {"repo:~/dotfiles": "git not installed"})

    def test_a_failed_fetch(self):
        (self.repo("crate") / ".bashrc").write_text("changed\n")
        self.git("crate", "remote", "set-url", "origin", str(self.fleet.root / "gone.git"))
        r = self.run_(fetch=True)
        self.assertEqual(self.found(r), {"repo:crate:uncommitted:~/dotfiles": []})
        self.assertEqual(self.states(r), {"anvil": "clean", "bench": "clean",
                                          "crate": "drift"})
        reason = r.machines["crate"].unknown["repo:~/dotfiles"]
        self.assertTrue(reason.startswith("fetch failed: "), reason)
        self.assertIn("gone.git", reason)

    def test_a_fetch_over_ssh_never_prompts(self):
        """The fake ssh stands in for the remote's and records how it was called."""
        self.git("crate", "remote", "set-url", "origin", "ssh://192.0.2.20/srv/dotfiles.git")
        r = self.run_(fetch=True)
        self.assertIn("fetch failed", r.machines["crate"].unknown["repo:~/dotfiles"])
        [call] = [c for c in self.fleet.calls() if "192.0.2.20" in c]
        self.assertIn("BatchMode=yes", call)
        self.assertIn("ForwardAgent=no", call)
        # Not forwarded and not asked: a password manager's agent would ask
        # for approval on that machine's desktop.
        self.assertIn("IdentityAgent=none", call)

    def test_a_fetch_that_works(self):
        self.commit("bench", 2, push=True)
        r = self.run_(fetch=True)
        self.assertEqual(self.found(r), {"repo:anvil:~/dotfiles": ["git.pull-ff"],
                                         "repo:crate:~/dotfiles": ["git.pull-ff"]})
        self.assertEqual(r.machines["crate"].unknown, {})

    def test_facts_that_do_not_read_right_are_unknown(self):
        sha = "a" * 40
        good = ["repo\tok\t/home/x/dotfiles", "branch\tmain", f"head\t{sha}",
                "upstream\torigin\trefs/heads/main\t/srv/x.git",
                f"counts\t0\t0\t{sha}", f"recent\t{sha}", "changed\t0", "untracked\t0"]
        other = "b" * 40
        bad = {
            "empty": [],
            "first line": good[1:],
            "state": ["repo\tfine\t/x"],
            "after missing": ["repo\tmissing\t/x", "branch\tmain"],
            "no branch": [good[0], *good[2:]],
            "two branches": [*good, "branch\tother"],
            "sha": [*good[:2], "head\tHEAD~1", *good[3:]],
            "count": [*good[:4], f"counts\t-1\t0\t{sha}", *good[5:]],
            "no counts": [*good[:4], *good[5:]],
            "no recent": [*good[:5], *good[6:]],
            "empty recent": [*good[:5], "recent", *good[6:]],
            "recent sha": [*good[:5], f"recent\t{sha}\tHEAD~1", *good[6:]],
            "recent start": [*good[:5], f"recent\t{other}\t{sha}", *good[6:]],
            "recent twice": [*good[:5], f"recent\t{sha}\t{other}\t{other}", *good[6:]],
            "recent long": [*good[:5], "recent\t" + "\t".join([sha] * 201), *good[6:]],
            "unknown line": [*good, "nonsense"],
            "control": [good[0], "branch\tma\x1bin", *good[2:]],
            "path": [*good[:-1], "untracked\t1", "untracked-file\t../out"],
            "too many": [*good[:-1], "untracked\t0", "untracked-file\tx"],
            "status": [*good[:-2], "changed\t1", "changed-file\tZZ\tx", good[-1]],
            "no diff": [*good[:-2], "changed\t1", good[-1]],
            "diff unchanged": [*good[:-1], f"diff\t{'a' * 64}", good[-1]],
            "diff sha": [*good[:-2], "changed\t1", "diff\tnot-a-hash", good[-1]],
            "detached upstream": ["repo\tok\t/x", "detached", f"head\t{sha}",
                                  "no-upstream", f"recent\t{sha}", "changed\t0",
                                  "untracked\t0"],
            "recent with no commits": ["repo\tok\t/x", "branch\tmain", "no-commits",
                                       "no-upstream", f"recent\t{sha}", "changed\t0",
                                       "untracked\t0"],
        }
        verdict = judge.judge(Repo("~/dotfiles"), judge.Clone("/nonexistent"),
                              {"good": good, **bad})
        self.assertEqual(verdict.findings, [])
        self.assertEqual(set(verdict.unknown), {"good", *bad})
        for machine in bad:
            self.assertTrue(verdict.unknown[machine].startswith("unreadable facts: "), machine)
        self.assertIn("cannot compare with empty: its facts do not read",
                      verdict.unknown["good"])


class ClassTest(unittest.TestCase):
    def test_pull_needs_the_key_unless_the_remote_is_keyless(self):
        for url in ("", "/srv/dotfiles.git", "file:///srv/x.git", "https://192.0.2.1/x.git",
                    "HTTP://192.0.2.1/x.git", "git://192.0.2.1/x.git"):
            self.assertEqual(judge._pull_class(url), "normal", url)
        for url in ("ssh://192.0.2.1/x.git", "git@192.0.2.1:x.git", "192.0.2.1:x.git",
                    "git+ssh://192.0.2.1/x.git", "ext::ssh -i key 192.0.2.1 %S x.git"):
            self.assertEqual(judge._pull_class(url), "needs_key", url)


class ForConfigTest(unittest.TestCase):
    def test_one_check_per_repo_rule(self):
        config = Config(path=Path("x"), repos=(Repo("~/dotfiles", fetch=True), Repo("/srv/x")),
                        machines=(Machine("bench"), Machine("anvil", local=True)))
        checks = [c for c in for_config(config) if c.id.startswith("repo:")]
        self.assertEqual(checks[0].judge.args[1].main, "anvil")
        self.assertEqual([c.id for c in checks], ["repo:~/dotfiles", "repo:/srv/x"])
        self.assertEqual(checks[0].variables, {"FD_PATH": "~/dotfiles", "FD_FETCH": "yes"})
        self.assertEqual(checks[1].variables["FD_FETCH"], "no")
        self.assertIsNone(checks[0].machines)


class CollectTest(RepoTest):
    def test_the_facts(self):
        head = self.git("anvil", "rev-parse", "HEAD")
        (self.repo("anvil") / ".bashrc").write_text("changed\n")
        check = repo_check.check(Repo("~/dotfiles"))
        facts = collect.collect(self.fleet.machine("anvil"), [check])
        self.assertEqual(facts.unknown, {})
        self.assertEqual(facts.facts["repo:~/dotfiles"], (
            f"repo\tok\t{self.repo('anvil')}", "branch\tmain", f"head\t{head}",
            f"recent\t{head}",
            f"upstream\torigin\trefs/heads/main\t{self.remote}",
            f"counts\t0\t0\t{head}", "changed\t1", "changed-file\t M\t.bashrc",
            f"diff\t{self.diff('anvil').removeprefix('sha256:')}", "untracked\t0",
        ))
