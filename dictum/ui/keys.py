"""Имена клавиш в Tk, конфиге и интерфейсе."""

MODIFIERS = {
    "Control_L": "ctrl_l", "Control_R": "ctrl_r",
    "Alt_L": "alt_l", "Alt_R": "alt_r",
    "Shift_L": "shift_l", "Shift_R": "shift_r",
    "Win_L": "cmd", "Win_R": "cmd_r",
    "Super_L": "cmd", "Super_R": "cmd_r",
}
KEYS = {
    **MODIFIERS,
    **{f"F{i}": f"f{i}" for i in range(1, 25)},
    "space": "space", "Caps_Lock": "caps_lock", "Tab": "tab",
    "Insert": "insert", "Pause": "pause", "Scroll_Lock": "scroll_lock",
}
LABELS = {
    "ctrl_l": "Левая Ctrl", "ctrl_r": "Правая Ctrl",
    "alt_l": "Левый Alt", "alt_r": "Правый Alt",
    "shift_l": "Левый Shift", "shift_r": "Правый Shift",
    "win_l": "Левая Win", "win_r": "Правая Win",
    "cmd": "Левая Win", "cmd_r": "Правая Win",
    "space": "Пробел", "caps_lock": "Caps Lock", "tab": "Tab",
    "insert": "Insert", "pause": "Pause", "scroll_lock": "Scroll Lock",
}

# Сколько миллисекунд между «левой Ctrl» и «правым Alt», чтобы считать это
# одним AltGr. Windows на многих раскладках присылает правый Alt именно так.
ALTGR_GAP_MS = 80.0


def display_name(spec):
    return " + ".join(LABELS.get(key, key.upper()) for key in spec.split("+"))


def is_altgr_pair(held, key, gap_ms):
    """Нажали правый Alt, а система прислала ещё и левую Ctrl.

    Windows и клавиатурные драйверы часто отдают правый Alt как AltGr: сначала
    KeyPress Control_L, через несколько миллисекунд Alt_R. Настоящее сочетание
    Ctrl+Alt так быстро не нажимается, поэтому такую пару показываем как один
    правый Alt — иначе в поле горячей клавиши появляется «Левый Ctrl + Правый
    Alt» и назначить правый Alt невозможно.
    """
    return (
        key == "alt_r"
        and len(held) == 1
        and held[0] == "ctrl_l"
        and 0.0 <= gap_ms <= ALTGR_GAP_MS
    )


def capture_key(event, allow_alphanumeric=False):
    # Tk под Windows может передать для Win только виртуальный код клавиши.
    key = {0x5B: "Win_L", 0x5C: "Win_R"}.get(event.keycode, event.keysym)
    if allow_alphanumeric and (0x30 <= event.keycode <= 0x39 or 0x41 <= event.keycode <= 0x5A):
        return chr(event.keycode).lower()
    return KEYS.get(key)
