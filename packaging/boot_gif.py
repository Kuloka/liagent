"""Record the boot animation (agent.FlyIn: the logo's pixels fly in) as boot.gif: python packaging/boot_gif.py
Needs Pillow and fontTools in the Python that runs it (not vyxlm's runtime deps)."""
import importlib.util
import random
import re
import sys
from pathlib import Path

from fontTools.ttLib import TTFont
from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parent.parent
sys.argv = ["boot_gif"]
for venv in (ROOT / ".venv/Lib/site-packages", *ROOT.glob(".venv/lib/python3*/site-packages")):
    sys.path.append(str(venv))
spec = importlib.util.spec_from_file_location("agent", ROOT / "agent.py")
a = importlib.util.module_from_spec(spec)
spec.loader.exec_module(a)
from rich.console import Console  # noqa: E402  (from vyxlm's venv)

FONTS = [p for p in ("C:/Windows/Fonts/consola.ttf", "C:/Windows/Fonts/seguisym.ttf",
                     "/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf") if Path(p).exists()]
SIZE, CW, LH, PAD, FPS = 16, 9, 19, 18, 15
fonts = [(ImageFont.truetype(p, SIZE), set(TTFont(p, fontNumber=0).getBestCmap())) for p in FONTS]
bold = ImageFont.truetype("C:/Windows/Fonts/consolab.ttf", SIZE) if Path("C:/Windows/Fonts/consolab.ttf").exists() else None


def font_for(ch, is_bold):
    for i, (f, cmap) in enumerate(fonts):
        if ord(ch) in cmap:
            return bold if (is_bold and i == 0 and bold) else f
    return fonts[0][0]


# block and box-drawing glyphs are drawn as shapes so they join up like in a real terminal
BLOCKS = {"█": [(0, 0, 1, 1)], "▀": [(0, 0, 1, .5)], "▄": [(0, .5, 1, 1)], "▐": [(.5, 0, 1, 1)], "▌": [(0, 0, .5, 1)],
          "▟": [(0, .5, 1, 1), (.5, 0, 1, .5)], "▙": [(0, .5, 1, 1), (0, 0, .5, .5)], "▓": [(0, 0, 1, 1)],
          "▪": [(.25, .35, .75, .65)]}
ARMS = {"─": "lr", "━": "LR", "│": "ud", "┃": "UD", "┏": "RD", "┓": "LD", "┗": "UR", "┛": "UL", "┣": "UDR", "┫": "UDL",
        "┳": "LRD", "┻": "LRU", "╻": "D", "╹": "U", "╸": "L", "╺": "R", "╲": "\\", "╱": "/", "╌": "-"}


def shape(d, ch, x0, y0, color):
    if ch in BLOCKS:
        if ch == "▓":
            color = tuple(int(c * .78) for c in color)
        for a0, b0, a1, b1 in BLOCKS[ch]:
            d.rectangle((x0 + a0 * CW, y0 + b0 * LH, x0 + a1 * CW - 1, y0 + b1 * LH - 1), fill=color)
        return True
    if ch not in ARMS:
        return False
    cx, cy = x0 + CW // 2, y0 + LH // 2
    for arm in ARMS[ch]:
        w = 3 if arm.isupper() else 1
        if arm in "\\/":
            ya, yb = (y0, y0 + LH - 1) if arm == "\\" else (y0 + LH - 1, y0)
            d.line((x0, ya, x0 + CW - 1, yb), fill=color, width=1)
        elif arm == "-":
            d.line((x0, cy, x0 + CW // 2, cy), fill=color, width=1)
        else:
            ex, ey = {"l": (x0, cy), "r": (x0 + CW - 1, cy), "u": (cx, y0), "d": (cx, y0 + LH - 1)}[arm.lower()]
            d.line((cx, cy, ex, ey), fill=color, width=w)
            if w > 1:  # square the joint
                d.rectangle((cx - 1, cy - 1, cx + 1, cy + 1), fill=color)
    return True


random.seed(7)
anim = a.FlyIn(56, 9)
COLS, ROWS = 60, 10
con = Console(width=COLS, color_system="truecolor", force_terminal=True, file=open("nul" if sys.platform == "win32" else "/dev/null", "w"))
size_px = (COLS * CW + PAD * 2, ROWS * LH + PAD * 2)
frames, n = [], int((anim.end + 0.3) * FPS)
steps = ("link", "memory", "reflexes", "tools")
for f in range(n + 1):
    t = f / FPS
    img = Image.new("RGB", size_px, "#070707")
    d = ImageDraw.Draw(img)
    x = y = 0
    st = a.boot_status({"now": None if t > anim.end else steps[min(3, int(t / anim.end * 4))]}, t)
    for seg in con.render(anim.frame(t, st)):
        color = seg.style.color.get_truecolor() if seg.style and seg.style.color else (200, 200, 200)
        for ch in seg.text:
            if ch == "\n":
                x, y = 0, y + 1
                continue
            if ch != " " and not shape(d, ch, PAD + x * CW, PAD + y * LH, tuple(color)):
                d.text((PAD + x * CW, PAD + y * LH), ch, font=font_for(ch, bool(seg.style and seg.style.bold)), fill=tuple(color))
            x += 1
    frames.append(img.quantize(64, dither=Image.Dither.NONE))
frames += [frames[-1]] * int(FPS * 2.5)  # hold the logo before the loop starts again
frames[0].save(ROOT / "boot.gif", save_all=True, append_images=frames[1:], duration=int(1000 / FPS), loop=0, optimize=True)
print("boot.gif", len(frames), "frames", (ROOT / "boot.gif").stat().st_size // 1024, "KB")
