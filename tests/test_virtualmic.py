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
Sink Input #104
\tDriver: PipeWire
\tClient: 77
\tSink: 9
\tProperties:
\t\tapplication.name = "PipeWire ALSA [python3.12]"
\t\tnode.name = "alsa_playback.python3.12"
"""

CLIENTS = """Client #76
\tProperties:
\t\tapplication.process.id = "2222"
Client #77
\tDriver: PipeWire
\tProperties:
\t\tpipewire.sec.pid = "4242"
\t\tapplication.process.id = "4242"
"""


def test_parse_sources_skips_monitors_and_own():
    assert vm.parse_sources(SOURCES) == [
        ("alsa_input.usb-Blue_Yeti-00.analog-stereo", "Yeti Stereo Microphone Analog Stereo")
    ]


def test_parse_sink_inputs_for_pid():
    assert vm.parse_sink_inputs_for_pid(SINK_INPUTS, 4242) == [(102, None)]
    assert vm.parse_sink_inputs_for_pid(SINK_INPUTS, 1) == []


def test_parse_sink_inputs_matches_on_client_pid():
    # PortAudio/ALSA streams on PipeWire carry the process id only on their client.
    clients = vm.parse_clients_for_pid(CLIENTS, 4242)
    assert clients == {77}
    assert vm.parse_sink_inputs_for_pid(SINK_INPUTS, 4242, clients) == [(102, None), (104, 9)]


def test_parse_sink_index():
    text = "53\talsa_output.x\tPipeWire\ts32le 2ch 48000Hz\tRUNNING\n9\tslamdeck_fx\tPipeWire\tfloat32le\tIDLE\n"
    assert vm.parse_sink_index(text, "slamdeck_fx") == 9
    assert vm.parse_sink_index(text, "nope") is None


def test_set_stream_target(monkeypatch):
    monkeypatch.setattr(vm, "_ORIGINAL_ENV", {"PIPEWIRE_NODE": None, "PULSE_SINK": "mine"})
    monkeypatch.delenv("PIPEWIRE_NODE", raising=False)
    monkeypatch.setenv("PULSE_SINK", "mine")
    vm.set_stream_target(vm.FX_SINK)
    assert vm.os.environ["PIPEWIRE_NODE"] == vm.os.environ["PULSE_SINK"] == "slamdeck_fx"
    vm.set_stream_target(None)
    assert "PIPEWIRE_NODE" not in vm.os.environ
    assert vm.os.environ["PULSE_SINK"] == "mine"


def test_parse_own_modules():
    text = ("7\tmodule-null-sink\tsink_name=other\n"
            "31\tmodule-null-sink\tsink_name=slamdeck_fx sink_properties=x\n"
            "34\tmodule-loopback\tsource=alsa_input.x sink=slamdeck_mix latency_msec=20\n")
    assert vm.parse_own_modules(text) == [31, 34]


class FakePactl:
    def __init__(self, fail_on=None, default_source="alsa_input.usb-Blue_Yeti-00.analog-stereo"):
        self.calls = []
        self.next_id = 100
        self.fail_on = fail_on
        self.default_source = default_source

    def __call__(self, *args):
        self.calls.append(args)
        if args[:1] == ("get-default-source",):
            return self.default_source + "\n"
        if args[:2] == ("list", "sources"):
            return SOURCES
        if args[:2] == ("list", "clients"):
            return CLIENTS
        if args[:2] == ("list", "sink-inputs"):
            return SINK_INPUTS
        if args[:3] == ("list", "short", "sinks"):
            return "9\tslamdeck_fx\tPipeWire\tfloat32le 2ch 48000Hz\tIDLE\n"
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


def test_setup_when_default_source_is_our_own_mic(monkeypatch):
    # e.g. the system remembered Slamdeck-Microphone as the default input
    fake = FakePactl(default_source="slamdeck_mic")
    monkeypatch.setattr(vm, "_pactl", fake)
    mic = vm.VirtualMic()
    mic.setup("default", hear_sounds=False)
    loads = [c[1:] for c in fake.calls if c[0] == "load-module"]
    assert ("source=alsa_input.usb-Blue_Yeti-00.analog-stereo", "sink=slamdeck_mix") == loads[4][1:3]


def test_route_own_streams_moves_only_streams_elsewhere(monkeypatch):
    fake = FakePactl()
    monkeypatch.setattr(vm, "_pactl", fake)
    monkeypatch.setattr(vm.os, "getpid", lambda: 4242)
    assert vm.VirtualMic().route_own_streams() == 2
    # 104 already plays into slamdeck_fx (sink 9); only 102 needs moving
    assert [c for c in fake.calls if c[0] == "move-sink-input"] == [("move-sink-input", "102", "slamdeck_fx")]


def test_parse_monitor_sources():
    assert vm.parse_monitor_sources(SOURCES) == [
        ("alsa_output.pci-0000_00_1f.3.analog-stereo.monitor",
         "Monitor of Built-in Audio Analog Stereo")
    ]


def test_hear_volume_sets_the_headphone_loopback(monkeypatch):
    fake = FakePactl()
    monkeypatch.setattr(vm, "_pactl", fake)
    mic = vm.VirtualMic()
    mic.setup("default", hear_sounds=True)
    assert mic.hear_module == 106
    inputs = "Sink Input #7\n\tOwner Module: 104\nSink Input #8\n\tOwner Module: 106\n"
    assert vm.parse_sink_input_for_module(inputs, 106) == 8
    assert vm.parse_sink_input_for_module(inputs, 99) is None
    monkeypatch.setattr(vm, "_pactl", lambda *a: (fake.calls.append(a), inputs)[1])
    mic.set_hear_volume(0.4)
    assert ("set-sink-input-volume", "8", "40%") in fake.calls
    mic.teardown()
    assert mic.hear_module is None


def test_hear_volume_without_headphones_does_nothing(monkeypatch):
    fake = FakePactl()
    monkeypatch.setattr(vm, "_pactl", fake)
    mic = vm.VirtualMic()
    mic.setup(None, hear_sounds=False)
    mic.set_hear_volume(0.5)
    assert not any(c[0] == "set-sink-input-volume" for c in fake.calls)


def test_setup_again_with_same_settings_keeps_the_devices(monkeypatch):
    fake = FakePactl()
    monkeypatch.setattr(vm, "_pactl", fake)
    mic = vm.VirtualMic()
    mic.setup("default", hear_sounds=True)
    built = len(fake.calls)
    mic.setup("default", hear_sounds=True)  # Options → OK with nothing changed
    assert len(fake.calls) == built
    mic.setup("default", hear_sounds=False)  # changed: rebuilt
    assert any(c[0] == "unload-module" for c in fake.calls[built:])
