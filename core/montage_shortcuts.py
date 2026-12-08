import os
import re


SHORTCUT_GROUPS = (
    ("Воспроизведение", (
        ("preview", "Воспроизведение / пауза", ("space",)),
        ("reverse", "Воспроизвести назад", ("j",)),
        ("stop", "Остановить воспроизведение", ("k",)),
        ("forward", "Воспроизвести вперёд", ("l",)),
        ("prev_frame", "На кадр назад", ("Left", "comma")),
        ("next_frame", "На кадр вперёд", ("Right", "period")),
        ("prev_second", "На секунду назад", ("Shift+Left",)),
        ("next_second", "На секунду вперёд", ("Shift+Right",)),
        ("start", "В начало", ("Home",)),
        ("end", "В конец", ("End",)),
    )),
    ("Монтаж", (
        ("split", "Разрезать по курсору", ("s", "Ctrl+k")),
        ("remove", "Удалить выбранные клипы", ("Delete",)),
        ("trim_left", "Обрезать слева", ("q",)),
        ("trim_right", "Обрезать справа", ("w",)),
        ("copy", "Копировать клипы", ("Ctrl+c",)),
        ("paste", "Вставить клипы", ("Ctrl+v",)),
        ("duplicate", "Дублировать клипы", ("Ctrl+d",)),
        ("undo", "Отменить действие", ("Ctrl+z",)),
        ("redo", "Повторить действие", ("Ctrl+y",)),
        ("snap", "Переключить привязку", ("n",)),
        ("marker", "Установить / убрать маркер", ("m",)),
        ("in", "Начало диапазона (In)", ("i",)),
        ("out", "Конец диапазона (Out)", ("o",)),
    )),
    ("Проект", (
        ("save", "Сохранить проект", ("Ctrl+s",)),
        ("settings", "Открыть настройки клавиш", ("F1", "Shift+slash")),
    )),
)
SHORTCUT_LABELS = {name: label for _, rows in SHORTCUT_GROUPS for name, label, _ in rows}
SHORTCUT_DEFAULTS = {
    name: tuple(keys) + ("",) * (2 - len(keys))
    for _, rows in SHORTCUT_GROUPS for name, _, keys in rows
}
SHORTCUT_KEYCODES = {
    8: "BackSpace", 32: "space", 33: "Page_Up", 34: "Page_Down",
    35: "End", 36: "Home", 37: "Left", 38: "Up", 39: "Right", 40: "Down",
    45: "Insert", 46: "Delete", 186: "semicolon", 187: "equal",
    188: "comma", 189: "minus", 190: "period", 191: "slash",
    192: "grave", 219: "bracketleft", 220: "backslash", 221: "bracketright", 222: "apostrophe",
    **{code: chr(code).lower() for code in (*range(48, 58), *range(65, 91))},
    **{111 + number: f"F{number}" for number in range(1, 13)},
}
SHORTCUT_KEY_LABELS = {
    "space": "Пробел", "Left": "←", "Right": "→", "Up": "↑", "Down": "↓",
    "Page_Up": "Page Up", "Page_Down": "Page Down", "BackSpace": "Backspace",
    "semicolon": ";", "equal": "=", "comma": ",", "minus": "-", "period": ".",
    "slash": "/", "grave": "`", "bracketleft": "[", "backslash": "\\",
    "bracketright": "]", "apostrophe": "'",
}


def shortcut_from_event(event):
    # Windows virtual key codes keep shortcuts stable across keyboard layouts.
    # Leave Alt combinations to the window manager and AltGr to text input.
    if event.state & (0x20000 | 8):
        return ""
    if os.name == "nt":
        key = SHORTCUT_KEYCODES.get(event.keycode, "")
    else:
        shifted = dict(zip("~!@#$%^&*()_+{}|:\"<>?", (
            "grave", "1", "2", "3", "4", "5", "6", "7", "8", "9", "0",
            "minus", "equal", "bracketleft", "bracketright", "backslash",
            "semicolon", "apostrophe", "comma", "period", "slash",
        )))
        key = shifted.get(event.char, event.keysym)
        if len(key) == 1:
            key = key.lower()
    if key not in SHORTCUT_KEYCODES.values():
        return ""
    return ("Ctrl+" if event.state & 4 else "") + ("Shift+" if event.state & 1 else "") + key


def shortcut_label(chord):
    if not chord:
        return "—"
    prefix, _, key = chord.rpartition("+")
    label = SHORTCUT_KEY_LABELS.get(key, key.upper() if len(key) == 1 else key)
    return f"{prefix}+{label}" if prefix else label


def load_shortcuts(saved):
    if not isinstance(saved, dict):
        return SHORTCUT_DEFAULTS.copy()
    bindings = SHORTCUT_DEFAULTS.copy()
    for name in bindings:
        pair = saved.get(name)
        if isinstance(pair, (list, tuple)) and len(pair) == 2 and all(
                isinstance(chord, str) and (not chord or re.fullmatch(r"(Ctrl\+)?(Shift\+)?[^+]+", chord)
                and chord.rsplit("+", 1)[-1] in SHORTCUT_KEYCODES.values()) for chord in pair):
            bindings[name] = tuple(pair)
    chords = [chord for pair in bindings.values() for chord in pair if chord]
    return bindings if len(chords) == len(set(chords)) else SHORTCUT_DEFAULTS.copy()


