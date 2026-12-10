import os
import stat
import sys
import time
import wave

import numpy as np
import pytest

from slamdeck.media import SAMPLE_RATE, decode
from slamdeck.recorder import Recorder, Source, write_wav


def test_write_wav_roundtrip(tmp_path):
    t = np.arange(SAMPLE_RATE) / SAMPLE_RATE
    mono = (0.5 * np.sin(2 * np.pi * 440 * t)).astype(np.float32)
    data = np.stack([mono, -mono], axis=1)
    path = tmp_path / "x.wav"
    write_wav(path, data)
    with wave.open(str(path)) as w:
        assert (w.getnchannels(), w.getsampwidth(), w.getframerate()) == (2, 2, SAMPLE_RATE)
    back = decode(path)
    assert back.shape == data.shape
    assert np.allclose(back, data, atol=1e-3)


@pytest.mark.skipif(sys.platform == "win32", reason="parec is Linux-only")
def test_parec_backend_with_fake_parec(tmp_path, monkeypatch):
    """A stand-in 'parec' that streams 0.25-valued float32 stereo until killed."""
    fake = tmp_path / "parec"
    fake.write_text(
        f"#!{sys.executable}\n"
        "import sys, struct, time\n"
        "frame = struct.pack('<ff', 0.25, 0.25)\n"
        "while True:\n"
        "    sys.stdout.buffer.write(frame * 480); sys.stdout.buffer.flush(); time.sleep(0.01)\n"
    )
    fake.chmod(fake.stat().st_mode | stat.S_IEXEC)
    monkeypatch.setenv("PATH", f"{tmp_path}{os.pathsep}{os.environ['PATH']}")
    rec = Recorder()
    rec.start(Source("whatever", "Fake", "parec"))
    time.sleep(0.4)
    assert rec.recording and rec.peak == 0.25
    data = rec.stop()
    assert not rec.recording and rec.error is None
    assert data.shape[1] == 2 and len(data) > SAMPLE_RATE * 0.05
    assert np.all(data == 0.25)
