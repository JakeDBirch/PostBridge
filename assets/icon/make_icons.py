"""Regenerate the app icons from assets/meateater_mark.png.

    python assets/icon/make_icons.py      (needs Pillow; build-time only)

Writes PostBridge.icns (macOS bundle), PostBridge.ico (Windows exe) and
PostBridge.png (window / Dock icon at runtime), and the same three for
MusicReporter: the mark in near-black on the orange, so the two apps tell
apart in a Dock or taskbar.  The outputs are committed, so builds don't
need Pillow.
"""
import os
from PIL import Image, ImageDraw

HERE = os.path.dirname(os.path.abspath(__file__))
MARK = os.path.join(HERE, "..", "meateater_mark.png")
BG   = (28, 28, 30, 255)          # near-black, matches the app's dark UI
ORANGE = (224, 92, 0, 255)        # the app's accent
N    = 1024


def render(bg=BG, ink=None):
    """The icon: the mark on a rounded square of `bg`.  `ink` recolours
    the mark; None leaves it as drawn."""
    logo = Image.open(MARK).convert("RGBA")
    logo = logo.crop(logo.getbbox())
    if ink is not None:
        flat = Image.new("RGBA", logo.size, ink)
        flat.putalpha(logo.getchannel("A"))
        logo = flat
    icon = Image.new("RGBA", (N, N), (0, 0, 0, 0))
    # macOS icon grid: an 824 px rounded square inset 100 px on a 1024 canvas.
    mask = Image.new("L", (N, N), 0)
    ImageDraw.Draw(mask).rounded_rectangle((100, 100, 924, 924),
                                           radius=185, fill=255)
    icon.paste(Image.new("RGBA", (N, N), bg), (0, 0), mask)
    w = int(824 * 0.80)
    h = int(logo.height * w / logo.width)
    logo = logo.resize((w, h), Image.LANCZOS)
    icon.alpha_composite(logo, ((N - w) // 2, (N - h) // 2 + 10))
    return icon


def write(icon, name):
    icon.save(os.path.join(HERE, name + ".icns"))
    # Windows: the rounded-square inset is macOS convention; crop it away
    # so the mark fills the taskbar slot like other Windows apps.
    win = icon.crop((100, 100, 924, 924))
    win.save(os.path.join(HERE, name + ".ico"),
             sizes=[(s, s) for s in (16, 24, 32, 48, 64, 128, 256)])
    icon.resize((256, 256), Image.LANCZOS).save(
        os.path.join(HERE, name + ".png"), optimize=True)


if __name__ == "__main__":
    write(render(), "PostBridge")
    write(render(ORANGE, BG), "MusicReporter")
    print("icons written to", HERE)
