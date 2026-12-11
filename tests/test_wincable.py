from slamdeck import wincable
from slamdeck.config import Settings

OUTS = ["Microsoft Sound Mapper - Output", "Speakers (Realtek(R) Audio)",
        "CABLE Input (VB-Audio Virtual C"]
INS = ["Microsoft Sound Mapper - Input", "Microphone (Realtek(R) Audio)",
       "CABLE Output (VB-Audio Virtual "]


def test_latest_pack():
    html = 'href="Download_CABLE/VBCABLE_Driver_Pack43.zip" x VBCABLE_Driver_Pack46.zip'
    assert wincable.latest_pack(html) == "VBCABLE_Driver_Pack46.zip"
    assert wincable.latest_pack("VBCABLE_Driver_Pack9.zip VBCABLE_Driver_Pack10.zip") \
        == "VBCABLE_Driver_Pack10.zip"
    assert wincable.latest_pack("nothing") == wincable.FALLBACK_PACK


def test_setup_name():
    assert wincable.setup_name("AMD64") == "VBCABLE_Setup_x64.exe"
    assert wincable.setup_name("ARM64") == "VBCABLE_Setup_x64.exe"
    assert wincable.setup_name("x86") == "VBCABLE_Setup.exe"


def test_installed():
    assert wincable.installed(OUTS)
    assert not wincable.installed(OUTS[:2])


def test_auto_configure_fresh():
    s = Settings()
    assert wincable.auto_configure(s, OUTS, INS, OUTS[1], INS[1])
    assert s.output_device == OUTS[2]
    assert s.monitor_device == OUTS[1]
    assert s.mic_passthrough_device == INS[1]
    assert not wincable.auto_configure(s, OUTS, INS, OUTS[1], INS[1])  # only once


def test_auto_configure_cable_became_default():
    s = Settings()
    wincable.auto_configure(s, OUTS, INS, OUTS[2], INS[2])
    assert s.monitor_device == OUTS[1]  # skips the cable and the sound mapper
    assert s.mic_passthrough_device is None  # never loop the cable into itself


def test_auto_configure_leaves_own_choice():
    s = Settings(output_device="Headphones")
    assert wincable.auto_configure(s, OUTS, INS, OUTS[1], INS[1])
    assert s.output_device == "Headphones" and s.cable_configured
    assert not wincable.auto_configure(Settings(), OUTS[:2], INS, OUTS[1], INS[1])


def test_installed_on_any_audio_system():
    assert wincable.installed(["Speakers", "CABLE In 16 Ch (VB-Audio Virtual Cable)"])
