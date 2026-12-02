"""The platform's modifier keys, in one place.

The shortcuts are written the Windows way throughout the app -- Ctrl+S,
Alt+A, "<Control-s>" -- and go through here on their way to Tk and to the
screen.  On Windows and Linux nothing changes.  On macOS they follow the
Mac's conventions, the same mapping Pro Tools uses between the two:

    Ctrl  ->  Command (⌘)        Alt  ->  Option (⌥)

    seq("<Control-s>")   the Tk sequence to bind     "<Command-s>"
    kbd("Ctrl+Shift+Z")  the text to show            "⇧⌘Z"
    MOD_MASK, ALT_MASK   the event.state bits        Command, Option

A right-click is also a Control-click or a two-finger click on a Mac, which
Tk reports as button 2: bind_menu() binds them all.
"""

import re
import sys

IS_MAC = sys.platform == "darwin"

SHIFT_MASK = 0x0001
if IS_MAC:
    MOD_MASK = 0x0008        # Command (Tk's Mod1 on Aqua)
    ALT_MASK = 0x0010        # Option  (Mod2)
elif sys.platform == "win32":
    MOD_MASK = 0x0004        # Control
    ALT_MASK = 0x20000       # Tk's Alt bit on Windows
else:
    MOD_MASK = 0x0004
    ALT_MASK = 0x0008        # Alt is Mod1 under X11


def seq(sequence):
    """A Tk event sequence written with Control / Alt, for this platform."""
    if not IS_MAC:
        return sequence
    return sequence.replace("Control-", "Command-").replace("Alt-", "Option-")


# What Option turns the letters we use into on a US Mac keyboard: Tk reports
# the composed character, so "<Option-a>" alone may never match.
_OPTION_CHARS = {"å": "a", "Å": "a", "ƒ": "f", "Ï": "f", "ß": "s", "Í": "s"}


def option_letter(event):
    """The plain letter of a key pressed with Option held (lower case), or
    "" if it isn't a letter."""
    k = getattr(event, "keysym", "") or ""
    if len(k) == 1 and k.isascii() and k.isalpha():
        return k.lower()
    ch = getattr(event, "char", "") or ""
    if ch in _OPTION_CHARS:
        return _OPTION_CHARS[ch]
    if len(ch) == 1 and ch.isascii() and ch.isalpha():
        return ch.lower()
    return ""


_GLYPH = {"Ctrl": "⌘", "Alt": "⌥", "Shift": "⇧"}
_ORDER = ("Alt", "Shift", "Ctrl")            # Apple's order: ⌃ ⌥ ⇧ ⌘
_KEYS = {"Enter": "↩", "Delete": "⌫"}
# A whole shortcut: modifiers, then one key (a capital, a digit, =, Enter).
_COMBO = re.compile(r"\b((?:(?:Ctrl|Alt|Shift)\+)+)(Enter|Delete|[A-Z0-9=])"
                    r"(?![A-Za-z0-9])")
_WORD = re.compile(r"\b(Ctrl|Alt)\b")


def _combo(m):
    mods = m.group(1).rstrip("+").split("+")
    return "".join(_GLYPH[x] for x in _ORDER if x in mods) + \
        _KEYS.get(m.group(2), m.group(2))


def kbd(text):
    """Text naming shortcuts the Windows way, as this platform writes them.
    On a Mac "Ctrl+Shift+Z" reads "⇧⌘Z", and a modifier alone or with the
    mouse ("Ctrl+click", "hold Ctrl", "Alt-drag") reads Cmd / Option."""
    if not IS_MAC or not text:
        return text
    text = _COMBO.sub(_combo, text)
    return _WORD.sub(lambda m: "Cmd" if m.group(1) == "Ctrl" else "Option",
                     text)


def bind_menu(widget, handler, modifier=""):
    """Bind a right-click.  On a Mac that is button 2 (a two-finger click)
    under Tk 8, button 3 under Tk 9, and Control-click on any of them."""
    widget.bind("<{}Button-3>".format(modifier), handler)
    if IS_MAC:
        widget.bind("<{}Button-2>".format(modifier), handler)
        widget.bind("<{}Control-Button-1>".format(modifier), handler)
