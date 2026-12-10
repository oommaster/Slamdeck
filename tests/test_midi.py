from types import SimpleNamespace as M

from slamdeck.midi import MidiListener, display_binding, message_binding


def test_message_binding():
    assert message_binding(M(type="note_on", note=60, velocity=100)) == "note:60"
    assert message_binding(M(type="note_on", note=60, velocity=0)) is None  # a release
    assert message_binding(M(type="note_off", note=60, velocity=0)) is None
    assert message_binding(M(type="control_change", control=21, value=127)) == "cc:21"
    assert message_binding(M(type="control_change", control=21, value=0)) is None
    assert message_binding(M(type="clock")) is None


def test_display_binding():
    assert display_binding("note:60") == "Note C4 (60)"
    assert display_binding("note:61") == "Note C#4 (61)"
    assert display_binding("cc:21") == "CC 21"
    assert display_binding("") == ""


def test_learn_then_trigger():
    lst = MidiListener()
    learned, fired = [], []
    lst.learned.connect(learned.append)
    lst.triggered.connect(fired.append)
    lst.learn()
    lst.handle(M(type="note_on", note=36, velocity=90))
    lst.handle(M(type="note_on", note=36, velocity=90))
    assert learned == ["note:36"] and fired == ["note:36"]
