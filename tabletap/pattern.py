import time
from enum import Enum
from typing import Optional


class TapPattern(Enum):
    SINGLE = "single"
    DOUBLE = "double"
    TRIPLE = "triple"
    QUADRUPLE = "quadruple"


class TapEvent:
    __slots__ = ("pattern", "timestamp")

    def __init__(self, pattern: TapPattern, now=None):
        self.pattern = pattern
        self.timestamp = time.monotonic() if now is None else now

    def key(self) -> str:
        return self.pattern.value

    def __repr__(self):
        return f"TapEvent({self.pattern.value})"


class PatternDetector:
    def __init__(self, min_gap_ms: int = 100, rhythm_window_ms: int = 800):
        self.min_gap = min_gap_ms / 1000.0
        self.rhythm_window = rhythm_window_ms / 1000.0
        self._last_tap_time = float("-inf")
        self.reset()

    def feed(self, now=None):
        now = time.monotonic() if now is None else now
        if self._overflow:
            self._last_overflow_tap = now
            return
        if now - self._last_tap_time < self.min_gap:
            return
        self._last_tap_time = now
        self._tap_count += 1
        if self._tap_count > 4:
            self._overflow = True
            self._last_overflow_tap = now
            self._tap_count = 0
        elif self._tap_count == 1:
            self._first_tap_time = now

    def check_window_timeout(self, now=None) -> Optional[TapEvent]:
        now = time.monotonic() if now is None else now
        if self._overflow:
            if now - self._last_overflow_tap >= 0.45:
                self.reset()
            return None
        if (not self._tap_count or now - self._last_tap_time < 0.15
                or now - self._first_tap_time <= self.rhythm_window):
            return None
        pattern = (TapPattern.SINGLE, TapPattern.DOUBLE,
                   TapPattern.TRIPLE, TapPattern.QUADRUPLE)[self._tap_count - 1]
        self._tap_count = 0
        return TapEvent(pattern, now)

    def reset(self):
        self._overflow = False
        self._last_overflow_tap = float("-inf")
        self._tap_count = 0
        self._first_tap_time = 0.0


class DoubleTapDetector:
    def __init__(self, min_ms: int, max_ms: int):
        self.minimum = min_ms / 1000
        self.maximum = max_ms / 1000
        self.first = None
        self.blocked_until = float("-inf")

    def feed(self, now, onset=None):
        onset = now if onset is None else onset
        if now < self.blocked_until:
            # Require a quiet interval after a burst before starting a new pair.
            self.blocked_until = now + self.maximum
            return None
        if self.first is None or onset - self.first > self.maximum:
            self.first = onset
            return None
        if onset - self.first < self.minimum:
            return None
        self.first = None
        self.blocked_until = now + self.maximum
        return TapEvent(TapPattern.DOUBLE, now)

    def reset(self):
        self.first = None
