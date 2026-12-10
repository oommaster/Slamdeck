"""Global hotkeys (work while the app is in the background) using pynput.

A combo is stored as a string of key tokens joined by '+', modifiers first, e.g.
"ctrl+shift+a", "f5", "alt+kp_1", "ctrl+space". Combos are recorded with the same
listener that matches them, so whatever a key looks like on the current OS and keyboard
layout, recording and matching agree.
"""

from __future__ import annotations

import sys
import threading

from PySide6.QtCore import QObject, Signal

MODIFIERS = ("ctrl", "alt", "altgr", "shift", "cmd")

_DISPLAY = {
    "ctrl": "Ctrl", "alt": "Alt", "altgr": "AltGr", "shift": "Shift", "cmd": "Super",
    "plus": "+", "space": "Space", "enter": "Enter", "esc": "Esc", "tab": "Tab",
    "backspace": "Backspace", "delete": "Del", "insert": "Ins", "home": "Home",
    "end": "End", "page_up": "PgUp", "page_down": "PgDn", "up": "Up", "down": "Down",
    "left": "Left", "right": "Right",
    "kp_add": "Num+", "kp_sub": "Num-", "kp_mul": "Num*", "kp_div": "Num/",
    "kp_dec": "Num.", "kp_enter": "NumEnter", "kp_equal": "Num=",
}


def normalize_combo(tokens) -> str:
    """Canonical string for a set of tokens: modifiers in fixed order, then the rest sorted."""
    tokens = set(tokens)
    mods = [m for m in MODIFIERS if m in tokens]
    rest = sorted(tokens - set(MODIFIERS))
    return "+".join(mods + rest)


def split_combo(combo: str) -> frozenset[str]:
    return frozenset(t for t in combo.split("+") if t) if combo else frozenset()


def display_combo(combo: str) -> str:
    if not combo:
        return ""
    parts = []
    for t in combo.split("+"):
        if t in _DISPLAY:
            parts.append(_DISPLAY[t])
        elif len(t) == 1:
            parts.append(t.upper())
        elif t.startswith("kp_"):
            parts.append("Num" + t[3:])
        else:
            parts.append(t.capitalize())
    return "+".join(parts)


# X11 keypad keysyms -> token, so numpad keys stay distinct from the top-row digits.
_X11_KEYPAD = {0xFFB0 + i: f"kp_{i}" for i in range(10)}
_X11_KEYPAD.update({0xFFAA: "kp_mul", 0xFFAB: "kp_add", 0xFFAD: "kp_sub",
                    0xFFAE: "kp_dec", 0xFFAC: "kp_dec", 0xFFAF: "kp_div",
                    0xFF8D: "kp_enter", 0xFFBD: "kp_equal"})
# Windows virtual-key codes for the keypad.
_WIN_KEYPAD = {0x60 + i: f"kp_{i}" for i in range(10)}
_WIN_KEYPAD.update({0x6A: "kp_mul", 0x6B: "kp_add", 0x6D: "kp_sub",
                    0x6E: "kp_dec", 0x6F: "kp_div"})


def keypad_aware_listener(base, keycode_cls=None):
    """Wrap pynput's X11 listener so numpad keys stay distinct from the top row.

    pynput's X11 backend turns numpad 1 into a plain "1", and with NumLock off into
    the same End key as the real one. This looks at the physical key first: if its
    NumLock-on symbol is a keypad symbol, it is reported as that keypad key, which
    key_token() turns into "kp_1" etc. NumLock on or off gives the same result.
    """
    if not (hasattr(base, "_event_to_key") and hasattr(base, "_keycode_to_keysym")):
        return base  # not the X11 backend (e.g. uinput): leave it alone

    if keycode_cls is None:
        from pynput.keyboard import KeyCode as keycode_cls

    class KeypadListener(base):
        def _event_to_key(self, display, event):
            try:
                keysym = self._keycode_to_keysym(display, event.detail, 1)
                if keysym in _X11_KEYPAD:
                    return keycode_cls.from_vk(keysym)
            except Exception:
                pass
            return super()._event_to_key(display, event)

    return KeypadListener


