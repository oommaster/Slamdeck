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


class _FakeKeyCode:
    def __init__(self, vk=None, char=None):
        self.vk, self.char = vk, char

    @classmethod
    def from_vk(cls, vk):
        return cls(vk=vk)


class _FakeXorgListener:
    """Stands in for pynput's X11 listener: keycode 87 is numpad 1, 10 is the top-row 1."""

    # keycode -> keysyms at index 0 (NumLock off) and 1 (NumLock on)
    TABLE = {87: (0xFF9C, 0xFFB1), 10: (0x31, 0x21), 104: (0xFF8D, 0)}

    def _keycode_to_keysym(self, display, keycode, index):
        sym = self.TABLE[keycode][index]
        return sym or self.TABLE[keycode][0]

    def _event_to_key(self, display, event):
        return "pynput's own answer"


class _Event:
    def __init__(self, detail):
        self.detail = detail


def test_numpad_keys_are_not_top_row_digits():
    from slamdeck.hotkeys import _X11_KEYPAD, keypad_aware_listener

    listener = keypad_aware_listener(_FakeXorgListener, _FakeKeyCode)()
    numpad1 = listener._event_to_key(None, _Event(87))
    assert numpad1.vk == 0xFFB1
    assert listener._event_to_key(None, _Event(10)) == "pynput's own answer"
    assert listener._event_to_key(None, _Event(104)).vk == 0xFF8D  # keypad Enter
    # key_token() turns that keysym into its own token (it needs pynput, so check the table).
    assert _X11_KEYPAD[numpad1.vk] == "kp_1"


def test_keypad_display_names():
    assert display_combo("kp_1") == "Num1"
    assert display_combo("ctrl+kp_add") == "Ctrl+Num+"
    assert display_combo("kp_enter") == "NumEnter"


def test_non_x11_listener_left_alone():
    from slamdeck.hotkeys import keypad_aware_listener

    class Other:
        pass

    assert keypad_aware_listener(Other, _FakeKeyCode) is Other


class _FakeKey:
    ctrl, shift, alt, alt_gr, cmd, space, f5 = "CTRL", "SHIFT", "ALT", "ALTGR", "CMD", "SPACE", "F5"


class _FakeKC:
    @staticmethod
    def from_char(c):
        return ("char", c)

    @staticmethod
    def from_vk(v):
        return ("vk", v)


class _FakeKeyboard:
    Key = _FakeKey
    KeyCode = _FakeKC


class _FakeController:
    def __init__(self):
        self.log = []

    def press(self, k):
        self.log.append(("down", k))

    def release(self, k):
        self.log.append(("up", k))


def test_token_to_key():
    from slamdeck.hotkeys import token_to_key

    kb = _FakeKeyboard
    assert token_to_key("ctrl", kb) == "CTRL"
    assert token_to_key("v", kb) == ("char", "v")
    assert token_to_key("plus", kb) == ("char", "+")
    assert token_to_key("f5", kb) == "F5"
    assert token_to_key("vk65", kb) == ("vk", 65)
    assert token_to_key("kp_1", kb)[0] == "vk"
    with pytest.raises(ValueError):
        token_to_key("nonsense_key", kb)


def test_push_to_talk_holds_and_releases_after_delay(mgr):
    from slamdeck.hotkeys import PushToTalk

    ctl = _FakeController()
    ptt = PushToTalk(mgr, ctl, _FakeKeyboard)
    ptt.configure("shift+v", 0.3)
    ptt.update(True, 10.0)
    ptt.update(True, 10.1)
    assert ctl.log == [("down", "SHIFT"), ("down", ("char", "v"))] and ptt.held
    ptt.update(False, 10.2)
    assert ptt.held  # still inside the release delay
    ptt.update(False, 10.5)
    assert not ptt.held
    assert ctl.log[2:] == [("up", ("char", "v")), ("up", "SHIFT")]


def test_injected_keys_do_not_trigger_hotkeys(mgr):
    from slamdeck.hotkeys import PushToTalk

    mgr.set_bindings({"s1": "v", "s2": "b"})
    ptt = PushToTalk(mgr, _FakeController(), _FakeKeyboard)
    ptt.configure("v", 0)
    ptt.update(True, 1.0)
    mgr.press_token("v")  # the listener sees our own key press
    assert mgr.fired == []
    ptt.update(False, 2.0)
    mgr.release_token("v")  # ...and its release, which is swallowed once
    mgr.press_token("b")
    assert mgr.fired == ["s2"]
    mgr.release_token("b")
    mgr.press_token("v")  # a real press later works again
    assert mgr.fired == ["s2", "s1"]


def test_released_fires_when_a_combo_key_is_let_go(mgr):
    let_go = []
    mgr.released.connect(let_go.append)
    mgr.set_bindings({"s1": "ctrl+a"})
    mgr.press_token("ctrl")
    mgr.press_token("a")
    mgr.press_token("a")  # held: auto-repeat
    assert let_go == []
    mgr.release_token("ctrl")  # either key ends the hold
    assert let_go == ["s1"]
    mgr.release_token("a")
    assert let_go == ["s1"]  # only once
