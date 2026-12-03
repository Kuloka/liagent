"""Draw logo.svg and banner.svg from the terminal logo (agent._FONT, agent.NAME): python packaging/brand.py
Each pixel of the 3x4 font becomes a square, so the SVGs match the logo the terminal prints."""
import importlib.util
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.argv = ["brand"]
spec = importlib.util.spec_from_file_location("agent", ROOT / "agent.py")
a = importlib.util.module_from_spec(spec)
spec.loader.exec_module(a)
T = a.THEMES["mono"]
HI, LO, BG = T["accent"], T["glow"], "#070707"


def pixels(text):
    """Rows of '0'/'1' for text in the logo font, one blank column between letters."""
    return ["0".join(a._FONT.get(c, a._FONT["-"]).split()[r] for c in text.lower()) for r in range(4)]


def squares(rows, x0, y0, px, gid):
    w = len(rows[0])
    rects = "".join(f'<rect x="{x0 + x * px:.1f}" y="{y0 + y * px:.1f}" width="{px - 1:.1f}" height="{px - 1:.1f}"/>'
                    for y, row in enumerate(rows) for x, v in enumerate(row) if v == "1")
    return (f'<linearGradient id="{gid}" gradientUnits="userSpaceOnUse" x1="{x0}" x2="{x0 + w * px}">'
            f'<stop offset="0" stop-color="{HI}"/><stop offset="1" stop-color="{LO}"/></linearGradient>'
            f'<g fill="url(#{gid})">{rects}</g>'), w * px


# icon: the first letter, big, on a dark tile
first = pixels(a.NAME[0])
px = 64
icon, w = squares(first, (512 - len(first[0]) * px) / 2, (512 - 4 * px) / 2, px, "gi")
(ROOT / "logo.svg").write_text(f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 512 512" width="512" height="512">'
                               f'<title>{a.NAME}</title><rect width="512" height="512" rx="112" fill="{BG}"/>{icon}</svg>\n',
                               encoding="utf-8")

word, ww = squares(pixels(a.NAME), 0, 0, 26, "gw")
x0 = (1280 - ww) / 2
mono = 'font-family="ui-monospace, SFMono-Regular, Consolas, \'DejaVu Sans Mono\', monospace" text-anchor="middle"'
banner = (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1280 360" width="1280" height="360"><title>{a.NAME}</title>'
          f'<rect width="1280" height="360" rx="28" fill="{BG}"/>'
          f'<g transform="translate({x0:.1f} 70)">{word}</g>'
          f'<text x="640" y="262" {mono} font-size="30" fill="#bdbdbd">terminal AI agent for Raspberry Pi cyberdecks</text>'
          f'<text x="640" y="304" {mono} font-size="22" fill="#5e5e5e">one Python file · the zero edition is ~80 KB · any Pi, Zero to 5</text></svg>\n')
(ROOT / "banner.svg").write_text(banner, encoding="utf-8")
print("logo.svg, banner.svg for", a.NAME)
