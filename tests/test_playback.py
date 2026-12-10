import random

import numpy as np

from slamdeck.config import Library, Sound
from slamdeck.media import normalize
from slamdeck.playback import Cooldowns, SoundQueue, pick_random


def test_queue_plays_in_order():
    q = SoundQueue()
    for x in "abc":
        q.add(x)
    assert q.start() == "a"
    assert q.tick(set()) is None  # not started yet
    assert q.tick({"a"}) is None  # playing
    assert q.tick(set()) == "b"  # a finished
    assert q.tick({"b"}) is None
    assert q.tick(set()) == "c"
    q.tick({"c"})
    assert q.tick(set()) is None and not q.running  # done


def test_queue_stop_and_skip():
    q = SoundQueue()
    q.add("a")
    q.add("b")
    q.start()
    assert q.skipped() == "b"
    q.stop()
    assert q.tick(set()) is None
    assert SoundQueue().start() is None


def test_cooldowns():
    c = Cooldowns()
    assert c.allow("a", 5, 100.0)
    assert not c.allow("a", 5, 102.0)
    assert c.remaining("a", 5, 102.0) == 3.0
    assert c.allow("a", 5, 105.0)
    assert c.allow("b", 0, 1.0) and c.allow("b", 0, 1.0)  # no cooldown


def test_pick_random_avoids_repeat():
    rng = random.Random(1)
    assert all(pick_random(["a", "b"], "a", rng) == "b" for _ in range(20))
    assert pick_random(["a"], "a", rng) == "a"
    assert pick_random([], None, rng) is None


def test_normalize_evens_out_levels():
    t = np.linspace(0, 1, 48000, dtype=np.float32)
    quiet = np.stack([0.01 * np.sin(2 * np.pi * 440 * t)] * 2, axis=1)
    loud = np.stack([0.9 * np.sin(2 * np.pi * 440 * t)] * 2, axis=1)
    rms = lambda x: float(np.sqrt(np.mean(x ** 2)))  # noqa: E731
    nq, nl = normalize(quiet), normalize(loud)
    assert rms(nq) > rms(quiet) * 5  # boosted (capped at 8x)
    assert rms(nl) < rms(loud)  # turned down
    assert np.abs(nq).max() <= 0.99 + 1e-6
    silent = np.zeros((10, 2), dtype=np.float32)
    assert normalize(silent) is silent


def test_recent_and_favorites(tmp_path):
    lib = Library(root=tmp_path)
    a, b = Sound(name="a", file="a"), Sound(name="b", file="b", favorite=True)
    lib.sounds = [a, b]
    lib.add_recent(a.id)
    lib.add_recent(b.id)
    lib.add_recent(a.id)
    assert [s.name for s in lib.recent_sounds()] == ["a", "b"]
    assert lib.favorite_sounds() == [b]
    lib.save()
    assert Library.load(tmp_path).recent == [a.id, b.id]
