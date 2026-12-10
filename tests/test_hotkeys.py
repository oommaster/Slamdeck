import pytest

from slamdeck.hotkeys import HotkeyManager, display_combo, normalize_combo


def test_normalize_orders_modifiers_first():
    assert normalize_combo({"a", "shift", "ctrl"}) == "ctrl+shift+a"
    assert normalize_combo({"f5"}) == "f5"


def test_display():
    assert display_combo("ctrl+shift+a") == "Ctrl+Shift+A"
    assert display_combo("alt+kp_1") == "Alt+Num1"
    assert display_combo("") == ""


@pytest.fixture
def mgr():
    m = HotkeyManager()
    fired, captured = [], []
    m.triggered.connect(fired.append)
    m.captured.connect(captured.append)
    m.fired, m.got = fired, captured
    return m


def test_combo_fires_once_and_not_on_repeat(mgr):
    mgr.set_bindings({"s1": "ctrl+a", "s2": "a", "none": ""})
    mgr.press_token("ctrl")
    mgr.press_token("a")
    mgr.press_token("a")  # auto-repeat
    assert mgr.fired == ["s1"]
    mgr.release_token("a")
    mgr.release_token("ctrl")
    mgr.press_token("a")
    assert mgr.fired == ["s1", "s2"]


def test_extra_keys_do_not_fire(mgr):
    mgr.set_bindings({"s1": "ctrl+a"})
    for t in ("ctrl", "shift", "a"):
        mgr.press_token(t)
    assert mgr.fired == []


def test_capture_records_full_combo(mgr):
    mgr.set_bindings({"s1": "ctrl+a"})
    mgr.begin_capture()
    mgr.press_token("ctrl")
    mgr.release_token("ctrl")  # modifiers alone don't end the recording
    mgr.press_token("ctrl")
    mgr.press_token("a")  # would normally fire s1; must not while recording
    mgr.release_token("a")
    mgr.release_token("ctrl")
    assert mgr.got == ["ctrl+a"]
    assert mgr.fired == []


def test_stuck_key_is_cleared(mgr):
    mgr.set_bindings({"s1": "b"})
    mgr.press_token("shift")
    mgr.press_token("!")
    mgr.release_token("shift")
    mgr.release_token("1")  # same physical key, different name
    mgr.press_token("b")
    assert mgr.fired == ["s1"]
