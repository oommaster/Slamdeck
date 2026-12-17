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


def test_loop_wraps_and_toggles():
    m = Mixer()
    data = np.arange(10, dtype=np.float32).repeat(2).reshape(10, 2)
    assert m.play("a", data, loop=True, mode="overlap")
    out = m.render(25)
    assert np.allclose(out[10:20, 0], np.clip(np.arange(10), -1, 1))
    assert m.is_playing("a")  # still going after 2.5 loops
    assert m.play("a", data, loop=True, mode="overlap") is False  # second trigger stops it
    assert not m.is_playing("a")


def test_fade_out_ramps_then_stops():
    from slamdeck.media import SAMPLE_RATE

    m = Mixer()
    m.play("a", np.full((SAMPLE_RATE, 2), 0.5, dtype=np.float32))
    m.fade_out(0.01)  # 480 frames
    out = m.render(600)
    assert out[0, 0] == np.float32(0.5)
    assert out[240, 0] < 0.3 and out[479, 0] < 0.01
    assert np.all(out[480:] == 0)
    assert not m.is_playing("a")


def test_fade_out_one_sound_only():
    m = Mixer()
    m.play("a", clip(1000))
    m.play("b", clip(1000))
    m.fade_out(0.001, "a")
    m.render(100)
    assert m.playing_keys() == {"b"}


def test_mic_buffer_primes_drains_and_caps():
    from slamdeck.audio import MicBuffer

    buf = MicBuffer(target=100)
    buf.write(np.ones((50, 1), dtype=np.float32))
    assert np.all(buf.read(10) == 0)  # not enough cushion yet
    buf.write(np.ones((60, 1), dtype=np.float32))  # mono becomes stereo
    out = buf.read(10)
    assert out.shape == (10, 2) and np.all(out == 1)
    buf.write(np.ones((1000, 2), dtype=np.float32))
    assert buf.queued == 100  # too far ahead: trimmed back to the target


def test_mic_is_mixed_after_master():
    from slamdeck.audio import MicBuffer

    m = Mixer()
    m.master = 0.0
    m.mic = MicBuffer(target=10)
    m.mic.write(np.full((10, 2), 0.25, dtype=np.float32))
    assert np.allclose(m.render(10), 0.25)


class _FakeDefault:
    hostapi = 1


class _FakeSD:
    default = _FakeDefault()

    @staticmethod
    def query_devices():
        return [
            {"name": "Speakers", "hostapi": 0, "max_output_channels": 2, "max_input_channels": 0},
            {"name": "Speakers", "hostapi": 1, "max_output_channels": 2, "max_input_channels": 0},
            {"name": "Mic", "hostapi": 1, "max_output_channels": 0, "max_input_channels": 1},
        ]


def test_device_lookup_sticks_to_default_hostapi():
    import pytest

    from slamdeck.audio import _devices, resolve_device

    assert _devices(_FakeSD, "output") == [(1, "Speakers")]
    assert resolve_device(_FakeSD, "Speakers", "output") == 1
    assert resolve_device(_FakeSD, "Mic", "input") == 2
    assert resolve_device(_FakeSD, None, "output") is None
    with pytest.raises(ValueError):
        resolve_device(_FakeSD, "Gone", "output")


def test_level_scales_on_top_of_master():
    m = Mixer()
    m.master, m.level = 0.5, 0.5
    m.play("a", clip(value=0.4), mode="overlap")
    assert np.allclose(m.render(10), 0.1)


def test_headphone_level_applies_after_clipping():
    m = Mixer()
    m.level = 0.01
    m.play("a", clip(value=0.5), gain=50.0, mode="overlap")  # a sound at 5000%
    assert np.allclose(m.render(10), 0.01)  # 1% of full scale, not 25% (0.5*50*0.01)


def test_engine_set_monitor_skips_first_output():
    from slamdeck.audio import AudioEngine

    e = AudioEngine()
    main, phones = Mixer(), Mixer()
    e._outputs = [(main, None), (phones, None)]
    e._monitors = [phones]
    e.set_monitor(0.3)
    assert [m.level for m in e.mixers] == [1.0, 0.3]


class _Stream:
    opened = 0

    def __init__(self, device=None, **_kw):
        if device == "fail":
            raise OSError("busy")
        _Stream.opened += 1

    def start(self):
        pass

    def stop(self):
        pass

    def close(self):
        pass


def _fake_engine(monkeypatch):
    import sys
    import types

    from slamdeck import audio

    sd = types.SimpleNamespace(OutputStream=_Stream)
    monkeypatch.setitem(sys.modules, "sounddevice", sd)
    monkeypatch.setattr(audio, "resolve_device", lambda _sd, name, *_a: name)
    monkeypatch.setattr(audio, "_extra", lambda *_a: None)
    monkeypatch.setattr(audio, "_apis_to_try", lambda _sd: [None])
    return audio.AudioEngine()


def test_headphones_keep_their_volume_when_main_output_fails(monkeypatch):
    e = _fake_engine(monkeypatch)
    e.configure(["fail", "phones"], 8, 1.0, monitor=0.01)
    assert [m.level for m in e.mixers] == [0.01]  # not full volume
    e.set_monitor(0.5)
    assert e.mixers[0].level == 0.5


def test_same_devices_are_not_reopened(monkeypatch):
    e = _fake_engine(monkeypatch)
    _Stream.opened = 0
    e.configure(["cable", "phones"], 8, 1.0, monitor=0.2)
    e.configure(["cable", "phones"], 8, 0.7, monitor=0.4)  # just volumes changed
    assert _Stream.opened == 2
    assert [(m.master, m.level) for m in e.mixers] == [(0.7, 1.0), (0.7, 0.4)]
    e.configure(["cable", "other"], 8, 0.7, monitor=0.4)
    assert _Stream.opened == 4
