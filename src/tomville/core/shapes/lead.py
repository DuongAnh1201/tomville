"""Lead + workers: Planning and Dev Floor above Review and Library.
The board and boss share Planning; workers have named desks in Dev Floor.
Designed by Tom (see idea.md, "Lead + workers layout").

Offices smaller than FULL_WIDTH × FULL_HEIGHT get a compact version: the desks are
one-row name tags, the board is left out, and the bottom zones are two rows high.
"""

from __future__ import annotations

from tomville.core.shapes.base import (
    MIN_HEIGHT,
    MIN_WIDTH,
    WALL,
    Canvas,
    OfficeMap,
    Rect,
    best_fit,
    bottom_zones,
    is_compact,
    tag,
    tag_widths,
    too_small,
    too_small_map,
)

DESK_W, DESK_H = 10, 3
BOSS_W, BOSS_H = 12, 3
DESK_GAP = 4
MIN_DESKS = 3  # always show a few desks, so empty ones wait for new workers
MAX_DESK_W, MAX_GAP = 16, 16  # on big screens the desks grow and spread, up to here

TAG_GAP = 2
TAG_PITCH = 3  # a tag row, its seat row and one free row
ROOM_GAP = 2
ROOM_FULL_WIDTH = 56
ROOM_FULL_HEIGHT = 22
MAX_WIDE_ROOM_WIDTH = 72
MAX_TOP_ROOM_HEIGHT = 18
MAX_BOTTOM_ROOM_HEIGHT = 14


class LeadShape:
    name = "lead"

    def layout(self, width: int, height: int, lead: str | None, workers: list[str]) -> OfficeMap:
        if too_small(width, height):
            return too_small_map(width, height)
        if is_compact(width, height) or width < ROOM_FULL_WIDTH or height < ROOM_FULL_HEIGHT:
            return _compact(width, height, lead, workers)
        return best_fit(_full(width, height, lead, workers), lambda: _compact(width, height, lead, workers), workers)


