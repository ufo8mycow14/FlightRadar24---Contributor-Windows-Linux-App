"""Transient screen-space bounds for one map layout pass."""
from __future__ import annotations

from collections.abc import Iterable, Iterator
from math import floor


Bounds = tuple[float, float, float, float]


class CollisionIndex:
    """Store each rectangle once and limit overlap tests to nearby cells."""

    def __init__(self, rectangles: Iterable[Bounds] = ()) -> None:
        self._cells: dict[tuple[int, int], list[Bounds]] = {}
        self._width = 0.0
        self._height = 0.0
        for rectangle in rectangles:
            self.append(rectangle)

    def append(self, rectangle: Bounds) -> None:
        left, top, right, bottom = rectangle
        self._width = max(self._width, right - left)
        self._height = max(self._height, bottom - top)
        key = floor(left / 96), floor(top / 64)
        self._cells.setdefault(key, []).append(rectangle)

    def nearby(self, left: float, top: float, right: float, bottom: float) -> Iterator[Bounds]:
        columns = range(floor((left - self._width) / 96), floor(right / 96) + 1)
        rows = range(floor((top - self._height) / 64), floor(bottom / 64) + 1)
        for column in columns:
            for row in rows:
                yield from self._cells.get((column, row), ())
