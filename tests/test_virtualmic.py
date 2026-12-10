import pytest

from slamdeck import virtualmic as vm

SOURCES = """Source #55
\tState: SUSPENDED
\tName: alsa_output.pci-0000_00_1f.3.analog-stereo.monitor
\tDescription: Monitor of Built-in Audio Analog Stereo
\tDriver: PipeWire
\tMonitor of Sink: alsa_output.pci-0000_00_1f.3.analog-stereo
Source #56
\tState: RUNNING
\tName: alsa_input.usb-Blue_Yeti-00.analog-stereo
\tDescription: Yeti Stereo Microphone Analog Stereo
\tDriver: PipeWire
\tMonitor of Sink: n/a
Source #90
\tState: RUNNING
\tName: slamdeck_mic
\tDescription: Slamdeck-Microphone
\tMonitor of Sink: n/a
"""

SINK_INPUTS = """Sink Input #101
\tDriver: PipeWire
\tProperties:
\t\tapplication.name = "Firefox"
\t\tapplication.process.id = "2222"
Sink Input #102
\tDriver: PipeWire
\tProperties:
\t\tapplication.name = "python3.11"
\t\tapplication.process.id = "4242"
Sink Input #103
\tProperties:
\t\tapplication.process.id = "42420"
"""


def test_parse_sources_skips_monitors_and_own():
    assert vm.parse_sources(SOURCES) == [
        ("alsa_input.usb-Blue_Yeti-00.analog-stereo", "Yeti Stereo Microphone Analog Stereo")
    ]


def test_parse_sink_inputs_for_pid():
    assert vm.parse_sink_inputs_for_pid(SINK_INPUTS, 4242) == [102]
    assert vm.parse_sink_inputs_for_pid(SINK_INPUTS, 1) == []


def test_parse_own_modules():
    text = ("7\tmodule-null-sink\tsink_name=other\n"
            "31\tmodule-null-sink\tsink_name=slamdeck_fx sink_properties=x\n"
            "34\tmodule-loopback\tsource=alsa_input.x sink=slamdeck_mix latency_msec=20\n")
    assert vm.parse_own_modules(text) == [31, 34]


class FakePactl:
    def __init__(self, fail_on=None):
        self.calls = []
        self.next_id = 100
        self.fail_on = fail_on

    def __call__(self, *args):
        self.calls.append(args)
        if args[:1] == ("get-default-source",):
            return "alsa_input.usb-Blue_Yeti-00.analog-stereo\n"
        if args[:1] == ("get-default-sink",):
            return "alsa_output.headphones\n"
        if args[:3] == ("list", "short", "modules"):
            return ""
        if args[0] == "load-module":
            if self.fail_on and args[1] == self.fail_on:
                raise vm.VirtualMicError("boom")
            self.next_id += 1
            return f"{self.next_id}\n"
        return ""


def test_setup_builds_graph(monkeypatch):
    fake = FakePactl()
    monkeypatch.setattr(vm, "_pactl", fake)
    mic = vm.VirtualMic()
    mic.setup("default", hear_sounds=True)
    loads = [c[1:] for c in fake.calls if c[0] == "load-module"]
    assert [l[0] for l in loads] == ["module-null-sink", "module-null-sink",
                                     "module-remap-source", "module-loopback",
                                     "module-loopback", "module-loopback"]
    assert ("source=alsa_input.usb-Blue_Yeti-00.analog-stereo", "sink=slamdeck_mix") == loads[4][1:3]
    assert ("source=slamdeck_fx.monitor", "sink=alsa_output.headphones") == loads[5][1:3]
    assert mic.modules == [101, 102, 103, 104, 105, 106]

    mic.teardown()
    unloads = [c[1] for c in fake.calls if c[0] == "unload-module"]
    assert unloads == ["106", "105", "104", "103", "102", "101"]
    assert not mic.active


def test_setup_without_mic_or_headphones(monkeypatch):
    fake = FakePactl()
    monkeypatch.setattr(vm, "_pactl", fake)
    mic = vm.VirtualMic()
    mic.setup(None, hear_sounds=False)
    assert len(mic.modules) == 4


def test_setup_failure_cleans_up(monkeypatch):
    fake = FakePactl(fail_on="module-remap-source")
    monkeypatch.setattr(vm, "_pactl", fake)
    mic = vm.VirtualMic()
    with pytest.raises(vm.VirtualMicError):
        mic.setup("default", hear_sounds=True)
    assert not mic.active
    assert sorted(c[1] for c in fake.calls if c[0] == "unload-module") == ["101", "102"]
