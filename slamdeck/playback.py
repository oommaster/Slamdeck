"""Playback helpers that don't touch audio devices: queue, cooldowns, random pick."""

from __future__ import annotations

import random


class SoundQueue:
    """Sounds played one after another.

    The window calls tick() regularly with the set of sounds playing; it returns the
    next sound id to play when the current one has finished, else None.
    """

    def __init__(self) -> None:
        self.items: list[str] = []
        self.running = False
        self.current: str | None = None
        self._started = False  # the current sound has been seen playing

    def add(self, sound_id: str) -> None:
        self.items.append(sound_id)

    def remove(self, index: int) -> None:
        if 0 <= index < len(self.items):
            del self.items[index]

    def clear(self) -> None:
        self.items.clear()

    def start(self) -> str | None:
        """Begin playing; returns the first sound to play (or None if empty)."""
        self.running = bool(self.items)
        return self._next()

    def stop(self) -> None:
        self.running = False
        self.current = None

    def _next(self) -> str | None:
        if not self.running or not self.items:
            self.stop()
            return None
        self.current = self.items.pop(0)
        self._started = False
        return self.current

    def tick(self, playing: set[str]) -> str | None:
        if not self.running or self.current is None:
            return None
        if self.current in playing:
            self._started = True
            return None
        if self._started:  # it was playing and has now finished
            return self._next()
        return None

    def skipped(self) -> str | None:
        """The current sound couldn't play (deleted, cooldown...): move on."""
        return self._next()


class Cooldowns:
    def __init__(self) -> None:
        self._last: dict[str, float] = {}

    def allow(self, sound_id: str, cooldown: float, now: float) -> bool:
        """True (and remember now) if the sound may play; False while cooling down."""
        last = self._last.get(sound_id)
        if cooldown > 0 and last is not None and now - last < cooldown:
            return False
        self._last[sound_id] = now
        return True

    def remaining(self, sound_id: str, cooldown: float, now: float) -> float:
        last = self._last.get(sound_id)
        return 0.0 if last is None else max(cooldown - (now - last), 0.0)


def pick_random(ids: list[str], last: str | None = None, rng=random) -> str | None:
    """A random id, avoiding repeating `last` when there's a choice."""
    choices = [i for i in ids if i != last] or list(ids)
    return rng.choice(choices) if choices else None
