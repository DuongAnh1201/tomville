"""Lead + workers: the boss at the top with the board beside it, one named desk per
worker facing the boss, and the lounge, review zone and door along the bottom.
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


class LeadShape:
    name = "lead"

    def layout(self, width: int, height: int, lead: str | None, workers: list[str]) -> OfficeMap:
        if too_small(width, height):
            return too_small_map(width, height)
        if is_compact(width, height):
            return _compact(width, height, lead, workers)
        return best_fit(_full(width, height, lead, workers), lambda: _compact(width, height, lead, workers), workers)


def _full(width: int, height: int, lead: str | None, workers: list[str]) -> OfficeMap:
    """Four category rooms, with the lead's board and worker desks built in."""
    c = Canvas(width, height)
    c.walls()
    zones: dict[str, Rect] = {}
    desks: dict[str, Rect] = {}
    seats: dict[str, tuple[int, int]] = {}

    gap = 4
    room_w = (width - gap - 4) // 2
    room_h = (height - gap - 4) // 2
    left_x, right_x = 2, 2 + room_w + gap
    top_y, bottom_y = 1, 1 + room_h + gap
    rooms = {
        "planning": Rect(left_x, top_y, room_w, room_h),
        "dev_floor": Rect(right_x, top_y, width - right_x - 2, room_h),
        "review": Rect(left_x, bottom_y, room_w, height - bottom_y - 2),
        "library": Rect(right_x, bottom_y, width - right_x - 2, height - bottom_y - 2),
    }
    for key, title in (("planning", "PLANNING"), ("dev_floor", "DEV FLOOR"),
                       ("review", "REVIEW"), ("library", "LIBRARY")):
        room = rooms[key]
        c.box(room, title=title)
        zones[f"room:{key}"] = room

    # Keep the floor board and lead desk in Planning. BoardPanel remains the live
    # task board; this small board gives the room a focal point on the office floor.
    planning = rooms["planning"]
    board_w = max(8, min(30, planning.w - 12))
    board = Rect(planning.x + 2, planning.y + 1, board_w, 5)
    c.box(board, title="BOARD")
    c.text(board.x + 2, board.y + 2, "Todo   Doing  Review"[: board.w - 4])
    zones["board"] = board
    zones["board_cards"] = Rect(board.x + 1, board.y + 3, board.w - 2, board.h - 3)
    dev = rooms["dev_floor"]
    boss_w = min(BOSS_W, max(5, planning.w - board_w - 4))
    boss = Rect(planning.x + planning.w - boss_w - 2, planning.y + 3, boss_w, 2)
    c.box(boss, label="BOSS")
    zones["boss_desk"] = boss
    boss_name = lead or ""
    desks[boss_name] = boss
    seats[boss_name] = (boss.cx, boss.y - 1)
    c.put(boss.cx, boss.y - 2, WALL)
    zones["planning"] = Rect(planning.x + 2, planning.y + 6, planning.w - 4, max(1, planning.h - 8))
    zones["dev_floor"] = Rect(dev.x + 1, dev.y + 1, dev.w - 2, dev.h - 2)
    review_room = rooms["review"]
    # Include the central aisle as the room's entrance so handoffs reach Review
    # promptly, then settle inside the lower-left room.
    review_y = min(review_room.y + 1, boss.y + boss.h + 3)
    zones["review"] = Rect(review_room.x + 1, review_y, review_room.w - 2,
                           review_room.y + review_room.h - 1 - review_y)

    # Workers have a home desk on the dev floor. Category routing moves them to the
    # Planning, Review, and Library rooms without changing their identity or desk.
    n_desks = max(len(workers), MIN_DESKS)
    desk_w = max(5, min(MAX_DESK_W, (dev.w - 4) // min(4, n_desks)))
    desk_h = 2
    desk_gap = 0
    per_row = max(1, min(n_desks, (dev.w - 4 + desk_gap) // (desk_w + desk_gap)))
    names = workers + [""] * (n_desks - len(workers))
    for i, name in enumerate(names):
        row, col = divmod(i, per_row)
        in_row = min(per_row, n_desks - row * per_row)
        row_w = in_row * desk_w + (in_row - 1) * desk_gap
        x = dev.x + max(1, (dev.w - row_w) // 2) + col * (desk_w + desk_gap)
        y = dev.y + 3 + row * (desk_h + 2)
        if y + desk_h >= dev.y + dev.h - 1:
            break
        desk = Rect(x, y, desk_w, desk_h)
        c.box(desk, label=name)
        key = name or f"_{i}"
        desks[key] = desk
        seats[key] = (desk.cx, desk.y + desk.h)

    library = rooms["library"]
    zones["library"] = Rect(library.x + 1, library.y + 1, library.w - 2, library.h - 2)
    zones["lounge"] = zones["library"]
    zones["door"] = Rect(width - 1, height - 2, 1, 1)
    c.put(width - 1, height - 2, " ")
    c.text(library.x + 2, library.y + library.h - 2, "EXIT →")
    return OfficeMap(width, height, c.rows(), zones, desks, seats)

def _compact(width: int, height: int, lead: str | None, workers: list[str]) -> OfficeMap:
    """Small screens: name tags instead of boxed desks, no board."""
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


__all__ = ["LeadShape", "MIN_DESKS", "MIN_HEIGHT", "MIN_WIDTH"]
