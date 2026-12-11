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


def test_decode_cached_runs_ffmpeg_once(tmp_path, monkeypatch):
    import os

    from slamdeck import media

    src = tmp_path / "a.wav"
    src.write_bytes(b"x")
    calls = []

    def fake_decode(path):
        calls.append(path)
        return np.full((100, 2), 0.5, dtype=np.float32)

    monkeypatch.setattr(media, "decode", fake_decode)
    cache = tmp_path / "cache"
    a, key = media.decode_cached(src, cache)
    b, key2 = media.decode_cached(src, cache)
    assert len(calls) == 1 and key == key2
    assert a.shape == (100, 2) and np.allclose(a, 0.5, atol=1e-4) and np.array_equal(a, b)

    os.utime(src, ns=(1, 1))  # the file changed: decode again
    _, key3 = media.decode_cached(src, cache)
    assert len(calls) == 2 and key3 != key

    (cache / "junk.tmp").write_bytes(b"")
    assert media.prune_cache(cache, {key3}) == 2  # old entry + junk
    assert [f.stem for f in cache.iterdir()] == [key3]


def test_decode_cached_survives_broken_cache_file(tmp_path, monkeypatch):
    from slamdeck import media

    src = tmp_path / "a.wav"
    src.write_bytes(b"x")
    monkeypatch.setattr(media, "decode", lambda p: np.zeros((10, 2), dtype=np.float32))
    cache = tmp_path / "cache"
    cache.mkdir()
    (cache / f"{media.cache_key(src)}.npy").write_bytes(b"not numpy")
    data, _ = media.decode_cached(src, cache)
    assert data.shape == (10, 2)
