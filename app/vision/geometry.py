"""Kamera tahlili uchun geometriya (OpenCV'siz, test qilinadi)."""
from __future__ import annotations

Point = tuple[float, float]


def side(line: tuple[Point, Point], p: Point) -> float:
    """Nuqta chiziqning qaysi tomonida: >0 bir tomon, <0 boshqa tomon."""
    (x1, y1), (x2, y2) = line
    return (x2 - x1) * (p[1] - y1) - (y2 - y1) * (p[0] - x1)


def point_in_polygon(p: Point, poly: list[Point]) -> bool:
    x, y = p
    inside = False
    n = len(poly)
    j = n - 1
    for i in range(n):
        xi, yi = poly[i]
        xj, yj = poly[j]
        if (yi > y) != (yj > y) and x < (xj - xi) * (y - yi) / ((yj - yi) or 1e-9) + xi:
            inside = not inside
        j = i
    return inside


class LineCounter:
    """Chiziqni kesib o'tganlarni sanaydi (do'kon eshigi, darvoza).

    in_sign: chiziqning qaysi tomoniga o'tish "kirish" hisoblanadi (+1 yoki -1).
    """

    def __init__(self, line: tuple[Point, Point], in_sign: int = 1):
        self.line = line
        self.in_sign = in_sign
        self.last: dict[int, float] = {}
        self.counted: dict[int, str] = {}
        self.ins = 0
        self.outs = 0

    def update(self, track_id: int, p: Point) -> str | None:
        s = side(self.line, p)
        prev = self.last.get(track_id)
        self.last[track_id] = s
        if prev is None or prev == 0 or s == 0 or (prev > 0) == (s > 0):
            return None
        direction = "in" if (s > 0) == (self.in_sign > 0) else "out"
        # bir odam eshik oldida u yoq-bu yoqqa yursa ikki marta sanalmasin
        if self.counted.get(track_id) == direction:
            return None
        self.counted[track_id] = direction
        if direction == "in":
            self.ins += 1
        else:
            self.outs += 1
        return direction


class ZoneTimer:
    """Zonada odam bor-yo'qligini kuzatadi (ish stoli, ombor)."""

    def __init__(self, absent_after_sec: float, present_after_sec: float = 10):
        self.absent_after = absent_after_sec
        self.present_after = present_after_sec
        self.last_seen: float | None = None
        self.first_seen_streak: float | None = None
        self.state = "unknown"  # present | absent | unknown
        self.absent_since: float | None = None

    def update(self, occupied: bool, t: float) -> str | None:
        """Holat o'zgarsa 'absent' yoki 'present' qaytaradi."""
        if occupied:
            self.last_seen = t
            if self.first_seen_streak is None:
                self.first_seen_streak = t
            if self.state != "present" and t - self.first_seen_streak >= self.present_after:
                was_absent = self.state == "absent"
                self.state = "present"
                self.absent_since = None
                return "present" if was_absent else None
            return None
        self.first_seen_streak = None
        if self.last_seen is None:
            self.last_seen = t
        if self.state != "absent" and t - self.last_seen >= self.absent_after:
            self.state = "absent"
            self.absent_since = self.last_seen
            return "absent"
        return None


def in_time_range(hhmm: str, rng: str) -> bool:
    """'19:00-07:00' kabi tunni kesib o'tuvchi oraliqlarni ham qo'llaydi."""
    a, b = rng.split("-")
    if a <= b:
        return a <= hhmm < b
    return hhmm >= a or hhmm < b
