# Tomville Work Summary and Execution Plan

This plan is based on the latest screenshots and review notes. The goal is to make Tomville’s terminal workspace correct, responsive, readable, and safe to extend without causing conflicts between contributors.

Current state:

```text
Completed in this pass:
- Board cards use assigned-agent colors and fixed cell geometry for rendering and clicks; narrow overflow labels remain within bounds.
- Snapshot/event sequence ordering applies newer recovery state and keeps Attention/Timeline synchronized.
- Portrait sidebar overlays preserve the Office minimum size and hide resize handles while overlaid.
- Office summary boxes no longer duplicate the detailed sidebar summaries.
- Overview Task Summary shows one task per non-empty column plus a column-specific `+N more` action; full rows remain in Board mode.
- Menu/options/help/focus/stats responsiveness and idle rendering caps are covered by the app implementation.
- Required focused and full test suites pass; see Phase 6 results below.
```

## Active ownership — 2026-12-05

Working branch: `m20-ui2-presentation`. Existing uncommitted work predates this pass; preserve it and make focused edits only.

- **Damdir:** `src/tomville/tui/office.py`, `src/tomville/core/world.py`, Board and office-layout tests. Own Phases 1 and the Office-structure parts of 4–5.
- **Rohi:** `src/tomville/tui/app.py`, attention, snapshot, timeline, resize and interaction tests. Own Phases 2–3 and app/footer parts of 5.
- **Codex lead integration:** `src/tomville/core/models.py`, `src/tomville/core/events.py`, and `tests/test_events.py` carry herdr `state_change_seq` through snapshots and status events so Rohi can merge recovery statuses in the right order.
- **Codex lead:** integrate/review the isolated changes, keep this coordination record, and run the required validation in Phase 6 after both reports.
- **Protected:** `src/tomville/core/shapes/lead.py` is already modified and the boss-seat fix is reported as complete. Do not edit it unless a regression is demonstrated.

Each owner should append progress only to their own report section below Phase 6. Do not stage or commit files in this pass. Keep existing unrelated workspace files untouched.

---

# Phase 0 — Protect the existing work before editing

## Context

The branch has uncommitted work from multiple people. The main risk is not Git itself; it is two people editing the same file and accidentally overwriting each other’s logic.

## Required actions

Before anyone edits:

```bash
git status --short
git diff --name-only
git diff -- src/tomville/tui/app.py
git diff -- src/tomville/tui/office.py
git diff -- src/tomville/core/world.py
```

Update `update1.md` with ownership:

```md
## Active ownership

- Damdir
  - `src/tomville/tui/office.py`
  - `src/tomville/core/world.py`
  - Board and office-layout tests

- Rohi
  - `src/tomville/tui/app.py`
  - Attention, snapshots, FPS, portrait layout, overlay tests

- No active edits
  - `src/tomville/core/shapes/lead.py`
  - Boss-seat issue is already fixed; do not touch unless it regresses.
```

## Do not do

```text
- Do not stage .DS_Store.
- Do not stage .codex/, .tomville/, or PhatLocal/ unless intentionally required.
- Do not remove AGENTS.md unless deletion is intentional.
- Do not rewrite or format another person’s owned file.
- Do not commit all changed files with git add .
- Do not use git reset --hard or git checkout --.
```

---

# Phase 1 — Finish Board rendering

## Owner

Damdir

## Files

```text
src/tomville/tui/office.py
src/tomville/core/world.py
Board-related tests
Office-layout tests
```

## Main context

The Planning room contains a compact Board preview. It is not supposed to be a complete task manager; it should show enough information to understand work distribution without opening Board mode.

Current behavior is only partially correct:

```text
- Multiple cards appear: good.
- Overflow exists: good.
- Click mapping exists: good.
- Task titles still render white: wrong.
- Overflow label may clip at narrow width: wrong.
```

## Required implementation

### 1. Use card ownership color consistently

Every visible Board card must expose:

```python
task_id
title
column
assigned_agent
assigned_agent_color
click_rect
```

Render the Board row using the assigned agent color:

```text
T3 Write docs       → codex2 yellow
T1 Add login form   → codex1 cyan, or blocked warning treatment
T2 Review tests     → claude purple
```

For unassigned cards:

```text
T8 Unassigned task  → neutral gray
```

Do not color only the task ID while leaving the title white.

### 2. Prevent Board column overlap

Each Board column must have a fixed width.

```text
TODO        DOING       REVIEW
T3 Write…  T1 Add…     T2 Review…
T4 Add…    T5 Wire…    T6 Check…
+2 more
```

Rules:

