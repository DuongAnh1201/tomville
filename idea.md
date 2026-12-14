# Tomville: the idea

2026-10-17 · Tom Nguyen

This file collects what we decided while planning, and why. [README.md](README.md) is the full design (screens, options, file layout); [milestones.md](milestones.md) is the build checklist. When the three disagree, update them together.

## What Tomville is

A retro game view of an agent team, in the terminal. Each agent (Claude, Codex, …) is a pixel pet walking around an office, and its movement shows what the agent is doing. You can see the whole team at a glance: who is working, who is stuck waiting for you, who is done.

**Tomville builds on top of herdr; it is not a new herdr.** herdr is the terminal manager: it runs the tabs and panes, starts the agents, keeps sessions alive and works out each agent's status. Tomville is one more app in its own herdr tab. It reads herdr's status and draws it, and a few keys send you back into herdr (for example `Enter` on a pet opens that agent's pane).

Why not build a new herdr: real terminals inside panes, persistent sessions, agent detection and the Claude/Codex integrations are months of work, harder still under Termux PRoot. Building on top, all of that is free and the two days go to the part that is ours: the office, pets, board and animations.

**Update (Tom, 2026-12-13, #250):** Tomville will run without herdr in the near future. herdr stays a supported runtime, but stops being the only one. See [Run without herdr (M24)](#run-without-herdr-m24).

## Name and command

| | Value |
| --- | --- |
| Name | **Tomville** (Tom + ville) |
| Command | `tomville`, short alias `tmv` |
| Package (PyPI) | `tomville`: free on PyPI and GitHub (checked 2026-10-16) |
| Repo | https://github.com/DuongAnh1201/tomville (private; old `pixel-office` links redirect) |
| Local folder | `~/tomville` |
| Settings | `~/.config/tomville/settings.toml`, env vars `TOMVILLE_*` |

Names we dropped: *Pixel Office* (didn't like it), *paddock* (`paddock` and `pdk` taken on PyPI), `tv` as the alias (clashes with the "television" fuzzy finder).

### How it becomes a command

1. `pyproject.toml` lists the commands and the function each runs:
   ```toml
   [project]
   name = "tomville"

   [project.scripts]
   tomville = "tomville.cli:main"
   tmv      = "tomville.cli:main"
   ```
2. `uv tool install --editable .` gives the app its own Python environment and writes `tomville` and `tmv` launchers into `~/.local/bin`, which is already on `PATH`.
3. `--editable` points the launchers at the code folder, so edits work on the next run without reinstalling.
4. Later, publishing to PyPI makes it `uv tool install tomville` for anyone, plus a one-line `install.sh`.

## What herdr gives us

Checked on this tablet with herdr 0.9.5.

### Agent status: 5 values

| Status | Meaning | Pet |
| --- | --- | --- |
| `working` | Busy on a turn | At its desk, typing |
| `blocked` | herdr saw an approval or question on screen: it needs **you** | Jumps with `❗`; the most important one to see |
| `done` | Finished, and the result has not been looked at | Walks to the review zone |
| `idle` | Ready, and the result has been seen | Lounge, then sleeps |
| `unknown` | An agent is there, but herdr can't classify it | Stands still with `?` |

- `done` → `idle` happens when someone focuses the agent. `Enter` on a pet should do the same.
- No agent in a pane is not a status: the agent just leaves `herdr agent list` (pet walks out the door).
- herdr can be wrong: it may miss an unfamiliar approval screen, and some agents (Antigravity, Grok) show `idle` while background jobs run. Show `unknown` honestly; never guess.
- herdr knows 24 agent kinds (claude, codex, gemini, cursor, copilot, opencode, amp, qwen, kimi, …), so every kind needs a default pet.

### Real `herdr agent list` output

From inside herdr, with only this Claude session running:

```json
{"id":"cli:agent:list","result":{"type":"agent_list","agents":[{
  "agent":"claude","agent_status":"working",
  "agent_session":{"agent":"claude","kind":"id","source":"herdr:claude","value":"2810c32f-…"},
  "pane_id":"w1:p1","tab_id":"w1:t1","workspace_id":"w1","terminal_id":"term_65e02e…",
  "cwd":"/root","foreground_cwd":"/root","focused":true,
  "revision":1,"state_change_seq":6,
  "terminal_title":"◑ Permission and GitHub config","terminal_title_stripped":"Permission and GitHub config"}]}}
```

**Named agents** (checked 2026-10-17 after `herdr agent start codex1 --kind codex …`): `agent` is always the **kind** and the given name is in a separate **`name`** field. An agent started by hand (like the lead) has no `name`:

```json
{"name":"codex1","agent":"codex","agent_status":"idle","pane_id":"w4:p1","cwd":"/root/.herdr/worktrees/tomville/m2-events", …}
{"agent":"claude","agent_status":"working","pane_id":"w1:p1","cwd":"/root", …}
```

So Tomville uses `name` when present, else the kind (`Agent.from_herdr` does this). **Seen on 2026-10-17:** after the herdr server restarted, herdr no longer recognised Codex as an agent: an existing codex1 and a newly started Codex both stayed `unknown` with no `agent` field, so `herdr agent prompt` refused them. Claude agents were recognised normally. Tomville copes (it falls back to `agent_session.agent` for the kind and shows `?`). Two unnamed agents of the same kind would clash, so every worker should be started with a name. Right after start, an agent can show `blocked` for a moment before it settles to `idle`.

### Live event stream

`events.subscribe` in the herdr API pushes events such as `pane.agent_status_changed` (pane, agent, new status), `pane.agent_detected`, `pane.created`, `pane.closed` and `pane.focused`. Tomville listens to it instead of polling, which is faster and easier on the battery. Polling `herdr agent list` every `poll_seconds` is the fallback.

### How agents work together in herdr

herdr has no chat channel, shared memory or task list. Agents use each other's terminals through the same commands:

| Command | Use |
| --- | --- |
| `herdr agent prompt NAME "…" --wait` | Type a prompt into another agent and wait until it settles |
| `herdr agent read NAME` | Read its screen; long answers go through a file |
| `herdr agent wait NAME --until blocked` | Wait for a status |
| `herdr agent send-keys NAME esc` | Press keys in its UI |
| `herdr worktree …` | Give each worker its own git worktree |
| `herdr --machine LABEL …` | The same, on another machine over SSH |

herdr sets `HERDR_WORKSPACE_ID`, `HERDR_TAB_ID` and `HERDR_PANE_ID` in every pane, so a command knows which pane it runs in.

## User journey

1. **Install**: `uv tool install git+https://github.com/DuongAnh1201/tomville` (later the one-line `install.sh`).
2. **Create a new ville**: like starting a new game. Inside herdr, in the project folder, run `tmv new` (or just `tomville`, which offers it when the project has no ville). It asks:
   - the ville's name (e.g. "Tom's ville"), shown in the title bar
   - team shape: lead + workers, or pipeline
   - the agents: boss `claude`; workers `codex1`, `codex2` (or pipeline stages)
   - a pet for each (built-in cat, dog, sheep, …)
   - the board: GitHub repo (from `git remote`) or `TASKS.md`, and how often to check it
   - the emoji test row (falls back to ASCII if it doesn't line up)

   Then it saves `.tomville/ville.toml` in the project, creates the GitHub labels, adds the `tmv send` / `tmv task` rules to `CLAUDE.md` / `AGENTS.md`, and installs the Claude hook.
3. **Start the agents** in herdr panes; `tmv doctor` lists who is missing and the command to start them.
4. **Open the ville**: `tmv` in its own herdr tab.
5. **Give prompts**: select the boss (`Tab`), `Enter` to jump to its pane, and give it the goal. The boss creates issues and hands them out; you only talk to the boss. For a pipeline, prompt the first stage.
6. **Watch**: `❗` = needs approval (`Enter` to go there), pets at the boss desk = ready for review, closed issues drop into Done.

## Lead + workers layout

Designed by Tom, 2026-10-17. (Pipeline layout: the conveyor belt in the README, not designed in detail yet.)

```
 ┌ BOARD ───────────────┐           🐱
 │ Todo   Doing  Review │      ┌──────────┐
 │ #14    #12    #9     │      │   BOSS   │
 └──────────────────────┘      └──────────┘

      ┌────────┐       ┌────────┐       ┌────────┐
      │ codex1 │       │ codex2 │       │        │
      └────────┘       └────────┘       └────────┘
          🐶               🐑
```

- **Boss on top**, behind the boss desk, facing the workers. The **board** hangs on the wall next to the boss.
- **One desk per worker**, with the worker's name on it, opposite the boss. Empty desks wait for new workers.
- **The handover**: the boss pushes a task to GitHub (an issue for that worker) → the boss pet walks to that worker's desk → a conversation bubble pops up ("#12 is yours") → the boss walks back and the worker checks the GitHub issues (or `TASKS.md`), bubble "checking issues…" → it takes the task, the card moves to Doing, bubble "on it: #12", and it types.
- **Done**: the worker walks to the boss desk ("#12 ready for review"); when the issue closes, the card drops into Done.
- Changes made through `tmv task` / `tmv send` move pets at once (logged locally); changes on the GitHub website or app show up on the next board check.

## Team shapes

Any agent can prompt any other, so the team shape is up to us. v1 draws two:

1. **Lead + workers** (default): the lead at the front desk hands tasks to workers at the desks around it.
2. **Pipeline**: stations in a row joined by a conveyor belt (planner → coder → tester). A card rides the belt on each handoff; a `blocked` stage stops the belt.

Picked with `[team]` in `settings.toml` (`shape`, `lead`, `stages`) or `--team lead|pipeline`. Later: pair/reviewer, parallel fan-out with worktrees, peer group, across machines.

## Task board: GitHub Issues

Decided 2026-10-17: **GitHub Issues is the main board from the start.** We compared it with `TASKS.md`: Issues are slower (Tomville has to ask GitHub) and need a network, but give history, comments, `Fixes #12` links to commits and PRs, and a good view on the phone. The slowness is the user's choice to make, so the check interval is a setting.

- **Card** = open issue. **Column** = label `status:todo` / `status:doing` / `status:review`; closed = done. **Who has it** = label `agent:codex1` (agents aren't GitHub users, so no assignees).
- **Check interval**: `[board] check_seconds` (default 60, minimum 10), `--board-check SEC`, or the `G` key in the app. Lower moves cards sooner; higher saves battery and network.
- Each check is one API call with `ETag`: an unchanged board returns `304` and doesn't use rate limit. Offline, the board keeps its last cards and shows `offline since …`.
- Agents use `tmv task new/take/move/list`, which call `gh` underneath, instead of long `gh issue edit … --add-label …` commands. Fewer tokens and fewer mistakes.
- `tmv new` (and `tmv setup` later) creates the labels and adds the board rules to `CLAUDE.md` / `AGENTS.md`.
- **Plug-in**: the board source is swappable like team shapes. `source = "github"` (default) or `"tasks-md"` for offline or quick projects. The office looks the same either way.
- Bugs and ideas outside the current milestone also go to Issues (label `bug` or `idea`), so agents stay on task.

```toml
[board]
source = "github"        # github | tasks-md
check_seconds = 60
repo = ""                # empty = the project's git remote
```

## Who talks to whom

**Decision 2026-12-05 (#188):** agents prompt each other only through `tmv send`, which logs once after delivery. Verified Claude and Codex PreToolUse hooks now refuse direct `herdr agent prompt` with a `tmv send` replacement instead of logging before execution. Codex 0.171.0 supports the deny decision and returns its reason to the model. Other commands remain allowed; errors fail open; unverified kinds get no guard. Earlier log-only notes below describe the previous behavior.

herdr shows *what* each agent is doing, but not *who sent a prompt to whom*: the reply goes only to the sender, and the event stream has no "prompt sent" event or sender field (checked in the API schema). So Tomville keeps its own message log, `.tomville/messages.jsonl`:

| Way | How | Reliable? |
| --- | --- | --- |
| `tmv send NAME "…"` | Agents send work through Tomville; the sender comes from `HERDR_PANE_ID`; Tomville calls `herdr agent prompt` and logs it | Exact, when agents use it. `tmv setup` adds the rule to `CLAUDE.md` / `AGENTS.md` |
| Claude Code hook | A `PreToolUse` hook logs any `herdr agent prompt` Claude runs directly | Exact for Claude as sender. Codex equivalent not checked yet |
| Timing guess | Sender `working`, then target `working` within seconds | Fallback only, shown as `? → codex1` |

In the office: the sender's pet carries `✉` to the target's desk with a speech bubble, the Events panel shows `10:42 claude → codex1: Fix the login test`, and an unknown sender shows `?`.


**Codex hooks** (checked 2026-10-17, Codex CLI 0.163.0): Codex has a hook system too. It is the `hooks` feature (stable, on in `~/.codex/config.toml`), with hooks in `~/.codex/hooks.json` in the same JSON shape as Claude's. herdr's Codex integration already uses a `SessionStart` hook there. Each hook has to be trusted once (a hash in `[hooks.state]`). Not checked yet: whether Codex offers a before-tool event like Claude's `PreToolUse`, and what its payload looks like. Until then, Codex messages are logged when Codex uses `tmv send`, and otherwise the pipeline's timing guess covers them.
**Update 2026-12-04 (#149):** checked installed Codex 0.171.0 and its versioned hook source. It supports PermissionRequest, PreToolUse (Bash) and Stop with compatible tool_input/last_assistant_message fields. Setup now installs these for a Codex lead in CODEX_HOME/hooks.json, preserving existing hooks and configuration/trust. Codex lacks PermissionDenied and a hook-compatible answer path for request_user_input dialogs; setup/up warn, while final-text questions still use Stop. Other kinds get no hooks and explicit feature-gap notices. This keeps the original hooks claim above as the historical 2026-10-17 check.

**Decision 2026-12-04 (#157, #158):** Tom chose built-in profile files (`src/tomville/clis/`) over `kind == 'codex'` branches in the code, laid out as a shared `default.toml` plus one file per CLI that lists only what differs (option B). `default.toml` may hold only safe values (model flag, `owner_check = "pane"`, start options), so no CLI inherits hooks, a quit command or anything typed into a pane unchecked; it is also the whole profile of a kind without its own file. CLI files hold the hooks file, which Tomville hooks map to which CLI events, the answer format, the lead-ownership check, start options and quit command; one loader (`core/clis.py`) checks them strictly. #158 only moved today's Claude/Codex behaviour into the files, unchanged. Planned next: profiles for other kinds built from the `tmv new` answers (#159), hooks installed for every kind in the team (#160), and a hook probe that checks a new CLI before approvals turn on (#161). Hook settings never come from `ville.toml`.

**Live-check correction 2026-12-04 (#155):** the #149 check found that a shared Codex daemon reuses the first pane's environment for later sessions and can overwrite herdr's session ownership. Tomville therefore starts every Codex agent with `--no-daemon`. Up pins the lead session; existing Codex processes must show the flag before their first pin is accepted, and repeated up cannot replace that pin with later SessionStart metadata. Codex approval/Stop hooks reject a missing or mismatched pin without a phone request. Legacy daemon sessions must restart in fresh panes before adoption; changing the launch default does not restart them. The live Check remains for the lead after Tom approves.

**Hook verification 2026-12-04 (#161, approved in #157):** only built-in CLI files may set `verified`; it defaults to false and is refused in shared defaults or ville overrides. Claude/Codex keep their checked approval contracts. Unverified profiles may log prompts and emit notices/Stop, but cannot install or answer permission/dialog hooks. The lead's interactive record-only probe captures hook payloads and pane IDs, checks independent herdr metadata, and restores a private exact backup. Its report is evidence for a reviewed profile PR; it never enables verification automatically. Marked leftovers from a killed probe are cleaned on the next setup/probe.

## Look and feel

- Retro game in a character grid, movement one cell at a time.
- Built for an 11-inch tablet in Termux, landscape first (~140 × 40 cells); portrait stacks the sidebar under the office.
- Options: frame rate (5/10/15/30, default 10), sprite style (emoji, ASCII, block pixels), a pet and colour per agent, themes (night, game-boy, green-screen).
- Built-in pets: cat, dog, sheep; your own in `~/.config/tomville/sprites/`.
- v1 only watches; a prompt box comes later.

## Scope: two parts

The build is split in two (details in [milestones.md](milestones.md)):

1. **Part 1 · Fundamentals** (target: the two-day weekend): live herdr data, movement, emoji and ASCII sprites, `tmv send` and the message log, CLI essentials, install from GitHub, with the **lead + workers** and **pipeline** shapes only.
2. **Part 2 · More shapes and polish**: pair/reviewer, parallel fan-out with worktrees, peer group, across machines; then custom pets and block pixels, themes, power saving, publishing (PyPI + `install.sh`) and the web UI (`tmv web`).

Part 1 builds the team shape as a plug-in, so Part 2 shapes don't change the core.

## Auto team setup

**Restart offer (#217, Tom, 2026-12-05):** plain `tmv` offers the normal startup when configured lead-team agents are absent, including partial teams. `[team] autostart` chooses ask (default), yes or no. Interactive herdr sessions only; the office hints to run `tmv up` while the team is absent. Pipeline startup remains a later issue (#212).

Decided 2026-10-17 with Tom (M7). Lead shape only for now.

**Two ways in.** `tmv up` in a project with no `.tomville/ville.toml` asks the `tmv new` questions first; with a ville it builds the team with no questions. `tmv new` asks again (old file kept as `ville.toml.bak`) and ends with "Start the team now?". `tmv down` stops the team.

**Questions per agent:** name, kind (any CLI `herdr agent start --kind` knows), model (free text passed as `--model`; empty = the CLI's default, so the list never goes stale), place (`worktree` by default, `tab`, `pane`; the lead `here`). Plus: "Add a secretary (Claude Haiku) to file issues and email you when work is finished?" and the email address.

**CLI profiles from the answers (Tom, 2026-12-04, #159).** The setup questions build each agent's profile; nobody edits files by hand. A kind without a built-in file in `src/tomville/clis/` is asked for its extra start options and whether it takes `--model`; the answers are saved as `[clis.KIND]` in `ville.toml` (only `start_args` and `model_flag`) and added to the built-in profile (start options after the built-in ones, never replacing them). Hooks never come from there: only from built-in, checked files. `tmv doctor` shows each agent's profile source and features.

```toml
[agents.claude]
kind = "claude"
model = "claude-opus-5-5"
place = "here"

[agents.codex1]
kind = "codex"
place = "worktree"      # branch defaults to the name

[agents.secretary]
kind = "claude"
model = "claude-haiku-5-5"
place = "tab"
role = "secretary"
email = "tom@example.com"
```

**Who is the lead.** `tmv up` run inside an agent's pane: that agent is the lead, no second lead is started. Run in a plain shell: Tomville starts the lead too, in a new tab.

**What `tmv up` does per agent:** skip it if the name is in `herdr agent list` (so it is safe after a herdr restart); make the place (`herdr worktree open`, or `create --branch` when there is none; `herdr tab create`; `herdr pane split`); wait for a shell prompt; `herdr agent start NAME --kind K --pane P --timeout <start_timeout> -- --model M`, one agent at a time to spare the tablet. Then the first prompt, sent with `tmv send` so it is logged (lead: who the workers and secretary are; worker: read AGENTS.md, work in your worktree, wait for the nudge; secretary: read its AGENTS.md part, email only the set address). Last, an `office` tab running `tmv`. A failure prints one line and goes on; a summary table at the end.

**Agents herdr can't detect.** herdr finds an agent by the pane's foreground process. When `agent start` times out or the name isn't in `herdr agent list` afterwards, Tomville says so with the facts (`herdr pane process-info`, last lines from `herdr pane read`) and a fix when it knows one:

| Cause | Seen as | Fix |
| --- | --- | --- |
| Script launcher in front of the real binary (npm Codex: `node /usr/bin/codex`, process name `MainThread`) | the pane runs `node`, a child runs the CLI | `tmv setup launcher codex`: a `~/.local/bin` wrapper that `exec`s the real binary (asks first: it is outside the project) |
| Startup prompt (folder trust, login) | herdr reports `blocked` during startup | Tomville does not answer it; it names the pane and the question |
| CLI not installed | shell says `command not found` | install hint |
| Shell remembers an old path | `hash` points at the old launcher | start in a fresh pane (`tmv up` always does) |

Anything else: the facts plus `herdr agent explain`. `tmv doctor` runs the same checks without starting anything.

**Shutdown (updated with Tom's approval, 2026-10-18, #49).** `tmv down` / `--office` closes only the recorded office tab and keeps every agent working. `tmv down --agents` lists configured agents with their statuses and asks once `Stop them? [y/N]` (`--yes` required non-interactively), then stops workers, secretary, lead and office in that order. It includes pre-existing ville agents: their panes remain at the shell; panes owned in `.tomville/team.json` close. The caller's own pane is kept, as are worktrees and agents outside the ville. `tmv down NAME` keeps the original single-owned-agent behavior. `NAME`, `--office` and `--agents` cannot be combined.

**Shutdown (Tom's decision, 2026-12-12, #242).** Supersedes the default above: `tmv down` closes the whole team **and herdr**, back to a normal terminal, without changing any settings, so the next plain `tmv` brings everyone back (#243). One preview and one question; busy agents (working or blocked) refuse the whole shutdown unless `--force`. Agents are this ville's only by recorded pane, never by herdr name, so pre-existing agents with a configured name are kept. herdr itself closes only when everything in it is this ville's (or the pane running the command); otherwise only the ville's tabs and panes close and the reason is shown. The result is kept in `.tomville/last-down.json`. `--office` is the old office-only default; `tmv down NAME` asks and refuses while busy; `--agents` stays as an alias.

## Agent colours and work categories (M20)

**Decision 2026-12-05 (Tom; reworks #117; issues #181, #182, #183).** The UI2 work (#115–#121) comes in as **options** beside today's office. Nothing changes unless it is turned on.

- **Statuses are not categories.** An agent's status is herdr's five values (`working`, `blocked`, `done`, `idle`, `unknown`), the same for every team shape; Tomville never invents one. A **work category** is the kind of work (planning, review, design…), and it belongs to the team. `idle` and `blocked` are never categories.
- **Categories are data, not code.** A fixed list in the code would stop users adding their own kinds of work, and every new team shape would need a code change. So each team shape has a built-in scheme file (`src/tomville/categories/lead.toml`). A pipeline's valid stage names are its categories (underscores allowed); invalid or reserved stage names are skipped and reported by doctor, so existing villes keep loading. Future shapes bring their own file. `[categories.NAME]` in `ville.toml` adds a category or changes a built-in one. This is the same pattern as the CLI profiles. `unknown` is the only name built into the code.
- **`core/models.py` stays unchanged.** An adapter (`core/categories.py`) wraps today's `Card` and `TimelineEvent` (`CategorizedCard`, `CategorizedEvent`) and the timeline store. Boards keep `category:` labels and the TASKS.md `category` column in a side table. Code that doesn't use categories never sees them.
- **Where a category comes from, first match wins:** the task, then the agent's default (`[agents.NAME] work_category`), then a guess from the scheme's words in the event text, then `unknown`. Never from agent names or status values; status-only events supply no guess text.
- **Off by default** (`work_categories = false`). Off means today's behaviour, and `events.jsonl` lines are unchanged. The log reader skips fields it doesn't know, so versions can share one log.
- **Agent colour is the existing `[pets.NAME] color`**, not a new key. Agents without one get a fixed palette colour by name, so it stays the same when the team order changes. The pet keeps its **status** colour; names and office board cards take the agent's colour.
- **Later, each an option needing Tom's go:** categories shown in the UI (#120), office rooms built from the category scheme instead of four fixed rooms (#115), and the workspace menu (#125).

## Docs app (M21)

Decided with Tom on 2026-12-04 (#126). Tom wants to work on docs without typing commands, flags or version tags:

- `tmv doc` with no subcommand, in a terminal, opens a menu-driven Textual app: **Places** (Team notes in `notes/`, Project docs in the repo; the place and its folder are always shown), **List**, **Open**, **New** (choose where to save), **Edit**, **History** with restore, **Conflicts**, **Search**, **Move/Rename**, **Delete** (recoverable).
- It lists only docs (`.md`), never code, and shows them formatted, not as raw Markdown. Editing uses a text area with a preview toggle.
- The subcommands (`list`, `read`, `new`, `edit`, …) stay unchanged: agents and scripts use them. The app calls the same `core/docs.py`, so version tags, 3-way merge, conflicts, the log and the notices (watch, office, secretary, Telegram) all apply to Tom's edits.
- Project docs follow the PR rule: the app saves Tom's edit as a draft in `.tomville/doc-drafts/`; the lead applies it on a branch and opens the PR. Nothing is written to `main`.
- Later: open the same app from the office.

## Run without herdr (M24)

Tom, 2026-12-13 (#250). Building on top of herdr was right for the first two days and for 1.0: Tomville got real terminals, sessions, agent detection and integrations for free. Now Tomville should run without herdr, in the near future.

- **herdr becomes one runtime, the way GitHub Issues is one board.** A runtime does what herdr does for Tomville today: workspaces, tabs and panes; starting an agent in a pane; sending it a prompt or keys; telling when a pane is back at its shell prompt; and reporting each agent's status. herdr's code moves behind that interface first, with no change in behaviour, so nothing breaks while the rest is built.
- **Agent status comes from Tomville's own hooks.** Tomville already installs hooks for every CLI that has them (M17). Those hooks report working, waiting for an answer, idle and done, without herdr's agent detection. A CLI without hooks shows `unknown` until a later task adds a fallback.
- **A second runtime proves it.** Which one is Tom's choice (open questions below): tmux, available on Linux, macOS, Termux and WSL; or a runtime built into Tomville, where Tomville runs each agent's terminal itself.
- **Nothing changes for existing villes.** herdr stays the default until the new runtime passes the full Check; then `tmv new` offers the choice.

## Later updates

Ideas saved for after the current plan. Not in any milestone yet.

- **Pets from online pixel-art sets.** For now pets are chosen normally (built-in cat, dog, sheep in emoji or ASCII). Later:
  - `tmv pets import cat.png --frames 4 --size 8x8 --name ginger`: cut a sprite sheet into frames, shrink it, save it as a block-pixel pet. Uses Pillow and the half-block trick (`▄`, top pixel as background colour, bottom as text colour: 2 pixels per cell), as in the Rich Pixels library.
  - Size is the catch: 16×16 pixels = 16 × 8 cells, too big for the ~128 × 24 office. So shrink to 8×8, or add a "big mode" office, or show full sprites in the web UI.
  - A community pet gallery (a GitHub repo of CC0 pets): `tmv pets install fox`.
  - Licence: ship only CC0 art inside the package. Candidates: OpenGameArt "Cat & Dog Free Sprites" (opengameart.org/node/48447), itch.io CC0 sets (zeenaz "Free Pixel Animation – Cat", rmazanek "Dog"). Avoid vscode-pets art: some came from paid packs.
- From the walkthrough, not yet decided: `tmv up` (start the whole team in herdr panes from settings), `tmv task assign 12 codex1`, a `P` key to prompt the selected pet from the office.

## Development setup

- Ubuntu 26.04 in Termux PRoot, aarch64; Python 3.14.4; herdr 0.9.5; Claude Code and Codex logged in; `gh` logged in as DuongAnh1201 over HTTPS.
- Work inside herdr, so agents show up in `herdr agent list` and can control each other. Outside herdr, `HERDR_ENV` is unset and the herdr integration can't report status.
- `uv` is not installed yet: `curl -LsSf https://astral.sh/uv/install.sh | sh`.
- Before CI work: the `gh` token lacks the `workflow` scope (`gh auth refresh -s workflow`), needed to push `.github/workflows/*`.

## Open questions

- Which pet and colour for each agent?
- Licence: MIT, or another?
- Which default for `check_seconds` feels right on the tablet: 30 or 60?
- Does Codex have a before-tool hook event (like Claude's `PreToolUse`) to log its direct `herdr agent prompt` calls?
- **M24, the second runtime:** tmux (smaller; already on Linux, macOS, Termux and WSL; agents keep running when you close the terminal) or a runtime built into Tomville (Tomville runs each agent's terminal itself; the most work, but no other program to install, and the way to native Windows)? Lead's recommendation: tmux first, built-in later.
- **M24, after the new runtime works:** keep herdr as a supported runtime (recommended), or drop it?
- **M24, the default for new villes** once the new runtime passes its Check: herdr, the new runtime, or whichever is installed?
- **M24, CLIs without hooks:** is `unknown` status enough, or should a fallback read the pane's output?
