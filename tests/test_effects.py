import numpy as np
import pytest

from slamdeck import effects
from slamdeck.media import SAMPLE_RATE, apply_fades, prepare_clip


def tone(seconds=1.0, hz=440.0, amp=0.5):
    t = np.arange(int(SAMPLE_RATE * seconds)) / SAMPLE_RATE
    mono = (amp * np.sin(2 * np.pi * hz * t)).astype(np.float32)
    return np.stack([mono, mono], axis=1)


def dominant_hz(clip):
    spec = np.abs(np.fft.rfft(clip[:, 0]))
    return np.fft.rfftfreq(len(clip), 1 / SAMPLE_RATE)[spec.argmax()]


def test_clean_drops_defaults_and_unknowns():
    assert effects.clean({"pitch": 0, "speed": 100, "echo": 30, "nope": 5}) == {"echo": 30.0}
    assert effects.clean({"pitch": 99}) == {"pitch": 12.0}
    assert effects.build_filter({}) is None


def test_atempo_chain_stays_in_range():
    for factor in (0.2, 0.5, 1.0, 1.7, 4.0, 7.5):
        parts = [float(p.split("=")[1]) for p in effects._atempo_chain(factor)]
        assert all(0.5 <= v <= 2.0 for v in parts)
        assert np.prod(parts) == pytest.approx(factor)
    assert effects._atempo_chain(1.0) == []


def test_no_effects_returns_same_array():
    clip = tone()
    assert effects.apply(clip, {}) is clip


def test_pitch_up_octave_keeps_length():
    out = effects.apply(tone(1.0, 440), {"pitch": 12})
    assert abs(dominant_hz(out) - 880) < 10
    assert abs(len(out) - SAMPLE_RATE) < SAMPLE_RATE * 0.05


def test_speed_double_halves_length_same_pitch():
    out = effects.apply(tone(1.0, 440), {"speed": 200})
    assert abs(len(out) - SAMPLE_RATE / 2) < SAMPLE_RATE * 0.05
    assert abs(dominant_hz(out) - 440) < 10


def test_echo_adds_tail():
    clip = tone(0.3)
    out = effects.apply(clip, {"echo": 80})
    assert len(out) > len(clip) + SAMPLE_RATE * 0.5


@pytest.mark.parametrize("fx", [{"bass": 12}, {"bitcrush": 60}, {"reverb": 50}, {"reverse": 1}])
def test_other_effects_run(fx):
    out = effects.apply(tone(0.5), fx)
    assert len(out) > 0 and np.isfinite(out).all()


def test_distortion_soft_clips():
    out = effects.distort(tone(amp=0.9), 100)
    assert np.abs(out).max() <= 1.0 + 1e-6
    assert np.abs(out).mean() > np.abs(tone(amp=0.9)).mean()  # squashed = denser


def test_fades():
    clip = np.ones((SAMPLE_RATE, 2), dtype=np.float32)
    out = apply_fades(clip, 0.5, 0.25)
    assert out[0, 0] == 0 and out[-1, 0] == 0
    assert out[SAMPLE_RATE // 2 + 10, 0] == 1.0
    assert out[int(SAMPLE_RATE * 0.25), 0] == pytest.approx(0.5, abs=0.01)


def test_prepare_clip_applies_everything():
    clip = prepare_clip(tone(2.0), 0.5, 1.5, fade_in=0.1, effects={"speed": 200})
    assert abs(len(clip) - SAMPLE_RATE / 2) < SAMPLE_RATE * 0.05
    assert clip[0, 0] == 0
