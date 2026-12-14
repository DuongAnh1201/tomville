# Changelog

## 1.1.0 (2026-12-13)

**Manage your team after `tmv new`.** Add, remove and reassign agents with one command each, instead of editing the ville by hand, or take Tomville out of a project. `tmv down` now closes the team and herdr, and plain `tmv` in a normal terminal brings everyone back. Tomville is now Apache 2.0 licensed. Tested with herdr 0.9.5, Python 3.11 and 3.13, on macOS and Ubuntu.

### 👥 Team commands

- **`tmv agent add [NAME]`** adds a teammate. It asks the same questions as `tmv new` (kind, model, place, role, pet, colour; the email for a secretary). It saves the ville, creates the GitHub `agent:NAME` label, installs hooks when the kind is new, and offers to start just that agent. Your existing settings and hand-written rules stay as they are. For scripts: `tmv agent add w3 --kind codex --place worktree --yes --no-start` (#234).
- **`tmv agent list`** shows each agent's kind, model, role, place and live status (`unknown` when herdr can't be reached); `--json` too. It only reports agents in this ville's own panes, never same-named agents of another project (#234).
- **A Team table in `AGENTS.md`.** The generated block now lists every agent with its kind, model, role and folder, so every agent knows the team. `tmv setup` refreshes it (#234).
- **`tmv remove NAME`** takes an agent out of the team. It's refused while the agent has any job: open issues or PRs, working or waiting in herdr, uncommitted files or commits not on GitHub. The lead can't be removed until another agent is the lead. Only the lead or a person can run it. It asks first, stops the agent, removes its worktree, and keeps its branches, notes and history; the GitHub label stays unless you add `--delete-label` (#235).
- **`tmv role NAME lead|worker|secretary`** reassigns roles. Moving the lead role is for a person only, from a terminal, and is refused while either lead is busy; the old lead becomes a worker in its own worktree. The secretary role can be moved or dropped by a person or the lead. It updates the ville, the Team table, the secretary rules and Telegram routing, tells the agents concerned and offers to restart them; `tmv doctor` warns until they have restarted (#238).

- **`tmv team delete`** takes Tomville out of a project. Only a person can run it: from a terminal, outside every agent pane, after typing the ville name (`--yes` can't skip either). It's refused while any agent has a job in progress (doing or review issues, open PRs, busy agents, uncommitted or unpushed work); todo issues don't block it. It writes a private backup of `.tomville/` to `~/.config/tomville/backups/` first, then stops the team, removes the worker worktrees, deletes `.tomville/` and removes the generated rules and ignore entries. **`notes/` is never touched**, `/notes/timeline/` stays ignored, and code, git history, branches, user settings and GitHub issues stay. The edit history of the notes lives in `.tomville/` and is in the backup. Shared hooks stay while another ville uses them; `--delete-labels` also deletes the `agent:*` labels (#236).

### ▶️ Start from a normal terminal

- **Plain `tmv` outside herdr** asks "herdr isn't running. Start herdr and the team?" Yes starts herdr, opens a workspace for the project (or reuses this ville's), runs `tmv up` there and attaches you. `[team] autostart = "yes"` skips the question, `"no"` turns it off. Without herdr installed it asks nothing and prints how to install it. Agents start fresh: their work stays in files, branches and issues (#243).

### ⏹ Close everything with `tmv down`

- **`tmv down` now closes the whole team and herdr**, back to a normal terminal. It shows each agent with its status, the office and Telegram tabs, and whether herdr closes, then asks `Close the team and herdr? [y/N]` (`--yes` without a terminal). It stops workers, then the secretary, then the lead, and quits herdr last, but only when nothing else is open in it; otherwise it closes only this project's tabs and says what keeps herdr open. Settings, `AGENTS.md`, notes and worktrees are untouched, so the next plain `tmv` brings everyone back (#242).
- **Busy agents are refused.** If an agent is working or waiting for an answer, nothing is stopped; `--force` closes anyway. Statuses are checked again after you answer.
- **Only this project's agents.** Agents are matched by the pane Tomville recorded, never by name, so another project's agent with the same name is never stopped.
- **`tmv down --office`** closes only the office (the old default). **`tmv down NAME`** now asks first, refuses while the agent is busy, and says when an agent wasn't started by Tomville. `--agents` still works for scripts.
- **With herdr off,** `tmv remove` and moving the lead with `tmv role` still work: when herdr clearly isn't running, nobody can be busy (#242).

### 🩺 Doctor

- **`tmv doctor` warns about worker worktrees outside the project**, from before 1.0.0, with their branch and whether they have uncommitted changes, and how to remove them. The README lists every file Tomville writes outside the project (#198).

### License

- **Tomville is now licensed under the Apache License 2.0**, instead of MIT. It's still free for everyone, companies included. It adds a patent grant from contributors, makes clear that the "Tomville" name isn't licensed, and covers contributions. Versions 0.1.0 to 1.0.0 stay MIT. The original MIT notice is kept in the new `NOTICE` file, which copies of Tomville must keep (#232).

## 1.0.0 (2026-12-06)

The first stable release. Highlights:
- a new **Workspace office UI** you can switch to with one key;
- a **Docs app**;
- an **event timeline** with a Needs Attention panel;
- **profiles and hooks for every agent CLI** herdr can start;
- worker checkouts kept **inside the project**.

Today's office is still the default, and existing villes keep working after `tmv setup` (see *Upgrading* below). Tested with herdr 0.9.5, Python 3.11 and 3.13, on macOS, Ubuntu and Termux (Android).

### 🏢 Office: a new Workspace UI, as an option

- **Press `u` in the office** to choose **Classic** (today's office, the default) or **Workspace**. Use ← / → and Enter to switch, Esc to cancel. The switch happens at once, with the same agents, board, timeline and Needs Attention items, and the choice is remembered for the next start. For scripts, `tmv --ui workspace` and `tmv config set ui workspace` do the same (#202, #210).
- **The Workspace UI:**
  - a header (ville, project, branch, mode, connection, time) and a **menu** (`m`): Options, Office UI, Help, Quit;
  - Overview / Focus / Board modes (`1` / `2` / `3`);
  - panels for Needs Attention, Team Summary, Task Summary and Timeline, which you can resize by dragging or with `Alt+←/→`; in portrait the sidebar floats over the office;
  - task previews, a task filter (`/`), the full board (`b`) and an inspector card (`p` jumps to the agent's pane, `o` opens the link);
  - render stats (`d`).

  Based on IamDavidLe's work in #125, with thanks.
- **A four-room office** in the Workspace UI for lead teams: Planning (the board and the boss), Dev Floor (each worker's desk), Review, and Library (with the lounge and the door). A working agent goes to the room of its work: its work category when categories are on, otherwise its card's column. A pipeline keeps its stations and conveyor belt (#211).
- **Both UIs:**
  - **Faster and lighter.** A still office is not redrawn at all, which saves battery. Big terminals cap their redraws so keys stay quick (#202).
  - **The layout comes back after a pane resize** (#202).
  - **A blocked pet clears as soon as its agent resumes.** herdr's status updates (`state_change_seq`) are now applied in order, so a late, older "blocked" can no longer stick (#202).
- **Agent colours.** Each agent has one colour, set with `[pets.NAME] color = "#RRGGBB"`, used for its name over the pet, in the Team panel and on its board cards. Agents may share a colour; agents without one get distinct palette colours that stay the same across restarts. A blocked pet still shows red (#182).
- **The green-screen theme opens again** on Textual 8. Before, it crashed at start-up with `InvalidThemeError` (#206).

### 🕒 Event timeline and Needs Attention

- **Every event is recorded:** herdr statuses, board changes, messages and doc changes all go to `.tomville/events.jsonl`. The **Needs Attention** panel lists what needs a human, such as a blocked agent, most urgent and longest-waiting first. `↑`/`↓` and Enter jump to the task or the agent's pane. Items survive a restart and are resolved when the agent resumes (#113).
- **The log stays small.** `events.jsonl` keeps the last 7 days (`[timeline] keep_days`). The **full history** is kept as one read-only Markdown file per day in `notes/timeline/`, readable in the Docs app (`[timeline] markdown`, on by default). `tmv timeline export` writes older events into it without duplicates (#180).
- **Optional work categories** (off by default, `work_categories = true` to turn on). A category is the kind of work (planning, coding, review…), separate from herdr's statuses. There's a built-in list per team shape; a pipeline's stages are its categories. Add your own with `[categories.NAME]`, and set a default per agent with `[agents.NAME] work_category`. The timeline records them, and `tmv doctor` shows the scheme (#181).

### 📝 Docs app

- **`tmv doc` with no subcommand opens a Docs app** in the terminal. You choose a place (Team notes in `notes/`, or Project docs in the repo) and browse docs, read them formatted, and create or edit them with safe save. When an agent changed the same part, a clash screen opens (#126, #127, #130).
- **History**, restore, and conflict resolving (#131). **Search, Move/Rename, and recoverable Delete** (#128, #132). A shortcut legend on `?` (#146).
- **Project-doc drafts.** Editing a Project doc (such as `README.md`) saves a draft and never writes to `main`; the lead turns it into a branch and PR. New commands: `tmv doc drafts` and `tmv doc draft save / show / drop / apply` (#129).
- New CLI commands: `tmv doc search`, `tmv doc move` and `tmv doc delete` (restore with `tmv doc revert`) (#128).

### 🤖 Every agent CLI herdr can start

- **CLI profiles.** What's specific to each CLI is no longer in the code. It lives in a built-in profile file per kind: how to start it, its model flag, its hooks and how to quit it. There are files for all 11 kinds herdr knows: Claude, Codex, Gemini, Cursor, opencode, Copilot, pi, amp, Grok, Qwen and Kimi (#158, #163).
  - Claude and Codex are fully supported and live-checked.
  - The other nine have their documented basics only, with no hooks or phone approvals yet. `tmv setup` and `tmv up` print what each one is missing.
- **`tmv clis`** lists the profiles; **`tmv clis show KIND`** shows one in full, where each value comes from and why a feature is missing (#164).
- **`tmv new` builds each agent's profile from your answers.** For every kind it asks for extra start options, and for kinds without a built-in file whether they take a model. The answers are saved in the ville; `tmv setup cli AGENT` asks again (#159, #171).
- **Hooks for every agent kind in the ville**, not only the lead's. For example, a Claude lead with Codex workers gets both hook files. Shared setup notes print once per kind (#149, #160, #167).
- **Phone approvals only where they're verified.** `tmv setup probe KIND` (lead only) records what a CLI's hooks really send and restores your hooks afterwards. Approvals on Telegram are enabled only for verified CLIs: Claude and Codex (#161).
- **Codex agents are isolated.** Each starts with `--no-daemon`, and the lead's session is pinned, so phone approvals and questions only ever go to the lead's own session (#155).

### 👥 Team and agents

- **`tmv` offers to start the team.** Before, after `tmv down` or a herdr restart, plain `tmv` opened an empty office. Now it asks `The team isn't running (…). Start it now with tmv up? [Y/n]`, or offers to start only the missing agents. Set `[team] autostart` to `ask` (default), `yes` or `no`. If you say no, Needs Attention shows "Team not running: run tmv up". Lead teams, inside herdr (#217).
- **Agents prompt each other only with `tmv send`.** A direct `herdr agent prompt` from an agent is refused with a pointer to `tmv send`, where the CLI's hooks support it. Each message is logged once (#188).
- **Worker checkouts live inside the project**, at `.tomville/worktrees/<agent>`:
  - for `place = "worktree"` workers and, new, for `place = "pane"` workers. Before, pane workers shared the lead's folder and branch;
  - an existing checkout of the branch is reused, never moved;
  - `tmv down` keeps them (#196).
- **One worktree per agent, for good.** A worker's start-up prompt names its checkout. It makes a new branch there for each issue and never creates worktrees elsewhere; the AGENTS.md rules say the same (#197).
- **A ville must live in a project.** Ville commands refuse your home folder ("~ is your home folder; run tmv inside a project") and folders that aren't git repositories. `tmv new` asks first, and `--not-git` allows it anyway. `--demo`, `config`, `clis` and `doctor` work anywhere (#197).
- **The secretary works with any agent kind**, not only Claude (#139).
- **One rulebook.** `AGENTS.md` holds every agent's rules; `CLAUDE.md` only imports it. Tomville's rules block is refreshed automatically, and now tells agents never to commit Tomville's local files (#142, #143, #150, #191).

### 🙈 Git-ignored by default

- **`tmv new` and `tmv setup` add a marked block to `.gitignore`:** `/.tomville/*` except `ville.toml`, plus `/notes/timeline/`. Running it again never duplicates the block, and your own lines are kept. `tmv doctor` warns when the block is missing; `--no-gitignore` opts out. `ville.toml` stays committable so a team can share its ville. Note that it can contain the secretary's email address (#190).

### Fixes

- `tmv up` no longer sends a pane worker into the lead's checkout (#196).
- Flaky tests fixed: the office redraw wait (#170) and the status-watch sleep patch (#187).
- The `tmv setup cli` hint prints after the agent setup steps (#171).

### Upgrading from 0.3.0

1. `uv tool install --upgrade tomville` (or `uv tool install --force tomville`).
2. In each project with a ville, run **`tmv setup`**. It adds the `.gitignore` block, installs hooks for every agent kind in the ville (the five Claude hooks from 0.3.0 are kept as one copy each), and refreshes the agent rules.
3. New settings are all optional:
   - `ui`: `classic` or `workspace`, or press `u`;
   - `[team] autostart`;
   - `[timeline] keep_days` and `markdown`;
   - `work_categories`, `[categories.NAME]` and `[agents.NAME] work_category`;
   - `[pets.NAME] color`.
4. Things that behave differently:
   - Agents can't use `herdr agent prompt` directly any more; they use `tmv send`.
   - New pane workers get their own checkout instead of the lead's folder.
   - `tmv` refuses to run in your home folder or outside a git repository.
   - Old worktrees beside the repo (`../<repo>-<agent>-<n>`) aren't moved. Remove them yourself once their branches are merged.

### Known limitations

- **Pipeline teams** draw in both UIs, but automatic setup (`tmv new` / `tmv up` / the start offer) builds only lead teams. Start a pipeline's agents yourself and set `[team] shape` and `stages` (#212). Telegram and the secretary are lead-only.
- **Other agent kinds:** the nine kinds besides Claude and Codex have no hooks or phone approvals yet, and none is live-checked.
- **Windows:** not supported natively (herdr runs on Linux and macOS). WSL2 should work but isn't checked yet (#199).
- **Workspace UI on small screens:** in a narrow, tall pane the sidebar covers part of the office (`t` hides it).
- **The green-screen theme** uses your terminal's own colours; a truly green look comes with the themes milestone (M13).

## 0.3.0 (2026-11-03)

### 📝 Shared Markdown docs

- **`tmv doc`**: agents and Tom read and write Markdown together. `list`, `read` (whole file or one section, with a version tag) and `new`; only `.md` files under `[docs] roots`, never outside the project (#94).
- `tmv doc edit`: lock + atomic write, 3-way merge of edits made at the same time, git-style conflict markers and `tmv doc resolve` (#95).
- Change log: `tmv doc log`, `diff`, `revert`; edits made outside tmv are logged as `tom (editor)` (#96).
- The team sees doc changes: `tmv watch` exits on them, the office shows them, the secretary's emails get a "Doc changes" part, and Telegram has `/doc read` and `/doc watch` (#97).
- Team notes in `notes/` of the main checkout are shared live by every worktree; project docs still go through branch and PR.

### Fixes

- `tmv up` starts pane agents again on herdr 0.9.5 (`pane split` needs `--direction`); later pane agents stack under the first. A herdr usage error now says the tmv and herdr versions don't match, and `tmv doctor` reports the herdr version and warns outside the tested range (#93, #104).
- `tmv setup` writes the agent rules to `AGENTS.md` only when `CLAUDE.md` imports `@AGENTS.md`, so Claude doesn't read them twice; the watch rule names `[board] watch = true` (#106).
- Tests no longer read the developer's own `.tomville/ville.toml` (#105).
- Also includes the 0.2.1 fixes below.

## 0.2.1 (2026-10-20, not published)

Merged but never tagged, so it was not uploaded to PyPI; these fixes ship in 0.3.0.

### Fixes

- The Telegram bot no longer stalls after running a while: taps are handled at once, acknowledged first and never lost. Network, herdr and lock waits now have time limits. `tmv telegram status` and `tmv doctor` show a heartbeat (#87, #88).
- The lead's end-of-turn questions reach Telegram even when the question isn't the last line, with the question lines in bold (#84, #86).

## 0.2.0 (2026-10-20)

### 📱 Telegram

- **Talk to your team from your phone.** Optional, one bot (so one chat) per ville: `tmv telegram setup`, or yes to the new last question of `tmv new`. Pair with a one-time code; only your private chat is answered (#58).
- Plain text goes to the lead, `/<agent>` to that agent; `/status`, `/board`, `/pending`, `/pause`, `/resume`, `/help`. Pings when an agent is blocked or a card is ready for review or done (#58).
- The lead's permission questions and choices arrive as buttons (allow once or deny; no answer in 10 minutes means no) (#78).
- Code and PR diffs are shown per file in IDE-style code blocks: `tmv reply --diff PR` (#72). Delivery and error fixes (#70).
- The secretary sends its summaries to the chat as well as by email (#59).
- The office shows the phone: a 📱 walks in from the door, replies and approvals appear as bubbles, and the Events panel logs them (#59).
- Safe by design: the token lives outside the project (mode 600), the bot has no shell, no server or open port is needed. Lead + workers team only for now.

### Also in this release

- The wall board in the office now shows the open cards under Todo, Doing and Review (#62).
- `tmv down` waits for slow agents to quit (#61).
- `tmv up` reports a running agent that is waiting on a question as running, not FAILED (#68, #69; thanks to @jay23606), and keeps blocked startups failed on repeated runs (#75).
- New opt-in `tmv watch`: waits for a GitHub issue or PR change for the lead (#74).
- Fixed a race in the event reader on Python 3.11 (#65).
- Secretary emails show what changed at every step, as plain text with bold and italic (#54, #56).

## 0.1.0 (2026-10-18)

First release, on PyPI as `tomville`:

- The office in the terminal: pets, desks, the board, movement and messages, in lead + workers and pipeline shapes.
- `tmv new` / `up` / `down` build and stop a team in herdr; `status`, `doctor`, `task`, `setup`, `send`.
- Tested on Ubuntu and macOS in CI; live use so far on Ubuntu in Termux PRoot.