def _full(width: int, height: int, lead: str | None, workers: list[str]) -> OfficeMap:
    """Four hard-edged rooms with category targets and named worker desks."""
    c = Canvas(width, height)
    c.walls()
    zones: dict[str, Rect] = {}
    desks: dict[str, Rect] = {}
    seats: dict[str, tuple[int, int]] = {}

    # Keep the office map's two-by-two room layout inside a one-cell wall margin.
    wide = width >= 160 and height >= 28
    room_w = (width - 6) // 2
    # Planning needs a boss plus a header, two bounded card rows and overflow.
    # Keep top rooms usable at the full-layout threshold without letting wide
    # terminals turn every room into an empty rectangle.
    room_h = max(11, height // 2 - 1)
    if wide:
        room_w = min(MAX_WIDE_ROOM_WIDTH, room_w)
        room_h = min(MAX_TOP_ROOM_HEIGHT, max(10, (height - 4) // 2))
        left_x = (width - (2 * room_w + ROOM_GAP)) // 2
        top_y = 1
    else:
        left_x, top_y = 2, 1
    right_x = left_x + room_w + ROOM_GAP
    bottom_y = top_y + room_h + ROOM_GAP
    right_room_w = room_w if wide else width - right_x - 2
    available_bottom_h = max(1, height - 1 - bottom_y)
    bottom_room_h = min(MAX_BOTTOM_ROOM_HEIGHT, available_bottom_h) if wide else available_bottom_h
    rooms = {
        "planning": Rect(left_x, top_y, room_w, room_h),
        "dev_floor": Rect(right_x, top_y, right_room_w, room_h),
        "review": Rect(left_x, bottom_y, room_w, bottom_room_h),
        "library": Rect(right_x, bottom_y, right_room_w, bottom_room_h),
    }
    for key, title in (("planning", "PLANNING"), ("dev_floor", "DEV FLOOR"),
                       ("review", "REVIEW"), ("library", "LIBRARY")):
        room = rooms[key]
        c.box(room, title=title)
        zones[f"room:{key}"] = room
    if wide:
        panel_w = min(44, left_x - 4)
        # Keep two clear inner rows below the side panels so every room can
        # still reach the door in the outer right wall.
        panel_h = max(8, height - 4)
        task_panel_w = min(44, width - (right_x + right_room_w + 4))
        task_panel_x = width - task_panel_w - 2
        if panel_w >= 18 and panel_h >= 8:
            summary_panel = Rect(2, top_y, panel_w, panel_h)
            c.box(summary_panel, title="TEAM SUMMARY")
            zones["summary_panel"] = summary_panel
        if task_panel_w >= 18 and panel_h >= 8:
            task_panel = Rect(task_panel_x, top_y, task_panel_w, panel_h)
            c.box(task_panel, title="TASK SUMMARY")
            zones["task_panel"] = task_panel
        for key, subtitle in (
            ("planning", "Task flow and coordination"),
            ("dev_floor", "Active agent work"),
            ("review", "Changes ready for review"),
            ("library", "Research and project docs"),
        ):
            room = rooms[key]
            c.text(room.x + 2, room.y + 1, subtitle[:room.w - 4])

    # The fixed-width mini-board spans Planning below the boss. Its three columns
    # stay equal even when there are no cards in one or more of them.
    planning = rooms["planning"]
    boss_w = max(6, min(BOSS_W, planning.w - 4))
    board_w = min(30, planning.w - 2)
    board_h = 7 if wide else 6
    side_by_side = planning.w >= board_w + boss_w + 5
    if side_by_side:
        board = Rect(planning.x + 1, planning.y + (2 if wide else 1), board_w, board_h)
        boss = Rect(board.x + board.w + 2, planning.y + 3, boss_w, min(BOSS_H, planning.h - 4))
    else:
        boss = Rect(planning.x + (planning.w - boss_w) // 2, planning.y + 2,
                    boss_w, min(BOSS_H, planning.h - 6))
        board = Rect(planning.x + (planning.w - board_w) // 2, boss.y + boss.h,
                     board_w, board_h)
    c.box(board, title="BOARD")
    zones["board"] = board
    zones["board_cards"] = Rect(board.x + 1, board.y + 2, board.w - 2, max(1, board.h - 3))

    c.box(boss, label="BOSS")
    zones["boss_desk"] = boss
    boss_name = lead or ""
    desks[boss_name] = boss
    seats[boss_name] = (boss.cx, boss.y - 1)
    # Keep a walkable Planning target beside the boss when the mini-board fills
    # the lower part of the room.
    if side_by_side:
        planning_y = board.y + board.h + 1
        planning_bottom = planning.y + planning.h - 1
        zones["planning"] = Rect(planning.x + 1, planning_y, planning.w - 2,
                                 max(1, planning_bottom - planning_y))
    else:
        planning_target_w = max(1, boss.x - planning.x - 2)
        zones["planning"] = Rect(planning.x + 1, boss.y, planning_target_w, boss.h)
    dev = rooms["dev_floor"]
    interior_y = dev.y + (3 if wide else 1)  # reserve the subtitle and live summary rows
    zones["dev_floor"] = Rect(dev.x + 1, interior_y, dev.w - 2,
                              max(1, dev.y + dev.h - 1 - interior_y))

    # Each worker has a permanent desk on Dev Floor. Category changes move the
    # pet to the named room target without losing its desk or identity.
    n_desks = max(len(workers), MIN_DESKS)
    desk_gap = 1
    desk_h = 2
    max_cols = min(4, n_desks)
    desk_w = max(5, min(12, (dev.w - 2 - (max_cols - 1) * desk_gap) // max_cols))
    per_row = max(1, min(max_cols, (dev.w - 2 + desk_gap) // (desk_w + desk_gap)))
    max_rows = max(1, (dev.h - 3) // (desk_h + 1))
    row_count = min(-(-n_desks // per_row), max_rows)
    desk_top = dev.y + 2 + max(0, (dev.h - 4 - row_count * (desk_h + 1)) // 2)
    names = workers + [""] * (n_desks - len(workers))
    for i, name in enumerate(names):
        row, col = divmod(i, per_row)
        if row >= row_count:
            break
        in_row = min(per_row, n_desks - row * per_row)
        gap = max(desk_gap, min(MAX_GAP, (dev.w - 2 - in_row * desk_w) // max(1, in_row - 1))) if in_row > 1 else 0
        row_w = in_row * desk_w + (in_row - 1) * gap
        x = dev.x + (dev.w - row_w) // 2 + col * (desk_w + gap)
        desk = Rect(x, desk_top + row * (desk_h + 1), desk_w, desk_h)
        c.box(desk, label=name)
        key = name or f"_{i}"
        desks[key] = desk
        seats[key] = (desk.cx, desk.y + desk.h)

    review = rooms["review"]
    review_y = review.y + (3 if wide else 1)
    zones["review"] = Rect(review.x + 1, review_y, review.w - 2,
                           max(1, review.y + review.h - 1 - review_y))

    library = rooms["library"]
    library_y = library.y + (3 if wide else 1)
    zones["library"] = Rect(library.x + 1, library_y, library.w - 2,
                            max(1, library.y + library.h - 5 - library_y))
    lounge_y = library.y + library.h - 3
    c.text(library.x + 2, lounge_y, "LOUNGE")
    zones["lounge"] = Rect(library.x + 1, lounge_y - 1, library.w - 2, 1)
    zones["door"] = Rect(width - 1, height - 2, 1, 1)
    c.put(width - 1, height - 2, " ")
    c.text(width - 7, height - 3, "DOOR")

    return OfficeMap(width, height, c.rows(), zones, desks, seats)

def _compact(width: int, height: int, lead: str | None, workers: list[str]) -> OfficeMap:
    """Compact readable rooms, falling back to tags only below their minimum size."""
    if width >= 30 and height >= 16:
        return _compact_rooms(width, height, lead, workers)
    c = Canvas(width, height)
    c.walls()
    zones: dict[str, Rect] = {}
    desks: dict[str, Rect] = {}
    seats: dict[str, tuple[int, int]] = {}
    bottom_zones(c, zones, compact=True)

    boss = Rect((width - 6) // 2, 2, 6, 1)
    tag(c, boss, "BOSS")
    zones["boss_desk"] = boss
    boss_name = lead or ""
    desks[boss_name] = boss
    seats[boss_name] = (boss.cx, boss.y - 1)

    # Tag rows below the boss, as many as fit above the walkway over the bottom zones.
    first_y, last_y = boss.y + 2, zones["lounge"].y - 3
    n_rows = (last_y - first_y) // TAG_PITCH + 1 if last_y >= first_y else 0
    room = width - 2
    n_desks = max(len(workers), MIN_DESKS)
    tw = tag_widths(workers, room, TAG_GAP)
    per_row = max(1, min(n_desks, (room + TAG_GAP) // (tw + TAG_GAP)))
    used_rows = max(0, min(n_rows, -(-n_desks // per_row)))
    top = first_y + ((last_y - first_y) - (used_rows - 1) * TAG_PITCH) // 2 if used_rows else first_y
    names = (workers + [""] * (n_desks - len(workers)))[: used_rows * per_row]
    for i, name in enumerate(names):
        row, col = divmod(i, per_row)
        in_row = min(per_row, len(names) - row * per_row)
        gap = max(1, min(6, (room - in_row * tw) // (in_row + 1)))
        x = (width - (in_row * tw + (in_row - 1) * gap)) // 2 + col * (tw + gap)
        desk = Rect(x, top + row * TAG_PITCH, tw, 1)
        tag(c, desk, name)
        key = name or f"_{i}"
        desks[key] = desk
        seats[key] = (desk.cx, desk.y + 1)

    return OfficeMap(width, height, c.rows(), zones, desks, seats)


def _compact_rooms(width: int, height: int, lead: str | None, workers: list[str]) -> OfficeMap:
    """Keep the room names and mini-board, with compact seats for each worker."""
    c = Canvas(width, height)
    c.walls()
    zones: dict[str, Rect] = {}
    desks: dict[str, Rect] = {}
    seats: dict[str, tuple[int, int]] = {}

    compact_w = min(width - 4, MAX_WIDE_ROOM_WIDTH)
    room_x = (width - compact_w) // 2
    planning_h = 8
    dev_h = min(6, max(3, height // 5))
    room_gap = 1 if height >= 17 else 0
    planning = Rect(room_x, 1, compact_w, planning_h)
    dev = Rect(room_x, planning.y + planning.h + room_gap, compact_w, dev_h)
    bottom_y = dev.y + dev.h + room_gap
    bottom_h = min(7, max(3, height - 1 - bottom_y))
    review_w = (compact_w - 1) // 2
    review = Rect(room_x, bottom_y, review_w, bottom_h)
    library = Rect(review.x + review.w + 1, bottom_y,
                   room_x + compact_w - (review.x + review.w + 1), bottom_h)
    rooms = {
        "planning": planning,
        "dev_floor": dev,
        "review": review,
        "library": library,
    }
    for key, title in (("planning", "PLANNING"), ("dev_floor", "DEV FLOOR"),
                       ("review", "REVIEW"), ("library", "LIBRARY")):
        room = rooms[key]
        c.box(room, title=title)
        zones[f"room:{key}"] = room

    board_w = min(30, max(1, planning.w - 4))
    board = Rect(planning.x + (planning.w - board_w) // 2, planning.y + 2,
                 board_w, 5)
    c.box(board, title="BOARD")
    zones["board"] = board
    zones["board_cards"] = Rect(board.x + 1, board.y + 2, board.w - 2, 2)

    lead_name = lead or ""
    lead_spot = (planning.x + 1, planning.y + 1)
    seats[lead_name] = lead_spot
    planning_target_w = max(1, board.x - planning.x - 2)
    zones["planning"] = Rect(planning.x + 1, planning.y + 1,
                             planning_target_w, max(1, planning.h - 2))
    zones["dev_floor"] = Rect(dev.x + 1, dev.y + 1, dev.w - 2, max(1, dev.h - 2))
    zones["review"] = Rect(review.x + 1, review.y + 1, review.w - 2, max(1, review.h - 2))
    zones["library"] = Rect(library.x + 1, library.y + 1, library.w - 2, max(1, library.h - 2))
    zones["lounge"] = zones["library"]
    dev_floor = zones["dev_floor"]
    worker_cols = max(1, dev_floor.w // 3)
    for index, name in enumerate(workers):
        seats[name] = (
            dev_floor.x + (index % worker_cols) * 3 + 1,
            dev_floor.y + (index // worker_cols) % dev_floor.h,
        )
    zones["door"] = Rect(width - 1, height - 2, 1, 1)
    c.put(width - 1, height - 2, " ")
    return OfficeMap(width, height, c.rows(), zones, desks, seats)


__all__ = ["LeadShape", "MIN_DESKS", "MIN_HEIGHT", "MIN_WIDTH"]
