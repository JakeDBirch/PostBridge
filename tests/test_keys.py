"""keys.py: the shortcuts as each platform writes and binds them."""
import os
import sys
import types

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import keys  # noqa: E402


def test_windows_and_linux_are_left_as_written(monkeypatch):
    monkeypatch.setattr(keys, "IS_MAC", False)
    assert keys.seq("<Control-Shift-z>") == "<Control-Shift-z>"
    assert keys.seq("<Alt-a>") == "<Alt-a>"
    assert keys.kbd("Ctrl+Shift+Z") == "Ctrl+Shift+Z"
    assert keys.kbd("hold Ctrl to place one freely") == \
        "hold Ctrl to place one freely"


def test_on_a_mac_ctrl_is_command_and_alt_is_option(monkeypatch):
    monkeypatch.setattr(keys, "IS_MAC", True)
    assert keys.seq("<Control-s>") == "<Command-s>"
    assert keys.seq("<Control-Shift-Z>") == "<Command-Shift-Z>"
    assert keys.seq("<Control-KP_Enter>") == "<Command-KP_Enter>"
    assert keys.seq("<Alt-a>") == "<Option-a>"
    assert keys.seq("<Control-Button-1>") == "<Command-Button-1>"
    assert keys.seq("<Return>") == "<Return>"


def test_a_mac_shows_its_own_key_symbols(monkeypatch):
    monkeypatch.setattr(keys, "IS_MAC", True)
    for win, mac in (("Ctrl+S", "⌘S"), ("Ctrl+Shift+Z", "⇧⌘Z"),
                     ("Alt+A", "⌥A"), ("Ctrl+Enter", "⌘↩"), ("Ctrl+=", "⌘="),
                     ("Shift+S", "⇧S"), ("Home", "Home"), ("Space", "Space"),
                     ("", "")):
        assert keys.kbd(win) == mac
    # A modifier alone, or with the mouse, is spelled out.
    assert keys.kbd("Ctrl+click or right-click to delete.  Ctrl+wheel: zoom"
                    ) == "Cmd+click or right-click to delete.  Cmd+wheel: zoom"
    assert keys.kbd("(Shift+G turns it off); hold Ctrl to place one freely") \
        == "(⇧G turns it off); hold Cmd to place one freely"
    assert keys.kbd("Shift/Ctrl for multi") == "Shift/Cmd for multi"
    assert keys.kbd("Alt-drag") == "Option-drag"
    assert keys.kbd("Shift+drag the bottom half") == "Shift+drag the bottom half"


def test_option_letter_reads_through_the_composed_character():
    ev = lambda keysym, char: types.SimpleNamespace(keysym=keysym, char=char)
    assert keys.option_letter(ev("a", "a")) == "a"
    assert keys.option_letter(ev("aring", "å")) == "a"
    assert keys.option_letter(ev("Aring", "Å")) == "a"
    assert keys.option_letter(ev("function", "ƒ")) == "f"
    assert keys.option_letter(ev("ssharp", "ß")) == "s"
    assert keys.option_letter(ev("Left", "")) == ""
