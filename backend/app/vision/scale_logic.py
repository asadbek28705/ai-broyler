"""Tarozi ko'rsatkichini tahlil qilish (apparatsiz, test qilinadi)."""
from __future__ import annotations

import re
from collections import deque

_NUM = re.compile(r"([+-]?\s*\d+(?:[.,]\d+)?)")


def parse_weight(line: str, unit: str = "kg") -> float | None:
    """Tarozi indikatori satridan og'irlikni ajratadi: 'ST,GS,+0012450kg' -> 12450.0"""
    if not line:
        return None
    low = line.lower()
    m = None
    for m in _NUM.finditer(line):
        pass  # oxirgi son - odatda og'irlik
    if not m:
        return None
    val = float(m.group(1).replace(" ", "").replace(",", "."))
    if unit == "t" or re.search(r"\d\s*t\b", low):
        val *= 1000
    return val


class StableWeight:
    """Og'irlik `stable_sec` davomida `tolerance_kg` ichida tursa - bir marta 'barqaror' deb qaytaradi.
    Tarozi bo'shaguncha (min_kg dan pastga tushguncha) qayta qaytarmaydi."""

    def __init__(self, min_kg: float = 300, stable_sec: float = 3, tolerance_kg: float = 20):
        self.min_kg = min_kg
        self.stable_sec = stable_sec
        self.tol = tolerance_kg
        self.buf: deque[tuple[float, float]] = deque()
        self.latched = False
        self.current: float | None = None

    def update(self, t: float, kg: float) -> float | None:
        self.current = kg
        if kg < self.min_kg:
            self.buf.clear()
            self.latched = False
            return None
        self.buf.append((t, kg))
        while self.buf and t - self.buf[0][0] > self.stable_sec * 2:
            self.buf.popleft()
        if self.latched:
            return None
        window = [w for ts, w in self.buf if t - ts <= self.stable_sec]
        span = t - min(ts for ts, _ in self.buf)
        if span >= self.stable_sec and window and max(window) - min(window) <= self.tol:
            self.latched = True
            return round(sum(window) / len(window), 1)
        return None