```text
- Card text must stay inside its own column.
- Task title must truncate inside its own column.
- One card row may never continue into the next column.
- The Board border must never be crossed.
```

### 3. Fix narrow-width overflow

If `+N more` does not fit:

```text
Normal width:  +2 more
Narrow width:  +2
Very narrow:    2+
```

The overflow label must remain inside the Board bounds.

### 4. Keep click geometry identical to render geometry

The visual card rectangle and click target rectangle must come from the same Board-cell data.

```text
Click task card → open that task in Focus mode
Click +N more  → open Board mode filtered to that status column
Click empty area → do nothing
```

## Required tests

```text
- Three Board columns render without text overlap.
- Cards use assigned-agent colors.
- Unassigned cards use neutral color.
- Compact mode shows one card plus overflow.
- Normal mode shows two cards plus overflow.
- Wide mode shows three cards plus overflow.
- +N more remains visible at minimum width.
- Click target maps to the task actually displayed.
```

---

# Phase 2 — Complete blocked-state recovery behavior

## Owner

Rohi

## Files

```text
src/tomville/tui/app.py
Attention tests
Event/snapshot tests
Timeline tests
```

## Main context

The application correctly protects a newer live `blocked` event from an older snapshot. However, the current protection is too aggressive: it also ignores a valid newer recovery snapshot.

That creates a stuck state:

```text
Live event:
codex1 → blocked

Later valid snapshot:
codex1 → working

Current incorrect result:
codex1 remains blocked forever
```

## Required state model

Maintain per-agent normalized UI state:

```python
agent_state[name] = {
    "status": "working" | "blocked" | "idle",
    "sequence": int,
    "source": "event" | "snapshot",
    "updated_at": timestamp,
}
```

## Required merge rules

```text
If incoming snapshot is older than latest event:
- ignore snapshot.

If incoming snapshot is newer than latest event:
- apply snapshot.

If a recovery event is newer:
- apply recovery immediately.
```

Required sequence:

```text
Snapshot #10: codex1 working
Event #11: codex1 blocked
Snapshot #10 arrives late: ignore it
Snapshot #12: codex1 working: apply it
```

## Required recovery cleanup

When a newer state changes:

```text
blocked → working
blocked → idle
blocked → offline
```

the application must:

```text
1. Update the Team panel.
2. Update the Office sprite/status.
3. Remove related Attention item, if it exists.
4. Add recovery event to Timeline.
5. Refresh only affected regions.
```

Example Timeline record:

```text
22:31 codex1 recovered · working on T1
```

## Needs Attention rule

Do not create Attention items for every blocked state.

Create Needs Attention only when the user must act:

```text
- agent asks a question;
- permission approval is needed;
- credentials are missing;
- retry limit is exhausted;
- worktree is missing;
- agent crashed;
- merge conflict needs a decision;
- protected-branch action needs approval.
```

A normal blocked/retrying state belongs in Team and Timeline only:

```text
codex1 · blocked
retrying environment setup · attempt 2/3
```

## Required tests

```text
- stale snapshot cannot clear a newer blocked event;
- newer snapshot can clear blocked state;
- recovery removes related Attention item;
- recovery writes a Timeline event;
- generic blocked event does not automatically create Attention;
- actionable blocked event does create Attention.
```

---

# Phase 3 — Fix portrait layout and sidebar overlay behavior

## Owner

Rohi

## Files

```text
src/tomville/tui/app.py
Layout/resize tests
Overlay tests
```

## Main context

The full test suite still has two portrait-layout failures. These are application bugs, not environment-only failures.

The sidebar must never shrink the Office below a usable size.

## Required layout behavior

### Wide terminal

```text
Office          Sidebar
large area      fixed-width right rail
```

### Narrow terminal or portrait terminal

```text
Office remains usable
Sidebar becomes overlay
Resize handle disappears
Footer remains visible
```

## Required constraints

```text
Minimum Office width:  30 terminal columns
Minimum Office height: 10 terminal rows
Sidebar width:         24–36 terminal columns
Footer:                always visible
Header:                always visible
```

## Required overlay behavior

When sidebar overlay is active:

```text
- sidebar floats over the Office;
- Office does not shrink;
- resize handle is hidden;
- drag resizing is disabled;
- no horizontal layout space is reserved for the handle.
```

When the terminal returns to wide layout:

```text
- sidebar returns to split layout;
- Office returns to full calculated width;
- resize behavior returns if supported;
- no stale room geometry remains.
```

## Required tests

Test each at:

```text
80 × 24
100 × 30
140 × 40
237 × 64
```

Verify:

