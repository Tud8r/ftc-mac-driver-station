"""
Practice timer: a countdown (2:00 by default) that works like a phone timer.
Start, pause, resume and reset it whenever you like. It never touches the robot or the OpMode;
it only beeps / rumbles the controller at 0:30 and 0:00.
"""

from __future__ import annotations

import array
import math
from dataclasses import dataclass

import pygame


@dataclass
class Countdown:
    duration: float = 120.0
    warn_at: float = 30.0                # cue when this many seconds are left
    finished: bool = False               # reached 0:00, waiting for reset / restart
    finished_at: float | None = None
    _end_at: float | None = None         # set while running
    _paused_left: float | None = None    # set while paused
    _warned: bool = False

    @property
    def running(self) -> bool:
        return self._end_at is not None

    @property
    def paused(self) -> bool:
        return self._paused_left is not None

    @property
    def idle(self) -> bool:
        return not (self.running or self.paused or self.finished)

    def remaining(self, now: float) -> float:
        if self._end_at is not None:
            return max(0.0, self._end_at - now)
        if self._paused_left is not None:
            return self._paused_left
        return 0.0 if self.finished else self.duration

    def start(self, now: float) -> str:
        """Start from the top, or resume if paused. Returns "start" or "resume"."""
        if self.running:
            return ""
        if self.paused:
            left, event = self._paused_left, "resume"
        else:
            left, event = self.duration, "start"
            self._warned = False
        self._paused_left = None
        self.finished = False
        self.finished_at = None
        self._end_at = now + left
        return event

    def pause(self, now: float) -> str:
        if not self.running:
            return ""
        self._paused_left = max(0.0, self._end_at - now)
        self._end_at = None
        return "pause"

    def toggle(self, now: float) -> str:
        """The one-button control: start / pause / resume."""
        return self.pause(now) if self.running else self.start(now)

    def reset(self) -> None:
        self._end_at = self._paused_left = self.finished_at = None
        self.finished = self._warned = False

    def update(self, now: float) -> list[str]:
        """Call every frame. Returns cue events: "warn" (0:30 left) and "expire" (0:00)."""
        if self._end_at is None:
            return []
        left = self._end_at - now
        if left <= 0:
            self._end_at = None
            self.finished = True
            self.finished_at = now
            return ["expire"]
        if left <= self.warn_at and not self._warned and self.duration > self.warn_at:
            self._warned = True
            return ["warn"]
        return []


def format_time(seconds: float) -> str:
    s = int(math.ceil(seconds))
    return f"{s // 60}:{s % 60:02d}"


class Beeper:
    """Short synthesized beeps; silently does nothing if there's no audio device."""

    def __init__(self):
        self.sounds = {}
        try:
            if not pygame.mixer.get_init():
                pygame.mixer.init(frequency=44100, size=-16, channels=1)
            freq, size, channels = pygame.mixer.get_init()
            if size != -16:
                return
            self.sounds = {
                "start": self._tone(freq, channels, [(880, 0.18)]),
                "warn": self._tone(freq, channels, [(988, 0.15), (0, 0.08), (988, 0.15)]),
                "expire": self._tone(freq, channels, [(440, 0.9)]),
            }
        except (pygame.error, TypeError, ValueError):
            self.sounds = {}

    @staticmethod
    def _tone(rate: int, channels: int, parts: list[tuple[float, float]]):
        samples = array.array("h")
        for hz, secs in parts:
            n = int(rate * secs)
            fade = max(1, int(rate * 0.01))
            for i in range(n):
                env = min(1.0, i / fade, (n - i) / fade)
                v = int(0.35 * 32767 * env * math.sin(2 * math.pi * hz * i / rate)) if hz else 0
                samples.extend([v] * channels)
        return pygame.mixer.Sound(buffer=samples.tobytes())

    def play(self, name: str) -> None:
        snd = self.sounds.get(name)
        if snd:
            snd.play()
