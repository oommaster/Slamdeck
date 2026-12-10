import os
import stat
import sys
from pathlib import Path

import pytest

from slamdeck import tts

VOICES_OUT = """Pty Language       Age/Gender VoiceName          File                 Other Languages
 5  af              --/M      Afrikaans          gmw/af
 5  en-us           --/M      English_(America)  gmw/en-US
"""


def test_parse_espeak_languages():
    assert tts.parse_espeak_languages(VOICES_OUT) == [
        ("af", "Afrikaans"), ("en-us", "English (America)")]


def test_espeak_command_rate():
    cmd = tts.espeak_command("espeak-ng", "en-us+f3", 0, Path("/x.wav"))
    assert cmd[:3] == ["espeak-ng", "-v", "en-us+f3"] and cmd[4] == "175"
    assert "--stdin" in cmd  # the text goes through stdin, not the command line
    assert int(tts.espeak_command("e", "", 10, Path("o"))[4]) == 280


@pytest.mark.skipif(sys.platform == "win32", reason="uses a fake espeak-ng script")
def test_synthesize_with_fake_espeak(tmp_path, monkeypatch):
    fake = tmp_path / "espeak-ng"
    fake.write_text(
        f"#!{sys.executable}\n"
        "import sys, wave\n"
        "text = sys.stdin.read()\n"
        "out = sys.argv[sys.argv.index('-w') + 1]\n"
        "w = wave.open(out, 'wb'); w.setnchannels(1); w.setsampwidth(2); w.setframerate(22050)\n"
        "w.writeframes(b'\\x00\\x01' * len(text) * 100); w.close()\n"
    )
    fake.chmod(fake.stat().st_mode | stat.S_IEXEC)
    monkeypatch.setenv("PATH", str(tmp_path) + os.pathsep + os.environ["PATH"])
    monkeypatch.setattr(sys, "platform", "linux")
    out = tts.synthesize("hello; rm -rf / $(whoami)", "en-us", 0, tmp_path / "o.wav")
    assert out.stat().st_size > 44
    with pytest.raises(tts.TTSError):
        tts.synthesize("   ", "en-us", 0, tmp_path / "p.wav")
