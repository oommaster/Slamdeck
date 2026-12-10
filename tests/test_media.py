import numpy as np

from slamdeck.media import SAMPLE_RATE, clamp_range, peaks, trim


def test_trim_seconds():
    data = np.zeros((SAMPLE_RATE * 3, 2), dtype=np.float32)
    assert len(trim(data, 1.0, 2.0)) == SAMPLE_RATE
    assert len(trim(data, 0.5, None)) == int(SAMPLE_RATE * 2.5)


def test_clamp_range():
    data = np.zeros((SAMPLE_RATE * 2, 2), dtype=np.float32)
    assert clamp_range(data, -1, 5) == (0.0, 2.0)
    assert clamp_range(data, 1.5, 1.0) == (1.0, 1.0)


def test_peaks():
    data = np.zeros((100, 2), dtype=np.float32)
    data[60, 1] = -0.8
    p = peaks(data, 10)
    assert p.shape == (10,)
    assert p[6] == np.float32(0.8) and p.sum() == np.float32(0.8)
    assert peaks(data[:0], 5).tolist() == [0.0] * 5


def test_fade_edges():
    from slamdeck.media import fade_edges

    clip = np.ones((SAMPLE_RATE, 2), dtype=np.float32)
    out = fade_edges(clip)
    assert out[0, 0] == 0.0 and out[-1, 1] == 0.0
    assert out[SAMPLE_RATE // 2, 0] == 1.0
    assert clip[0, 0] == 1.0  # original untouched
    assert len(fade_edges(clip[:3])) == 3  # tiny clips don't break
