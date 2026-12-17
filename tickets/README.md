# Tickets

The work to build Fleet doctor, one file per ticket. [SPEC.md](../SPEC.md) is
the source of truth; each ticket links the sections it builds. Things left for
later are in [BACKLOG.md](BACKLOG.md).

## How this works

- **Status lives only in the table below.** Ticket files hold no status, so the
  two can never disagree.
- **Next ticket:** the lowest-numbered `todo` whose dependencies are all `done`.
- **Starting:** set it to `in progress`. **Finishing:** every box under "Done
  when" ticked, `./tests/run` passes, set it to `done`.
- **Commits** start with the ticket number: `006: stow links check`.
- **Statuses:** `todo`, `in progress`, `done`, `blocked`.
- New work found along the way goes to the backlog or a new ticket, never into
  the current one.
- **Numbers are never reused.** 022, a Fleet doctor section in Fleetwatch
  and later findings in fleetlog's panel, was removed when merging into
  fleetlog was turned down (see [Rejected](../SPEC.md#rejected)), so it has
  no file or row.

Every ticket has the same parts: front matter (`id`, `title`, `milestone`,
`depends_on`), then Goal, Spec, Scope, sometimes Not in this ticket, and Done
when.

## Milestones and status

### M1 Report: see drift

At the end, `fleetdoctor check` reports every kind of drift, and says
"unknown" when it does not know.

| # | Ticket | Depends on | Status |
| --- | --- | --- | --- |
| 001 | [Project scaffold](001-scaffold.md) | | done |
| 002 | [Config loading and validation](002-config.md) | 001 | done |
| 003 | [Collector framework, the ssh call and "unknown"](003-collector-framework.md) | 002 | done |
| 004 | [Findings, comparison and the results store](004-findings-and-results.md) | 003 | done |
| 005 | [Show, check and edit commands, and the JSON contract](005-show-and-check-commands.md) | 004 | done |
| 006 | [Stow links check](006-check-stow.md) | 005 | done |
| 007 | [Dotfiles and git repos check](007-check-git-repos.md) | 005 | done |
| 008 | [Config files check](008-check-config-files.md) | 005 | done |
| 009 | [Tool and plugin locations check](009-check-tool-locations.md) | 005 | done |
| 010 | [Machine list against Fleetwatch hosts check](010-check-fleetwatch-hosts.md), removed since | 005 | done |
| 011 | [User-written checks](011-user-checks.md) | 005 | done |

### M2 Act: fix and leave

At the end, the user can fix or leave every finding, in manual or auto mode.

| # | Ticket | Depends on | Status |
| --- | --- | --- | --- |
| 012 | [Leave it](012-leave-it.md) | 006 | done |
| 013 | [Fix engine and normal fixes](013-fix-engine.md) | 006, 008, 011 | done |
| 014 | [Destructive fixes and diff](014-destructive-fixes.md) | 013 | done |
| 015 | [Needs-key fixes](015-needs-key-fixes.md) | 013 | done |
| 016 | [Permission modes and approvals](016-permission-modes.md) | 014, 015 | done |
| 024 | [A push updates the main machine's clone](024-push-updates-main-clone.md) | 015 | done |

### M3 Run on its own: timers, viewers, notifications

At the end, it runs hourly on the main machine, works from any machine, and
tells the user about new drift once.

| # | Ticket | Depends on | Status |
| --- | --- | --- | --- |
| 017 | [Timers on the main machine](017-timers.md) | 016 | done |
| 018 | [Viewer mode](018-viewer-mode.md) | 016 | done |
| 019 | [News and notifications](019-news-and-notifications.md) | 017, 018 | done |

### M4 First run

At the end, a new user gets a working config by answering questions.

| # | Ticket | Depends on | Status |
| --- | --- | --- | --- |
| 020 | [First run on the main machine](020-init-main.md) | 007, 009, 010, 017 | done |
| 021 | [First run on a viewer](021-init-viewer.md) | 018, 019 | done |

### M5 Live use

At the end, it has been used on real machines, and what that use found is
fixed.

| # | Ticket | Depends on | Status |
| --- | --- | --- | --- |
| 023 | [README and live acceptance](023-readme-and-live-acceptance.md) | 020, 021, 024, 025 | done |
| 025 | [Notifications without Fleetwatch's badge](025-notify-without-fleetwatch.md) | 019, 021 | done |
| 026 | [A package file that is a link counts as stowed elsewhere](026-stow-package-file-links.md) | 006 | done |
| 027 | [Stow fixes and folding](027-stow-fixes-no-folding.md) | 013 | done |
| 028 | [A config file on a machine an only rule leaves out](028-file-rule-where-only-leaves-a-package-out.md) | 008 | done |
| 029 | [No "cannot reach" notification when the viewer is offline](029-notify-offline-viewer.md) | 019 | done |
| 030 | [Behind another machine, when the main machine's clone lacks the commit](030-behind-without-the-main-clone.md) | 007 | done |
| 031 | [News on every viewer](031-news-on-every-viewer.md) | 019 | done |
| 032 | [Dangling links in ~/.local/bin](032-dangling-commands.md) | 009, 013 | done |
| 035 | [init on a viewer tries the main machine without the agent](035-viewer-init-without-agent.md) | 021 | done |
| 036 | [Why the stow test that asks paths one by one fails now and then](036-flaky-stow-test.md) | 006 | done |

### M6 On its own

At the end, Fleet doctor stands beside fleetlog without repeating it, and
removes itself when asked.

| # | Ticket | Depends on | Status |
| --- | --- | --- | --- |
| 033 | [Where work was left is a setting](033-local-work-setting.md) | 007, 020 | done |
| 034 | [fleetdoctor uninstall](034-uninstall.md) | 017, 019, 023 | done |

### M7 After the audit

At the end, what the audit of 2026-11-13 found is fixed: no way left to
read clean without knowing, a README a viewer can follow, the fixes' last
checks tested, and a hostile checked machine held to what it can do now.

| # | Ticket | Depends on | Status |
| --- | --- | --- | --- |
| 037 | [Two ways a machine reads clean without knowing](037-audit-rule-one-holes.md) | 003, 008 | done |
| 038 | [The README for a viewer, and a too-old Python](038-audit-readme.md) | 023 | done |
| 039 | [Tests for the checks a fix makes before it changes anything](039-audit-tests.md) | 014, 016, 032 | done |
| 040 | [What a hostile checked machine can still do](040-audit-far-side.md) | 014, 016, 017 | done |
| 041 | [One copy of the shell preamble and the stow dir logic, one prompt](041-audit-shared-helpers.md) | 034, 039 | done |

### M8 Loose ends

At the end, what the audit and its tickets left in the backlog is done, in
order of what it protects: the rules first, then what the user sees, then
the tests and the code.

| # | Ticket | Depends on | Status |
| --- | --- | --- | --- |
| 042 | [A copy that does not go ahead leaves the home as it was](042-copy-leaves-no-directories.md) | 039 | done |
| 043 | [A needs-key fix in a terminal whose launcher returns at once](043-window-launcher-returns-early.md) | 015 | done |
| 044 | [Ctrl-C while a command works](044-ctrl-c-while-working.md) | 041 | done |
| 045 | [--json where it does nothing, and an approval that will not cover the copy](045-say-what-was-not-done.md) | 040 | done |
| 046 | [Two more shared far-side helpers](046-two-more-shared-helpers.md) | 041 | done |
| 047 | [CI on Python 3.11, and the hosts format in the README](047-ci-and-hosts-format.md) | 039 | done |
| 048 | [A time limit on each judge](048-judge-time-limit.md) | 040 | done |
| 049 | [Tests that measure loosely](049-tests-that-measure-loosely.md) | 039 | done |
| 050 | [Small Python cleanups](050-small-python-cleanups.md) | 041, 048 | done |

### M9 Second sweep

At the end, nothing left in the backlog can read clean without knowing or
stop checking, `init` on the main machine writes a config whose hourly
calls work, and no line says what did not happen. What stays in the
backlog waits for a layout or a user that needs it.

| # | Ticket | Depends on | Status |
| --- | --- | --- | --- |
| 051 | [Unreadable facts in the file and tool checks](051-unreadable-facts-file-and-tool.md) | 008, 009, 030 | done |
| 052 | [A stow package linked to $HOME or above](052-stow-package-linked-to-home.md) | 006, 026, 032 | done |
| 053 | [A judging child lets go of the run's locks](053-judging-child-lets-go.md) | 048 | done |
| 054 | [The -o spellings of options that stop the remote command](054-ssh-o-spellings.md) | 003, 018 | done |
| 055 | [init on the main machine asks skip and ssh options, and tries without the agent](055-init-main-options-and-skip.md) | 020, 035 | done |
| 056 | [Unknowns that say why](056-unknowns-that-say-why.md) | 036, 048, 055 | done |
| 057 | [Four lines that say the wrong thing](057-lines-that-say-the-wrong-thing.md) | 018, 019, 043, 045 | done |
| 058 | [An unreadable file that could tip the comparison](058-unreadable-file-tips-the-comparison.md) | 051 | done |
| 059 | [A stow dir that can be read but not searched](059-stow-dir-that-cannot-be-searched.md) | 006, 013, 056 | done |
| 060 | [A stow dir that can be searched but not read, and a locked directory in $HOME](060-stow-dir-that-cannot-be-read.md) | 059 | done |

### M10 Back on the real fleet

At the end, the version on main has run on the author's machines for two
weeks, and what that use found is in tickets or the backlog. 061 is the
user's to run on their own machines: an implementer session does not take
it.

| # | Ticket | Depends on | Status |
| --- | --- | --- | --- |
| 061 | [Back on the real fleet](061-back-on-the-real-fleet.md) | 051 to 060 | done |
| 062 | [edit with no EDITOR set](062-edit-without-editor.md) | 005, 018 | done |
| 063 | [No "cannot reach" on every lid open](063-cannot-reach-after-a-resume.md) | 019, 029 | done |

### M11 The bar widget

At the end, the bar widget (`../fleetdoctor-omarchy`) is on the author's
bar reading the real results, and has from `fleetdoctor --json` all it
shows. The widget itself is built in its own repo; tickets here are only
for what its JSON lacks.

| # | Ticket | Depends on | Status |
| --- | --- | --- | --- |
| 064 | [The machines of a finding across machines, in the JSON](064-json-machines.md) | 005 | done |

## Dependency graph

```mermaid
graph LR
  001 --> 002 --> 003 --> 004 --> 005
  005 --> 006 & 007 & 008 & 009 & 010 & 011
  006 --> 012
  006 & 008 & 011 --> 013
  013 --> 014 & 015
  014 & 015 --> 016
  015 --> 024
  016 --> 017 & 018
  017 & 018 --> 019
  007 & 009 & 010 & 017 --> 020
  018 & 019 --> 021
  019 & 021 --> 025
  020 & 021 & 024 & 025 --> 023
  006 --> 026
  013 --> 027
  008 --> 028
  019 --> 029 & 031
  007 --> 030
  009 & 013 --> 032
  007 & 020 --> 033
  021 --> 035
  006 --> 036
  017 & 019 & 023 --> 034
  003 & 008 --> 037
  023 --> 038
  014 & 016 & 032 --> 039
  014 & 016 & 017 --> 040
  034 & 039 --> 041
  039 --> 042 & 047 & 049
  015 --> 043
  041 --> 044 & 046
  040 --> 045 & 048
  041 & 048 --> 050
  008 & 009 & 030 --> 051
  006 & 026 & 032 --> 052
  048 --> 053
  003 & 018 --> 054
  020 & 035 --> 055
  036 & 048 & 055 --> 056
  018 & 019 & 043 & 045 --> 057
  051 --> 058
  006 & 013 & 056 --> 059
  059 --> 060
  057 & 058 & 060 --> 061
  005 & 018 --> 062
  019 & 029 --> 063
  005 --> 064
```

006 to 011 are independent of each other and can be done in any order or in
parallel.

## Where each acceptance scenario is proven

The [acceptance scenarios](../SPEC.md#acceptance-scenarios) from the spec, and
the tickets whose "Done when" covers them.

| Scenario | Tickets |
| --- | --- |
| 1. Dotfiles behind on desktop, pull waits for the user | 007, 015 |
| 2. Stale links from a removed package, removed by a fix | 006, 013 |
| 3. Tool from the wrong place, three ways | 009 |
| 4. fleetdrop hosts file missing, and a plain copy | 006, 014 |
| 5. starship only on xps; as-is rule re-reports on change | 006, 012 |
| 6. Failing or silent check is unknown | 003 |
| 7. Unreachable machine, checked again when back | 003, 017 |
| 8. Main machine off: cannot reach it; back: "hasn't run since" | 005, 018 |
| 9. Defaults change nothing on a scheduled run | 016 |
| 10. Destructive still asks and needs-key still waits in auto | 016 |
| 11. Forwarded agent session survives a run | 003, 023 (live) |
| 12. Fix approved from a viewer runs on the main machine | 018 |