```text
- no clipped room title;
- no hidden footer;
- no Office below minimum size;
- overlay hides resize handle;
- closing overlay restores Office layout immediately;
- room map refreshes after resize.
```

---

# Phase 4 — Improve Overview information density

## Owner

Damdir for Office structure; Rohi only if sidebar behavior changes.

## Main context

The latest UI is visually stronger, but large terminals still contain oversized rooms and empty boxed space.

The Office canvas should show spatial status, not become a giant empty floor plan.

## Required changes

### 1. Cap room dimensions

Use maximum room sizes:

```text
Planning / Dev Floor:
max 72 columns × 18 rows

Review / Library:
max 72 columns × 14 rows
```

Extra space must become unboxed office background, not enlarged empty rooms.

### 2. Remove duplicate detailed information

Use this rule:

```text
Office canvas:
- room identity;
- sprites;
- compact Board;
- one-line room status.

Sidebar:
- detailed agent rows;
- task lists;
- Attention;
- Timeline.
```

Do not duplicate full Team Summary inside Office if the Agents sidebar already provides it.

Do not duplicate full Task Summary inside Office if the Board sidebar already provides it.

### 3. Use released space intentionally

Use any recovered space for one of:

```text
- compact Activity panel;
- selected-agent preview;
- selected-task preview;
- unobtrusive empty background.
```

Do not create a large bordered empty panel merely to fill the terminal.

---

# Phase 5 — Finish UI polish and interaction clarity

## Owner

Rohi for interaction/footer; Damdir for sprite placement.

## Required changes

### Agent labels

Fix all label collisions and abbreviations.

Placement order:

```text
1. right of sprite
2. above sprite
3. below sprite
4. left of sprite
5. short fallback label
```

Never render clipped text such as:

```text
C1
CODER…OR
```

unless the abbreviation is intentional and documented.

### Footer clarity

Separate mode and focus state:

```text
Mode: Overview · Focus: Office
1 Overview · 2 Focus · 3 Board · Tab Next panel
```

Do not make users guess whether `Focused: Office` refers to app mode or keyboard focus.

### Task Summary behavior

Overview Task Summary must not become a scrolling list.

```text
TODO · 2
T3 Write docs
+1 more

DOING · 2
T1 Add login form
+1 more
```

Clicking a task opens Focus mode. Clicking `+N more` opens Board mode.

---

# Phase 6 — Validation and test completion

## Required commands

```bash
PYTHONPATH="$PWD/src" uv run pytest tests/test_app.py
PYTHONPATH="$PWD/src" uv run pytest tests/test_office_sizes.py
PYTHONPATH="$PWD/src" uv run pytest
```

## Validation results — 2026-12-05 (after merging latest `main`)

All required commands passed:

```text
PYTHONPATH="$PWD/src" uv run pytest tests/test_app.py         48 passed
PYTHONPATH="$PWD/src" uv run pytest tests/test_office_sizes.py 38 passed
PYTHONPATH="$PWD/src" uv run pytest                          954 passed
git diff --check                                             passed
```

`uv run` required permission to read its existing package cache outside the workspace; the tests themselves completed successfully. No Unix socket failures or product test failures remain.

## Test classification

| Result | Action |
|---|---|
| Board failure | Fix Board implementation |
| Snapshot/Attention failure | Fix normalized state merge |
| Portrait layout failure | Fix app layout behavior |
| Boss-seat failure | Recheck lead layout; do not ignore |
| Unix socket failure inside sandbox only | Document as environment restriction |
| Unix socket test passing outside sandbox | Do not change product code for it |

## Definition of done

Do not commit or merge until:

```text
- Board titles use assigned-agent colors.
- Overflow never clips at minimum width.
- Board click targets match visible Board cards.
- Newer recovery snapshots clear blocked state.
- Attention and Timeline clean up after recovery.
- Generic blocked state does not automatically create Attention.
- Portrait-layout tests pass.
- Boss does not move when blocked.
- Full test suite passes except documented sandbox-only socket restriction.
- update1.md contains file ownership, test results, and known restrictions.
```

## Agent reports — append only to your own subsection

### Damdir

Status: completed Phase 1 and the owned Office/world portions of Phases 4–5.

