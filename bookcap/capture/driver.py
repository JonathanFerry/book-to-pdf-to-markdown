"""Reader-app driver interface used by the capture engine.

Two implementations: `macos.MacReaderDriver` (real app, real screenshots) and
`sim.SimReader` (deterministic simulator with fault injection, used by tests).
The engine never talks to the OS directly, so every failure mode can be
reproduced in tests with a virtual clock.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Protocol


class Clock:
    def now(self) -> float:
        return time.monotonic()

    def sleep(self, s: float) -> None:
        if s > 0:
            time.sleep(s)


@dataclass
class Context:
    app_running: bool
    frontmost: bool
    window_id: int | None
    window_title: str
    bounds: tuple[float, float, float, float] | None  # x, y, w, h (points)
    displays: str              # signature of the display configuration
    screen_locked: bool = False
    display_asleep: bool = False
    capture_allowed: bool = True   # False if the window opts out of capture (sharing state none)
    notes: list[str] = field(default_factory=list)


@dataclass
class Location:
    """Reader-provided position, e.g. 'Page 12 of 300'. `kind` says how much it
    can be trusted: 'page' (fixed pagination) or 'screen' (reflowable index)."""
    current: int
    total: int | None
    kind: str
    raw: str = ""


@dataclass
class Preflight:
    ok: bool
    problems: list[str]
    warnings: list[str]
    facts: dict


class ReaderDriver(Protocol):
    name: str
    clock: Clock
    content_crop: tuple[float, float, float, float] | None

    def preflight(self) -> Preflight: ...
    def context(self) -> Context: ...
    def ensure_focus(self) -> bool: ...
    def capture(self, path: Path) -> None: ...
    def press(self, direction: str) -> None: ...          # "next" | "prev": exactly one key event
    def location(self) -> Location | None: ...
    def restore_bounds(self, bounds: tuple[float, float, float, float]) -> bool: ...
