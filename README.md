# Proposal: Tomville, a retro game view of the agent team

2026-10-16 · Tom Nguyen

**Status (2026-12-13):** **1.1.0** (see [CHANGELOG.md](CHANGELOG.md)). New since 1.0.0:
- `tmv agent add` / `tmv agent list`, `tmv remove NAME`, `tmv role NAME lead|worker|secretary` and `tmv team delete`: manage the team without editing the ville;
- a Team table in the generated `AGENTS.md` block;
- `tmv down` closes the whole team and herdr; plain `tmv` in a normal terminal starts them again;
- `tmv doctor` warns about worker worktrees outside the project;
- the Apache 2.0 license (1.0.0 and earlier: MIT).

1.0.0 brought the Workspace office UI, the event timeline and Needs Attention panel, the Docs app, profiles and hooks for every agent CLI, and worker checkouts inside the project.

Part 1 (M0–M7) is done. In Part 2, M17–M21 are merged. See [milestones.md](milestones.md).

## Quick start

```bash
uv tool install tomville          # or the latest main: uv tool install --force git+https://github.com/DuongAnh1201/tomville
tmv --demo                        # try it: fake agents, no herdr needed
```

In a project (a git repository), inside herdr:

```bash
tmv new        # questions: team, agents (CLI, model, place), pets, board; "Start the team now?"
tmv            # the office; if the team isn't running, it offers to start it
```

In the office:
- `u` switches between the Classic and Workspace UIs;
- `↑`/`↓` and Enter go through Needs Attention;
- `t` hides the sidebar;
- `?` shows every key;
- `q` quits.

