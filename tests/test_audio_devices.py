import pytest

from slamdeck import audio


class FakeSD:
    """Two host APIs, like Windows: MME (default, short names) and WASAPI (full names)."""

    class default:
        hostapi = 0

    HOSTAPIS = [{"name": "MME", "default_output_device": 1, "default_input_device": 0},
                {"name": "Windows WASAPI", "default_output_device": 4, "default_input_device": 3}]
    DEVICES = [
        {"name": "Microphone (Realtek(R) Audio)", "hostapi": 0, "max_input_channels": 2, "max_output_channels": 0},
        {"name": "Speakers (Realtek(R) Audio)", "hostapi": 0, "max_input_channels": 0, "max_output_channels": 2},
        {"name": "CABLE Input (VB-Audio Virtual C", "hostapi": 0, "max_input_channels": 0, "max_output_channels": 2},
        {"name": "Microphone (Realtek(R) Audio)", "hostapi": 1, "max_input_channels": 2, "max_output_channels": 0},
        {"name": "Speakers (Realtek(R) Audio)", "hostapi": 1, "max_input_channels": 0, "max_output_channels": 2},
        {"name": "CABLE Input (VB-Audio Virtual Cable)", "hostapi": 1, "max_input_channels": 0, "max_output_channels": 2},
    ]

    def __init__(self, wasapi_fails=False):
        self.wasapi_fails = wasapi_fails
        self.opened = []

    def query_hostapis(self, index=None):
        return self.HOSTAPIS if index is None else self.HOSTAPIS[index]

    def query_devices(self, index=None, kind=None):
        return self.DEVICES if index is None else self.DEVICES[index]

    def WasapiSettings(self, auto_convert):
        return ("wasapi", auto_convert)

    def OutputStream(self, device, extra_settings, **kw):
        sd = self

        class S:
            def start(self):
                if sd.wasapi_fails and extra_settings:
                    raise RuntimeError("WASAPI said no")
                sd.opened.append(device)

        return S()


@pytest.fixture
def windows(monkeypatch):
    monkeypatch.setattr(audio.sys, "platform", "win32")
    audio.set_windows_api("wasapi")
    yield
    audio.set_windows_api("wasapi")


def test_match_name():
    names = ["Speakers (Realtek(R) Audio)", "CABLE Input (VB-Audio Virtual Cable)"]
    assert audio.match_name("CABLE Input (VB-Audio Virtual C", names) == names[1]  # MME -> WASAPI
    assert audio.match_name("CABLE Input (VB-Audio Virtual Cable)", ["CABLE Input (VB-Audio Virtual C"]) \
        == "CABLE Input (VB-Audio Virtual C"  # and back
    assert audio.match_name("Speakers", ["Speakers (A)", "Speakers (B)"]) is None  # ambiguous
    assert audio.match_name(None, names) is None


def test_wasapi_devices_and_default(windows):
    sd = FakeSD()
    assert [n for _, n in audio._devices(sd, "output")] == [
        "Speakers (Realtek(R) Audio)", "CABLE Input (VB-Audio Virtual Cable)"]
    assert audio.resolve_device(sd, None, "output") == 4  # WASAPI's default, not MME's
    assert audio.resolve_device(sd, "CABLE Input (VB-Audio Virtual C", "output") == 5
    assert audio._extra(sd) == ("wasapi", True)
    audio.set_windows_api("mme")
    assert audio.resolve_device(sd, None, "output") is None
    assert audio.resolve_device(sd, "CABLE Input (VB-Audio Virtual Cable)", "output") == 2
    assert audio._extra(sd) is None


def test_falls_back_to_mme(windows):
    sd = FakeSD(wasapi_fails=True)
    audio._open_stream(sd, sd.OutputStream, "CABLE Input (VB-Audio Virtual Cable)", "output")
    assert sd.opened == [2]


def test_not_windows_uses_default_api(monkeypatch):
    monkeypatch.setattr(audio.sys, "platform", "linux")
    sd = FakeSD()
    assert audio._apis_to_try(sd) == [0]