def key_token(key) -> str | None:
    """Turn a pynput key event into a stable token string."""
    from pynput.keyboard import Key, KeyCode

    if isinstance(key, Key):
        name = key.name
        for mod in ("ctrl", "alt_gr", "alt", "shift", "cmd"):
            if name == mod or name.startswith(mod + "_"):
                return "altgr" if mod == "alt_gr" else mod
        return name
    if isinstance(key, KeyCode):
        vk = key.vk
        if vk is not None:
            if sys.platform == "win32":
                if vk in _WIN_KEYPAD:
                    return _WIN_KEYPAD[vk]
                # Letters and digits by virtual key: unaffected by Ctrl/Shift.
                if 0x30 <= vk <= 0x39 or 0x41 <= vk <= 0x5A:
                    return chr(vk).lower()
            elif vk in _X11_KEYPAD:
                return _X11_KEYPAD[vk]
        ch = key.char
        if ch:
            if len(ch) == 1 and ord(ch) < 32:  # Ctrl+letter control characters
                ch = chr(ord(ch) + 96)
            ch = ch.lower()
            return "plus" if ch == "+" else ch
        if vk is not None:
            return f"vk{vk}"
    return None


class HotkeyManager(QObject):
    """Listens to the keyboard system-wide and emits `triggered(binding_id)`.

    Signals are emitted from the listener thread; Qt queues them onto the UI thread.
    """

    triggered = Signal(str)
    captured = Signal(str)  # a combo recorded by begin_capture()
    capture_progress = Signal(str)  # keys held so far while recording

    def __init__(self, parent=None):
        super().__init__(parent)
        self._bindings: dict[frozenset[str], str] = {}
        self._pressed: set[str] = set()
        self._capturing = False
        self._capture_max: set[str] = set()
        self._lock = threading.Lock()
        self._listener = None
        self.error: str | None = None

    def start(self) -> bool:
        try:
            from pynput import keyboard

            listener_cls = keyboard.Listener
            if sys.platform.startswith("linux"):
                listener_cls = keypad_aware_listener(listener_cls)
            self._listener = listener_cls(on_press=self._on_press, on_release=self._on_release)
            self._listener.daemon = True
            self._listener.start()
            return True
        except Exception as exc:
            self.error = str(exc)
            self._listener = None
            return False

    def stop(self) -> None:
        if self._listener is not None:
            self._listener.stop()
            self._listener = None

    def set_bindings(self, bindings: dict[str, str]) -> None:
        """bindings: binding id -> combo string. Empty combos are ignored."""
        with self._lock:
            self._bindings = {split_combo(c): bid for bid, c in bindings.items() if c}

    def begin_capture(self) -> None:
        with self._lock:
            self._capturing = True
            self._capture_max = set()

    def cancel_capture(self) -> None:
        with self._lock:
            self._capturing = False

    # Listener callbacks (listener thread). Public so tests can drive them with tokens.
    def press_token(self, tok: str) -> None:
        fire = None
        with self._lock:
            repeat = tok in self._pressed
            self._pressed.add(tok)
            if self._capturing:
                self._capture_max |= self._pressed
                progress = normalize_combo(self._capture_max)
            elif not repeat:
                fire = self._bindings.get(frozenset(self._pressed))
        if self._capturing:
            self.capture_progress.emit(progress)
        elif fire is not None:
            self.triggered.emit(fire)

    def release_token(self, tok: str) -> None:
        done = None
        with self._lock:
            if tok in self._pressed:
                self._pressed.discard(tok)
            else:
                # Released under another name (e.g. "!" pressed, "1" released after Shift
                # went up): drop the non-modifier keys so nothing stays stuck down.
                self._pressed &= set(MODIFIERS)
            # A recording ends on the first release, unless only modifiers were held.
            if self._capturing and self._capture_max and not self._capture_max <= set(MODIFIERS):
                done = normalize_combo(self._capture_max)
                self._capturing = False
        if done is not None:
            self.captured.emit(done)

    def _on_press(self, key) -> None:
        tok = key_token(key)
        if tok:
            self.press_token(tok)

    def _on_release(self, key) -> None:
        tok = key_token(key)
        if tok:
            self.release_token(tok)
