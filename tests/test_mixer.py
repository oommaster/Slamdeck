import numpy as np

from slamdeck.audio import Mixer


def clip(n=100, value=0.1):
    return np.full((n, 2), value, dtype=np.float32)


def test_overlap_stacks_voices():
    m = Mixer()
    m.play("a", clip(), mode="overlap")
    m.play("a", clip(), mode="overlap")
    out = m.render(10)
    assert np.allclose(out, 0.2)


def test_restart_replaces_voice_from_start():
    m = Mixer()
    m.play("a", np.arange(200, dtype=np.float32).reshape(100, 2) / 1000, mode="restart")
    m.render(50)
    assert m.position("a") > 0
    m.play("a", clip(), mode="restart")
    assert m.position("a") == 0
    assert np.allclose(m.render(10), 0.1)  # only one voice


def test_toggle_stops_when_playing():
    m = Mixer()
    assert m.play("a", clip(), mode="toggle") is True
    assert m.play("a", clip(), mode="toggle") is False
    assert not m.is_playing("a")
    assert m.play("a", clip(), mode="toggle") is True


def test_voices_end_and_are_removed():
    m = Mixer()
    m.play("a", clip(15))
    out = m.render(10)
    assert m.is_playing("a")
    out = m.render(10)
    assert np.allclose(out[:5], 0.1) and np.allclose(out[5:], 0.0)
    assert not m.is_playing("a")


def test_max_voices_drops_oldest():
    m = Mixer(max_voices=2)
    for key in "abc":
        m.play(key, clip())
    assert m.playing_keys() == {"b", "c"}


def test_master_volume_and_clipping():
    m = Mixer()
    m.master = 0.5
    m.play("a", clip(value=0.4))
    assert np.allclose(m.render(4), 0.2)
    m.master = 1.0
    m.play("b", clip(value=0.9))
    assert m.render(4).max() <= 1.0


def test_stop():
    m = Mixer()
    m.play("a", clip())
    m.play("b", clip())
    m.stop("a")
    assert m.playing_keys() == {"b"}
    m.stop()
    assert m.playing_keys() == set()