- Files: `src/tomville/core/world.py`, `src/tomville/tui/office.py`, and `tests/test_wall_board.py` (plus the already-created owned `tests/test_lead_layout.py` from the preceding layout slice). `tests/test_office_sizes.py` was inspected but not changed in this pass.
- Completed: typed `BoardLayout`/`BoardCell` geometry is the shared source for fixed-width Board rendering and hit targets; assigned-agent color now covers the whole visible card row, while unassigned ID and title remain neutral; narrow overflow labels compact from `+N more` to `+N` then `N+`; compact/normal/wide limits remain 1/2/3 with overflow; overflow clicks pass their `Column` to Rohi's `open_board_column`; compact task preview remains bounded rather than a scrolling detailed list; existing collision-aware sprite-label placement order is retained.
- Tests written/updated: normal, compact, wide, fixed-column, task-hit, overflow-hit, assigned-title-color, unassigned-neutral, and minimum-width overflow cases in `tests/test_wall_board.py`; layout/lead-placement coverage is in `tests/test_lead_layout.py`.
- Tests not run in this pass, per lead instruction. Earlier focused runs before the updated brief recorded 11 passing board/lead tests; integration validation is now the lead's responsibility.
- Follow-up (latest Phase 4 direction): Office rendering now masks the lead-owned `summary_panel` and `task_panel` box glyphs as normal floor, emits no wide Task Summary overlay, and no longer treats either hidden zone as a label or movement obstacle. The sidebar is therefore the only detailed task view. No `lead.py` edit was needed.
- Correction: excluded both hidden panel rectangles from the initial wall-glyph masks as well as the later furniture pass, so their original `office.rows` borders cannot still block label placement or pathfinding.
- Follow-up outcome: the sidebar `+N more` interaction is implemented by Rohi under Phase 5 and covered in app interaction tests.

### Rohi

Status: completed assigned app/UI slice; no tests run in this pass per lead instruction.

- Files: `src/tomville/tui/app.py`, `tests/test_app.py`, and `tests/test_timeline.py`.
- Completed: normalized per-agent UI state now retains source ordering separately from its local update order. A snapshot at or behind the latest sequenced live event is ignored; a strictly newer `state_change_seq` snapshot updates Team/Office, emits the normal resumed Timeline record, and clears a linked actionable blocked item through the same Attention resolution path. Generic blocked events remain out of Needs Attention; only explicit user-action events and approval/login/merge-conflict types enter it. The Attention display/selection coverage remains in the owned timeline tests.
- Completed layout/interaction: portrait sidebars always float as overlays, so they never take Office rows; overlay and Board mode hide/disable all resize handles. Returning to a wide split restores the handle. Sidebar drag starts from the stored/default width rather than a stale laid-out region. The footer now separates `Mode:` and `Focus:` and gives the mode/Tab shortcuts on wide terminals. Existing `TEAM SUMMARY`, `TASK SUMMARY`, demo column display, Board-column callback, and performance work were retained.
- Tests written/updated: sequenced stale-snapshot versus newer-recovery coverage (including Team/Office/Attention/Timeline outcomes); portrait overlay/handle/footer and required 80x24, 100x30, 140x40, 237x64 size coverage; actionable-only Attention and recovery-resolution Timeline coverage.
- Remaining: if either a live status event or a following snapshot has no `state_change_seq`, the app deliberately retains event ownership because ordering cannot be proven. The new reader/model plumbing supplies the optional sequence when herdr provides it; integration validation should exercise real payloads and run the requested suite.
- Follow-up (Phase 5): `BoardOverflowTarget(column)` now maps every rendered Overview `+N more` row to `open_board_column(column)`, while a rendered card continues to open `FocusScreen`. Overview now limits each non-empty column to one visible card plus its overflow row (the full list is Board mode), and updates the existing keyboard summary selection from those visible cards. Added focused pointer coverage for card and overflow rows, bounded-summary coverage at 80x24/100x30/140x40/237x64, and an ordinary-width demo assertion that `TEAM SUMMARY` and `TASK SUMMARY` (with demo content) are visible together. Tests were not run per lead instruction.
- Follow-up (latest Phase 5 correction): replaced the temporary blocked/review-only Overview selection with the required compact per-column renderer. Each TODO/DOING/REVIEW/DONE section now always shows its matching count, one single-line clickable task when present, and a typed `+N more` target when more remain; Board mode retains the full multi-line rows. Updated the app tests for per-column content, task Focus action, column-filtered overflow action, filters, and bounded rows. Tests were not run per lead instruction.

### Codex integration

Status: complete. Carried optional herdr `state_change_seq` from snapshots and live status events into `Agent` and `AgentStatusChanged`; `tests/test_events.py` documents the sequence contract. Completed the per-column Task Summary preview and overflow action integration, reconciled the latest `main` category-scheme adapters with the UI's fixed work-category presentation, updated the app/category coverage, and ran all required Phase 6 commands successfully (954 full-suite tests). `git diff --check` is clean. Changes are committed and pushed on `m20-ui2-presentation` for PR #125.