`tmv doctor` checks the setup and prints a fix for each problem. Every command is listed under [CLI](#cli). Upgrading from 0.3.0: install, then run `tmv setup` in each project (details in the [CHANGELOG](CHANGELOG.md)).

## Summary

Build a terminal app where each agent (Claude, Codex, or any CLI herdr can start) is a pixel pet walking around a retro office. Its movement shows what the agent is doing. The app reads live status from herdr, which is already installed, and the task board from GitHub Issues (or `TASKS.md`), so v1 needs no change to the agent setup.

- **Look:** a retro game in a character grid, with movement one cell at a time.
- **Screen:** designed for an 11-inch tablet in Termux, landscape first.
- **Options:** frame rate, sprite style (emoji, ASCII, block pixels), and a pet for each agent.
- **Built with:** Python + [Textual](https://textual.textualize.io/), running in its own herdr tab.

Two ways to use it, built in this order:

| Phase | What | When |
| --- | --- | --- |
| 1. CLI | `tomville` / `tmv`: the office in the terminal, plus one-shot commands | The two-day weekend build |
| 2. Publish | PyPI: `uv tool install tomville` (since 0.1.0); a one-line `install.sh` like herdr's is still planned | Right after the weekend |
| 3. Web UI | The same office in a browser: `tmv web` | Later |

Both the CLI and the web UI use one shared core (event reader, world model, sprites, settings), so the web UI adds a new front end, not a second app. See [Roadmap](#roadmap).

## Prerequisites

All in place on the development tablet (Ubuntu 26.04 in Termux PRoot, aarch64):

- [x] herdr 0.9.5 in `~/.local/bin`, on `PATH`
- [x] herdr integrations for Claude and Codex (`herdr integration install claude|codex`)
- [x] herdr agent skill in `~/.claude/skills/herdr/SKILL.md`
- [x] Claude Code and Codex CLI, both logged in
- [x] `gh` logged in, with access to this repo

Still needed at build time: Python 3.11+ and `uv` (install steps in [Install](#install)).

### Running agents in Termux PRoot

Things learned on the tablet that every setup there needs:

| Problem | What you see | Fix |
| --- | --- | --- |
| npm Codex starts through a Node launcher, so herdr sees `node` (process name `MainThread`), not `codex` | `herdr agent start … --kind codex` times out; the agent never gets its name | A `~/.local/bin/codex` wrapper that `exec`s the real binary (`tmv setup launcher codex`); `~/.local/bin` first on `PATH` |
| Codex's background server can't run in PRoot | Codex panics with `Function not implemented (os error 38)` and says to rerun with `--no-daemon` | Start Codex with `--no-daemon` (also for `resume` and `fork`) |
| Codex's sandbox can't start in PRoot | Every command fails with `app-server socket directory has an unsupported host mount` | Start Codex with `--sandbox danger-full-access`; approvals then follow `--ask-for-approval` |
| A crashed Codex leaves its session locked | "This conversation is open in another app" | `codex --no-daemon fork <session>` keeps the context in a new, unlocked session |
| Claude Code asks whether to trust a new folder | `herdr agent start` reports the agent `blocked` during startup | Answer it yourself in that pane; Tomville never answers it |
| A shell that already ran `codex` remembers the old path | The launcher is still used after the wrapper is installed | `hash -r`, or start in a fresh pane (`tmv up` always does) |
| Agents start slowly | `herdr agent start` times out at its 30 s default | `--timeout 120000`; Tomville uses `start_timeout` (120 s) |

## What it looks like

Landscape on an 11-inch tablet, about 140 × 40 cells:

```
┌ Tom's ville · myproject ────────────────────────────────────────┬ Team ──────────────────────────┐
│ ▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓ │ 🐱 claude  boss    working     │
│ ▓ ┌ BOARD ───────────────────┐          🐱                      ▓ │ 🐶 codex1  worker  BLOCKED !   │
│ ▓ │ Todo   Doing   Review    │      ┌──────────┐                ▓ │ 🐑 codex2  worker  idle        │
│ ▓ │ #14    #12     #9        │      │   BOSS   │                ▓ ├ Events ────────────────────────┤
│ ▓ │ #15                      │      └──────────┘                ▓ │ 10:42 codex1 needs approval    │
│ ▓ └──────────────────────────┘                                  ▓ │ 10:40 claude → codex1: #12     │
│ ▓                                                               ▓ │ 10:40 #12 → Doing (codex1)     │
│ ▓        ┌────────┐        ┌────────┐        ┌────────┐         ▓ │ 10:31 #9 → Review (codex2)     │
│ ▓        │ codex1 │        │ codex2 │        │        │         ▓ │                                │
│ ▓        └────────┘        └────────┘        └────────┘         ▓ │                                │
│ ▓           🐶❗                                                 ▓ │                                │
│ ▓                                                               ▓ │                                │
│ ▓  LOUNGE 🛋  🐑 z z        REVIEW ▭                     DOOR ▯  ▓ │                                │
│ ▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓ │                                │
└─────────────────────────────────────────────────────────────────┴────────────────────────────────┘
 [F]ps 10  [S]prites emoji  [G] board check 60s  [Tab] next agent  [Enter] open pane  [?] help
```

The boss sits at the top, behind the boss desk, facing the workers. The task board hangs on the wall next to the boss. Each worker has a desk with its name on it, facing the boss. Empty desks wait for new workers.

In portrait, the sidebar moves under the office floor.

## Event timeline and Attention Mode

Events from herdr, agents, and the task board are normalized into one schema and appended to `.tomville/events.jsonl`. Tomville evaluates each event for urgency before updating the office. Events that do not need a person update the timeline and office; events that do create a prioritized item in **Needs Attention**. Use ↑/↓ to select an item and Enter to focus its herdr pane or open its issue/PR link. When an agent resumes or a task is resolved, Tomville records a `resolved` event and removes the item.

The startup log is bounded by `[timeline]` settings in the ville (or user config):

```toml
[timeline]
keep_days = 7    # whole number, 1–365
markdown = true # keep the full readable history in notes/timeline/
```

At startup and at most once an hour, Tomville trims events older than the retention window. Records backing open Needs Attention items remain, along with any resolving records needed to restore the same items. Both plain and categorized events share one append/trim lock; trimming preserves category fields and other extra fields on retained lines.

With Markdown enabled, each event also appears in `notes/timeline/YYYY-MM-DD.md`, grouped by local day and kept in log order. Existing retained events are backfilled before trimming. These files are the full history and are never trimmed. Open the Docs app with `tmv doc`, then **Team notes › timeline**, or use `tmv doc list notes`, `tmv doc read` and search. Messages are escaped; the generated files are read-only through Docs, and do not create doc-change notices or stored versions.

`tmv timeline export` backfills the events still in the JSON log without duplicating archived event IDs (`--json` is supported). It can recover a Markdown write missed after a JSON append. With `markdown = false`, appends and export write no Markdown; trimming drops old resolved events without archiving them. Existing Markdown history remains untouched. The settings also accept `tmv config set timeline.keep_days 14` and `tmv config set timeline.markdown false`.

The flow is **Observe → Decide → Act → Learn**: normalize and store → evaluate urgency → create an Attention item when a person is needed → let the alert policy decide whether to notify → open the relevant pane or task → save the resolution. Configurable alert delivery, timeline filtering, and replay are later phases.

![Classic office with Needs Attention and the event timeline](docs/images/classic-office-timeline.png)

## How agent status becomes pet behaviour

| herdr status | Pet goes to | Animation | Extra |
| --- | --- | --- | --- |
| `working` | Its desk | Typing: 2 frames, keys flicker | Task ID in a speech bubble |
| `blocked` | Stays where it is | Jumps, `❗` blinks | Name turns red in the Team list; event logged |
| `done` | Review zone | Walks over, drops its card | Card appears on the board's Review column |
| `idle` | Lounge | Wanders slowly, then sleeps (`z z`) | Sleeps after 60 s idle |
| `unknown` | Stays where it is | Stands still, `?` bubble | |
| Agent gone | Leaves through the door | Walks off-screen | Removed from the Team list |

When the lead assigns a task (an issue gets `status:doing` and a worker's `agent:` label), the lead pet walks to the worker's desk and hands over a card.

## Team shapes

herdr has no idea of a "team": any agent can prompt any other. Tomville supports two common shapes in v1 and draws a different office for each. You pick the shape in `settings.toml` or with `--team`.

### 1. Lead + workers (default)

One lead (the **boss**) hands tasks to workers. The office in [What it looks like](#what-it-looks-like) is this shape: the boss at the top behind the boss desk with the board beside it, and a named desk per worker, facing the boss.

The handover, step by step:

| Step | What happens | How Tomville knows | What you see |
| --- | --- | --- | --- |
| 1 | Boss puts a task on GitHub for a worker | Issue created or labelled `agent:codex1` (from `tmv task` at once; from elsewhere on the next board check) | Card appears in Todo on the board |
| 2 | Boss tells the worker | `tmv send codex1 "…"` in the message log | Boss pet stands up, walks to codex1's desk; bubble: "#12 is yours" |
| 3 | Worker checks the board | Worker reads GitHub Issues (or `TASKS.md`) | Boss walks back; worker bubble: "checking issues…" |
| 4 | Worker takes it | `tmv task take 12`: `status:doing` | Card moves to Doing; bubble: "on it: #12"; worker types |
| 5 | Worker finishes | Worker `done`; issue `status:review` | Worker walks to the boss desk; bubble: "#12 ready for review"; card to Review |
| 6 | Boss reviews and closes | Issue closed (`Fixes #12`) | Card to Done; boss bubble: "merged ✓" |

Changes made through `tmv task` and `tmv send` move pets at once, because Tomville logs them locally. Changes made elsewhere (the GitHub website or app) show up on the next board check.

**Team rules** (in each project's `AGENTS.md`, which every agent reads; a `CLAUDE.md` imports it with `@AGENTS.md`):

- Only the lead prompts other agents, with `tmv send`.
- **Workers never use herdr**, not even to read: no `herdr` commands, no `tmv up`, `tmv down` or `tmv send`, no creating or closing panes, tabs, workspaces or worktrees. Only the lead does, after the user approves. A Check that needs real herdr goes in the PR for the lead to run.
- An optional **secretary** (any kind: by default Claude with Haiku) writes no code. When the lead asks, it files GitHub issues and emails the user at each step (PR opened for review, PR merged, worker blocked, milestone done), always with what changed: the changes in plain words, each file with its added and removed lines, and the worker's full summary comment. It emails only the one address in its `[agents.NAME]` table, with its own email tool (for example a Gmail connector); without one it reports `BLOCKED` (Telegram still works when on). Its job is written into the project's rules (a **Secretary** part with its own name and address), so it works with any team: Claude-only, Codex-only or mixed.

### 2. Pipeline

Each agent does one step and passes the work on, for example planner → coder → tester. The office is a row of stations joined by a conveyor belt:

```
 ▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓
 ▓   PLAN            CODE             TEST             DONE  ▓
 ▓   ┌──┐            ┌──┐             ┌──┐             ┌──┐  ▓
 ▓   └──┘            └──┘             └──┘             └──┘  ▓
 ▓   🐱 z z          🐶⌨               🐑❗                     ▓
 ▓  ═════▶══════════[T1]▶═════════════▶════════════════▶═══  ▓
 ▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓
```

| What happens | How Tomville knows | What you see |
| --- | --- | --- |
| A step finishes and the next starts | Stage N goes `done` and stage N+1 goes `working` within 30 s | The card rides the belt to the next station |
| A step is stuck | That stage is `blocked` | Its pet jumps with `❗`; the belt stops behind it |
| The last step finishes | Last stage goes `done` | Card drops into DONE |

The status table above still applies to each pet; the shape only changes where desks are and how cards move.

### Settings

```toml
[team]
shape = "lead"                          # lead | pipeline
lead = "claude"                         # lead shape: who sits at the front desk

# pipeline shape: stage order, left to right
# shape = "pipeline"
# stages = ["planner", "coder", "tester"]
```

If `[team]` is missing, Tomville uses the lead shape with the first agent it sees as the lead. Agents not listed in `stages` wait in the lounge.

Other shapes (pair/reviewer, parallel fan-out with worktrees, peer group, across machines) are in [Later](#later-any-phase).

## Task board

The board's main source is **GitHub Issues**: each issue is a card. The board is a plug-in, like team shapes, so a project can use `TASKS.md` instead (offline, instant) by changing one setting.

| Board idea | GitHub Issues (default) | `TASKS.md` |
| --- | --- | --- |
| Card | An open issue, `#12 Fix login test` | A row |
| Column | Label `status:todo`, `status:doing`, `status:review`; closed = done | The row's status |
| Who has it | Label `agent:codex1` (agents aren't GitHub users, so no assignees) | The row's agent |
| Finished | A commit or PR with `Fixes #12` closes it | Row set to `done` |
| Notes | Issue comments (`gh issue comment`) | None |
| Updates | Checked every `check_seconds` (you choose) | Instant, on file change |

```toml
[board]
source = "github"        # github | tasks-md
check_seconds = 60       # how often Tomville checks GitHub; you choose (minimum 10)
repo = ""                # owner/name; empty = the project's git remote
```

- `check_seconds` is the user's trade-off: lower moves cards sooner, higher saves battery and network. Change it in the app (`G` key cycles 15/30/60/120 s), with `--board-check SEC`, or `tmv config set board.check_seconds 30`.
- Each check is one GitHub API call for issues updated since the last check, sent with the last `ETag`; an unchanged board returns `304` and does not count against GitHub's rate limit.
- When GitHub can't be reached, the board keeps the last cards and shows `offline since 10:42`; pets keep moving from herdr data.
- Agents use `tmv task` instead of long `gh` commands: `tmv task new "Fix login test"`, `tmv task take 12` (adds `status:doing` and the agent's own `agent:` label), `tmv task move 12 review`, `tmv task list`. They call `gh` underneath, and the change shows on the next check.
- `tmv setup` (and `tmv new`) creates the labels in the repo and writes the rules to `AGENTS.md`, creating it if missing; `tmv up` makes sure of it again before starting agents, and tells every agent to read `AGENTS.md`. A `CLAUDE.md` is kept but gets an `@AGENTS.md` import line instead of its own copy of the rules, so Claude Code reads them once; Tomville never creates a `CLAUDE.md`.

For the offline source, set `[board] source = "tasks-md"` or run `tmv --board tasks-md`.
The project file uses this table (extra columns are allowed):

```markdown
| id | title | status | agent |
| --- | --- | --- | --- |
| T1 | Fix login test | doing | codex1 |
| T2 | Review changes | review | claude |
```

Status is `todo`, `doing`, `review`, or `done`; use `-` for no agent. The reader
checks the file's modified time every `poll_seconds` and keeps the last cards if
it becomes unreadable. `--board PATH` selects another Markdown file.

## Shared docs

Agents and Tom share Markdown docs. **Project docs** (README, `docs/`, `AGENTS.md`, any `.md` in the repo) change through the normal branch, PR and review. **Team notes** live in `notes/` of the project's main checkout, outside branches; every worktree finds it through `git rev-parse --git-common-dir`, and notes are edited live.

**The Docs app.** Run `tmv doc` with no subcommand in a terminal to browse docs without commands or version tags. Pick a place on the left: *Team notes* (`notes/`), *Project docs* (the other `[docs] roots`) or *Recently deleted*; the header always shows the place and its real folder. The list shows only `.md` docs with their title, last editor and last change; folders open and close; ⚠ marks a conflicted doc and ✎ a Project doc with an open draft. Opening a doc shows it formatted, with an outline of its sections to jump to. The list and the open doc refresh on their own when someone edits through `tmv doc` or saves a file in `notes/`; `r` refreshes by hand. **New** (`n`): a title, a place and a folder (pick one or type a new name; folders are created); the new doc opens. **Edit** (`e`): the whole doc, or, when the cursor is on a heading in the outline, just that section, in a text editor with undo (`Ctrl-T` toggles a formatted preview; install `tomville[syntax]` for Markdown colours). `Ctrl-S` saves through `tmv doc edit`'s safe path from the version you opened, so you never type a tag: other people's changes to other lines are merged in ("merged with codex1's change"); a change to the same lines opens a **clash screen** with their change and three choices: *Merge with markers* (the doc becomes conflicted), *Reload theirs* (your text stays beside it to copy from) or *Cancel*. Quitting or closing with unsaved text asks first. Saves are logged as `tom` (or the agent whose pane runs the app), so watch, the office, the secretary and Telegram see them. **Project docs** change through a PR: Edit and `Ctrl-S` work the same, but save a draft (`tmv doc draft`) instead of writing the file; the header says *Saved as a draft for the lead to open a PR*, the file stays unchanged, the lead's `tmv watch` reports it, and opening the doc again shows the draft text (editing it again updates the same draft). New docs, moves, deletes, restores and conflict fixes for Project docs happen on a branch, so the app refuses them. **History** (`h`): every change to the doc, newest first (who, when, section, what kind), following it across moves, back to its starting version; the highlighted change is shown section by section as *Before* / *After* (or *Added* / *Removed*), not as a raw diff. `r` restores the highlighted version as a new, logged version (asks first; it goes through `tmv doc revert` from the version you opened, so someone's later change to the same lines opens the clash screen). **Conflicts:** `e` on a ⚠ doc opens the resolve view: each conflict shows *ours* (the edit that clashed, and who made it) and *theirs* (what the file had) side by side; keep ours, theirs, both, or write it by hand, then `Ctrl-S` writes the result and clears the mark in one step (logged as `resolve`). It refuses while a choice is missing or a conflict marker is left. **Search** (`/`): type a word or phrase (no case) to see every matching line in the current place with its doc, section and line number; Enter goes to the results, Enter on one opens the doc scrolled to that section. **Move/Rename** (`m`, Team notes): a new file name and folder (pick one or type a new name); it goes through `tmv doc move`, so the history and any ⚠ mark follow the doc. **Delete** (`d`, Team notes): asks first and says it can be restored; the doc then appears under *Recently deleted* (who deleted it and when), where Enter restores its last version, with its history, as a new logged version. `q` quits. Without a terminal (a pipe, a script), `tmv doc` prints its usage as before; the subcommands below stay for agents and scripts. Press `?` from any Docs app screen for a shortcut legend grouped by screen; `Esc` or `?` closes it and returns to your work. The footer shows `? Keys`.

![Docs app showing a Team note with a formatted preview and its outline](docs/images/docs-app-preview.png)

![Docs app shortcut legend for editing and previewing Markdown](docs/images/docs-app-shortcuts.png)

`tmv doc` rules (safety):

- Only `.md` files, only under the folders in `[docs] roots` (default `[".", "notes"]`: the repo and `notes/`), never outside the project, and never through a symlink that points out of it.
- `tmv doc read PATH --section "Setup > Linux"` picks a heading path; a section ends at the next heading of the same or higher level. `#` lines inside fenced code blocks are not headings. A missing section or a name that matches several headings is an error that lists the choices.
- Every read prints a version tag for the whole file; `tmv doc edit --base TAG` says which version you edited from.

Safe edits (nobody silently overwrites anybody):

- `tmv doc read notes/plan.md --section Beta`, then `printf '## Beta\nnew\n' | tmv doc edit notes/plan.md --section Beta --base TAG`. Without `--section` the whole file is edited; `--append` adds to the end of the section or file.
- The write takes a lock (`flock` on a file in `.tomville/doc-locks/`), writes a temp file, `fsync`s and `os.replace`s it. The text of every version you read or write is kept by tag in `.tomville/doc-objects/` (also the history for the change log).
- File unchanged since `TAG`: written. Changed by someone else (an agent, or Tom saving in any editor, which needs no lock): your edit is merged against the new content when the changes touch different lines. Same lines: refused with exit code 3 and the other change shown; read again and redo it.
- `--merge` writes git-style markers (`<<<<<<< ours` / `=======` / `>>>>>>> theirs`) instead and marks the doc **conflicted**. Every `edit` is refused until the markers are fixed and `tmv doc resolve PATH` passes.
- `tmv doc search TEXT [DIR]` finds literal text in titles and content, ignoring case (default `notes/`). Each hit has its path, heading path, line number and matching line; `--json` returns these as `path`, `section`, `line` and `text`.
- `tmv doc move PATH NEW_PATH` creates missing folders and refuses an existing target. History, kept versions and conflict state follow the doc to its new path. Project docs use the caller's checkout; Team notes use the shared main checkout.
- `tmv doc delete PATH` keeps the final version and logs the deletion. `tmv doc log PATH` still shows its history and tags; `tmv doc revert PATH TAG` restores it as a new logged change. Omit `--base` when restoring a deleted doc. The final version is kept under the normal retention policy.

Change log:

- Every `doc new`, `edit`, `resolve`, `revert`, `move` and `delete` appends a line to `.tomville/doc-log.jsonl`: time, who, path, section, op, version before and after. *Who* is the agent whose herdr pane runs the command (as `tmv task` finds it), else `--as NAME`, else `tom`.
- A save made outside tmv (Tom's editor) moves the hash with no log line. The next doc command that sees it logs it as `tom (editor)`; the first `doc read` of a doc records a starting `seen` line so later outside edits can be told apart.
- `tmv doc list` takes last editor and last change from the log (git, then file time, for docs not in it yet).
- Old versions live in `.tomville/doc-objects/`. The last `[docs] keep_versions` (default 50) versions of each doc are kept; versions that were read but never logged expire after a week.

- Project docs (outside `notes/`) are written in your own worktree, so the PR flow still applies; only `notes/` is shared in the main checkout. `.tomville/doc-*` and `/notes/` are git-ignored.

Project-doc drafts (for the lead's PR):

- `tmv doc read README.md` gives the base tag. Send the edited whole text on stdin to `tmv doc draft save README.md --base TAG`; it saves a draft in the main checkout's ignored `.tomville/doc-drafts/` and leaves the file unchanged, even on `main`. Drafts edit existing Project docs; Team notes continue to use the live edit commands.
- `tmv doc drafts` lists open drafts and their IDs. `tmv doc draft show ID` shows the diff against the saved base; `--json` also includes the saved text and base text. Saving the same doc again updates its one open draft, retaining the ID. The draft keeps its own base so it survives ordinary version pruning.
- Each save logs a message to the lead in `.tomville/messages.jsonl`. The lead's next `tmv watch` exits with `Draft README.md saved by tom` (after its initial silent baseline). Draft saves have a separate journal and never count as changes to the live doc. Telegram sends no extra ping; the lead relays the request.
- The lead creates a branch or uses its own branch worktree, then runs `tmv doc draft apply ID` there. It uses the existing three-way merge checks against that checkout's current doc. Overlapping changes are refused with exit code 3; `main`, detached HEAD and folders without a Git branch are refused. Existing direct doc subcommands keep their behavior.
- The lead reviews the resulting diff and opens a PR linked to an issue. Applying leaves the draft open; run `tmv doc draft drop ID` after the request is handled. Draft commands accept `--json`; save/apply accept `--as NAME` with the usual pane attribution.

The team sees doc changes:

- **`tmv watch`** also exits when the doc log gets a new entry or someone saves a file in `notes/` outside tmv (new files too). It prints `Doc notes/plan.md changed by codex1 · section Rollout` (`created by`, `reverted by`, `resolved conflicts in`, `moved by`, `deleted by` for the other operations). The lead handles it like a board change. Changes the watching agent made itself are skipped. The first run is a silent baseline; its state is `.tomville/watch-docs.json`.
- **Office:** the Events panel shows `codex1 edited notes/plan.md › Rollout`, and a 📄 slides from the writer's desk (or the door, for Tom) to the shelf, the review area, and disappears.
- **Secretary:** its emails get a `Doc changes` part (see AGENTS.md, "The secretary").
- **Telegram** (when on): `/doc read PATH [section]` sends the text, trimmed to 3000 characters; `/doc watch PATH` pings `📄 codex1 edited notes/plan.md › Rollout` when that doc changes; `/doc unwatch PATH`, `/doc watching`. It reads only what `tmv doc read` may read.

```toml
[docs]
roots = [".", "notes"]
keep_versions = 50   # versions of each doc kept for diff and revert
```

## Who talks to whom

herdr shows what each agent is doing, but not who sent a prompt to whom: when the lead runs `herdr agent prompt codex1 "..."`, only the lead gets a reply, and herdr's event stream has no "prompt sent" event or sender field (checked against the herdr 0.9.5 API schema). Tomville records messages itself, in a log both shapes use:

| Way | How it works | Reliability |
| --- | --- | --- |
| `tmv send` | Agents send work with `tmv send codex1 "Fix the login test"`. Tomville finds the sender from `HERDR_PANE_ID` (herdr sets it in every pane), calls `herdr agent prompt` itself and appends the message to the log | Exact, when agents use it. `tmv setup` adds a short rule to the project's `AGENTS.md` (a `CLAUDE.md` imports it) telling agents to use it |
| Claude and Codex hooks | A Bash `PreToolUse` hook refuses direct `herdr agent prompt …` with a reason naming `tmv send` | Direct prompts are refused in a ville; no message is logged. `tmv send` logs once after successful delivery |
| Timing guess | Sender was `working`, then the target became `working` within a few seconds | Fallback only; shown as `? → codex1` |

The log is one JSON line per message in `.tomville/messages.jsonl` in the project:

```json
{"time": "2026-10-17T10:42:03Z", "from": "claude", "to": "codex1", "text": "Fix the login test", "via": "send"}
```

What you see:

- The sender's pet walks to the target's desk carrying `✉`; a speech bubble shows the start of the prompt.
- The Events panel shows `10:42 claude → codex1: Fix the login test`.
- In the pipeline shape, a logged handoff moves the card at once; the timing guess is used only when there is no log line.
- An unknown sender shows as `?`, so the office never claims more than it knows.

## Architecture

```
 herdr / GitHub / agent events ─┐
 messages.jsonl (tmv send, hook)├─▶  Event reader  ─▶  Normalize + timeline ─▶ Rules ─┬─▶ Attention
 docs / TASKS.md               ─┘                         events.jsonl          │         └─▶ World ─▶ Renderer ─▶ screen
                                                                              └─ no intervention: timeline + office
                                                              ▲
                                          settings.toml ──────┘  (fps, sprite style, pets)
```

| Part | Job |
| --- | --- |
| Event reader | Runs `herdr agent list` once at start, then listens to herdr's live event stream (`pane.agent_status_changed`, `pane.agent_detected`, `pane.closed`) instead of polling. Also follows the message log and reads the board (GitHub Issues every `check_seconds`, or `TASKS.md` when it changes). Turns them into events: "codex1 became blocked", "claude → codex1: Fix the login test", "T1 moved to review". Falls back to polling `herdr agent list` every `poll_seconds` if the stream drops |
| Timeline and rules | Converts source events into stable records in `.tomville/events.jsonl`; attention rules create and resolve human-action items. The sidebar puts prioritized **Needs Attention** above Team, Board, and Timeline |
| World model | Holds each pet's position, target zone and current animation. Events change targets; it does not draw anything |
| Movement | Each tick, a pet steps one cell toward its target: first along x, then along y, around walls |
| Renderer | A Textual widget that draws the office map, then each pet's current frame at its position. Textual only redraws changed cells |
| Settings | `settings.toml`, changed in the app with hotkeys or from the shell with `tmv config set` |

The renderer never calls herdr directly, and the event reader never draws. That keeps the game part testable with fake events and no agents running.

## Frame rate option

Movement speed is set in cells per second and does not depend on fps. Changing fps only changes how smooth it looks, not how fast pets move.

| Option | Feel | Use when |
| --- | --- | --- |
| 5 fps | Choppy, very retro | Battery saver |
| 10 fps (default) | Classic handheld game | Normal use |
| 15 fps | Smooth walking | Tablet plugged in |
| 30 fps | Smoothest | Testing; heavy on battery under PRoot |

Two automatic savings:

- When every agent is idle and every pet is asleep, the app drops to 2 fps.
- When the app's tab is not visible, it stops animating and only keeps polling.
- A frame that would look the same as the last one is not drawn again: an office where nothing walks, blinks or talks costs almost nothing.
- On big terminals the redraws are capped (30 fps from 8,000 cells, 20 fps from 20,000), and when drawing gets slow the office leaves about a third of each second free for your keys (never below 5 fps). The chosen fps is unchanged; movement speed is too.

Press `F` to cycle through the options; the choice is saved.

## Emoji width on an 11-inch screen

The core rule: **every map tile is 2 cells wide.** Emoji are 2 cells wide in most terminals, so one emoji fills one tile. ASCII and block sprites also use 2-cell tiles. All three styles share the same map and stay aligned.

How it stays aligned:

1. **Fixed pet list.** Pets come only from a tested list of 2-cell emoji (🐱 🐶 🐑 🐸 🦊 🐼 🤖 👾). Skip emoji built from several parts (skin tones, `🧑‍💻`), because they render at different widths on different fonts.
2. **Width check at start.** The app measures each sprite with Rich's `cell_len`. Anything that is not exactly 2 cells is replaced by its ASCII version, with a note in the Events panel.
3. **First-run calibration screen.** It shows a ruler and a row of every pet:
   ```
   |..|..|..|..|..|..|..|..|
   |🐱|🐶|🐑|🐸|🦊|🐼|🤖|👾|
   ```
   If the bars line up, press Enter. If not, the app switches to ASCII sprites. This catches fonts that measure differently from what Python expects.
4. **Screen size.** The map is 64 tiles × 24 rows (128 × 24 cells) on an 11-inch landscape screen at a normal Termux font size. Smaller windows get a 40 × 20 tile map, and the sidebar moves below it. Pinch-zoom in Termux changes the cell count, and the app re-lays out on resize.

## Sprite styles

Press `S` to cycle through styles. Each pet has the same frames in each style.

| Style | Idle | Walk frames | Typing | Notes |
| --- | --- | --- | --- | --- |
| Emoji | `🐱` | `🐱` / `🐱` with a dust `·` behind it | `🐱⌨` | Default on the tablet |
| ASCII | `^^` | `^^` / `^-` | `^^#` | Works on every font |
| Block pixel | `▟▙` | `▟▙` / `▙▟` | `▟▙▒` | Most "retro game" |

Sprites are plain text files, one folder per pet. Built-in pets ship inside the package; your own go in `~/.config/tomville/sprites/` (see [Custom pets and colours](#custom-pets-and-colours)):

```
src/tomville/data/sprites/
  cat/
    emoji.txt     # frames separated by a line with ---
    ascii.txt
    blocks.txt
  dog/ ...
```

`~/.config/tomville/settings.toml`:

```toml
fps = 10
style = "emoji"          # emoji | ascii | blocks
idle_sleep_seconds = 60
poll_seconds = 1

[pets.claude]
sprite = "cat"

[pets.codex1]
sprite = "dog"

[pets.codex2]
sprite = "sheep"
```

Colours and your own pet designs are covered in [Custom pets and colours](#custom-pets-and-colours).

## Office UI: classic or workspace

There are two office UIs. **Press `u`** in either one to pick the other:

```
╭─ Office UI ───────────────────────────────────╮
│  Office UI:  ◀  Classic ✓   ·   Workspace  ▶  │
│  ←/→ choose · Enter switch · Esc close        │
╰───────────────────────────────────────────────╯
```

![Office UI chooser showing Classic and Workspace](docs/images/office-ui-switcher.png)

The highlighted name is the one `Enter` picks and `✓` marks the current UI. `←`/`→` (or `↑`/`↓`) move, `Enter` switches at once and `Esc` closes with no change. The agents, board, timeline and Needs Attention items carry over; nothing restarts. The choice is saved as `ui` in your user settings (`~/.config/tomville/settings.toml`), so the next `tmv` opens the same UI. The workspace menu (`m`) has the same chooser under *Office UI*.

![Workspace menu with the Office UI option](docs/images/workspace-menu.png)

| UI | What it is |
| --- | --- |
| `classic` | The default: today's office, with the floor, and Attention, Team, Board and Timeline beside it |
| `workspace` | The same office with a menu, three modes and panels you can resize (based on #125 by IamDavidLe) |

Both read the same herdr events, board, timeline and settings, and pets show the same status colours. A saved `ui` that is neither opens the classic office with a notice. For scripts: `tmv --ui workspace` picks a UI for one run, and `tmv config set ui workspace` saves it without opening the office.

The classic office (`tmv --demo --style ascii`, 100 × 30):

```
▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓╭─ Needs Attention ─────╮
▓ ┌─ BOARD ────────────────────┐                     ^^claude             ▓│ Nothing needs         │
▓ │ Todo   Doing  Review       │               ┌──────────┐               ▓│ attention             │
▓ │ T3     T1     T2           │               │   BOSS   │               ▓╰───────────────────────╯
▓ │                            │               └──────────┘               ▓╭─ Team ────────────────╮
▓ └────────────────────────────┘                                          ▓│ claude  claude        │
▓                                                                         ▓│ working               │
▓           ┌────────┐          ┌────────┐          ┌────────┐            ▓│ codex1  codex         │
▓           │ codex1 │          │ codex2 │          │        │            ▓│ blocked               │
▓           └────────┘          └────────┘          └────────┘            ▓│ codex2  codex  idle   │
▓                Uucodex1 ❗                                              ▓╰───────────────────────╯
▓ Uucodex2                                                                ▓╭─ Board · 60 s ────────╮
▓  LOUNGE                         REVIEW                            DOOR   │ T3 todo Write docs    │
▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓│ T1 doing Add login    │
 t Sidebar  u UI  g Board interval  ⏎ Open attention  q Quit  f FPS  s Style  ? Help
```

The workspace UI (`tmv --demo --ui workspace --style ascii`, 100 × 30; the demo has more cards so the previews overflow). A lead team works in four rooms:

```
                   TOMVILLE · proj · main · Overview · DEMO · 19:41                      Menu
┌────────────────────────────────────────────────────────────────────────┐ ╭─ Needs Attention · 0 ─╮
│▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓│ │ No actions required   │
│▓ ┌─ PLANNING ────────────────────┐  ┌─ DEV FLOOR ───────────────────┐ ▓│ ╰───────────────────────╯
│▓ │               ^-claude        │  │                               │ ▓│ ·························
│▓ │         ┌──────────┐          │  │                               │ ▓│ ╭─ TEAM SUMMARY ────────╮
│▓ │     ·   │   BOSS   │        · │  │  ·       ·       ·       ·    │ ▓│ │ 2 working · 1 blocked │
│▓ │         └──────────┘          │  │┌───────┐  ┌───────┐  ┌───────┐│ ▓│ │ › codex1 BLOCKED      │
│▓ │┌─ BOARD ────────────────────┐ │  │└codex1─┘  └codex2─┘  └───────┘│ ▓│ │   T1                  │
│▓ ││TODO     DOING    REVIEW    │ │  │               U-codex2 T5     │ ▓│ │ +2 more               │
│▓ ││T3 Write…T1 Add l…T2 Revie… │ │  │  · Uucodex1      ·       ·    │ ▓│ │                       │
│▓ ││T4 Add r…T5 Wire …          │ │  │                               │ ▓│ ╰───────────────────────╯
│▓ ││+2 more                     │ │  │                               │ ▓│ ·························
│▓ │└────────────────────────────┘ │  │                               │ ▓│ ╭─ TASK SUMMARY ────────╮
│▓ └───────────────────────────────┘  └───────────────────────────────┘ ▓│┃│ Total 8 · Active 3    │
│▓                                                                      ▓│ │ TODO 4 · DOING 2      │
│▓                                                                      ▓│ │ REVIEW 1 · DONE 1     │
│▓ ┌─ REVIEW ──────────────────────┐  ┌─ LIBRARY ─────────────────────┐ ▓│ │ TODO · 4              │
│▓ │     ·       ·       ·       · │  │  ·       ·       ·       ·    │ ▓│ │         ▋             │
│▓ │                               │  │                               │ ▓│ ╰───────────────────────╯
│▓ │                               │  │                               │ ▓│ ·························
│▓ │                               │  │                               │ ▓│ ╭─ Timeline ────────────╮
│▓ │     ·       ·       ·       · │  │  ·       ·       ·       ·    │ ▓│ │Office open. Waiting   │
│▓ │                               │  │                               │ ▓│ │                       │
│▓ │                               │  │ LOUNGE                        │ ▓│ │                       │
│▓ │                               │  │                           DOOR│ ▓│ │                       │
│▓ └───────────────────────────────┘  └───────────────────────────────┘  │ │                       │
│▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓│ │             ▉         │
└────────────────────────────────────────────────────────────────────────┘ ╰───────────────────────╯
 Overview · Office                                  m    t    g    ↵    q    f    d    s    u    ?
```

![Workspace office with Planning, Dev Floor, Review and Library rooms](docs/images/workspace-four-rooms.png)

(The classic capture is trimmed to fit here; rows of empty floor are left out.)

What the workspace adds:

- **Menu** (`m`, or the Menu button): Options, Office UI, Help, Quit. Options change theme, layout, pet style, frame rate and board check for this run only; `tmv config set` keeps a setting. Render diagnostics (`d`) show the frame rate, its cap and the render cost.
- **Modes:** `1` Overview (everything), `2` Focus (office, Needs Attention, Team), `3` the full board.
- **Panels:** `Tab` moves between the office and the panels; each scrolls both ways (`←`/`→`). Drag the grips (`·····`) between panels, or the sidebar's edge, to resize; `Alt+←`/`Alt+→` too. In portrait the sidebar floats over the office, so the office keeps all its rows; `t` hides it.
- **Task Summary:** the counts per column and each column's first card; `↑`/`↓` select, `Enter` opens a card, `b` the full board, `/` filters by id, title, agent or status.
- **Four rooms** for a lead team (#115, from #125): Planning (the board and the boss), Dev Floor (each worker's desk), Review and Library, with the lounge and door in Library. A working agent stands in the room of its work: with `work_categories` on, its category picks the room (planning and coordination: Planning; development, testing and deployment: its desk on Dev Floor; review: Review; research and documentation: Library); otherwise its card's column does (Todo: Planning, Doing: its desk, Review: Review). Idle agents go to the lounge, done ones to Review, and blocked ones stay where they are, as in the classic office. A pipeline team keeps its stations and conveyor belt.
- **Office board:** fixed-width columns with each card's id and title in its agent's colour; click a card to open it, or `+N more` to open the full board on that column. Names stand next to their pets, shortened (`C1` for codex1) where the floor is crowded.
- **Enter** on a Needs Attention item goes to the agent's pane as in the classic office; on a Team agent or a card it opens a short card with `P` (go to the pane) and `O` (open the link).
- The office stops animating while a menu or dialog is open, which saves the battery.

## Interaction

| Key or touch | Action |
| --- | --- |
| Tap a pet, or `Tab` | Select it; the Team list highlights it |
| `Enter` on a selected pet | Switch herdr to that agent's pane (to approve, read output) |
| `F` | Cycle frame rate |
| `S` | Cycle sprite style |
| `B` | Show the board full-screen |
| `T` | Cycle colour themes |
| `G` | Cycle how often the GitHub board is checked (15/30/60/120 s) |
| `U` | Switch the office UI: Classic or Workspace (see [Office UI](#office-ui-classic-or-workspace)) |
| `?` | Help |

v1 only watches. Approvals still happen in the agent's own pane: the blocked pet tells you where to go, and `Enter` takes you there. Sending prompts from the app comes later (see [Later](#later-any-phase)).

## Custom pets and colours

You can design both the pet and its colours. How much depends on the sprite style:

| Style | Shape | Colour |
| --- | --- | --- |
| Emoji 🐱 | Pick from the tested emoji list | Fixed by the font. Only the name label takes a colour |
| ASCII `^^` | Any characters | One colour per pet |
| Block pixel `▟▙` | Draw pixel by pixel | Any colour, per pixel. Best for your own designs |

Termux supports 24-bit colour, so any hex colour works.

### Sprite file format

Each frame has two grids side by side: the shape on the left, colour letters on the right. A `[palette]` maps each letter to a hex colour. Frames are separated by `---`.

`~/.config/tomville/sprites/fox/blocks.txt`:

```
# shape        # colours
 ▄▀▀▄           OOOO
 █▄▄█           OWWO
 ▀  ▀           B  B
---
 ▄▀▀▄           OOOO
 █▄▄█           OWWO
  ▀▀             BB

[palette]
O = "#ff8800"   # orange fur
W = "#ffffff"   # white face
B = "#5a3a1a"   # brown feet
```

Rules:

- A pet is a whole number of 2-cell tiles wide; this fox is 2 tiles (4 cells).
- Every frame of one pet has the same size.
- A space in the colour grid means "no colour".
- The first frame is used when standing still; all frames play in a loop when moving or working.

Your own pets go in `~/.config/tomville/sprites/<name>/` and override a built-in pet with the same name. Run `tomville pets list` to preview them all, and `tomville pets check <name>` to find mistakes in a pet file.

### Colours and themes

In `~/.config/tomville/settings.toml`:

```toml
theme = "night"          # night | game-boy | green-screen

[pets.claude]
sprite = "cat"
color  = "#f5a97f"       # the agent's colour: its name and its office board cards

[pets.codex1]
sprite = "fox"           # your own design
```

**Agent colours.** Each agent has its own colour, used for its name over its pet, its name in the sidebar's Team panel and its cards on the office board. `[pets.NAME] color` sets it, as `#RRGGBB` in any case (in `settings.toml` or the ville's `ville.toml`, or `tmv config set pets.codex1.color '#2997ff'`). A bad colour is refused with a message naming its key. Two agents may share a colour, for example one per role. Agents without one get the next colour of a fixed palette (amber, blue, purple, green, pink, cyan, yellow, teal) that no agent uses yet, in name order, so an agent keeps its colour when the team order changes; past eight agents, more colours are generated. The pet itself keeps its **status** colour (green working, red blocked, …), and a blocked agent's name is red too: status wins. The `green-screen` theme keeps the terminal's own colours: names stay plain and board cards use the terminal's cyan, magenta, yellow, … in name order; `[pets.NAME] color` isn't used there.

Three built-in themes. Press `T` in the app to cycle them.

## Work categories (optional)

A work category describes the kind of work; it is separate from herdr's working, blocked, done, idle and unknown statuses. Categories are off by default. Set the top-level `work_categories = true` in the ville or user config, use `TOMVILLE_WORK_CATEGORIES=true`, or run `tmv config set work_categories true`. The environment overrides the ville/user switch. With it off, timeline lines and office behavior are unchanged, even when tasks have category metadata. With it on, the timeline stores `work_category` and `work_category_inferred`; existing readers ignore those extra fields. Categories are not yet displayed in the office or board.

The lead scheme, shipped in `tomville/categories/lead.toml`, contains planning, development, research, review, testing, documentation, deployment and coordination in that order. A pipeline uses stages with valid category names as its categories, preserving underscores. Other stage names are skipped without preventing the ville from loading; doctor lists skipped stages and reasons, even with categories off. The `unknown` fallback is built in; `unknown`, `idle` and `blocked` cannot be defined as categories.

```toml
work_categories = true  # top-level, before any table

[categories.design]
label = "Design"
words = ["figma", "mockup"]
# labels defaults to ["design"]

[categories.review]
words = ["review", "qa"]  # replace only this key; keep the built-in label/labels

[agents.ana]
kind = "codex"
work_category = "design"
```

Each category accepts only `label` (display text), `words` (whole-word, case-insensitive guesses) and `labels` (task metadata values); words/labels are arrays of non-empty strings. Ville entries add categories or replace the specified keys of built-ins. Names use lowercase letters, digits, underscores and hyphens and start with a letter. Settings and agent defaults are validated even while the switch is off; errors list the active choices.

GitHub tasks use `category:VALUE` labels; TASKS.md may add a `category` column. An event takes its task's category first, then its agent's `work_category`, then a guess from the event's content in scheme order, then unknown. Unrecognized task labels fall through to the agent default and then to a guess. Guesses and unknown are marked inferred. Agent names and statuses are never guess hints; status events can still use an explicit agent default. This metadata lives in adapters and board side tables; shared Card/TimelineEvent types and normal normalization stay unchanged. `tmv doctor` shows `Work categories: off` or the active scheme and category names.

## Start your team

You answer a few questions once; Tomville builds the team in herdr. Nobody types `herdr` commands. Lead + workers shape only for now.

```bash
tmv new      # the questions, saved in .tomville/ville.toml
tmv up       # builds the team (no ville yet? it asks the tmv new questions first)
tmv down     # shows the team, asks once, stops it, then closes herdr if nothing else runs there
tmv down --office  # closes only the office; agents keep working
tmv down codex1    # stops one agent (asks first)
```

After `tmv down` or a herdr restart, plain `tmv` offers to start the team again before opening the office. If only some configured agents are absent, it lists those missing names. Accepting uses the normal `tmv up` startup and table, reuses running agents, and opens this office without a second office tab. Declining opens the office; Needs Attention shows `Team not running: run tmv up` while none of the configured agents is running.

`[team] autostart = "ask"` is the default. Choose `"yes"` to start missing agents without a question or `"no"` to disable the offer (`tmv config set team.autostart no`; standard config-file precedence applies). Automatic startup needs an interactive terminal and a configured lead team. Demo mode, redirected stdin/stdout, villes without agents and pipeline teams skip it.

**Back from a normal terminal.** `tmv down` can close the team and herdr, leaving you in a normal terminal (#242). Run plain `tmv` in the project there to get everyone back:

1. It prints the last shutdown line when there is one, for example "Last shutdown: 2026-12-12 18:04, 4 agents stopped, herdr closed".
2. It asks `herdr isn't running. Start herdr and the team? [Y/n]`, or `Open the team in herdr?` when herdr runs but this ville's team doesn't. `[team] autostart = "yes"` skips the question. `"no"` opens the offline office with a one-line hint instead.
3. On yes:
   - it starts a headless herdr server if needed;
   - it opens this ville's workspace: the one it recorded, else one with a pane in the project folder, else a new workspace with the project folder and the ville's name (never found by agent names, which are global across projects);
   - it runs `tmv up` in a shell pane there, so the lead, workers, secretary, office and Telegram start as they always do;
   - it hands your terminal to herdr, on that workspace.

Nothing in `ville.toml`, `AGENTS.md` or your notes changes; only the runtime record in `.tomville/team.json` remembers the workspace. Without a terminal (scripts, pipes), `tmv` starts nothing and prints how to start the team. When herdr isn't installed (not on `PATH`), it asks nothing: it prints how to install herdr and opens the offline office.

Agents start fresh each time. Their work stays in files, branches and issues, but their conversations don't carry over: the start-up prompt points each one back to `AGENTS.md` and the board.

Add someone later with `tmv agent add [NAME]`. It asks for kind, model, place (`worktree` or `pane`), role (`worker` or `secretary`), the secretary's email when relevant, pet and colour. It keeps existing settings, creates the GitHub agent label, installs hooks when the kind is new, and refreshes a `### Team` table inside the generated `AGENTS.md` block. Your hand-written rules stay intact. `tmv setup` also refreshes the table after a hand edit of the ville.

For scripts: `tmv agent add w3 --kind codex --place worktree --yes --no-start`. Override defaults with `--model`, `--role`, `--pet` and `--color '#RRGGBB'`. `--yes` accepts defaults; `--no-start` suppresses startup. Inside herdr with terminal input/output, the command otherwise offers `Start NAME now? [Y/n]` (`--yes` accepts it). Startup targets only that agent, without another office tab or changing the lead. Inside herdr, a lead in this ville’s recorded pane gets one notice through the `tmv send` transport, unless the caller is that lead. Global name matches never trigger notices. A failed setup/notification step is reported after saving; use `tmv setup` to repair setup steps.

`tmv agent list` shows configured agents, their kind/model/role/place, and current status when herdr is reachable and the pane matches this ville’s team record (`unknown` otherwise). `--json` works for the list; it is read-only and works outside herdr. Adding is lead-team-only for now; pipeline setup is tracked in #212. Use `tmv remove` below for an individual agent; whole-team deletion is separate work (#236).

Remove a teammate with `tmv remove NAME`. Only the current lead's recorded pane or a human shell may do this; workers and the secretary are refused. The current lead cannot be removed: give that role to another agent first. Pipeline stages are not supported yet (#212).

Removal first checks for every known job: open assigned GitHub issues, open PRs on the configured/current/worktree-history branches or labelled for the agent, working/blocked or unknown herdr activity, dirty files, and worktree/branch commits (including checkout history) not verifiably stored on GitHub. Local TASKS.md jobs are also checked when that board is in use. GitHub, Git and herdr must be readable; incomplete results refuse removal. One exception: when `herdr status server` clearly says no server is running (for example after `tmv down` closed herdr), nothing can be running or busy, so there is no pane to stop and the worktree and settings are removed as usual. Any other herdr error still refuses. There is no force option. Normal confirmation is `Remove NAME from the team? [y/N]`; `--yes` skips only the question. Checks run again after confirmation, with activity refreshed after remote checks.

Once confirmed and job-free, Tomville stops only its owned agent/pane and removes the registered `.tomville/worktrees/NAME` checkout with normal `git worktree remove`. Branches stay. It updates agent/pet/Telegram membership, the team record, and the generated Team/secretary rules, then notifies this ville's recorded lead inside herdr unless the caller is that lead. The GitHub label stays for history (`--delete-label` opts into deleting it); CLI profiles, shared hooks, timeline, messages, and Team notes stay. A pre-existing agent/pane is not stopped. Removing a whole team is separate work (#236).

Change roles later with `tmv role NAME lead|worker|secretary` (lead teams only). It checks everything first and changes nothing if a check fails; then it prints one line per step.

- **`tmv role NAME lead`: Tom only.** Run it in a terminal from your own shell. It is refused with no terminal and from any agent's pane, the lead's included, because the lead merges PRs and answers you on Telegram. It is also refused when the old or the new lead is `working` or `blocked` in herdr, or when herdr can't be read. When herdr's server clearly isn't running (after `tmv down` closed it), nobody can be busy, so the change goes on. It asks `Make NAME the lead instead of OLD? [y/N]` (`--yes` skips the question, never the checks). Then:
  - `[team] lead = NAME` in `ville.toml`. NAME works in the project folder (`place = "here"`); the old lead becomes a worker in `.tomville/worktrees/OLD`.
  - The generated `AGENTS.md` block is rewritten: the Team table, and the secretary's "Only the lead (`NAME`)" line. Hooks for NAME's kind are installed if they're missing.
  - The lead registry and the lead's session pin in the team record are cleared; NAME is registered when it starts. `[telegram] from = ["lead"]` now means NAME.
  - Both agents are told with `tmv send`. Inside herdr you're offered `Restart OLD and NAME now? [Y/n]`: each agent quits, its pane closes, and it starts again in its new place, the new lead first (`--no-restart` skips the offer). A running agent keeps its old start-up instructions until it restarts, so until then `tmv doctor` warns "role change pending: restart OLD and NAME (tmv up)".
- **`tmv role NAME secretary`** (Tom or the lead; refused from a worker's or the secretary's pane). There is one secretary, so the current one becomes a worker. The secretary's email carries over; if the ville has none it asks (or takes `--email`). The secretary section in `AGENTS.md` and the secretary's name in `[telegram] from` follow. Both agents are told and offered a restart.
- **`tmv role NAME worker`** on the secretary leaves the team with no secretary, and its section leaves `AGENTS.md`. On the lead it is refused: "give the lead role to another agent first: tmv role OTHER lead".

`tmv up` run from a worker's pane no longer makes that worker the lead; `tmv role` is the way to move the lead role.

**Questions.** For each agent: its name, its **kind** (`claude`, `codex`, `gemini`, … any kind `herdr agent start --kind` knows), its **model** (free text passed with the CLI's model flag, `--model` by default; empty means the CLI's own default, so the list never goes stale) and its **place**.

A kind without its own file in `src/tomville/clis/` gets two more questions, once per kind: "Extra start options for KIND? (empty = none)" (typed as on a command line) and "Does KIND take a model with --model? (yes/no)" (no: the model is not passed). A kind with its own file gets only the start-options question (`tmv new` asks nothing for it), shown with its built-in options first ("built in: --no-daemon; yours are added after them"). It gets the model question too only when its file marks the model flag unconfirmed (`model_unconfirmed = true`, amp today). The answers are that kind's profile, saved as `[clis.KIND]` in `ville.toml` with only `start_args` and `model_flag` (`""` = no model flag). An empty start-options answer removes the ville's `start_args` for that kind; the built-in ones stay. `tmv new` ends its agent list with a hint: "Extra start options for an agent: `tmv setup cli AGENT`". Nobody edits files by hand: `tmv setup` offers to redo them, and `tmv setup cli AGENT` redoes them for that agent's kind. `[clis.KIND]` can never set hooks, events, the answer format, the lead check or a quit command; those come only from Tomville's built-in, checked files, and the ville is refused if it tries. Places:

| Place | What Tomville makes |
| --- | --- |
| `here` | The pane you are in (the lead only) |
| `worktree` | A git worktree on its own branch at `.tomville/worktrees/<agent>`, in a new tab (default for workers). An existing checkout of the branch is reopened at its current path |
| `tab` | A new tab in the project folder |
| `pane` | A split of the current pane, using an existing checkout of its branch when available; otherwise a git worktree at `.tomville/worktrees/<agent>` |

Both worktree places keep their checkouts when `tmv down` stops the team. The lead stays in the main checkout. Existing worktrees are never moved or deleted.

**One worktree per worker, for good.** A worker's startup prompt names its checkout: "Your worktree is .tomville/worktrees/codex1, yours for good. For each issue, make a branch inside it (git switch -c <branch> origin/main); never run git worktree add." The rules block in `AGENTS.md` says the same for every ville. A `tab` worker is told to make its branches in the project folder.

**A ville lives in a project.** Tomville refuses to run a ville from your home folder ("~ is your home folder; run tmv inside a project (a git repository)"), for `tmv`, `up`, `down`, `status`, `task`, `send`, `watch`, `doc`, `setup`, `new`, `timeline`, `telegram` and `reply`. Outside a git repository those commands ask you to run `git init` first. `tmv new` asks "This folder isn't a git repository. Create the ville anyway? (no)" instead; `--yes` doesn't skip that question, and `tmv new --not-git` creates the ville anyway. `--demo`, `--version`, `--help`, `config`, `clis` and `doctor` work anywhere.

Then: "Add a secretary to file issues and email you when work is finished?" If yes, its **kind** and **model**, asked like a worker's (default kind `claude`; default model `claude-haiku-5-5` for a Claude secretary, empty = the CLI's default for other kinds), and the email address it may write to (default: `git config user.email`). It always works in its own tab. A missing CLI shows in `tmv up` and `tmv doctor` like any agent's, with the fix: install it or change `[agents.secretary] kind`. The answers become `[agents.NAME]` tables:

```toml
[agents.claude]
kind = "claude"
model = "claude-opus-5-5"
place = "here"

[agents.codex1]
kind = "codex"
place = "worktree"

[agents.secretary]
kind = "claude"
model = "claude-haiku-5-5"
place = "tab"
role = "secretary"
email = "tom@example.com"

[agents.goose1]
kind = "goose"
place = "worktree"

[clis.goose]               # answers for a kind without a built-in file
start_args = ["--sandbox"]
model_flag = "--model"     # "" = it takes no model
```

`tmv doctor` lists each agent's kind, where its profile comes from (`built-in`, `ville.toml`, both, or `none` = defaults only), its start options and model, and which Tomville features are on or off.

`tmv new` ends with "Start the team now?". Answering yes starts the saved team immediately; `--yes` saves the defaults without starting agents. With an existing ville, `tmv up` asks no questions and starts agents sequentially, then opens the office. Running it again reuses running agents and the office. Pane workers stack beside the lead: the first splits right from the lead, and each later worker splits down from the previous pane worker.

**Who is the lead.** Run `tmv up` inside an agent's pane and that agent is the lead; no second lead is started. Run it in a plain shell and Tomville starts the lead too, in a new tab.

**If herdr can't detect an agent**, Tomville names the pane, the running process and the last lines, with the known fix: a script launcher in front of the real binary (`tmv setup launcher codex`), a startup prompt such as folder trust (answer it yourself), a CLI that is not installed, or a shell that remembers an old path. `tmv doctor` runs the same checks without starting anything. It also reports the installed herdr version and warns outside the tested range. A herdr usage or argument error reports a CLI version mismatch instead of suggesting agent detection fixes.

**`tmv down` closes the whole team and herdr**, back to a normal terminal, so the next plain `tmv` can bring everyone back (#242):

1. **Preview, then one question.** One line per agent with its status (`idle`, `working (busy)`, `blocked (waiting for an answer)`), the office and Telegram tabs, and what happens to herdr: `herdr closes`, or `herdr stays open: …` with the other workspaces and panes that keep it running. Then `Close the team and herdr? [y/N]` (or `Close the team? herdr stays open. [y/N]`). Pressing Enter declines. `--yes` skips the question; without a terminal it is required.
2. **Busy agents: refused.** If any of this ville's agents is working or waiting for an answer, nothing is stopped and the message names them. `--force` closes anyway. The pane running `tmv down` doesn't count as busy.
3. **The team stops**: workers, then the secretary, then the lead, then the office and the Telegram bot. Worktrees, branches and uncommitted files stay on disk.
4. **herdr closes** (`herdr server stop`, the very last step) when everything left in it is this ville's: its panes, idle shells in the project folder or its worktrees, and the pane running the command. Anything else (another project, a shell busy with something, an agent this ville didn't start) keeps herdr open; only this ville's tabs and panes close, and the line says why.
5. **No settings change.** `.tomville/ville.toml`, `AGENTS.md`, `CLAUDE.md`, notes and issues are untouched. Only the runtime record in `.tomville/team.json` (which pane holds which agent) is cleared, so the next start is clean.
6. **A summary is kept** in the git-ignored `.tomville/last-down.json`, written before herdr closes (the pane running the command closes with it). The next plain `tmv` prints it: "Last shutdown: 2026-12-12 18:04, 4 agents stopped, herdr closed".

Agents start fresh next time: their work stays in files, branches and issues, but their conversations don't carry over.

**Only this ville's agents stop.** herdr names are global across projects, so an agent counts as this ville's only in a pane `tmv up` recorded for it (pane, terminal and kind), never by name. An agent with a configured name that this ville has no record of is listed as `not this ville's; kept` and left running. Panes `tmv up` created close after their agent quits. The lead adopted by `tmv up` in its own pane stays at its shell, reported as `stopped (pane kept)`. The caller's pane is reported as `kept: lead/caller`. Panes with replaced or uncertain identities are kept for inspection.

`tmv down --office` closes only the office tab recorded in `.tomville/team.json`; every agent keeps working (this was the default before #242). `tmv down NAME` stops one agent `tmv up` started: it shows its status and asks `Stop NAME? [y/N]` (`--yes`), refuses while it is working or waiting for an answer unless `--force`, and says "NAME wasn't started by Tomville; stop it in its pane" for an agent it didn't start. `--agents` is the old name of the default, kept for scripts. `--office`, `--agents` and `NAME` are mutually exclusive.

If startup stops at a trust or login question, answer it in the named pane yourself and retry `tmv up`. The pending first message is sent once the agent is ready. A failed start whose pane is still open is retained for inspection; use `tmv down NAME` before starting a replacement. Failed agents do not prevent the rest of the team from starting.

`tmv setup launcher codex` supports npm Codex's native binary and preserves its package environment. It asks before writing `~/.local/bin/codex`, keeps an existing file as `codex.bak`, and refuses to overwrite an existing backup. `--yes` accepts the write. Other launcher kinds report that automatic resolution is unsupported instead of guessing a binary or its environment. Put `~/.local/bin` first on `PATH` and use a fresh pane afterwards. Startup uses `start_timeout` seconds (default 120); herdr requires at least 3001 milliseconds, so smaller configured values use that minimum for the agent-start call.

## Phone (Telegram)

Talk to your ville from your phone. It is **optional**: with Telegram off, nothing about it runs, asks or shows (`tmv doctor` only says "Telegram: not set up (optional)").

**Lead + workers only, for now.** For any other team shape, `tmv new` skips the question and says `Sorry, we haven't done Telegram for the <shape> team yet`.

**One bot per ville.** Each ville gets its own bot, so it is its own chat on your phone, named after the ville. Why not one shared bot: Telegram lets only one program at a time receive a bot's messages, so two villes on one tablet would steal each other's messages. With one bot per ville each runs on its own, the chat is never mixed up with another project's, and stopping one ville never touches another.

### Set it up

1. Last question of `tmv new` ("Connect a Telegram chat to this ville? (no)"), or any time later `tmv telegram setup` in the project.
2. In Telegram, talk to **@BotFather**: `/newbot`, a name (Tomville suggests `<project> ville`), a username ending in `bot`. It gives you a token.
3. Paste the token when asked (hidden input). Tomville checks it and shows the bot's username.
4. Send the 6-digit code Tomville shows to that bot from your phone. Only your private chat with it is paired.
5. Choose who may message you here (`from`, default `secretary` and `lead`) and whether to allow approvals from the chat.

The ville keeps no secret: `[telegram] enabled`, `bot`, `id`, `approvals`, `from` in `.tomville/ville.toml`. The token and your chat ID live in `~/.config/tomville/telegram/<id>.toml`, mode 600. `tmv up` opens a `telegram` tab with the bot. `tmv telegram off` stops it and deletes the token.

### What you can say

| You type in the ville's chat | Goes to |
| --- | --- |
| Plain text, e.g. `start issue #12` | The lead |
| `/claude2 check the board layout` | That agent (one `/<agent>` per agent; `codex-1` becomes `/codex_1`) |
| `/status`, `/board`, `/pending` | Team, board and waiting agents |
| `/pause`, `/resume`, `/help` | Stop and restart forwarding and pings; help |

The Telegram command menu lists them. Every message is logged as from `tom` (via Telegram); only the lead answers, with `tmv reply`.

### What you get

- **Answers** from the lead (`tmv reply "text"`).
- **Summaries from the secretary**: the same content as its emails (what changed, files, the worker's summary), in bold and italic; when code changed, `tmv reply --diff PR` sends the diff per file in code blocks. Email stays bold and italic only.
- **Pings** from the bot itself when an agent is blocked, or a card moves to review or done.
- Only agents in `[telegram] from` can post; `tmv reply` from anyone else says so.

### Approvals (off by default)

With `approvals = true`, a blocked agent's exact question arrives with ✅ Approve and ❌ Decline. Before the key is sent, the bot reads the pane again and checks it is still the same question; if anything changed the tap does nothing and says so. Buttons expire after 10 minutes, and only your paired chat counts. A question it cannot read clearly gets no buttons.

### In the office

- Your message shows as a 📱 coming in at the door and walking to the target's desk, with a bubble of the start of the text. You have no pet.
- A reply shows as the sender's bubble `📱 → tom: …`; an approval as a ✅ or ❌ bubble over the agent.
- The Events panel shows `📱 tom → codex1: …`.

### Safety

Only your private chat is answered. The bot has no shell: it forwards text to agents and presses a key for an approval, nothing else. It uses long polling from the tablet, so there is no server, no open port and nothing to host.

## Install and setup from the terminal

One command installs it, and `tomville doctor` shows the whole setup in the terminal: what is ready, what is missing, and the command to fix it.

### Install

From PyPI (needs Python 3.11+ and [uv](https://docs.astral.sh/uv/)):

```bash
curl -LsSf https://astral.sh/uv/install.sh | sh   # only if you don't have uv yet
uv tool install tomville                          # or: pipx install tomville
tmv --version
```

The latest `main`, before it reaches PyPI:

```bash
uv tool install --force git+https://github.com/DuongAnh1201/tomville
```

- **Update:** `uv tool upgrade tomville`, then `tmv setup` in each project with a ville. Close a running office and open it again (`q`, then `tmv`) so it runs the new version.
- **Remove:** `uv tool uninstall tomville`. Settings in `~/.config/tomville/` and each project's `.tomville/` stay.

### Remove Tomville from one project

Run `tmv team delete` from a human terminal in the project, outside every agent pane (the lead included). It lists the recorded agents and app tabs to stop, every worktree file to delete, generated rules and local settings to clean, and what stays. Type the ville name exactly to proceed; `--yes` skips neither the terminal check nor this question.

Doing/review issues, open PRs, working/blocked agents, dirty worktrees and unpublished work refuse deletion, with no override. Todo issues stay on GitHub and do not block. Unknown GitHub or herdr state also refuses; after `tmv down`, a confirmed stopped herdr server is fine. The checks run again after confirmation.

Before stopping anything, Tomville saves a private `.tomville/` backup (including note edit history and worker checkouts) in `~/.config/tomville/backups/<ville>-<YYYYMMDD-HHMM>.tar.gz`; an existing backup is never overwritten. A failed backup stops deletion. Cleanup stops at the first failure and prints the remaining steps and backup path. It stops only agents in this ville’s recorded panes, closes its office and Telegram tabs, removes clean managed worker worktrees with normal Git removal, then removes `.tomville/`, generated AGENTS/CLAUDE blocks, state ignore entries, this ville’s Telegram token and lead-registry entry. Manual rules stay; empty/import-only rules files are removed. Herdr stays open so the terminal can finish cleanup.

**`notes/` is never touched**, including `notes/timeline/`, which stays ignored. There is no notes-deletion option. Project code, Git history, branches, user settings and GitHub issues also stay. Labels stay unless `--delete-labels` is given: that removes only `agent:*`, keeping `status:*` and other labels. External worktrees stay. Symlinks into deletion targets or notes are refused rather than risking note loss.

Shared Claude/Codex hooks stay while another registered ville uses them. Setup records dormant hook users in `~/.config/tomville/hook-users.json`; older running villes can also be found through `leads.json`. If none remain, a separate question asks you to confirm this was the last ville, including older unregistered villes. Decline to keep the hooks. Only exact Tomville hook commands are removed; other hooks and CLI configuration/trust stay. Run `tmv new` afterwards for a fresh ville.

- A one-line `install.sh` like herdr's, and `tmv update` / `tmv uninstall`, are planned (see [Roadmap](#roadmap)).

### Files Tomville keeps out of git

Tomville writes local, generated files into the project: its state in `.tomville/` (events, messages, the team record, the watch baseline, doc versions, locks and drafts, approvals) and the Markdown timeline in `notes/timeline/`, one machine's history that is rewritten on every event and can hold blocked reasons, approval requests and message text. None of it belongs in a commit, so `tmv new` (after saving the ville) and `tmv setup` add a marked block to the project's `.gitignore`, creating the file if needed:

```gitignore
# tomville:start (local, generated; managed by tmv)
/.tomville/*
!/.tomville/ville.toml
/notes/timeline/
# tomville:end
```

- `ville.toml` stays committable, so a team can share its ville; `/.tomville/*` also covers state files added later.
- It's `.gitignore`, not `.git/info/exclude`, so the rules are visible and come with every clone.
- Running it again never adds a second block: only the lines between the markers are Tomville's. Your own lines, their order and the file's line endings are kept. Each run prints one line: `gitignore: added the Tomville block …` or `gitignore: already there`.
- `tmv doctor` warns (it's not an error) when the block is missing or git doesn't ignore `notes/timeline/`; the fix is `tmv setup`.
- The agents' rules in `AGENTS.md` say never to commit these files, and to fix `.gitignore` with `tmv setup` if one shows as untracked.
- To opt out: `tmv new --no-gitignore` or `tmv setup --no-gitignore`.

### What Tomville writes outside your project

Most ville state is in the project's git-ignored `.tomville/` (see above). User settings honor `TOMVILLE_CONFIG` / `--config`; Claude hook paths honor `CLAUDE_CONFIG_DIR` / `--claude-settings`, and Codex hooks honor `CODEX_HOME`. Defaults and files owned by the underlying tools are listed here:

| Path | What | When |
| --- | --- | --- |
| `~/.config/tomville/` | `settings.toml`, your sprites, `leads.json` (lead pane registry, mode 600), `hook-users.json` (projects sharing hook files), `backups/` (private team-deletion archives), `telegram/<id>.toml` (bot token, mode 600) | Settings, Telegram setup, lead startup |
| `~/.claude/settings.json` | Five `tmv hook` entries (direct-prompt guard, Telegram questions and approvals). These are **global**: they run in every Claude Code session on the machine and do nothing outside a ville | `tmv new`, `tmv setup hook` |
| `~/.codex/hooks.json` | Global Codex hooks (also used in every Codex session); inactive outside a ville. `CODEX_HOME` overrides the folder | `tmv new`, `tmv setup hook` |
| `~/.codex/config.toml` | Codex owns configuration and hook trust hashes. Tomville does **not** write this file; you review/trust hooks in `/hooks` | Codex setup by the user |
| `~/.herdr/` | herdr owns its terminal/session state and older worktrees under `worktrees/`; Tomville invokes herdr but does not maintain its state format | herdr sessions and worktrees created before #196 |
| `~/.local/bin/<kind>` | Native Codex launcher (the old file is kept as `.bak`) | `tmv setup launcher codex`, after you confirm |

**Older villes (#109):** worktrees may remain beside the repo, in `/tmp`, or under `~/.herdr/worktrees/`. New worker checkouts use `.tomville/worktrees/<agent>`; existing checkouts are reused in place. `tmv doctor` warns about every checkout outside the managed folder, excluding the main checkout. It shows the path, branch and `uncommitted changes` when dirty, with the same list in `--json`. Git checks have bounded timeouts; unavailable status is marked explicitly. The warning never fails the doctor run. Finish or commit the work before using `git worktree remove <path>` yourself. Tomville never moves or deletes these checkouts. It also refuses the home folder as a ville; old `~/.tomville/` state is left untouched.

To remove a worktree once its branch is merged: `git worktree remove ../<repo>-<agent>-<n>` (it refuses if there are uncommitted changes).

### Cleaning up worktrees

Tomville checks `git worktree list` for checkouts whose branch is merged (its PR is merged on GitHub — squash merges included — or, with `source = "tasks-md"` or offline, its branch is an ancestor of `origin/main`).

- **`tmv worktree prune`** lists every merged worktree and asks before removing each safe extra one (`Remove worktree … and branch … (PR #… merged)? [y/N]`), using normal `git worktree remove` (never `--force`) and deleting the merged local branch too. `--dry-run` only lists, `--yes` removes every safe one without asking, and `--json` prints structured output.
- **Safety rules:** main checkouts, the current folder, dirty worktrees (`git status --porcelain`), and worktrees with unpushed commits after the merge (`HEAD` differs from the merged PR's `headRefOid`) are never removed and are listed with their reason. An agent's own worktree (`.tomville/worktrees/<agent>`) is kept because it is theirs for good — if it is still on a merged branch, Tomville notes that it will switch on its next issue.
- **Watch and office:** when `tmv watch` sees a merged PR with an extra worktree on its branch, it prints a `tmv worktree prune` hint line. In both office UIs (Classic and Workspace), a **Needs Attention** item (`Merged: remove worktree …?`) opens a yes/no dialog on `Enter`. `tmv doctor` also reports merged worktrees and points to `tmv worktree prune`.
- **Setting:** `[worktrees] prune = "ask"` (default), `"auto"` (removes safe extra ones without asking after a merge), or `"never"` (no watch hint, no auto-removal, and no Attention item; manual `tmv worktree prune` still works). Configure with `tmv config set worktrees.prune ask|auto|never`.

## CLI

`tomville` works like `claude` and `codex`: run it bare for the interactive app, add options to change how it runs, or use a command for a one-shot job that prints and exits. The installer also adds a short alias, `tmv`.

```
tomville [options]              open the office (interactive)
tomville <command> [options]    run one command and exit
tomville <command> --help       help for one command
```

Every option is optional. With none, settings come from `settings.toml`, then built-in defaults.

### Global options (any command)

| Option | Default | What it does |
| --- | --- | --- |
| `-C, --project DIR` | current folder | Project whose board is shown |
| `--config FILE` | `~/.config/tomville/settings.toml` | Use another settings file |
| `--json` | off | Machine-readable output, for scripts and agents |
| `--no-color` | off | Plain text; also on when `NO_COLOR` is set |
| `-q, --quiet` / `-v, --verbose` | normal | Less or more output |
| `-h, --help` | | Show help |
| `-V, --version` | | Show the version |

### Office options (bare `tomville`)

| Option | Values | What it does |
| --- | --- | --- |
| `--fps N` | `5` `10` `15` `30` | Frame rate for this run |
| `--style S` | `emoji` `ascii` `blocks` | Sprite style |
| `--theme T` | `night` `game-boy` `green-screen` | Colour theme |
| `--pet AGENT=PET` | e.g. `codex1=fox` | Pet for one agent; repeat for more |
| `--board SOURCE` | `github` `tasks-md` `FILE` | Board source for this run; a path means a `TASKS.md`-style file |
| `--board-check SEC` | number | How often to check GitHub Issues (default 60) |
| `--layout L` | `auto` `landscape` `portrait` | Force a layout |
| `--ui U` | `classic` `workspace` | Office UI for this run, for scripts; in the office, `u` switches and remembers it (see [Office UI](#office-ui-classic-or-workspace)) |
| `--team SHAPE` | `lead` `pipeline` | Team shape for this run (see [Team shapes](#team-shapes)) |
| `--poll SEC` | number | Polling interval if herdr's event stream is unavailable (default 1) |
| `--demo` | | Fake agents and tasks; works without herdr. Good for trying pets and themes |
| `--still` | | No animation; pets jump straight to their zone |

### Commands

| Command | What it does | Useful options |
| --- | --- | --- |
| `send AGENT TEXT` | Prompt another agent and log who sent it (see [Who talks to whom](#who-talks-to-whom)). For agents to use instead of `herdr agent prompt` | `--wait`, `--timeout MS` (passed to herdr) |
| `status` | Print the team and board once, then exit. Like `claude -p`: no app opens | `--json`, `--watch [SEC]` (reprint every N s), `--agent NAME` |
| `doctor` | Check the setup and print fixes | `--json` |
| `timeline export` | Backfill retained events into generated Team notes › timeline history, without duplicates | `--json` |
| `clis` | List packaged CLI profiles: approvals, feature count, start options, model flag and quit; final row covers any other kind | `--json` |
| `clis show KIND` | Show the full built-in profile, value sources, resolved hook path and missing-feature reasons | `--json` |
| `new [NAME]` | Create a new ville for this project: name, team shape, agents (kind, model, place), secretary, pets, board, emoji check, and last "Connect a Telegram chat?" (default no). Saved in `.tomville/ville.toml`. Bare `tomville` offers this when the project has no ville yet | `--yes` (accept defaults), `--not-git` (create it outside a git repository), `--claude-settings FILE` (hook file, default `~/.claude/settings.json`) |
| `telegram setup` / `run` / `status` / `pause` / `resume` / `off` | Optional phone chat for this ville (see [Phone (Telegram)](#phone-telegram)). `off` stops the bot and deletes its token | |
| `reply TEXT` | Send a reply to Tom's chat. For the lead and the agents in `[telegram] from` | `--diff PR`, `--diff-file FILE` (diff per file in code blocks) |
| `task new TITLE` / `take N` / `move N COLUMN` / `list` | Task cards on the GitHub board: create, take (moves to doing and labels it), move to `todo` `doing` `review` `done`, list | `--body`, `--agent AGENT`, `--status` |
| `watch` | Lead only: wait until something changes on GitHub (issues, PRs, reviews, CI), print one line per change, then exit (see [Lead GitHub watcher](#lead-github-watcher)) | `--limit N`, `--json` |
| `doc` | In a terminal, open the Docs app (see [Shared docs](#shared-docs)) | |
| `doc list [DIR]` | List docs with title, last editor and last change (default `notes/`) | `--json` |
| `doc search TEXT [DIR]` | Search titles and content, ignoring case; prints path, section, line number and matching line (default `notes/`) | `--json` |
| `doc move PATH NEW_PATH` | Move or rename a doc and its history; refuses an existing target | `--as NAME`, `--json` |
| `doc delete PATH` | Recoverably delete a doc; prints the tag to restore with `doc revert` | `--as NAME`, `--json` |
| `doc drafts` | List open Project-doc drafts shared across worktrees | `--json` |
| `doc draft save PATH` | Save edited text from stdin as a draft, leaving the Project doc unchanged; one open draft per doc | `--base TAG` (required), `--as NAME`, `--json` |
| `doc draft show ID` / `drop ID` | Show the diff against the saved base, or remove the open draft | `--json` |
| `doc draft apply ID` | Merge into the current branch checkout for a PR; refuses main and overlapping changes, keeps the draft open | `--as NAME`, `--json` |
| `doc read PATH` | Print a doc and its version tag (a short content hash of the whole file) | `--section "A > B"` (that heading down to the next one of the same or higher level), `--json` |
| `doc new PATH` | Create a doc from a small template; refuses if it exists | `--title TEXT` (required), `--json` |
| `doc edit PATH` | Edit a doc or one section, new text on stdin. `--base TAG` is the version you read; if the file changed meanwhile, the edit is 3-way merged. Overlapping changes are refused (exit 3, shows the other change). | `--section "A > B"`, `--base TAG` (required), `--replace` (default; give the section's heading line too) / `--append`, `--merge` (write conflict markers instead of refusing), `--as NAME`, `--json` |
| `doc resolve PATH` | Clear the conflicted mark once no `<<<<<<<` / `>>>>>>>` lines are left | `--json` |
| `doc log PATH` | Who changed what: time, who, operation, section, version before → after | `-n N` (last N, default 20; 0 = all), `--json` |
| `doc diff PATH` | Unified diff from a stored version to the file now | `--since TAG` (default: the version before the latest change), `--json` |
| `doc revert PATH TAG` | Restore a deleted doc, or an old version as a **new** edit: same lock, merge and conflict rules as `edit`, logged | `--base TAG`, `--merge`, `--as NAME` |
| `agent add [NAME]` | Add an agent; update ville settings, GitHub labels, hooks for a new kind, and the generated Team table; offer targeted startup | `--kind`, `--model`, `--place`, `--role`, `--pet`, `--color`, `--yes`, `--no-start` |
| `agent list` | Read configured teammates and their live status, or unknown when offline | `--json` |
| `remove NAME` | Remove a job-free non-lead agent after lead/human authorization and confirmation; keep branches, hooks and notes | `--yes`, `--delete-label` |
| `worktree prune` | List merged worktrees and ask before removing clean extra ones and their merged branches | `--dry-run`, `--yes`, `--json` |
| `team delete` | Human-only removal of this ville, after a private backup; `notes/` always stays | Typed ville name required even with `--yes`; `--delete-labels` removes only `agent:*` labels |
| `role NAME ROLE` | Give an agent the `lead` (Tom only, from a terminal), `worker` or `secretary` role; update `ville.toml`, the generated Team table and secretary section, the lead registry, and offer to restart the agents concerned (see [Start your team](#start-your-team)) | `--yes`, `--email`, `--no-restart` |
| `up` | Build the team in herdr from the ville (see [Start your team](#start-your-team)); with no ville it asks the `new` questions first. Safe to run again | |
| `down [NAME] [--office \| --agents] [--yes] [--force]` | Default (`--agents` is its old name): preview, confirm, stop this ville's agents (recorded panes only), the office and Telegram, then close herdr if nothing else runs in it; refused while an agent is busy unless `--force`; settings untouched; summary in `.tomville/last-down.json`. `--office`: close only the office. `NAME`: one agent `tmv up` started, after a question | |
| `setup probe KIND` | Lead-only, interactive record-only hook check inside herdr; saves evidence and restores the original hooks | `--yes` cannot bypass confirmation |
| `setup cli AGENT` | Ask one agent's CLI questions again (extra start options, model flag) and save them in the ville | |
| `setup launcher KIND` | Write a `~/.local/bin` wrapper that runs the real binary, so herdr can detect it (asks first) | |
| `setup` | Redo parts of setup for this ville: emoji calibration, labels, agent rules, hook | `--yes` (no questions; skips the emoji test unless `--style` is given), `--style`, `--theme`, `--claude-settings FILE` |
| `pets list` (later) | Show every pet, animated | `--style` |
| `pets show NAME` (later) | Show one pet's frames and palette | `--style`, `--fps` |
| `pets new NAME` (later) | Create a pet file to edit | `--from cat` (copy a built-in), `--size 2x3` (tiles × rows) |
| `pets check NAME` (later) | Check a pet file: sizes, palette letters, emoji width | |
| `theme list` (later) | Preview all themes | |
| `config path` / `config show` | Print the settings file location or contents | |
| `config get KEY` / `config set KEY VALUE` | Read or change one setting, e.g. `config set fps 15` | |
| `update` (later) | Upgrade to the latest release, like `herdr update` | `--check` (only report) |
| `uninstall` (later) | Remove the app; keep or delete settings | `--purge` (also delete `~/.config/tomville/`) |
| `web` (phase 3) | Serve the office in a browser | `--port 8787`, `--host 127.0.0.1` |
| `completion SHELL` (later) | Print tab-completion for `bash`, `zsh` or `fish` | |

Commands marked *(later)* are planned and not built yet. Until then, use `uv tool upgrade tomville` and `uv tool uninstall tomville`; `--demo` shows every pet and theme.

### Where settings come from

The highest line wins:

1. Command-line options (`--fps 15`)
2. Environment variables: `TOMVILLE_FPS`, `TOMVILLE_STYLE`, `TOMVILLE_THEME`, `TOMVILLE_CONFIG`
3. `~/.config/tomville/settings.toml`
4. Built-in defaults

So `--fps 30` tries 30 fps once, and `tomville config set fps 30` keeps it.

### Exit codes

| Code | Meaning |
| --- | --- |
| `0` | OK |
| `1` | Problem found (`doctor`, a broken pet file) or runtime error |
| `2` | Wrong command or option |

Same convention as herdr, so scripts can check the result.

### Examples

```bash
tomville                                      # open the office
tmv --demo --theme game-boy                   # try it with fake agents
tmv --style blocks --pet codex1=fox --fps 15  # one-off look
tmv status                                    # quick text summary
tmv status --watch 5                          # live summary in a small pane
tmv status --json                             # for scripts and agents
tmv watch                                     # wait for a GitHub issue/PR change, then exit
tmv watch --json                              # the same changes as a JSON array
tmv doctor
tmv pets new fox --from cat && tmv pets check fox
tmv config set theme night
```

`tmv status` output:

```
myproject · 3 agents · 3 tasks
  🐱 claude   lead    working   T2 Write tests for login
  🐶 codex1   worker  blocked   T1 Add login form   ← needs approval
  🐑 codex2   worker  idle
  Todo 1 · Doing 1 · Review 1 · Done 0
```

### Agents can use it too

Because `status --json` prints the team and board as JSON, Claude can read it with one command. An optional line for the `duo` skill:

```markdown
- To see the whole team at once, run `tomville status --json`.
```

### Lead GitHub watcher

GitHub watching is opt-in, with `[board] watch = false` by default. `tmv new` asks whether to enable it (default no); `tmv config set board.watch true` enables it later for the current ville and refreshes its generated rules. When enabled, the lead keeps `tmv watch` running in the background. Manual `tmv watch` works even when the setting is off. Telegram blocked/review/done pings are unchanged. It reads issues and PRs every `[board] check_seconds` (the same interval chosen by `tmv new`), exits with changes, and should be restarted after the lead handles them. The first successful read creates a silent baseline in the ignored `.tomville/watch.json`. Later runs compare with it, including new/edited/closed items, reviews and CI red/green. GitHub failures print to stderr and retry at the next interval; `--json` keeps stdout machine-readable.

The watcher makes only read-only `gh issue list` / `gh pr list` calls. It includes closed/merged records so a closure is explicit, never guessed from a missing row. If its default history limit of 1,000 items per kind is reached, it reports this instead of saving a partial baseline; restart with a larger `--limit`. Forks and authors other than the repository owner are marked outside/unverified because the list API does not expose collaborator membership. The lead reviews and reports those PRs to Tom, and never merges them without his approval. Team PRs still require conflict checks, tests and review before merging; new issues need labels/assignment or a question to Tom. `tmv doctor` shows the watcher interval.

### Doctor

```
Tomville doctor · v1.0.0

 Environment
  ✔ Python 3.12.3
  ✔ Terminal 142 × 41 cells, 24-bit colour
  ✔ Emoji width calibrated (emoji style)

 herdr
  ✔ herdr 0.9.5 at /root/.local/bin/herdr
  ✔ Running inside herdr (HERDR_ENV=1)
  ✔ Claude integration installed
  ✔ Codex integration installed

 Agents
  ✔ claude   (cat, #f5a97f)
  ✖ codex1   not running → herdr agent start codex1 --kind codex --pane <pane>

 Board
  ✔ GitHub Issues: DuongAnh1201/tomville (3 open, labels ready)

 Settings  ~/.config/tomville/settings.toml
 Sprites   ~/.config/tomville/sprites/ (1 custom pet)

 1 problem found.
```

Required: Python, herdr, and running inside herdr. Everything else is a warning; the office still starts and shows what it can.

## Tech stack

Kept small so it fits in two days.

| Layer | Choice | Why |
| --- | --- | --- |
| Language | Python 3.11+ | Already on Ubuntu; `tomllib` built in |
| Terminal UI | [Textual](https://textual.textualize.io/) + [Rich](https://rich.readthedocs.io/) | Layouts, touch, animation timers, 24-bit colour, `cell_len` for emoji width |
| CLI | `argparse` (standard library) with subcommands; two entry points, `tomville` and `tmv` | Options and commands with built-in `--help`; no extra dependency |
| Settings | TOML: `tomllib` to read, `tomli-w` to write | Human-editable, same format as Codex and herdr |
| Agent status | `herdr agent list` (JSON via `subprocess`) | Uses the existing setup; no extra server |
| Board | GitHub Issues via `gh api` (with `ETag`) or `TASKS.md` by modified time | Uses the existing `gh` login; no extra library |
| Packaging | `pyproject.toml` + hatchling; [uv](https://docs.astral.sh/uv/) | One command to install, update, remove |
| Tests | pytest for the world model, sprite loader and doctor | The game logic is tested with fake events, no agents needed |

Dependencies: `textual` and `tomli-w` only.

## Project layout

```
tomville/
  pyproject.toml
  README.md
  install.sh         # one-line installer (phase 2)
  CHANGELOG.md
  src/tomville/
    cli.py           # argparse: office options + status, doctor, setup, pets, theme, config
    core/            # shared by CLI and web; no UI code here
      events.py      # herdr event stream + messages.jsonl + board -> events
      board/         # board plug-ins: github.py (default), tasks_md.py
      messages.py    # tmv send, message log, hook entry point
      world.py       # pets, zones, targets, movement
      sprites.py     # load sprite files, palette, width check
      settings.py    # read/write settings.toml
      doctor.py      # checks shared by doctor and setup
    tui/             # phase 1: terminal front end
      app.py         # Textual app, layout, keys
      office.py      # renderer: office map + sprites widget
      workspace/     # the workspace UI (ui = "workspace"): app, panels, screens, office, board
      status.py      # status output, text and JSON
    web/             # phase 3: browser front end
    data/
      sprites/       # built-in pets: cat, dog, sheep
      themes/        # night, game-boy, green-screen
      office.txt     # the floor plan, drawn as text
  tests/
```

User files live outside the package, so updates never overwrite them: `~/.config/tomville/settings.toml` and `~/.config/tomville/sprites/`.

## Two-day plan

> The build is now tracked in two parts in [milestones.md](milestones.md): Part 1 (fundamentals, lead + workers and pipeline) and Part 2 (other team shapes, custom pets, themes, publishing). The table below is the original plan; where they differ, `milestones.md` wins.

**Day 1: a live, moving office**

| Block | Build | Done when |
| --- | --- | --- |
| Morning | Project skeleton, `pyproject.toml`, office map, Textual layout (office + Team + Board + Events) | `tomville` opens the empty office |
| Midday | Event reader: `herdr agent list` + herdr event stream + GitHub Issues board into events | Team list and board show real data |
| Afternoon | World model: zones, status-to-behaviour table, cell-by-cell movement, fps option (`F`); lead + workers shape | Pets walk to their desk when you start Claude or Codex |
| Evening | Emoji and ASCII sprites, built-in cat, dog and sheep | Style switch (`S`) works; tests for the world model pass |

**Day 2: your own pets, setup and install**

| Block | Build | Done when |
| --- | --- | --- |
| Morning | Pipeline shape: conveyor office map, `[team]` settings, `--team`; `tmv send`, message log, Claude Code hook; handoff detection | `tmv send` moves an envelope and a card from planner to coder to tester |
| Midday | Block-pixel sprite format with palettes; custom pets folder; `pets list`, `pets show`, `pets new`, `pets check` | Your own fox walks around in its colours |
| Afternoon | Themes (`T`), agent colours, emoji width check and calibration screen | Map stays aligned on the 11-inch screen |
| Evening | CLI: office options, `status` (with `--json`, `--watch`), `doctor`, `setup`, `config`, `theme list`; `tmv` alias | `tmv status --json` and `tmv doctor` work; `--help` lists every option |
| Late | Tap to select, `Enter` to open the pane, idle power saving; install test with `uv tool install` from GitHub | Fresh install works end to end |

If day 1 runs late, drop block-pixel sprites from day 2 first: emoji and ASCII are enough to use the app.

Each day ends with a usable app.

## Roadmap

### Phase 2: publish the CLI (right after the weekend)

Goal: anyone installs it with one line, updates with `tmv update`, the same experience as herdr.

| Step | What | Done when |
| --- | --- | --- |
| 1. Name | `tomville` is free on PyPI and GitHub (checked 2026-10-16); pick a licence (MIT suggested) | Name and `LICENSE` in the repo |
| 2. Package | Version `0.1.0` in `pyproject.toml`, `CHANGELOG.md`, project links | `uv build` makes a wheel that installs cleanly |
| 3. Installer | `install.sh`: checks OS and arch, installs `uv` if missing, runs `uv tool install tomville`, prints the PATH line if needed | Works on Ubuntu (x86_64 and aarch64), macOS, Termux PRoot |
| 4. Update and uninstall | `tmv update` and `tmv uninstall` call `uv tool upgrade/uninstall` | Update from 0.1.0 to 0.1.1 works |
| 5. CI | GitHub Actions: lint and tests on every push | Green check on `main` |
| 6. Release | Push tag `v0.1.0` → Actions builds, publishes to PyPI (trusted publishing, no token) and creates a GitHub Release with the changelog | `uv tool install tomville` works on a clean machine |
| 7. Go public | Make the repo public; README starts with the one-line install | The install line works for anyone |

How it compares to herdr:

| | herdr | Tomville |
| --- | --- | --- |
| One-line install | `curl -fsSL https://herdr.dev/install.sh \| sh` | `curl -fsSL https://raw.githubusercontent.com/DuongAnh1201/tomville/main/install.sh \| sh` |
| What it installs | A Rust binary per platform | A Python app via `uv`, any platform with Python 3.11+ |
| Self-update | `herdr update` | `tmv update` |
| Releases | GitHub Releases | GitHub Releases + PyPI |

A short install domain (like `herdr.dev`) and standalone binaries without Python are optional extras for later.

### Phase 3: web UI (later)

The same office in a browser, for a bigger screen or to watch from another device.

| Step | What |
| --- | --- |
| 1. Quick version | `tmv web` runs the existing Textual app in the browser with `textual serve`. Almost no new code |
| 2. Real web UI | A small server (FastAPI) streams world events from `core/` over a WebSocket; the page draws pets on a pixel canvas, with real pixel art instead of characters |
| 3. Extras | Drag-and-drop board, pet editor in the browser, view from a phone on the same Wi-Fi |

Rules for phase 1 that keep phase 3 easy:

- All logic lives in `core/`; `tui/` only draws and handles keys.
- The world model emits plain events (dicts), so the web server can send the same events as JSON.
- `status --json` uses the same event format, so it doubles as the web API's data shape.

### Later (any phase)

- Pet editor: paint pets by tapping cells.
- Pixel-art pets from online sets: `tmv pets import cat.png --frames 4 --size 8x8 --name ginger` turns a sprite sheet into a block-pixel pet (Pillow + half-block `▄` rendering, as in Rich Pixels); a "big mode" office for full-size sprites; a community pet gallery repo (`tmv pets install fox`). Bundle only CC0 art (e.g. OpenGameArt "Cat & Dog Free Sprites", itch.io CC0 cat and dog sheets); not vscode-pets art, whose licence is unclear.
- Prompt box that sends tasks to the lead (`herdr agent prompt claude "..."`).
- GitHub Projects (kanban) view on top of the Issues board; needs the `project` scope on `gh`.
- Full setup wizard with live previews; more themes.
- Shell tab-completion (`tomville completion bash|zsh|fish`).
- More team shapes: pair/reviewer (two facing desks), parallel fan-out with git worktrees, peer group, and agents on other machines (`herdr --machine`).

## Risks

| Risk | Effect | Fallback |
| --- | --- | --- |
| `herdr agent list` output changes in a herdr update | Pets freeze or vanish | The event reader is one small file; test after `herdr update` |
| Emoji width differs on the tablet font | Map tiles shift | Calibration screen; ASCII style |
| Agents call `herdr agent prompt` directly instead of `tmv send` | Sender unknown (`?`) | Rules in `AGENTS.md` (`CLAUDE.md` imports it); verified Claude/Codex hooks refuse it and name `tmv send` |
| Battery drain under PRoot | Tablet gets warm | 10 fps default; auto 2 fps when idle; 5 fps saver |
| herdr event stream drops or changes | Pets stop updating | Fall back to polling `herdr agent list`; raise `poll_seconds` to 2–3 (`--poll 3`) |
| Repo stays private | Others cannot install it | Phase 2, step 7: make it public |
| `install.sh` runs on unknown machines | Install fails or surprises users | Script stays short and readable; it only installs `uv` and the app |

## Decided

- Name: Tomville. Command `tomville`, short alias `tmv`; settings in `~/.config/tomville/`.
- First run: the user creates a new ville (`tmv new`), like starting a new game. One ville per project.
- Lead + workers layout: boss at the top behind the boss desk, facing named worker desks; the board on the wall beside the boss.
- The task board is GitHub Issues by default, checked every `check_seconds` (user's choice); `TASKS.md` is the offline plug-in.
- Messages are logged by Tomville (`tmv send` + Claude Code hook), because herdr does not record senders.
- Status comes from herdr's event stream, with polling as a fallback.
- v1 team shapes: lead + workers, and pipeline. Other shapes come later.
- Tomville builds on top of herdr, not as a replacement. herdr still runs the panes, sessions and agent status; Tomville reads that status and draws it, running in its own herdr tab.
- v1 is watch-only; the prompt box comes later.
- Built-in pets: cat, dog, sheep. Built-in themes: night, game-boy, green-screen.
- Landscape first; portrait stacks the sidebar under the office.

## Open questions

- [ ] Which pet and colour for each agent?
- [ ] Licence: MIT, or another?


### Lead questions on Telegram

With the lead + workers team shape, Telegram enabled and paired, `tmv setup` installs Claude Code hooks for the lead’s permission requests, auto-mode safety blocks, structured questions and plain-text questions at the end of a turn. Workers and subagents are ignored. Enable `telegram.approvals` in the ville to answer permission and structured question dialogs; the bot must be running. Workers’ old screen-based approval buttons have been removed; Tomville never sends approval keys to a pane.

Permission requests show the exact tool input and cwd, with edits also shown as diff blocks. Choose Allow once or Deny; replying to that message denies with your reason. Structured questions have option buttons, multi-select, and Other via a typed reply to the particular question message. Tap Submit answers after answering every question. Unanswered permission requests are denied after ten minutes; unanswered questions are cancelled. There is no persistent allow option. Pausing the bot prevents delivery and answers; accepted hook requests still reach their ten-minute deny deadline. The installed hook timeout is 660 seconds so the 600-second decision can return first.

Safety blocks show the action and reason. Approve, retry sends Tom’s message to the lead; the safety check still decides on the retry. Leave it sends no prompt. Plain-text final messages with a question in any prose line or sentence are forwarded in full, with question lines bold and basic italic/code formatting preserved. Question marks in code, URLs and quoted text are ignored; replying reaches the lead normally.

The hooks exchange requests and answers through private, ignored `.tomville/approvals/` files. Only the bot polls Telegram. Request IDs are random, answers are consumed once, late taps are ignored, and decisions/questions are logged in `messages.jsonl` as `telegram-approval` / `telegram-question`. Only the paired private chat can answer. Hooks look up their pane in the private, mode-600 `~/.config/tomville/leads.json` registry, then verify that the ville’s own state names this pane as lead and Telegram is enabled. A stale or invalid registry entry gets no answer. If the pane is not registered, hooks search cwd and its parents for the first matching ville. Lead startup/adoption and Telegram pairing register the pane; a confirmed full `tmv down` and `tmv telegram off` remove that ville’s entries. Registered leads therefore keep using their ville from any folder, including outside its directory tree. Workers and other panes remain excluded.

Other team shapes are not supported: setup stops before token entry; a running bot replies with the unsupported-shape message and sends no notifications or questions. Telegram can be set up again after switching back to lead + workers.

For a Claude lead, coverage follows Claude Code’s hook events: PermissionDenied observes auto-mode denials, not manual denials, deny rules or another PreToolUse hook’s block. Sandboxed network permission prompts do not emit PermissionRequest and still require an in-pane answer. The implementation uses the documented hook contracts, checked against installed Claude Code 2.1.305; tests use synthetic contract fixtures, not live captures. Live hook/UI validation belongs to the lead after Tom’s approval.

What Tomville knows about each CLI lives in built-in files in `src/tomville/clis/`. `default.toml` holds the values every kind shares: the model flag (`--model`), the lead check (`owner_check = "pane"`) and start options (none). It is also the whole profile of a kind without its own file, so such an agent starts normally, gets no hooks and stops with `ctrl+c`. It may hold only these safe values; the loader refuses anything else there. Each CLI's own file lists only what differs: where its hooks file is, which Tomville hook goes under which event, the answer format, the quit command, and for Codex `--no-daemon`, the session-based lead check and why some features are off. Code reads the profile, never the kind name; `tomville.core.clis` checks every file strictly. Adding a CLI means adding its file, and its hooks only after a live check of the real ones.

Every kind `tmv new` offers has its own file. Only Claude and Codex have hooks so far; the others hold the documented basics, each value with its source in a comment, and a `[missing]` reason per feature, so `tmv setup` and `tmv up` say "not checked yet for KIND (hook probe: #161)". A value that could not be confirmed is left out, so the default applies (`--model`, no start options, `ctrl+c` to stop).

| Kind | Hooks | Quit command | Model flag | Notes |
| --- | --- | --- | --- | --- |
| `claude` | all five | `/quit` | `--model` | |
| `codex` | approvals, stop, prompt guard | `/quit` | `--model` | starts with `--no-daemon`; session-checked lead |
| `gemini` | none yet | `/quit` | `--model` | |
| `qwen` | none yet | `/quit` | `--model` | |
| `pi` | none yet | `/quit` | `--model` | |
| `kimi` | none yet | `/exit` | `--model` | |
| `copilot` | none yet | `/exit` | `--model` | `/exit` quits when it is the last session, as in a Tomville pane |
| `cursor` | none yet | (`ctrl+c`) | `--model` | quit command not confirmed |
| `grok` | none yet | (`ctrl+c`) | `--model` | no typed quit command documented |
| `opencode` | none yet | (`ctrl+c`) | (`--model`) | neither documented in the current docs |
| `amp` | none yet | (`ctrl+c`) | (`--model`) | no model option documented (leave the model empty); quits with Ctrl+C twice |

Values in brackets are defaults, not confirmed for that CLI. A ville's `[clis.KIND]` (the setup answers for a kind without its own file) adds to this profile, but may set only `start_args` and `model_flag`: its start options come after the built-in ones and never replace them (Codex always keeps `--no-daemon`), and its model flag is used.

Inspect the shipped profiles with `tmv clis` or `tmv clis show codex` (`--json` works for both). `show` marks values inherited from `default.toml`, names the built-in file it read and resolves hook paths using the current environment. Missing-feature reasons use the same wording as setup; a valid unknown kind shows the shared defaults alone. These commands read only the installed package: they do not copy a profile folder, load ville/user settings, write hooks or call herdr. They show built-ins before ville overrides; `tmv doctor` shows each configured agent's profile. Approval support requires a verified profile.

Hook setup follows every distinct configured `[agents.NAME] kind` with a hooks file in its built-in profile, including workers and the secretary. Each shared file is written once. Claude uses `settings.json` under `CLAUDE_CONFIG_DIR` (default `~/.claude`); Codex uses `hooks.json` under `CODEX_HOME` (default `~/.codex`). Existing hooks, including herdr's SessionStart hook, are preserved; repeat setup reports `unchanged`. Verified lead and worker hooks refuse direct `herdr agent prompt` commands with a `tmv send` replacement and write no message line. Old `via: hook` lines remain readable; Telegram hooks still verify lead ownership and ignore workers. A Codex-only team writes no Claude file. `--claude-settings` overrides only the Claude path, including for Claude workers.

Codex support was checked against CLI 0.171.0 and its [versioned hook schemas](https://github.com/openai/codex/blob/rust-v0.171.0/codex-rs/hooks/src/schema.rs): PermissionRequest routes approval decisions, PreToolUse with Bash refuses direct agent prompts using `permissionDecision: deny` and a model-visible `permissionDecisionReason`, and Stop forwards final-text questions. Codex has no PermissionDenied event, and its [request_user_input handler](https://github.com/openai/codex/blob/rust-v0.171.0/codex-rs/core/src/tools/handlers/request_user_input.rs) cannot receive Telegram dialog answers through a hook rewrite. Setup and up label feature notices by agent and kind. Shared setup notes appear once per kind and name all agents using it. Telegram gaps are reported only for a lead using those features; workers get direct-prompt guard and hook-setup notices. Kinds without a hooks file get no hook installation. Unverified profiles get no prompt guard; doctor shows refusal off. The legacy profile key `prompt-log` now means refuse direct prompts for the verified Claude/Codex profiles. Hook errors fail open, and commands outside a ville are allowed. Setup updates the old command, so review and trust the changed Codex command in `/hooks`; it does not edit `config.toml` or trust state.

Tomville starts every Codex agent (lead, worker or secretary) with `--no-daemon`, before any optional `--model` argument. This keeps hooks and herdr's SessionStart hook in that agent's own pane environment. A shared Codex daemon can inherit a different pane's HERDR_PANE_ID and mix up session ownership. Existing Codex agents are not restarted automatically: restart legacy sessions in fresh panes with `--no-daemon`, then run `tmv up` before relying on Telegram routing.

`tmv up` pins the lead's session ID in `.tomville/team.json`. For an existing Codex lead it first checks for `--no-daemon` in the foreground Codex process arguments. Missing process/session metadata leaves Codex hook routing off. A Codex hook must match both the lead pane and this pinned session; a missing or different session creates no phone request and leaves approval in the Codex pane. Repeated up in the same pane/terminal preserves the original pin rather than trusting a session ID that a stray SessionStart may have overwritten. A fresh launch or replacement pane can establish a new pin. The hook makes no herdr call for this check.

A built-in CLI profile must explicitly set `verified = true` before Tomville installs or handles `permission-request` and `ask-user-question`. Claude and Codex are verified; every other profile defaults to false. `default.toml` and ville overrides cannot set verification. Logging, Stop and feature notices remain available without verification. A successful probe is evidence for a reviewed profile change, and never changes verification itself.

Run `tmv setup probe KIND` interactively from the recorded herdr lead pane. It asks before changing hooks, backs up their exact bytes in `.tomville/probe/KIND/hooks.backup.json`, and temporarily replaces Tomville's handlers with marked record-only commands for that profile's events. Other user hooks and herdr's SessionStart hook stay installed. Start or restart the target agent, request a harmless command requiring permission, and answer it in the agent's pane; then enter its herdr name. The probe checks the declared JSON format, session ID, event, project cwd and hook pane against that agent's independent herdr metadata. It saves private recordings and `report.json` beside the backup and reports each failed check. These files can contain tool input; they stay in ignored `.tomville/`.

For Codex, trust the temporary commands in `/hooks` before testing: changing a command changes its trust hash. The probe restores the exact original hook file in `finally`, including after cancellation or errors, bringing back the original command hashes. Tomville never edits `config.toml` or trust state. Do not edit that hooks file while a probe is running. If a process is killed before cleanup, the next setup hook step or probe removes the marked leftovers and says so; it restores the backup when it belongs to that ville. Without a local backup it removes only the marked commands, preserving unrelated hooks. Restart the agent after restoration if it caches hooks.

After Codex setup, review and trust the Tomville hooks in Codex `/hooks`; enable `[features] hooks = true` if disabled and restart the session as needed. Tomville leaves `config.toml` and hook trust hashes untouched. The legacy `tmv hook claude-pre-tool-use` entry point also handles Codex's compatible Bash payload; its name does not limit it to Claude. See the [Codex hook guide](https://learn.chatgpt.com/docs/hooks) for hook discovery and trust.


Telegram polling and approval decisions run separately from slow herdr commands, notifications and request sends. Callback taps are acknowledged first; acknowledgement errors do not discard a still-pending answer. Request locks cover only local state changes, with a one-second lock deadline; a busy request is skipped by the scan and retried later. Slow lanes have bounded waits and one in-flight worker each, so an outstanding send cannot occupy the polling/decision workers. Bot API requests use 10-second I/O timeouts (30 for the 20-second long poll, 3 for callback acknowledgement), and Telegram-to-agent prompt subprocesses have a 10-second deadline. Request reads no longer rewrite unchanged queue files.

`tmv telegram status` shows the last successful poll in UTC and its age. `tmv doctor` warns when no successful poll has been recorded or it is over two minutes old, with a hint to inspect the bot log/restart it. An active loop iteration taking over 30 seconds logs a heartbeat warning. These diagnostics do not expose the token.

## License

Tomville is licensed under the [Apache License 2.0](LICENSE). Versions 0.1.0 to 1.0.0 were released under the MIT License and stay available under it; the original MIT notice is kept in [NOTICE](NOTICE). "Tomville" is the project's name: the license doesn't grant use of it for other products (Apache 2.0, section 6).
