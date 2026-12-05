Yes. The problem is that this panel is trying to be both a **summary** and a **full task board**. It shows every task, its title, agent, and status in one narrow column, so important information gets truncated:

```text
codex1 blo...
claude worki...
T7 · Draft release checklist · c...
```

Make this panel an **operational summary**, not a complete task list. The full details belong in Board mode.

## Recommended replacement

```text
┌ TASK SUMMARY ───────────────────┐
│ Total 7 · Active 4 · Blocked 1  │
│                                 │
│ TODO       2                    │
│ DOING      2                    │
│ REVIEW     2                    │
│ DONE       1                    │
│                                 │
│ NEEDS REVIEW                    │
│ T2  Review tests · claude       │
│                                 │
│ BLOCKED                         │
│ › T1  Add login form            │
│     codex1 · needs input        │
│                                 │
│ [Enter] Board · [↑↓] Select     │
└─────────────────────────────────┘
```

This answers the useful questions immediately:

- How many tasks exist?
- How many are active?
- Is anything blocked?
- What needs review next?
- Which task should the user inspect?

## Exact implementation rules

### 1. Do not list every task in Overview

Show:

- counts for `Todo`, `Doing`, `Review`, and `Done`;
- one blocked task, if present;
- one task needing review, if present;
- optionally one currently selected task.

Do not render all seven tasks in the narrow summary panel.

### 2. Separate title, agent, and status

Never render this:

```text
T1 · Add login form · codex1 blocked
```

Render this instead:

```text
T1  Add login form
    codex1 · BLOCKED
```

Rules:

- Task ID and title occupy the first line.
- Agent and status occupy the second line.
- Status is aligned consistently on the right or rendered as a second-line badge.
- Truncate only the title, never the status.
- Never truncate to unclear text such as `blo...` or `worki...`.

### 3. Give blocked tasks priority

If a task requires human action, show it at the top regardless of Board column:

```text
BLOCKED
› T1 Add login form
  codex1 · needs credentials
```

If it is merely blocked but retrying automatically:

```text
WAITING
T1 Add login form
codex1 · retry 2/3
```

Do not put every blocked task into a critical visual style.

### 4. Use status color, not full-line color

Use color only for meaningful state:

```text
TODO      cyan
DOING     cyan or blue
REVIEW    purple
DONE      muted gray
BLOCKED   magenta/red
```

Keep normal task titles white or light gray for readability. Color the task title only if the user is actively focusing or selecting it.

### 5. Remove the unlabeled blue bar

The blue bar at the bottom is unclear because it has no meaning or label.

Either remove it, or label it explicitly:

```text
Progress: 1 / 7 complete
```

or:

```text
Sprint completion: 14%
```

Do not show a progress bar if it is not tied to a defined metric.

### 6. Add clear interaction behavior

```text
↑ / ↓     Select visible priority item
Enter     Open Task Focus
b         Open full Board mode
/         Filter tasks
Esc       Clear selection
```

The selected item should have one clear visual treatment:

```text
› T1 Add login form
```

Do not use multiple competing indicators.

## Short instruction for another developer

```text
Replace the current Task Summary list with a compact operational summary.

The Overview panel must display:
1. Total task count, active task count, and blocked task count.
2. Status counts for Todo, Doing, Review, and Done.
3. One highest-priority blocked/actionable task.
4. One next review task.
5. A clear shortcut to full Board mode.

Do not list every task in the Overview summary.
Render task title on line one and agent/status on line two.
Never truncate agent status; truncate task title only.
Remove the unlabeled progress bar unless it has an explicit completion metric.
```

This will make the panel much easier to read while preserving Board mode for full task management.
