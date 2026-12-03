#!/usr/bin/env python3
"""vyxlm — terminal AI agent for a Raspberry Pi 5 cyberdeck (also runs on Windows for testing).

Talks to any OpenAI-compatible API (Groq by default, Ollama for offline use)
and can run shell commands, read/write files, show system status, open apps
and drive GPIO pins. Anything that changes the system asks for permission.
"""
import array
import base64
import configparser
import filecmp
import getpass
import hashlib
import hmac
import html
import html.parser
import http.server
import io
import json
import math
import os
import platform
import random
import re
import secrets
import shlex
import shutil
import socket
import socketserver
import ssl
import subprocess
import sys
import tempfile
import textwrap
import threading
import unicodedata
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
import wave
from collections import deque
from datetime import datetime
from pathlib import Path


NAME = "vyxlm"
VERSION = "0.10.0-zero"  # the zero-dependency edition; main has the rich + prompt_toolkit one
APP = "deck-agent"  # config folder name — kept stable so the saved key survives renames
IS_WIN = sys.platform == "win32"
if IS_WIN:
    CONF_DIR = DATA_DIR = Path(os.environ.get("APPDATA", Path.home())) / APP
    for _s in (sys.stdout, sys.stderr):
        try:
            _s.reconfigure(encoding="utf-8")
        except Exception:
            pass
else:
    CONF_DIR = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config")) / APP
    DATA_DIR = Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local" / "share")) / APP
CONF_FILE = CONF_DIR / "config.json"
SHELL_NAME = "PowerShell" if IS_WIN else "bash"

def _p(base_url, model, env_key, key_url, about):
    return {"base_url": base_url, "model": model, "env_key": env_key, "key_url": key_url, "about": about}


# Any OpenAI-compatible endpoint works. Default models are starting points — /model lists what's live.
PROVIDERS = {
    "groq": _p("https://api.groq.com/openai/v1", "openai/gpt-oss-120b", "GROQ_API_KEY",
               "https://console.groq.com/keys", "free tier, very fast"),
    "cerebras": _p("https://api.cerebras.ai/v1", "gpt-oss-120b", "CEREBRAS_API_KEY",
                   "https://cloud.cerebras.ai", "free tier, fastest"),
    "gemini": _p("https://generativelanguage.googleapis.com/v1beta/openai/", "gemini-2.5-flash", "GEMINI_API_KEY",
                 "https://aistudio.google.com/apikey", "free tier, Google"),
    "openrouter": _p("https://openrouter.ai/api/v1", "openai/gpt-oss-120b", "OPENROUTER_API_KEY",
                     "https://openrouter.ai/keys", "hundreds of models, some free"),
    "pollinations": _p("https://gen.pollinations.ai/v1", "openai", "POLLINATIONS_API_KEY",
                       "https://enter.pollinations.ai/keys", "many models behind one key"),
    "coarena": _p("https://coarena.ai/api/v1", "ergo-1-0", "COARENA_API_KEY",
                  "https://coarena.ai/account/api/keys", "free key, no card · stores prompts"),
    "nvidia": _p("https://integrate.api.nvidia.com/v1", "nvidia/nemotron-3.5-super-vl-120b-a12b", "NVIDIA_API_KEY",
                 "https://build.nvidia.com/settings/api-keys", "free credits, big open models"),
    "huggingface": _p("https://router.huggingface.co/v1", "openai/gpt-oss-120b", "HF_TOKEN",
                      "https://huggingface.co/settings/tokens", "free monthly credits, 100+ open models"),
    "zai": _p("https://api.z.ai/api/paas/v4", "glm-4.7-flash", "ZAI_API_KEY",
              "https://z.ai/manage-apikey/apikey-list", "GLM Flash models free"),
    "requesty": _p("https://router.requesty.ai/v1", "google/gemma-4-31b-it", "REQUESTY_API_KEY",
                   "https://app.requesty.ai/api-keys", "free plan, 200 requests a day"),
    "mistral": _p("https://api.mistral.ai/v1", "mistral-small-latest", "MISTRAL_API_KEY",
                  "https://console.mistral.ai/api-keys", "free tier, EU"),
    "openai": _p("https://api.openai.com/v1", "gpt-5-mini", "OPENAI_API_KEY",
                 "https://platform.openai.com/api-keys", "paid"),
    "deepseek": _p("https://api.deepseek.com/v1", "deepseek-chat", "DEEPSEEK_API_KEY",
                   "https://platform.deepseek.com/api_keys", "paid, cheap"),
    "freellmapi": _p("http://127.0.0.1:31415/v1", "auto", "FREELLMAPI_API_KEY", "http://localhost:3001",
                     "your FreeLLMAPI router: 80+ free providers"),
    "ollama": _p("http://localhost:11434/v1", "qwen2.5:3b", None, None, "local, works offline"),
    "custom": _p(None, "", "CUSTOM_API_KEY", None, "any OpenAI-compatible URL"),
}

MAX_TOOL_STEPS = 15        # tool calls per one user message
MAX_HISTORY = 40           # messages kept in context (Groq free tier has small TPM limits)
MAX_TOOL_OUTPUT = 6000     # chars of tool output sent back to the model
SHELL_TIMEOUT = 90         # seconds

# ───────────────────────────── terminal UI (no dependencies) ─────────────────────────────
# A small subset of the rich + prompt_toolkit APIs this file uses, on plain ANSI escapes: styled text and
# [markup], grids, panels, markdown, live redraw, raw keys, pickers and a line editor with history, slash
# completion and a bottom toolbar. Linux/macOS through termios, Windows through msvcrt + VT mode.

_OUT = threading.RLock()


def _enable_vt():
    if not IS_WIN:
        return
    try:
        import ctypes
        k = ctypes.windll.kernel32
        for h in (-11, -12):
            handle, mode = k.GetStdHandle(h), ctypes.c_uint32()
            if k.GetConsoleMode(handle, ctypes.byref(mode)):
                k.SetConsoleMode(handle, mode.value | 4)  # ENABLE_VIRTUAL_TERMINAL_PROCESSING
    except Exception:
        pass


_enable_vt()


def _color_mode():
    if os.environ.get("NO_COLOR") or not sys.stdout.isatty():
        return 0
    term, ct = os.environ.get("TERM", ""), os.environ.get("COLORTERM", "")
    if ct in ("truecolor", "24bit") or IS_WIN or os.environ.get("WT_SESSION") or \
            os.environ.get("TERM_PROGRAM") in ("vscode", "iTerm.app", "WezTerm", "ghostty"):
        return 3
    if "256" in term or "kitty" in term or "alacritty" in term or "foot" in term:
        return 2
    return 1  # TERM=linux and other basic consoles: 8 colors


COLOR_MODE = _color_mode()
_BASIC = ["black", "red", "green", "yellow", "blue", "magenta", "cyan", "white"]
_BASIC_RGB = [(0, 0, 0), (205, 49, 49), (13, 188, 121), (229, 229, 16), (36, 114, 200), (188, 63, 188),
              (17, 168, 205), (229, 229, 229)]
_ATTRS = {"bold": "1", "dim": "2", "italic": "3", "underline": "4", "blink": "5", "reverse": "7", "strike": "9"}


def _rgb(tok):
    if tok.startswith("#") and len(tok) == 7:
        return tuple(int(tok[i:i + 2], 16) for i in (1, 3, 5))
    m = re.match(r"gr[ae]y(\d+)$", tok)
    if m:
        v = round(int(m.group(1)) * 2.55)
        return v, v, v
    return None


def _color(tok, bg):
    base = 40 if bg else 30
    name = tok.replace("bright_", "")
    if name in _BASIC:
        return str(base + _BASIC.index(name) + (60 if tok.startswith("bright_") else 0))
    rgb = _rgb(tok)
    if rgb is None or COLOR_MODE == 0:
        return None
    r, g, b = rgb
    if COLOR_MODE == 3:
        return f"{base + 8};2;{r};{g};{b}"
    if COLOR_MODE == 2:
        if abs(r - g) < 10 and abs(g - b) < 10:
            idx = 16 if r < 8 else 231 if r > 248 else 232 + min(23, (r - 8) // 10)
        else:
            idx = 16 + 36 * round(r / 255 * 5) + 6 * round(g / 255 * 5) + round(b / 255 * 5)
        return f"{base + 8};5;{idx}"
    i = min(range(8), key=lambda k: sum((a - c) ** 2 for a, c in zip(rgb, _BASIC_RGB[k])))
    return str(base + i + (60 if sum(rgb) > 500 and i else 0))


_SGR = {}


def sgr(style):
    """'bold #ff6a1a on grey11' → an ANSI escape ('' when colors are off)."""
    if not style or COLOR_MODE == 0:
        return ""
    if style in _SGR:
        return _SGR[style]
    codes, bg = [], False
    for tok in style.split():
        if tok == "on":
            bg = True
        elif tok in _ATTRS:
            codes.append(_ATTRS[tok])
        else:
            c = _color(tok, bg)
            if c:
                codes.append(c)
            bg = False
    _SGR[style] = f"\x1b[{';'.join(codes)}m" if codes else ""
    return _SGR[style]


def _is_style(tag):
    toks = tag.split()
    return bool(toks) and all(t in _ATTRS or t == "on" or _rgb(t) or t.replace("bright_", "") in _BASIC
                              for t in toks)


def cell_width(s):
    w = 0
    for ch in s:
        o = ord(ch)
        if o < 32 or 0x300 <= o < 0x370 or o in (0x200b, 0x200d, 0xfe0e, 0xfe0f):
            continue
        w += 2 if 0x1F300 <= o <= 0x1FAFF or unicodedata.east_asian_width(ch) in "WF" else 1
    return w


class Text:
    def __init__(self, text="", style="", no_wrap=False, overflow=None, end="\n", justify=None):
        self.spans = [(str(text), style or "")] if text else []
        self.style, self.no_wrap = style or "", no_wrap

    @property
    def plain(self):
        return "".join(t for t, _ in self.spans)

    def __str__(self):
        return self.plain

    def __len__(self):
        return len(self.plain)

    def append(self, text, style=None):
        if isinstance(text, Text):
            self.spans += text.spans
        elif text:
            self.spans.append((str(text), style or ""))
        return self

    def copy(self):
        t = Text(style=self.style, no_wrap=self.no_wrap)
        t.spans = list(self.spans)
        return t

    def __add__(self, other):
        t = self.copy()
        return t.append(other if isinstance(other, Text) else Text(str(other)))

    def __radd__(self, other):
        return Text(str(other)) + self

    def join(self, items):
        t = Text()
        for i, x in enumerate(items):
            if i:
                t.append(self)
            t.append(x if isinstance(x, Text) else Text(str(x)))
        return t

    @classmethod
    def assemble(cls, *parts):
        t = cls()
        for p in parts:
            if isinstance(p, tuple):
                t.append(p[0], p[1] if len(p) > 1 else None)
            else:
                t.append(p)
        return t

    @classmethod
    def from_markup(cls, s):
        t, stack, pos = cls(), [], 0
        for m in re.finditer(r"(?<!\\)\[(/?)([\w#. ]*)\]", s):
            close, tag = m.group(1), m.group(2)
            if not close and not _is_style(tag):
                continue
            t.append(s[pos:m.start()].replace("\\[", "["), " ".join(stack))
            if close:
                if stack:
                    stack.pop()
            else:
                stack.append(tag)
            pos = m.end()
        return t.append(s[pos:].replace("\\[", "["), " ".join(stack))

    def with_base(self, base):
        if not base:
            return self
        t = Text(no_wrap=self.no_wrap)
        t.spans = [(x, f"{base} {s}".strip()) for x, s in self.spans]
        return t

    def lines(self, width, wrap=True):
        """Wrapped lines as lists of (text, style) spans."""
        out, cur, cw = [], [], 0
        words = []
        for txt, st in self.spans:  # split into (chunk, style) where chunk is a word, a space run or a newline
            for piece in re.findall(r"\n|[^\S\n]+|[^\s]+", txt):
                words.append((piece, st))
        for piece, st in words:
            if piece == "\n":
                out.append(cur)
                cur, cw = [], 0
                continue
            w = cell_width(piece)
            if wrap and cw + w > width and cw > 0:
                if piece.isspace():
                    continue
                out.append(cur)
                cur, cw = [], 0
            if wrap and w > width:  # one long word: split by characters
                for ch in piece:
                    if cw + cell_width(ch) > width:
                        out.append(cur)
                        cur, cw = [], 0
                    cur.append((ch, st))
                    cw += cell_width(ch)
                continue
            if not wrap and cw + w > width:
                piece = "".join(_take_cells(piece, width - cw))
                w = cell_width(piece)
            if piece:
                cur.append((piece, st))
                cw += w
        out.append(cur)
        return out


def _take_cells(s, n):
    out, w = [], 0
    for ch in s:
        if w + cell_width(ch) > n:
            break
        out.append(ch)
        w += cell_width(ch)
    return out


def _ansi(spans):
    out = []
    for txt, st in spans:
        code = sgr(st)
        out.append(f"{code}{txt}\x1b[0m" if code else txt)
    return "".join(out)


def _spans_width(spans):
    return sum(cell_width(t) for t, _ in spans)


def render_lines(obj, width):
    """Any renderable → list of span-lists, each at most `width` cells."""
    if isinstance(obj, str):
        obj = Text.from_markup(obj)
    if isinstance(obj, Text):
        return obj.lines(width, wrap=not obj.no_wrap)
    if hasattr(obj, "render_lines"):
        return obj.render_lines(width)
    if hasattr(obj, "__rich__"):
        return render_lines(obj.__rich__(), width)
    return Text(str(obj)).lines(width)


def measure(obj):
    if isinstance(obj, str):
        obj = Text.from_markup(obj)
    if isinstance(obj, Text):
        return max((cell_width(line) for line in obj.plain.split("\n")), default=0)
    if hasattr(obj, "measure"):
        return obj.measure()
    if hasattr(obj, "__rich__"):
        return measure(obj.__rich__())
    return cell_width(str(obj))


class box:
    ROUNDED = "╭╮╰╯─│"


class Table:
    def __init__(self, padding=(0, 1), **kw):
        self.pad = padding[1] if isinstance(padding, tuple) else padding
        self.cols, self.rows = [], []

    @classmethod
    def grid(cls, padding=0, **kw):
        return cls(padding=padding)

    def add_column(self, style=None, no_wrap=False, width=None, max_width=None, overflow=None, **kw):
        self.cols.append({"style": style or "", "no_wrap": no_wrap, "width": width, "max": max_width})

    def add_row(self, *cells):
        while len(self.cols) < len(cells):
            self.add_column()
        row = []
        for c, col in zip(cells, self.cols):
            if isinstance(c, str):
                c = Text.from_markup(c)
            if isinstance(c, Text):
                c = c.with_base(col["style"])
            row.append(c)
        self.rows.append(row)

    def _widths(self, width):
        ws = []
        for i, col in enumerate(self.cols):
            w = col["width"] or max((measure(r[i]) for r in self.rows if i < len(r)), default=0)
            ws.append(min(w, col["max"]) if col["max"] else w)
        over = sum(ws) + self.pad * (len(ws) - 1) - width
        for i in reversed(range(len(ws))):  # shrink from the last (usually the wrapping) column
            if over <= 0:
                break
            if self.cols[i]["no_wrap"] and i != len(ws) - 1:
                continue
            cut = min(over, max(0, ws[i] - 4))
            ws[i] -= cut
            over -= cut
        return ws

    def measure(self):
        return sum(self._widths(10 ** 6)) + self.pad * max(0, len(self.cols) - 1)

    def render_lines(self, width):
        ws, out = self._widths(width), []
        for row in self.rows:
            cells = [render_lines(c, ws[i]) if ws[i] > 0 else [[]] for i, c in enumerate(row)]
            for k in range(max(len(c) for c in cells)):
                line = []
                for i, c in enumerate(cells):
                    spans = c[k] if k < len(c) else []
                    line += spans
                    if i < len(cells) - 1:
                        line.append((" " * (ws[i] - _spans_width(spans) + self.pad), ""))
                out.append(line)
        return out


class Panel:
    def __init__(self, renderable, title=None, subtitle=None, border_style="", box=None, padding=(0, 1),
                 expand=True, title_align="center", subtitle_align="center", **kw):
        self.r, self.title, self.subtitle, self.border = renderable, title, subtitle, border_style or ""
        self.pv, self.ph = (padding if isinstance(padding, tuple) else (padding, padding))[:2]
        self.expand, self.ta, self.sa = expand, title_align, subtitle_align

    def measure(self):
        return measure(self.r) + 2 + 2 * self.ph

    def _edge(self, left, right, label, align, inner):
        b = self.border
        if label is None:
            return [(left + "─" * inner + right, b)]
        lab = (label if isinstance(label, Text) else Text.from_markup(str(label)))
        lw = cell_width(lab.plain) + 2
        if lw > inner - 2:
            return [(left + "─" * inner + right, b)]
        before = 1 if align == "left" else inner - lw - 1 if align == "right" else (inner - lw) // 2
        return [(left + "─" * before + " ", b)] + lab.spans + [(" " + "─" * (inner - lw - before) + right, b)]

    def render_lines(self, width):
        inner = (width - 2) if self.expand else min(width - 2, self.measure() - 2)
        body_w = max(1, inner - 2 * self.ph)
        body = [[]] * self.pv + render_lines(self.r, body_w) + [[]] * self.pv
        out = [self._edge("╭", "╮", self.title, self.ta, inner)]
        for spans in body:
            out.append([("│", self.border), (" " * self.ph, "")] + spans +
                       [(" " * (body_w - _spans_width(spans) + self.ph), ""), ("│", self.border)])
        out.append(self._edge("╰", "╯", self.subtitle, self.sa, inner))
        return out


class Markdown:
    """Headings, bullets, numbered lists, code blocks, **bold**, *italic*, `code`, [links](url)."""

    def __init__(self, text, **kw):
        self.text = text

    def measure(self):
        return 10 ** 6

    @staticmethod
    def inline(s, base=""):
        t, pos = Text(), 0
        for m in re.finditer(r"`([^`]+)`|\*\*(.+?)\*\*|(?<![\w*])\*([^*\n]+)\*(?!\w)|\[([^\]]+)\]\((\S+?)\)", s):
            t.append(s[pos:m.start()], base)
            if m.group(1) is not None:
                t.append(m.group(1), f"{base} bold {ACCENT2}".strip())
            elif m.group(2) is not None:
                t.append(Markdown.inline(m.group(2), f"{base} bold".strip()))
            elif m.group(3) is not None:
                t.append(m.group(3), f"{base} italic".strip())
            else:
                t.append(m.group(4), f"{base} underline".strip())
                t.append(f" ({m.group(5)})", FAINT)
            pos = m.end()
        return t.append(s[pos:], base)

    def render_lines(self, width):
        out, code, para = [], None, []

        def flush():
            if para:
                out.extend(Markdown.inline(" ".join(para), "grey85").lines(width))
                para.clear()

        for raw in self.text.split("\n"):
            if raw.strip().startswith("```"):
                flush()
                if code is None:
                    code = []
                else:
                    for line in code or [""]:
                        out.extend(Text("  " + line, style="#d7d7d7 on grey15").lines(width))
                    code = None
                continue
            if code is not None:
                code.append(raw)
                continue
            m = re.match(r"^(\s*)([-*•+]|\d+[.)])\s+(.*)", raw)
            h = re.match(r"^(#{1,6})\s+(.*)", raw)
            if h:
                flush()
                out.extend(Markdown.inline(h.group(2), f"bold {ACCENT2}").lines(width))
            elif m:
                flush()
                indent = len(m.group(1)) // 2 * 2
                bullet = "•" if not m.group(2)[0].isdigit() else m.group(2)
                pre = " " * indent + bullet + " "
                body = Markdown.inline(m.group(3), "grey85").lines(max(8, width - len(pre)))
                for k, spans in enumerate(body):
                    out.append([(pre if k == 0 else " " * len(pre), ACCENT if k == 0 else "")] + spans)
            elif re.match(r"^\s*(---+|\*\*\*+)\s*$", raw):
                flush()
                out.append([("─" * min(width, 40), FAINT)])
            elif not raw.strip():
                flush()
                if out and out[-1]:
                    out.append([])
            elif raw.lstrip().startswith("|") or raw.startswith("    "):
                flush()
                out.extend(Text(raw, style="grey85", no_wrap=True).lines(width, wrap=False))
            elif raw.startswith(">"):
                flush()
                for spans in Markdown.inline(raw.lstrip("> "), "italic grey70").lines(width - 2):
                    out.append([("▌ ", FAINT)] + spans)
            else:
                para.append(raw.strip())
        if code is not None:
            for line in code:
                out.extend(Text("  " + line, style="#d7d7d7 on grey15").lines(width))
        flush()
        while out and not out[-1]:
            out.pop()
        return out or [[]]


class _Size:
    def __init__(self, w, h):
        self.width = self.columns = w
        self.height = self.lines = h


class Console:
    def __init__(self, **kw):
        self.live = None

    @property
    def is_terminal(self):
        return sys.stdout.isatty()

    @property
    def size(self):
        s = shutil.get_terminal_size((80, 24))
        return _Size(s.columns, s.lines)

    @property
    def width(self):
        return self.size.columns

    @staticmethod
    def write(s):
        with _OUT:
            try:
                sys.stdout.write(s)
                sys.stdout.flush()
            except (OSError, ValueError):
                pass

    def print(self, *objs, markup=True, style=None, end="\n", soft_wrap=False, no_wrap=False, crop=True,
              highlight=None, **kw):
        parts = []
        for o in objs:
            if isinstance(o, str):
                o = Text.from_markup(o) if markup else Text(o)
            parts.append(o)
        if len(parts) > 1 and all(isinstance(p, Text) for p in parts):
            parts = [Text(" ").join(parts)]
        width = 10 ** 6 if soft_wrap or no_wrap else max(10, self.width - (1 if IS_WIN else 0))
        lines = []
        for p in parts:
            if style and isinstance(p, Text):
                p = p.with_base(style)
            lines += render_lines(p, width)
        text = "\n".join(_ansi(spans) for spans in lines) if parts else ""
        with _OUT:
            live = self.live
            if live:
                live.clear()
            self.write(text + end)
            if live:
                live.refresh()

    def clear(self):
        self.write("\x1b[2J\x1b[H")


class Live:
    """Redraws a renderable in place (spinners, menus) or full screen (HUD, rain)."""

    def __init__(self, renderable=None, console=None, refresh_per_second=10, transient=False, auto_refresh=True,
                 screen=False, **kw):
        self.r, self.rps, self.transient, self.auto, self.screen = renderable, refresh_per_second, transient, \
            auto_refresh, screen
        self.drawn, self.stop, self.last = 0, threading.Event(), None
        self.off = not sys.stdout.isatty()  # piped / systemd: no animations, like rich

    def __enter__(self):
        if self.off:
            return self
        console.write(("\x1b[?1049h\x1b[H" if self.screen else "") + "\x1b[?25l")
        console.live = None if self.screen else self
        if self.r is not None:
            self.refresh()
        if self.auto and self.r is not None:
            threading.Thread(target=self._loop, daemon=True).start()
        return self

    def _loop(self):
        while not self.stop.wait(1 / max(1, self.rps)):
            self.refresh()

    def update(self, renderable, refresh=False):
        self.r = renderable
        if refresh:
            self.refresh()

    def clear(self):
        with _OUT:
            if self.drawn:
                console.write("\r\x1b[2K" + "\x1b[1A\x1b[2K" * (self.drawn - 1))
                self.drawn, self.last = 0, None

    def refresh(self):
        if self.r is None or self.off:
            return
        size = console.size
        with _OUT:
            lines = render_lines(self.r, max(10, size.columns - 1))
            if self.screen:
                lines = lines[:size.lines - 1]
                console.write("\x1b[H" + "".join(f"{_ansi(s)}\x1b[K\n" for s in lines) + "\x1b[J")
                return
            frame = [_ansi(s) for s in lines]
            if frame == self.last and self.drawn:
                return
            # overwrite in place (no blank flash between frames): back to the first line, write each line and
            # erase what's left of it, then erase leftover lines below
            out = "\r" + (f"\x1b[{self.drawn - 1}A" if self.drawn > 1 else "")
            out += "\x1b[K\n".join(frame) + "\x1b[K" + ("\x1b[J" if len(frame) < self.drawn else "")
            console.write(out)
            self.drawn, self.last = len(frame), frame

    def __exit__(self, *exc):
        self.stop.set()
        if self.off:
            return
        with _OUT:
            if self.screen:
                console.write("\x1b[?1049l")
            elif self.transient:
                self.clear()
            elif self.drawn:
                console.write("\n")
            console.live = None
            console.write("\x1b[?25h")


# ── keys ──

_WIN_KEYS = {"H": "up", "P": "down", "K": "left", "M": "right", "G": "home", "O": "end", "S": "delete",
             "I": "pageup", "Q": "pagedown", "<": "f2", "R": "insert"}
_SEQ = {"[A": "up", "[B": "down", "[C": "right", "[D": "left", "[H": "home", "[F": "end", "OH": "home",
        "OF": "end", "[1~": "home", "[7~": "home", "[4~": "end", "[8~": "end", "[3~": "delete", "[5~": "pageup",
        "[6~": "pagedown", "OQ": "f2", "[12~": "f2", "[Z": "s-tab", "[2~": "insert"}
_CTRL = {"\r": "enter", "\n": "enter", "\x7f": "backspace", "\x08": "backspace", "\t": "tab", "\x03": "c-c",
         "\x04": "c-d", "\x00": "c-space", "\x01": "home", "\x05": "end", "\x15": "c-u", "\x17": "c-w",
         "\x0c": "c-l", "\x1b": "escape", "\x0b": "c-k"}


class Keys:
    """Raw keyboard input as names: 'up', 'enter', 'c-c', 'f2' … or the typed character."""

    def __enter__(self):
        self.old = None
        if not IS_WIN and sys.stdin.isatty():
            import termios
            self.fd = sys.stdin.fileno()
            self.old = termios.tcgetattr(self.fd)
            new = termios.tcgetattr(self.fd)
            new[0] &= ~(termios.IXON | termios.ICRNL)
            new[3] &= ~(termios.ICANON | termios.ECHO | termios.ISIG | termios.IEXTEN)
            new[6][termios.VMIN], new[6][termios.VTIME] = 1, 0
            termios.tcsetattr(self.fd, termios.TCSANOW, new)
        return self

    def __exit__(self, *exc):
        if self.old is not None:
            import termios
            termios.tcsetattr(self.fd, termios.TCSADRAIN, self.old)

    def get(self, timeout=None):
        try:
            return self._win(timeout) if IS_WIN else self._unix(timeout)
        except KeyboardInterrupt:
            return "c-c"

    @staticmethod
    def _win(timeout):
        import msvcrt
        end = None if timeout is None else time.monotonic() + timeout
        while not msvcrt.kbhit():
            if end is not None and time.monotonic() >= end:
                return None
            time.sleep(0.015)
        ch = msvcrt.getwch()
        if ch in ("\x00", "\xe0"):
            return _WIN_KEYS.get(msvcrt.getwch())
        return _CTRL.get(ch, ch)

    def _unix(self, timeout):
        import select
        fd = sys.stdin.fileno()
        if not select.select([fd], [], [], timeout)[0]:
            return None
        b = os.read(fd, 1)
        if b == b"\x1b":
            if not select.select([fd], [], [], 0.03)[0]:
                return "escape"
            seq = ""
            while len(seq) < 8 and select.select([fd], [], [], 0.03)[0]:
                seq += os.read(fd, 1).decode(errors="replace")
                if len(seq) >= 2 and "@" <= seq[-1] <= "~" and seq[-1] not in "[;0123456789":
                    break
            return _SEQ.get(seq)
        n = 1 if b[0] < 0x80 else 2 if b[0] >> 5 == 6 else 3 if b[0] >> 4 == 14 else 4
        while len(b) < n:
            b += os.read(fd, 1)
        ch = b.decode(errors="replace")
        return _CTRL.get(ch, ch)


# ── prompt_toolkit-shaped pieces: styles, key bindings, small apps, the prompt ──

class Style(dict):
    @classmethod
    def from_dict(cls, d):
        return cls(d)


class DynamicStyle:
    def __init__(self, fn):
        self.fn = fn


def _frag_style(cls):
    styles = STYLE.fn() if isinstance(STYLE, DynamicStyle) else {}
    out = []
    for part in cls.split():
        if part.startswith("class:"):
            for name in part[6:].split(","):
                out.append(styles.get(name, ""))
        else:
            out.append(part)
    s = " ".join(out).replace("fg:", "").replace("bg:", "on ").replace("noreverse", "")
    return " ".join(s.split())


def fragments(frags):
    t = Text()
    for f in frags:
        t.append(f[1], _frag_style(f[0]) if f[0] else "")
    return t


class KeyBindings:
    def __init__(self):
        self.map = {}

    def add(self, *keys, eager=False, **kw):
        def deco(fn):
            for k in keys:
                self.map[k] = fn
            return fn
        return deco


class FormattedTextControl:
    def __init__(self, fn, **kw):
        self.fn = fn


class Window:
    def __init__(self, content, **kw):
        self.content = content


class Layout:
    def __init__(self, window, **kw):
        self.window = window


class _Buffer:
    def __init__(self):
        self.text = ""


class _Event:
    def __init__(self, app, data):
        self.app, self.data, self.current_buffer = app, data, getattr(app, "current_buffer", _Buffer())


class Application:
    def __init__(self, layout, key_bindings=None, refresh_interval=None, **kw):
        self.render = layout.window.content.fn
        self.kb, self.interval = key_bindings or KeyBindings(), refresh_interval
        self.done, self.result = False, None

    def exit(self, result=None):
        self.done, self.result = True, result

    def run(self):
        if not sys.stdin.isatty():
            return None
        with Keys() as keys, Live(transient=True, auto_refresh=False) as live:
            while not self.done:
                live.update(fragments(self.render()), refresh=True)
                k = keys.get(self.interval)
                if k is None:
                    continue
                fn = self.kb.map.get(k) or (self.kb.map.get("<any>") if len(k) == 1 else None)
                if fn:
                    fn(_Event(self, k))
                elif k == "c-c":
                    raise KeyboardInterrupt
        return self.result


class Completer:
    def get_completions(self, document, event):
        return []


class Completion:
    def __init__(self, text, start_position=0, display_meta=None, **kw):
        self.text, self.start, self.meta = text, start_position, display_meta or ""


class _Doc:
    def __init__(self, text):
        self.text = self.text_before_cursor = text


class FileHistory:
    """Same file format as prompt_toolkit's, so the old history keeps working."""

    def __init__(self, path):
        self.path, self.items = path, []
        try:
            entry = []
            for line in Path(path).read_text(encoding="utf-8", errors="replace").splitlines():
                if line.startswith("+"):
                    entry.append(line[1:])
                elif entry:
                    self.items.append("\n".join(entry))
                    entry = []
            if entry:
                self.items.append("\n".join(entry))
        except OSError:
            pass
        self.items = self.items[-1000:]

    def append(self, text):
        if not text or (self.items and self.items[-1] == text):
            return
        self.items.append(text)
        try:
            with open(self.path, "a", encoding="utf-8") as f:
                f.write(f"\n# {datetime.now()}\n" + "".join(f"+{x}\n" for x in text.split("\n")))
        except OSError:
            pass


class _Loop:
    def __init__(self, prompt):
        self.prompt = prompt

    def call_soon_threadsafe(self, fn):
        self.prompt.calls.append(fn)


class _PromptApp:
    def __init__(self, prompt):
        self.is_running, self.loop, self.current_buffer = False, _Loop(prompt), _Buffer()
        self.prompt = prompt

    def exit(self, result=None):
        self.prompt.forced = result


_EDITOR = {"active": None}


def run_in_terminal(fn):
    """Print something above the prompt that is being edited, then redraw it."""
    ed = _EDITOR["active"]
    if ed is None:
        return fn()
    ed.clear()
    fn()
    ed.draw()


class PromptSession:
    """A line editor: history (↑↓), slash-command completion menu (tab), a bottom toolbar, hotkeys."""

    def __init__(self, history=None, completer=None, complete_while_typing=False, style=None, bottom_toolbar=None,
                 key_bindings=None, **kw):
        self.history, self.completer, self.live_complete = history, completer, complete_while_typing
        self.toolbar, self.kb = bottom_toolbar, key_bindings or KeyBindings()
        self.app, self.calls, self.forced = _PromptApp(self), deque(), None

    def prompt(self, message, default="", is_password=False):
        if not sys.stdin.isatty():
            line = sys.stdin.readline()
            if not line:
                raise EOFError
            return line.rstrip("\n")
        self.msg = fragments(message if isinstance(message, list) else [("", message)])
        self.buf, self.pos, self.pw = list(default), len(default), is_password
        self.hist, self.hpos, self.saved = (self.history.items if self.history else []), None, ""
        self.menu, self.sel, self.below = [], -1, 0
        self.app.current_buffer.text, self.forced, self.app.is_running = default, None, True
        _EDITOR["active"] = self
        try:
            with Keys() as keys:
                self.update_menu()
                self.draw()
                while True:
                    while self.calls:
                        self.calls.popleft()()
                    if self.forced is not None:
                        self.finish()
                        return self.forced
                    k = keys.get(0.1)
                    if k is None:
                        continue
                    res = self.key(k)
                    if res is not None:
                        return res
                    self.app.current_buffer.text = "".join(self.buf)
                    self.draw()
        finally:
            _EDITOR["active"], self.app.is_running = None, False

    def text(self):
        return "".join(self.buf)

    def finish(self):
        self.clear()
        shown = "*" * len(self.buf) if self.pw else self.text()
        console.write(_ansi(self.msg.spans) + shown + "\n")

    def key(self, k):
        if k in self.kb.map:
            self.kb.map[k](_Event(self.app, k))
            if self.forced is not None:
                self.finish()
                return self.forced
            return None
        if k == "enter":
            if self.menu and self.sel >= 0:  # like prompt_toolkit: enter takes the highlighted completion
                self.accept_completion()
                return None
            text = self.text()
            self.finish()
            if self.history and text.strip() and not self.pw:
                self.history.append(text)
            return text
        if k == "c-c":
            self.finish()
            raise KeyboardInterrupt
        if k == "c-d":
            if not self.buf:
                self.finish()
                raise EOFError
            if self.pos < len(self.buf):
                del self.buf[self.pos]
        elif k == "tab" and self.menu:
            self.sel = max(self.sel, 0)
            self.accept_completion()
        elif k in ("up", "down") and self.menu and self.live_menu_open():
            self.sel = (self.sel + (1 if k == "down" else -1)) % len(self.menu)
            return None
        elif k == "up" and self.hist:
            if self.hpos is None:
                self.hpos, self.saved = len(self.hist), self.text()
            if self.hpos > 0:
                self.hpos -= 1
                self.set_text(self.hist[self.hpos])
            self.menu = []
            return None
        elif k == "down" and self.hpos is not None:
            self.hpos += 1
            self.set_text(self.saved if self.hpos >= len(self.hist) else self.hist[self.hpos])
            if self.hpos >= len(self.hist):
                self.hpos = None
            self.menu = []
            return None
        elif k == "left":
            self.pos = max(0, self.pos - 1)
        elif k == "right":
            self.pos = min(len(self.buf), self.pos + 1)
        elif k == "home":
            self.pos = 0
        elif k == "end":
            self.pos = len(self.buf)
        elif k == "backspace":
            if self.pos:
                self.pos -= 1
                del self.buf[self.pos]
        elif k == "delete":
            if self.pos < len(self.buf):
                del self.buf[self.pos]
        elif k == "c-u":
            del self.buf[:self.pos]
            self.pos = 0
        elif k == "c-k":
            del self.buf[self.pos:]
        elif k == "c-w":
            i = self.pos
            while i and self.buf[i - 1] == " ":
                i -= 1
            while i and self.buf[i - 1] != " ":
                i -= 1
            del self.buf[i:self.pos]
            self.pos = i
        elif k == "escape":
            self.menu, self.sel = [], -1
            return None
        elif len(k) == 1 and (k.isprintable() or k == " "):
            self.buf.insert(self.pos, k)
            self.pos += 1
            self.hpos = None
        else:
            return None
        self.update_menu()
        return None

    def live_menu_open(self):
        return self.hpos is None and (self.sel >= 0 or self.text().startswith("/"))

    def set_text(self, s):
        self.buf, self.pos = list(s), len(s)

    def update_menu(self):
        self.menu, self.sel = [], -1
        if self.completer and self.live_complete and not self.pw:
            self.menu = list(self.completer.get_completions(_Doc(self.text()[:self.pos]), None))[:8]

    def accept_completion(self):
        c = self.menu[self.sel]
        before = self.text()[:self.pos]
        new = before[:len(before) + c.start] + c.text
        self.set_text(new + self.text()[self.pos:])
        self.pos = len(new)
        self.menu, self.sel = [], -1

    def clear(self):
        console.write("\r\x1b[J")

    def draw(self):
        cols = max(20, console.width - 1)
        shown = "*" * len(self.buf) if self.pw else self.text()
        pw = cell_width(self.msg.plain)
        avail = max(5, cols - pw - 1)
        start = 0
        while cell_width(shown[start:self.pos]) > avail - 1:
            start += 1
        visible = "".join(_take_cells(shown[start:], avail))
        below = []
        for i, c in enumerate(self.menu):
            on = i == self.sel
            below.append(fragments([("class:completion-menu.completion" + (".current" if on else ""),
                                     f" {c.text:<12} "),
                                    ("class:completion-menu.meta.completion" + (".current" if on else ""),
                                     f" {c.meta[:max(0, cols - 16)]} ")]))
        if self.toolbar:
            tb = self.toolbar()
            below.append(fragments(tb if isinstance(tb, list) else [("", str(tb))]))
        out = "\r\x1b[J" + _ansi(self.msg.spans) + visible
        for t in below:
            out += "\n" + _ansi(t.lines(cols, wrap=False)[0])
        if below:
            out += f"\x1b[{len(below)}A"
        col = pw + cell_width(shown[start:self.pos])
        out += "\r" + (f"\x1b[{col}C" if col else "")
        console.write(out)


# ── palette ──
THEMES = {  # accent: prompt/selection · accent2: secondary · glow: spinner/logo end · warn: permission boxes
    "underground": {"accent": "#e23b4e", "accent2": "#c9a3a8", "glow": "#8f1d2c", "warn": "#e8b04b",
                    "border": "#262626", "menu": "#2a1216", "about": "black, ash and one red"},
    "ember":  {"accent": "#ff6a1a", "accent2": "#ffb347", "glow": "#ff2e2e", "warn": "#ffd23f",
               "border": "#6b2d0f", "menu": "#4a1f0a", "about": "orange fire"},
    "matrix": {"accent": "#39ff14", "accent2": "#8dff9e", "glow": "#00a83e", "warn": "#e6ff4d",
               "border": "#145c24", "menu": "#0f3d1a", "about": "green phosphor"},
    "amber":  {"accent": "#ffb000", "accent2": "#ffd27a", "glow": "#ff7b00", "warn": "#fff1a8",
               "border": "#5c3d00", "menu": "#4d3300", "about": "retro CRT terminal"},
    "ice":    {"accent": "#4cc9f0", "accent2": "#a0e9ff", "glow": "#4361ee", "warn": "#ffd166",
               "border": "#1d3557", "menu": "#16324f", "about": "cold blue"},
    "blood":  {"accent": "#e0001b", "accent2": "#ff6b6b", "glow": "#7a0010", "warn": "#ffb000",
               "border": "#4d0009", "menu": "#3d0008", "about": "dark red"},
    "mono":   {"accent": "#ffffff", "accent2": "#bdbdbd", "glow": "#7a7a7a", "warn": "#ffd166",
               "border": "#444444", "menu": "#333333", "about": "black & white (default)"},
    "neon":   {"accent": "#ff4fd8", "accent2": "#b388ff", "glow": "#00e5ff", "warn": "#ffb000",
               "border": "#5a2d82", "menu": "#3a1f5d", "about": "pink / violet / cyan"},
}
DIM, FAINT = "grey58", "grey39"
console = Console(highlight=False)
ACCENT = ACCENT2 = GLOW = WARN = BORDER = MENU_BG = ""
PT_STYLE = None
THEME = "mono"


def apply_theme(name):
    """Recolor everything; menus and the prompt pick it up live through STYLE (a DynamicStyle)."""
    global ACCENT, ACCENT2, GLOW, WARN, BORDER, MENU_BG, PT_STYLE, THEME
    THEME = name if name in THEMES else "mono"
    t = THEMES[THEME]
    ACCENT, ACCENT2, GLOW, WARN, BORDER, MENU_BG = (t["accent"], t["accent2"], t["glow"], t["warn"],
                                                    t["border"], t["menu"])
    PT_STYLE = Style.from_dict({
        "prompt": f"fg:{ACCENT} bold",
        "bottom-toolbar": "noreverse fg:#6c6c6c",
        "bottom-toolbar.accent": f"noreverse fg:{ACCENT2}",
        "bottom-toolbar.warn": f"noreverse fg:{WARN} bold",
        "rec": "fg:#ff3b3b bold",
        "meter": f"fg:{ACCENT}",
        "box": f"fg:{WARN}",
        "boxtitle": f"fg:{WARN} bold",
        "body": "fg:#e4e4e4",
        "add": "fg:#5fd75f",
        "del": "fg:#ff5f5f",
        "sel": f"fg:{ACCENT} bold",
        "group": f"fg:{ACCENT2} bold",
        "opt": "fg:#bcbcbc",
        "hint": "fg:#6c6c6c",
        "completion-menu": "bg:#0e0e0e fg:#9e9e9e",
        "completion-menu.completion.current": f"bg:{MENU_BG} fg:#ffffff bold",
        "completion-menu.meta.completion": "bg:#0e0e0e fg:#5a5a5a",
        "completion-menu.meta.completion.current": f"bg:{MENU_BG} fg:#d0d0d0",
    })


apply_theme("mono")
STYLE = DynamicStyle(lambda: PT_STYLE)

# The logo is NAME in a 3×4 pixel font, two pixel rows per text row in half blocks (▀ ▄ █), so a rename redraws it.
_FONT = {"a": "011 101 111 101", "b": "110 111 101 111", "c": "111 100 100 111", "d": "110 101 101 110",
         "e": "111 100 110 111", "f": "111 100 110 100", "g": "111 100 101 111", "h": "101 111 101 101",
         "i": "1 1 1 1", "j": "001 001 101 111", "k": "101 110 101 101", "l": "100 100 100 111",
         "m": "10001 11011 10101 10001", "n": "1001 1101 1011 1001", "o": "111 101 101 111", "p": "111 101 111 100",
         "q": "1110 1010 1010 1111", "r": "111 101 110 101", "s": "011 100 001 110", "t": "111 010 010 010",
         "u": "101 101 101 111", "v": "101 101 101 010", "w": "10001 10101 10101 01010", "x": "101 101 010 101",
         "y": "101 101 010 010", "z": "111 001 100 111", "0": "111 101 101 111", "1": "11 01 01 01",
         "2": "110 001 010 111", "3": "111 011 001 111", "4": "101 101 111 001", "5": "111 110 001 110",
         "6": "100 111 101 111", "7": "111 001 010 010", "8": "111 111 101 111", "9": "111 101 111 001",
         "-": "000 111 000 000"}


def _logo(name):
    rows = ["0".join(_FONT.get(c, _FONT["-"]).split()[r] for c in name.lower()) for r in range(4)]
    cell = {(1, 1): "█", (1, 0): "▀", (0, 1): "▄", (0, 0): " "}
    return ["".join(cell[rows[2 * j][x] == "1", rows[2 * j + 1][x] == "1"] for x in range(len(rows[0])))
            for j in (0, 1)]


LOGO = _logo(NAME)


def logo_color(i):
    """Colour of logo column i: a left-to-right gradient from the accent to the glow colour."""
    return blend(ACCENT, GLOW, i / max(len(LOGO[0]) - 1, 1))


def logo_text():
    return Text("\n").join(Text.assemble(*[(ch, f"bold {logo_color(i)}") for i, ch in enumerate(line)])
                           for line in LOGO)


VERBS = [
    "Hacking the mainframe", "Rerouting packets", "Overclocking", "Decrypting", "Compiling thoughts",
    "Jacking in", "Pinging the void", "Scanning frequencies", "Soldering logic", "Spinning up neurons",
    "Defragmenting", "Tracing routes", "Booting brain.exe", "Calibrating reality", "Bending spacetime",
    "Reticulating splines", "Warming up the GPU", "Consulting the oracle",
]

COMMANDS = {
    "/model": "pick a model",
    "/provider": "switch provider + API key",
    "/hud": "live system dashboard",
    "/wifi": "scan & connect to Wi-Fi",
    "/memory": "what it remembers about you",
    "/talk": "speak to it (or ctrl+space / F2)",
    "/speak": "read replies aloud on/off",
    "/learn": "quiz + your command cheatsheet",
    "/skills": "what it taught itself: skills + lessons",
    "/undo": "revert the last file change",
    "/theme": "change colors",
    "/rain": "screensaver",
    "/fx": "animations on/off",
    "/icons": "language icons: emoji / nerd font / badge",
    "/status": "system status",
    "/reflexes": "if-then rules the deck runs by itself",
    "/fallback": "switch provider when one hits its limit",
    "/mesh": "talk to your other decks",
    "/devices": "calculators, Arduino/ESP32, LoRa, SMS, MQTT",
    "/wiring": "photo check before GPIO writes on/off",
    "/web": "web UI for your phone (same Wi-Fi)",
    "/discord": "control the deck from Discord",
    "/clear": "new conversation",
    "/yolo": "toggle auto-approve",
    "/key": "change API key",
    "/help": "help",
    "/exit": "quit",
}


# ───────────────────────────── UI ─────────────────────────────

def blend(c1, c2, t):
    a = [int(c1[i:i + 2], 16) for i in (1, 3, 5)]
    b = [int(c2[i:i + 2], 16) for i in (1, 3, 5)]
    return "#" + "".join(f"{round(x + (y - x) * t):02x}" for x, y in zip(a, b))


def gradient(s, c1=None, c2=None):
    c1, c2 = c1 or ACCENT, c2 or GLOW
    out = Text()
    n = max(len(s) - 1, 1)
    for i, ch in enumerate(s):
        out.append(ch, style=f"bold {blend(c1, c2, i / n)}")
    return out


def short_path(p):
    home = str(Path.home())
    return "~" + p[len(home):] if p.startswith(home) else p


TURN = {"t0": None}  # start of the current turn: the spinner's clock keeps running across phases
REMOTE = threading.local()  # .hub is set while a turn runs for the web UI / Discord (see the remote section)


def emit(kind, **data):
    """Mirror what the terminal shows to the remote hub, if this thread runs a remote turn."""
    hub = getattr(REMOTE, "hub", None)
    if hub:
        hub.publish(kind, **data)


def remote():
    return getattr(REMOTE, "hub", None) is not None


class Thinking:
    """A hex counter ticking in front of the label. Use as a context manager.
    The label can change mid-flight (set()); the elapsed time counts from the start of the turn."""

    def __init__(self, label=None):
        self.label = label or random.choice(VERBS)
        self.detail, self.badge = "", None
        self.anim0 = time.monotonic()

    def set(self, label, detail="", badge=None):
        if label != self.label or detail != self.detail:
            emit("busy", label=label, detail=detail)
        self.label, self.detail, self.badge = label, detail, badge

    def __rich__(self):
        now = time.monotonic()
        t = now - self.anim0
        elapsed = now - (TURN["t0"] or self.anim0)
        out = Text.assemble((f"0x{int(t * 29) * 48271 % 65536:04x}", f"bold {ACCENT}"), " ")
        if self.badge is not None:
            out += self.badge + Text(" ")
        out += Text(self.label + "…", style="#cccccc")
        if self.detail:
            out += Text(f"  {self.detail}", style="bold green")
        return out + Text(f"  ({int(elapsed)}s · ctrl+c to stop)", style=FAINT)

    def __enter__(self):
        emit("busy", label=self.label, detail=self.detail)
        self.live = Live(self, console=console, refresh_per_second=24 if (os.cpu_count() or 1) > 1 else 6, transient=True)
        self.live.__enter__()
        return self

    def __exit__(self, *exc):
        self.live.__exit__(*exc)


def flush_input():
    """Drop keys pressed while the agent was busy, so a stray Enter can't auto-pick an option."""
    try:
        if IS_WIN:
            import msvcrt
            while msvcrt.kbhit():
                msvcrt.getwch()
        else:
            import termios
            termios.tcflush(sys.stdin, termios.TCIFLUSH)
    except Exception:
        pass


def choose(options, title=None, body=None, start=0, hint="↑↓ move · enter select · esc cancel", on_move=None):
    """Inline arrow-key picker. Returns the chosen index, or None on esc / ctrl+c."""
    flush_input()
    state = {"i": max(0, min(start, len(options) - 1))}
    kb = KeyBindings()

    @kb.add("up")
    @kb.add("s-tab")
    def _up(e):
        state["i"] = (state["i"] - 1) % len(options)
        if on_move:
            on_move(state["i"])

    @kb.add("down")
    @kb.add("tab")
    def _down(e):
        state["i"] = (state["i"] + 1) % len(options)
        if on_move:
            on_move(state["i"])

    @kb.add("enter")
    def _ok(e):
        e.app.exit(result=state["i"])

    @kb.add("escape", eager=True)
    @kb.add("c-c")
    def _cancel(e):
        e.app.exit(result=None)

    for n in range(min(len(options), 9)):
        kb.add(str(n + 1))(lambda e, n=n: e.app.exit(result=n))

    body_lines = []
    for line in (body or "").splitlines()[:14]:
        body_lines.append(line if len(line) < 300 else line[:300] + "…")

    def render():
        out = []
        if title:
            out += [("class:box", "╭─ "), ("class:boxtitle", title), ("", "\n")]
            for line in body_lines:
                cls = "class:add" if line.startswith("+") else "class:del" if line.startswith("-") else "class:body"
                out += [("class:box", "│ "), (cls, line), ("", "\n")]
            out += [("class:box", "╰─"), ("", "\n")]
        for i, o in enumerate(options):
            num = f"{i + 1}. " if i < 9 else "   "
            if i == state["i"]:
                out.append(("class:sel", f" ❯ {num}{o}\n"))
            else:
                out.append(("class:opt", f"   {num}{o}\n"))
        out.append(("class:hint", f"   {hint}"))
        return out

    app = Application(
        layout=Layout(Window(FormattedTextControl(render, show_cursor=False), wrap_lines=True,
                             dont_extend_height=True)),
        key_bindings=kb, style=STYLE, full_screen=False, erase_when_done=True,
    )
    return app.run()


TYPE_MODEL = "__type__"


def choose_model(ids, current, title="Model"):
    """Folder-style picker for long model lists: 'vendor/model' ids grouped by vendor,
    type to search, scrolls inside the terminal. Returns a model id, TYPE_MODEL, or None."""
    flush_input()
    groups, loose = {}, []
    for m in ids:
        if "/" in m:
            groups.setdefault(m.split("/", 1)[0], []).append(m)
        else:
            loose.append(m)
    st = {"cur": 0, "top": 0, "q": "", "open": set()}
    if "/" in current:
        st["open"].add(current.split("/", 1)[0])

    def rows():
        q = st["q"].lower()
        out = [] if q else [("type", None, "✎ type a model name…")]
        out += [("model", m, m) for m in loose if q in m.lower()]
        for g in sorted(groups, key=str.lower):
            items = [m for m in groups[g] if q in m.lower()]
            if not items:
                continue
            is_open = bool(q) or g in st["open"]
            out.append(("group", g, f"{'▾' if is_open else '▸'} {g}  ({len(items)})"))
            if is_open:
                out += [("model", m, "    " + m.split("/", 1)[1]) for m in items]
        return out

    r0 = rows()
    st["cur"] = next((i for i, r in enumerate(r0) if r[0] == "model" and r[1] == current), 0)

    def clamp():
        n = len(rows())
        st["cur"] = max(0, min(st["cur"], n - 1))

    def visible():
        return max(5, shutil.get_terminal_size().lines - 7)

    kb = KeyBindings()

    @kb.add("up")
    def _up(e):
        st["cur"] -= 1
        clamp()

    @kb.add("down")
    def _down(e):
        st["cur"] += 1
        clamp()

    @kb.add("pageup")
    def _pgup(e):
        st["cur"] -= visible()
        clamp()

    @kb.add("pagedown")
    def _pgdn(e):
        st["cur"] += visible()
        clamp()

    @kb.add("right")
    def _open(e):
        kind, val, _ = rows()[st["cur"]]
        if kind == "group":
            st["open"].add(val)

    @kb.add("left")
    def _close(e):
        rs = rows()
        kind, val, _ = rs[st["cur"]]
        g = val if kind == "group" else (val.split("/", 1)[0] if kind == "model" and val and "/" in val else None)
        if g and not st["q"]:
            st["open"].discard(g)
            st["cur"] = next(i for i, r in enumerate(rows()) if r[0] == "group" and r[1] == g)

    @kb.add("enter")
    def _enter(e):
        kind, val, _ = rows()[st["cur"]]
        if kind == "group":
            st["open"] ^= {val}
        elif kind == "type":
            e.app.exit(result=TYPE_MODEL)
        else:
            e.app.exit(result=val)

    @kb.add("backspace")
    def _bs(e):
        st["q"] = st["q"][:-1]
        clamp()

    @kb.add("escape", eager=True)
    def _esc(e):
        if st["q"]:
            st["q"] = ""
            clamp()
        else:
            e.app.exit(result=None)

    @kb.add("c-c")
    def _cancel(e):
        e.app.exit(result=None)

    @kb.add("<any>")
    def _type(e):
        ch = e.data
        if len(ch) == 1 and ch.isprintable():
            st["q"] += ch
            st["cur"] = next((i for i, r in enumerate(rows()) if r[0] == "model"), 0)

    def render():
        rs, vis = rows(), visible()
        if st["cur"] < st["top"]:
            st["top"] = st["cur"]
        elif st["cur"] >= st["top"] + vis:
            st["top"] = st["cur"] - vis + 1
        st["top"] = max(0, min(st["top"], max(0, len(rs) - vis)))
        out = [("class:box", "╭─ "), ("class:boxtitle", title), ("", "\n")]
        if st["q"]:
            out += [("class:box", "│ "), ("class:sel", f"search: {st['q']}"), ("class:hint", "▏"), ("", "\n")]
        out += [("class:box", "╰─"), ("", "\n")]
        if st["top"] > 0:
            out.append(("class:hint", f"     ↑ {st['top']} more\n"))
        for i in range(st["top"], min(len(rs), st["top"] + vis)):
            kind, val, label = rs[i]
            mark = " ●" if kind == "model" and val == current else ""
            if i == st["cur"]:
                out.append(("class:sel", f" ❯ {label}{mark}\n"))
            else:
                out.append(("class:group" if kind == "group" else "class:opt", f"   {label}{mark}\n"))
        if not rs:
            out.append(("class:hint", "   nothing matches\n"))
        below = len(rs) - st["top"] - vis
        if below > 0:
            out.append(("class:hint", f"     ↓ {below} more\n"))
        out.append(("class:hint", "   ↑↓ move · → open · ← close · enter select · type to search · esc"))
        return out

    app = Application(
        layout=Layout(Window(FormattedTextControl(render, show_cursor=False), dont_extend_height=True)),
        key_bindings=kb, style=STYLE, full_screen=False, erase_when_done=True,
    )
    return app.run()


CJK = re.compile(r"[\u3000-\u303f\u3040-\u30ff\u3400-\u4dbf\u4e00-\u9fff\uac00-\ud7af\uff00-\uffef]+")


def _say_grid(body):
    g = Table.grid(padding=(0, 1))
    g.add_column(width=1, no_wrap=True)
    g.add_column()
    g.add_row(Text("◆", style=ACCENT), body)
    return g


def say(text):
    emit("say", text=text)
    if FX["on"] and console.is_terminal and len(text) < 4000:
        steps = max(1, min(28, len(text) // 6))  # whole reveal stays under ~0.7 s
        with Live(console=console, transient=True, auto_refresh=False) as live:
            for k in range(1, steps + 1):
                live.update(_say_grid(Text(text[: len(text) * k // steps] + "▌", style="grey85")), refresh=True)
                time.sleep(0.024)
    console.print(_say_grid(Markdown(text)))


def fail(markup):
    """An error line: rich markup on the terminal, plain text for the web UI / Discord."""
    try:
        plain = Text.from_markup(markup).plain
    except Exception:
        plain = re.sub(r"\[/?[^\]]*\]", "", markup)
    emit("error", text=plain)
    console.print(markup)


def tool_line(name, arg="", mark="◇", style=None):
    style = style or GLOW
    emit("tool", name=name, arg=str(arg), mark=mark, bad=style in ("red", "#ff6b6b"))
    console.print(Text.assemble((f"{mark} ", style), (name, "bold"), (f"  {arg}" if arg else "", "grey70")))


LANGS = {  # extension -> (badge text, background, foreground) — GitHub's language colors
    "py": ("py", "#3572A5", "#ffd43b"), "js": ("js", "#f1e05a", "#000000"), "mjs": ("js", "#f1e05a", "#000000"),
    "ts": ("ts", "#3178c6", "#ffffff"), "tsx": ("tsx", "#3178c6", "#ffffff"), "jsx": ("jsx", "#f1e05a", "#000000"),
    "html": ("html", "#e34c26", "#ffffff"), "css": ("css", "#563d7c", "#ffffff"), "sh": ("sh", "#89e051", "#000000"),
    "bash": ("sh", "#89e051", "#000000"), "ps1": ("ps1", "#012456", "#ffffff"), "c": ("c", "#555555", "#ffffff"),
    "h": ("h", "#555555", "#ffffff"), "cpp": ("c++", "#f34b7d", "#ffffff"), "rs": ("rs", "#dea584", "#000000"),
    "go": ("go", "#00ADD8", "#000000"), "java": ("java", "#b07219", "#ffffff"), "json": ("json", "#cbcb41", "#000000"),
    "md": ("md", "#083fa1", "#ffffff"), "yml": ("yml", "#cb171e", "#ffffff"), "yaml": ("yml", "#cb171e", "#ffffff"),
    "toml": ("toml", "#9c4221", "#ffffff"), "lua": ("lua", "#000080", "#ffffff"), "rb": ("rb", "#701516", "#ffffff"),
    "php": ("php", "#4F5D95", "#ffffff"), "ino": ("ino", "#00979D", "#ffffff"), "sql": ("sql", "#e38c00", "#000000"),
    "txt": ("txt", "#3a3a3a", "#dddddd"), "cfg": ("cfg", "#3a3a3a", "#dddddd"), "ini": ("ini", "#3a3a3a", "#dddddd"),
}


# Language "logos": emoji work in most modern terminals; Nerd Font glyphs are the real logos
# but need a Nerd Font (e.g. "CaskaydiaCove Nerd Font") set in the terminal. /icons switches.
EMOJI = {"py": "🐍", "js": "🟨", "mjs": "🟨", "jsx": "⚛️", "ts": "🔷", "tsx": "⚛️", "html": "🌐", "css": "🎨",
         "sh": "🐚", "bash": "🐚", "ps1": "🐚", "c": "⚙️", "h": "⚙️", "cpp": "⚙️", "rs": "🦀", "go": "🐹",
         "java": "☕", "json": "📦", "md": "📝", "yml": "🔧", "yaml": "🔧", "toml": "🔧", "ini": "🔧", "cfg": "🔧",
         "lua": "🌙", "rb": "💎", "php": "🐘", "ino": "🔌", "sql": "🗄️", "txt": "📄"}
NERD = {"py": "", "js": "", "mjs": "", "jsx": "", "ts": "", "tsx": "",
        "html": "", "css": "", "sh": "", "bash": "", "ps1": "", "c": "",
        "h": "", "cpp": "", "rs": "", "go": "", "java": "", "json": "",
        "md": "", "lua": "", "rb": "", "php": "", "sql": ""}
ICONS = {"style": "emoji" if IS_WIN else "badge"}


def lang_badge(name):
    ext = name.rsplit(".", 1)[-1].lower() if "." in name else ""
    label, bg, fg = LANGS.get(ext, (ext[:4] or "file", "#3a3a3a", "#dddddd"))
    style = ICONS["style"]
    if style == "emoji":
        return Text(EMOJI.get(ext, "📄")) + Text(f" {label}", style=f"bold {bg if bg != '#3a3a3a' else fg}")
    if style == "nerd":
        r, g, b = (int(bg[i:i + 2], 16) for i in (1, 3, 5))
        color = bg if (0.299 * r + 0.587 * g + 0.114 * b) > 110 else fg  # keep it readable on a dark terminal
        return Text(NERD.get(ext, ""), style=f"bold {color}") + Text(f" {label}", style=f"bold {color}")
    return Text(f" {label} ", style=f"bold {fg} on {bg}")


def line_diff(old, new, context=1):
    """Unified-diff lines (without file headers) plus counts of added/removed lines."""
    import difflib
    out, added, removed = [], 0, 0
    for line in difflib.unified_diff(old.splitlines(), new.splitlines(), lineterm="", n=context):
        if line.startswith(("---", "+++")):
            continue
        if line.startswith("@@"):
            out.append("…")
            continue
        added += line.startswith("+")
        removed += line.startswith("-")
        out.append(line)
    return out, added, removed


def edit_line(verb, path, added, removed):
    emit("tool", name=verb, arg=f"{short_path(str(path))}  +{added} −{removed}", mark="✎")
    console.print(Text.assemble(("✎︎ ", GLOW), (verb, "bold"), "  ") + lang_badge(path.name) +
                  Text.assemble("  ", (short_path(str(path)), "grey70"), "  ",
                                (f"+{added}", "bold green"), " ", (f"−{removed}", "bold red")))


def show_diff(diff, max_lines=8):
    shown = [d for d in diff if d != "…"][:max_lines]
    emit("diff", lines=[d[:300] for d in diff if d != "…"][:60])
    for line in shown:
        style = "green" if line.startswith("+") else "red" if line.startswith("-") else FAINT
        console.print(Text("  │ ", style=FAINT) + Text(line[:150], style=style))
    rest = len([d for d in diff if d != "…"]) - len(shown)
    if rest > 0:
        console.print(Text(f"  │ … +{rest} more changed lines", style=FAINT))


def tool_out(text, max_lines=4, style=DIM):
    lines = text.rstrip().splitlines() or ["(empty)"]
    emit("out", text=clip(text.rstrip() or "(empty)", 3000), bad=style in ("red", "#ff6b6b"))
    for i, line in enumerate(lines[:max_lines]):
        console.print(Text("  └ " if i == 0 else "    ", style=FAINT) + Text(line[:160], style=style))
    if len(lines) > max_lines:
        console.print(Text(f"    … +{len(lines) - max_lines} lines", style=FAINT))


class SlashCompleter(Completer):
    def get_completions(self, document, complete_event):
        t = document.text_before_cursor
        if t.startswith("/") and " " not in t:
            for c, d in COMMANDS.items():
                if c.startswith(t):
                    yield Completion(c, start_position=-len(t), display_meta=d)


# ───────────────────────────── config ─────────────────────────────

def load_config():
    cfg = {"provider": "groq", "keys": {}, "models": {}, "auto_approve": False}
    if CONF_FILE.exists():
        try:
            cfg.update(json.loads(CONF_FILE.read_text(encoding="utf-8")))
        except (OSError, json.JSONDecodeError) as e:
            console.print(f"[red]Could not read {CONF_FILE}: {e}[/]")
    return cfg


def save_config(cfg):
    CONF_DIR.mkdir(parents=True, exist_ok=True)
    CONF_FILE.write_text(json.dumps(cfg, indent=2, ensure_ascii=False), encoding="utf-8")
    try:
        CONF_FILE.chmod(0o600)  # the file holds the API key
    except OSError:
        pass


def text_input(label, default="", password=False):
    """One-line input field. Returns the text, or None on ctrl+c / ctrl+d."""
    if remote():  # nobody at the keyboard; secrets like the sudo password are never asked for remotely
        emit("error", text=f"'{label}' can only be entered on the deck itself.")
        return None
    flush_input()
    try:
        return PromptSession(style=STYLE).prompt(
            [("class:prompt", f"  {label} › ")], default=default, is_password=password).strip()
    except (EOFError, KeyboardInterrupt):
        return None


KEY_HELP = {  # what to click on the key page
    "groq": "sign in (Google / GitHub works) → Create API Key → copy",
    "cerebras": "sign in → API Keys → copy the key",
    "gemini": "sign in with Google → Create API key → copy",
    "openrouter": "sign in → Create Key → copy (models ending in :free cost nothing)",
    "pollinations": "sign in → create a key → copy",
    "coarena": "sign in → accept the Model API terms → Create key → copy (free, no card)",
    "mistral": "sign in → choose the free Experiment plan → Create new key → copy",
    "nvidia": "sign in (free NVIDIA developer account) → Generate API Key → copy (starts with nvapi-)",
    "huggingface": "sign in → Create new token → Fine-grained → tick 'Make calls to Inference Providers' → copy",
    "zai": "sign up → API Keys → Create → copy (the GLM *-flash models are free)",
    "requesty": "sign up (free plan, no card) → Create API key → copy; models priced 0 are the free ones",
    "openai": "sign in → add billing → Create new secret key → copy",
    "deepseek": "sign in → top up a little → Create new API key → copy",
}


def can_open_browser():
    if IS_WIN or sys.platform == "darwin":
        return True
    return bool(os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY")) and not os.environ.get("SSH_TTY")


def open_page(url):
    """Open a page for the user when there's a desktop; over SSH just show it."""
    if can_open_browser():
        try:
            import webbrowser
            if webbrowser.open(url):
                tool_out("opened in your browser")
        except Exception:
            pass


FREELLMAPI_URLS = ("http://127.0.0.1:31415/v1",  # the desktop app (tray)
                   "http://localhost:3001/v1")    # Docker / the server install


def freellmapi_find(cfg):
    """Look for a running FreeLLMAPI router (the saved address, the desktop app, Docker). Saves and returns it."""
    saved = cfg.get("base_urls", {}).get("freellmapi")
    for base in ([saved] if saved else []) + [u for u in FREELLMAPI_URLS if u != saved]:
        try:
            urllib.request.urlopen(base.rstrip("/") + "/models", timeout=1.5).close()
        except urllib.error.HTTPError:
            pass  # it answered (401 without a key): the router is running
        except (urllib.error.URLError, OSError, ValueError):
            continue
        cfg.setdefault("base_urls", {})["freellmapi"] = base
        return base
    return None


def freellmapi_ready(cfg):
    """FreeLLMAPI is a router you run yourself; its key only exists once it's installed. Explain if it isn't."""
    base = freellmapi_find(cfg)
    if base:
        dash = re.sub(r"/v1/?$", "", base) + "/keys"  # the dashboard page; the /v1 address is for programs
        console.print(Text.assemble(("  found your FreeLLMAPI router · its dashboard: ", FAINT), (dash, GLOW)))
        tool_out("1. on that page add your providers' keys (Groq, Gemini, Cerebras…)" + chr(10) +
                 "2. copy the unified key (top of the page, or tray icon → Copy Key) and paste it below")
        open_page(dash)
        return True
    console.print(Panel(Text.assemble(
        ("FreeLLMAPI isn't running on this computer.\n", ""),
        ("It's a separate app that pools free AI providers. Its key comes from the app itself:\n\n", DIM),
        ("1. ", ACCENT), "install and start it: the Windows/macOS app (tray) or Docker\n",
        ("   ", ""), ("https://github.com/tashfeenahmed/freellmapi", GLOW), "\n",
        ("2. ", ACCENT), "tray icon → Open Dashboard → Keys → add keys of free providers\n",
        ("3. ", ACCENT), "tray icon → Copy Key, then /provider → freellmapi again\n",
        ("   On another computer? /provider → custom with its address and key.\n\n", DIM),
        ("Simpler: pick groq, cerebras or gemini directly; vyxlm's own /fallback switches "
         "between them when one hits its limit.", DIM)),
        title="FreeLLMAPI", border_style=BORDER, box=box.ROUNDED, expand=False))
    return False


def prompt_key(cfg, provider):
    """Ask for an API key with hidden input and save it. Returns True if saved."""
    p = PROVIDERS[provider]
    if not p["env_key"]:
        console.print(f"[{DIM}]This provider needs no key.[/]")
        return False
    if provider == "freellmapi":
        if not freellmapi_ready(cfg):
            return False
    elif p["key_url"]:
        console.print(Text.assemble(("  get a key: ", FAINT), (p["key_url"], GLOW)))
        if provider in KEY_HELP:
            tool_out(KEY_HELP[provider])
        open_page(p["key_url"])
    key = text_input("unified key from the router" if provider == "freellmapi" else f"{provider} API key (paste, hidden)",
                     password=True)
    if not key:
        console.print(f"[{WARN}]Empty — nothing saved.[/]")
        return False
    cfg.setdefault("keys", {})[provider] = key
    save_config(cfg)
    tool_line("key saved", f"{provider} …{key[-4:]}", mark="✓", style="green")
    return True


URL_PROVIDERS = ("custom", "freellmapi")  # providers whose address the user may need to type


def pick_provider(cfg, name=None):
    """Choose a provider (a menu, unless named), ask for its key or URL, and make it the active one.
    Returns the provider name, or None if cancelled."""
    names = list(PROVIDERS)
    if name is None:
        keys = cfg.get("keys", {})
        cur = cfg.get("provider", "groq")
        c = choose([f"{n:<13} {PROVIDERS[n]['about']}" + ("   ✓ key" if keys.get(n) else "") for n in names],
                   title="Provider · free: groq, cerebras, gemini, mistral, coarena, nvidia, zai… · offline: ollama",
                   start=names.index(cur) if cur in names else 0)
        if c is None:
            return None
        name = names[c]
    if name == "freellmapi":
        pass  # found (or explained) by freellmapi_ready() in prompt_key
    elif name in URL_PROVIDERS:
        url = text_input("base URL (e.g. http://host:8000/v1)",
                         default=cfg.get("base_urls", {}).get(name) or PROVIDERS[name]["base_url"] or "")
        if not url:
            return None
        cfg.setdefault("base_urls", {})[name] = url
    if PROVIDERS[name]["env_key"] and not prompt_key(cfg, name) and name != "custom":
        return None
    if name == "ollama":
        tool_out("needs Ollama running on this machine: curl -fsSL https://ollama.com/install.sh | sh "
                 "&& ollama pull qwen2.5:3b")
    cfg["provider"] = name
    save_config(cfg)
    if name == "freellmapi":
        tool_out("the key is the router's unified key (its dashboard → Keys). Router: "
                 "https://github.com/tashfeenahmed/freellmapi")
    tool_line("provider", f"{name} is active · change any time with /provider", mark="✓", style="green")
    return name


# ───────────────────────────── helpers ─────────────────────────────

def clip(text, limit=MAX_TOOL_OUTPUT):
    if len(text) <= limit:
        return text
    half = limit // 2
    return f"{text[:half]}\n... [{len(text) - limit} chars cut] ...\n{text[-half:]}"


def read_sys(path):
    try:
        return Path(path).read_text(errors="ignore").strip().strip("\x00")
    except OSError:
        return None


def run_quiet(cmd):
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, errors="replace", timeout=5)
        return (r.stdout or "").strip() if r.returncode == 0 else None
    except (OSError, subprocess.SubprocessError):
        return None


SUDO_RE = re.compile(r"(^|[;&|(`\s])sudo(?=\s)")


def os_name():
    m = re.search(r'PRETTY_NAME="([^"]+)"', read_sys("/etc/os-release") or "")
    return m.group(1) if m else platform.platform()


def desktop_session():
    t = os.environ.get("XDG_SESSION_TYPE")
    if t:
        return t
    if os.environ.get("WAYLAND_DISPLAY"):
        return "wayland"
    return "x11" if os.environ.get("DISPLAY") else "none detected (maybe SSH or a text console)"


def gui_env():
    """Environment that lets GUI apps appear on the deck's screen even when we run over SSH/TTY."""
    env = os.environ.copy()
    if IS_WIN:
        return env
    runtime = env.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}"
    env.setdefault("XDG_RUNTIME_DIR", runtime)
    if not env.get("WAYLAND_DISPLAY") and not env.get("DISPLAY"):
        for name in ("wayland-0", "wayland-1"):
            if os.path.exists(os.path.join(runtime, name)):
                env["WAYLAND_DISPLAY"] = name
                break
        env["DISPLAY"] = ":0"
    return env


# ───────────────────────────── LLM client ─────────────────────────────
# Plain urllib instead of the openai SDK: no pydantic/httpx, so it installs on any Pi (armv6 too).

class APIError(Exception):
    def __init__(self, status, message):
        super().__init__(message)
        self.status, self.message = status, message


class LLM:
    def __init__(self, base_url, api_key, timeout=120):
        self.base = (base_url or "").rstrip("/")
        self.key, self.timeout = api_key, timeout
        self.last_headers, self.last_usage = {}, None

    @staticmethod
    def _error_text(err):
        if isinstance(err, dict):
            msg = err.get("message", str(err))
            return msg + (f" ({err['code']})" if err.get("code") else "")
        return str(err)

    def _open(self, path, body=None, data=None, content_type="application/json", retries=2):
        """Open a request with retries; maps every failure to APIError. Caller closes the response."""
        if body is not None:
            data = json.dumps(body).encode()
        headers = {"Authorization": f"Bearer {self.key}", "User-Agent": f"{NAME}/{VERSION}",
                   "Accept": "application/json, text/event-stream"}
        if data is not None:
            headers["Content-Type"] = content_type
        req = urllib.request.Request(self.base + path, data=data, headers=headers,
                                     method="POST" if data is not None else "GET")
        for attempt in range(retries + 1):
            try:
                r = urllib.request.urlopen(req, timeout=self.timeout)
                self.last_headers = {k.lower(): v for k, v in r.headers.items()}
                return r
            except urllib.error.HTTPError as e:
                raw = e.read().decode("utf-8", "replace")
                try:
                    msg = self._error_text(json.loads(raw).get("error", raw))
                except (ValueError, AttributeError):
                    msg = raw[:300] or e.reason
                if e.code >= 500 and attempt < retries:
                    time.sleep(1.5 * (attempt + 1))
                    continue
                raise APIError(e.code, msg)
            except (urllib.error.URLError, TimeoutError, ConnectionError, socket.timeout) as e:
                if attempt < retries:
                    time.sleep(1.5 * (attempt + 1))
                    continue
                raise APIError(0, str(getattr(e, "reason", e)))

    def _request(self, path, **kw):
        with self._open(path, **kw) as r:
            res = json.loads(r.read().decode("utf-8"))
        self.last_usage = res.get("usage") if isinstance(res, dict) else None
        return res

    def chat(self, **payload):
        return self._request("/chat/completions", body=payload)["choices"][0]["message"]

    def chat_stream(self, on_event=None, **payload):
        """Streaming chat (SSE). on_event(kind, data) gets 'reasoning' / 'text' / 'tool' as they arrive,
        so the UI can show what the model is doing. Returns the assembled assistant message."""
        payload = dict(payload, stream=True, stream_options={"include_usage": True})
        text, calls, usage = [], {}, None
        try:
            with self._open("/chat/completions", body=payload) as r:
                for raw in r:
                    line = raw.decode("utf-8", "replace").strip()
                    if not line.startswith("data:"):
                        continue
                    data = line[5:].strip()
                    if data == "[DONE]":
                        break
                    chunk = json.loads(data)
                    if chunk.get("error"):
                        raise APIError(400, self._error_text(chunk["error"]))
                    usage = chunk.get("usage") or (chunk.get("x_groq") or {}).get("usage") or usage
                    for choice in chunk.get("choices") or []:
                        delta = choice.get("delta") or {}
                        if delta.get("reasoning") or delta.get("reasoning_content"):
                            on_event and on_event("reasoning", None)
                        if delta.get("content"):
                            text.append(delta["content"])
                            on_event and on_event("text", None)
                        for tc in delta.get("tool_calls") or []:
                            slot = calls.setdefault(tc.get("index", len(calls)), {
                                "id": "", "type": "function", "function": {"name": "", "arguments": ""}})
                            slot["id"] = tc.get("id") or slot["id"]
                            fn_ = tc.get("function") or {}
                            slot["function"]["name"] += fn_.get("name") or ""
                            slot["function"]["arguments"] += fn_.get("arguments") or ""
                            on_event and on_event("tool", slot)
        except (ConnectionError, TimeoutError, socket.timeout) as e:
            raise APIError(0, f"stream interrupted: {e}")
        self.last_usage = usage
        msg = {"role": "assistant", "content": "".join(text) or None}
        if calls:
            msg["tool_calls"] = [dict(calls[i], id=calls[i]["id"] or f"call_{i}") for i in sorted(calls)]
        return msg

    def models(self):
        return [m["id"] for m in self._request("/models").get("data", [])]

    def transcribe(self, audio, model, filename="speech.wav"):
        boundary = uuid.uuid4().hex
        parts = [f'--{boundary}\r\nContent-Disposition: form-data; name="model"\r\n\r\n{model}\r\n'.encode(),
                 f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="{filename}"\r\n'
                 f"Content-Type: application/octet-stream\r\n\r\n".encode(), audio,
                 f"\r\n--{boundary}--\r\n".encode()]
        res = self._request("/audio/transcriptions", data=b"".join(parts),
                            content_type=f"multipart/form-data; boundary={boundary}")
        return res.get("text", "").strip()


# ───────────────────────────── system status ─────────────────────────────

def _cpu_times():
    vals = [int(x) for x in (read_sys("/proc/stat") or "cpu 0 0 0 0").splitlines()[0].split()[1:]]
    idle = vals[3] + (vals[4] if len(vals) > 4 else 0)
    return idle, sum(vals)


def _linux_stats(s):
    """Everything from /proc and /sys — no psutil, works on every Pi."""
    i1, t1 = _cpu_times()
    time.sleep(0.3)
    i2, t2 = _cpu_times()
    s["cpu_percent"] = round(100 * (1 - (i2 - i1) / max(t2 - t1, 1)), 1)
    f = read_sys("/sys/devices/system/cpu/cpu0/cpufreq/scaling_cur_freq")
    s["cpu_mhz"] = int(f) // 1000 if f and f.isdigit() else None
    up = read_sys("/proc/uptime")
    s["uptime_min"] = int(float(up.split()[0]) / 60) if up else None
    mem = {}
    for line in (read_sys("/proc/meminfo") or "").splitlines():
        k, _, v = line.partition(":")
        mem[k] = int(v.split()[0]) / 2**20 if v.strip() else 0  # GB
    if mem.get("MemTotal"):
        used = mem["MemTotal"] - mem.get("MemAvailable", 0)
        s["ram"] = f"{used:.1f}/{mem['MemTotal']:.1f} GB ({100 * used / mem['MemTotal']:.0f}%)"
        s["swap"] = f"{mem.get('SwapTotal', 0) - mem.get('SwapFree', 0):.1f}/{mem.get('SwapTotal', 0):.1f} GB"
    s["battery"] = "not found"
    for ps in Path("/sys/class/power_supply").glob("*"):
        if read_sys(ps / "type") == "Battery" and read_sys(ps / "capacity"):
            s["battery"] = f"{read_sys(ps / 'capacity')}% ({(read_sys(ps / 'status') or '').lower()})"
            break
    s["wifi_ssid"] = run_quiet(["iwgetid", "-r"]) or None
    ips = {}
    for line in (run_quiet(["ip", "-4", "-o", "addr", "show"]) or "").splitlines():
        parts = line.split()
        if len(parts) > 3 and parts[1] != "lo":
            ips[parts[1]] = parts[3].split("/")[0]
    s["ip"] = ips


def _psutil_stats(s):
    """Windows (test builds): psutil if present."""
    try:
        import psutil
    except ImportError:
        return
    s["cpu_percent"] = psutil.cpu_percent(interval=0.3)
    freq = psutil.cpu_freq()
    s["cpu_mhz"] = int(freq.current) if freq else None
    s["uptime_min"] = int((time.time() - psutil.boot_time()) / 60)
    vm, sw = psutil.virtual_memory(), psutil.swap_memory()
    s["ram"] = f"{vm.used / 2**30:.1f}/{vm.total / 2**30:.1f} GB ({vm.percent}%)"
    s["swap"] = f"{sw.used / 2**30:.1f}/{sw.total / 2**30:.1f} GB"
    bat = psutil.sensors_battery()
    s["battery"] = f"{bat.percent:.0f}% ({'charging' if bat.power_plugged else 'on battery'})" if bat else "not found"
    out = run_quiet(["netsh", "wlan", "show", "interfaces"]) or ""
    m = re.search(r"^\s*SSID\s*:\s*(.+)$", out, re.M)
    s["wifi_ssid"] = m.group(1).strip() if m else None
    s["ip"] = {i: a.address for i, addrs in psutil.net_if_addrs().items() for a in addrs
               if a.family == socket.AF_INET and "Loopback" not in i and not a.address.startswith("169.254.")}


def system_status():
    s = {}
    s["model"] = read_sys("/proc/device-tree/model") or platform.machine()
    osr = read_sys("/etc/os-release") or ""
    m = re.search(r'PRETTY_NAME="([^"]+)"', osr)
    s["os"] = m.group(1) if m else platform.platform()
    s["kernel"] = platform.release()
    s["hostname"] = socket.gethostname()
    t = read_sys("/sys/class/thermal/thermal_zone0/temp")
    s["cpu_temp_c"] = round(int(t) / 1000, 1) if t and t.isdigit() else None
    if hasattr(os, "getloadavg"):
        s["load_avg"] = [round(x, 2) for x in os.getloadavg()]
    thr = run_quiet(["vcgencmd", "get_throttled"])
    if thr:
        val = int(thr.split("=")[-1], 16)
        s["throttled"] = {
            "raw": thr.split("=")[-1],
            "undervoltage_now": bool(val & 0x1),
            "throttled_now": bool(val & 0x4),
            "undervoltage_since_boot": bool(val & 0x10000),
        }
    for p in Path("/sys/devices/platform/cooling_fan/hwmon").glob("*/fan1_input"):
        fan = read_sys(p)
        if fan and fan.isdigit():
            s["fan_rpm"] = int(fan)
    du = shutil.disk_usage("/")
    s["disk_root"] = f"{du.used / 2**30:.1f}/{du.total / 2**30:.1f} GB ({100 * du.used / du.total:.0f}%)"
    if IS_WIN:
        _psutil_stats(s)
    else:
        _linux_stats(s)
    return s


def show_status():
    try:
        with Thinking("Scanning system"):
            s = system_status()
    except Exception as e:
        console.print(f"[red]Error: {e}[/]")
        return
    rows = []
    temp = s.get("cpu_temp_c")
    if temp is not None:
        col = "green" if temp < 60 else WARN if temp < 75 else "red"
        rows.append(("temp", Text(f"{temp} °C", style=col)))
    if s.get("throttled"):
        th = s["throttled"]
        bad = th["undervoltage_now"] or th["throttled_now"]
        rows.append(("power", Text(("PROBLEM " if bad else "ok ") + th["raw"], style="red" if bad else "green")))
    labels = {"cpu_percent": "cpu %", "cpu_mhz": "cpu MHz", "load_avg": "load", "fan_rpm": "fan",
              "ram": "ram", "swap": "swap", "disk_root": "disk", "battery": "battery",
              "wifi_ssid": "wifi", "ip": "ip", "uptime_min": "uptime min", "os": "os"}
    for k, label in labels.items():
        v = s.get(k)
        if v is None or v == {}:
            continue
        if isinstance(v, dict):
            v = ", ".join(f"{a} {b}" for a, b in v.items())
        elif isinstance(v, list):
            v = " ".join(map(str, v))
        rows.append((label, Text(str(v))))
    g = Table.grid(padding=(0, 2))
    g.add_column(style=ACCENT2, no_wrap=True)
    g.add_column()
    for k, v in rows:
        g.add_row(k, v)
    tool_line("system", s.get("hostname", ""))
    console.print(Panel(g, box=box.ROUNDED, border_style="grey30", padding=(0, 1), expand=False))


# ───────────────────────────── apps ─────────────────────────────

APP_DIRS = [
    Path.home() / ".local/share/applications",
    Path("/usr/share/applications"),
    Path("/usr/local/share/applications"),
    Path("/var/lib/flatpak/exports/share/applications"),
]


def win_entries():
    """Start Menu shortcuts (.lnk) on Windows."""
    entries = {}
    for env in ("APPDATA", "PROGRAMDATA"):
        root = Path(os.environ.get(env, "")) / "Microsoft/Windows/Start Menu/Programs"
        if not root.is_dir():
            continue
        for f in root.rglob("*.lnk"):
            folder = f.parent.name if f.parent != root else ""
            entries.setdefault(f.stem, {"id": f.stem, "name": f.stem, "comment": folder,
                                        "exec": str(f), "terminal": False})
    return entries


def desktop_entries():
    if IS_WIN:
        return win_entries()
    entries = {}
    for d in APP_DIRS:
        if not d.is_dir():
            continue
        for f in d.glob("*.desktop"):
            cp = configparser.ConfigParser(interpolation=None, strict=False)
            cp.optionxform = str
            try:
                cp.read(f, encoding="utf-8")
                e = cp["Desktop Entry"]
            except Exception:
                continue
            if e.get("Type") != "Application" or e.get("NoDisplay") == "true" or "Exec" not in e:
                continue
            app_id = f.stem
            entries.setdefault(app_id, {
                "id": app_id,
                "name": e.get("Name[ru]") or e.get("Name", app_id),
                "comment": e.get("Comment[ru]") or e.get("Comment", ""),
                "exec": e["Exec"],
                "terminal": e.get("Terminal") == "true",
            })
    return entries


def list_apps(query=""):
    q = query.lower().strip()
    rows = []
    for e in sorted(desktop_entries().values(), key=lambda x: x["name"].lower()):
        hay = f"{e['id']} {e['name']} {e['comment']}".lower()
        if not q or q in hay:
            rows.append(f"{e['id']} — {e['name']}" + (f" — {e['comment']}" if e["comment"] else ""))
    if not rows:
        return f"Nothing found for '{query}'. Try another word or an empty query."
    return "\n".join(rows[:60]) + (f"\n... and {len(rows) - 60} more" if len(rows) > 60 else "")


def launch(cmd):
    extra = {"creationflags": subprocess.DETACHED_PROCESS} if IS_WIN else {"start_new_session": True}
    subprocess.Popen(cmd, env=gui_env(), stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                     stderr=subprocess.DEVNULL, **extra)


def terminal_wrap(cmd):
    for term in ("x-terminal-emulator", "lxterminal", "foot", "xterm"):
        if shutil.which(term):
            return [term, "-e"] + cmd
    return cmd


# ───────────────────────────── GPIO ─────────────────────────────

_gpio = {}


def gpio_tool(action, pin, value=None, pull="down"):
    try:
        from gpiozero import DigitalInputDevice, DigitalOutputDevice, PWMOutputDevice
    except ImportError:
        return "gpiozero is not installed: sudo apt install python3-gpiozero python3-lgpio"

    dev = _gpio.get(pin)

    def reset():
        nonlocal dev
        if dev is not None:
            dev.close()
            _gpio.pop(pin, None)
            dev = None

    def as_output():
        nonlocal dev
        if not isinstance(dev, DigitalOutputDevice) or isinstance(dev, PWMOutputDevice):
            reset()
            dev = DigitalOutputDevice(pin)
            _gpio[pin] = dev
        return dev

    if action == "release":
        reset()
        return f"GPIO{pin} released"
    if action == "read":
        if isinstance(dev, (DigitalOutputDevice, PWMOutputDevice)):
            return f"GPIO{pin} is an output, value {dev.value}"
        if dev is None:
            dev = DigitalInputDevice(pin, pull_up=(pull == "up"))
            _gpio[pin] = dev
        return f"GPIO{pin} (input, pull {pull}) = {dev.value}"
    if action == "write":
        as_output().value = 1 if value else 0
        return f"GPIO{pin} = {dev.value}"
    if action == "pwm":
        v = max(0.0, min(1.0, float(value or 0)))
        if not isinstance(dev, PWMOutputDevice):
            reset()
            dev = PWMOutputDevice(pin)
            _gpio[pin] = dev
        dev.value = v
        return f"GPIO{pin} PWM = {v:.2f}"
    if action == "blink":
        n = int(value or 5)
        as_output().blink(on_time=0.3, off_time=0.3, n=n, background=False)
        return f"GPIO{pin} blinked {n} times"
    return f"Unknown action {action}"


# ───────────────────────────── voice ─────────────────────────────
# Speech-to-text: Whisper on Groq (free key). Text-to-speech: Piper, fully offline.

STT_MODEL = "whisper-large-v3-turbo"
PIPER_VOICES = {  # optional nicer voices (64-bit only); id on huggingface.co/rhasspy/piper-voices
    "English": "en/en_US/lessac/medium/en_US-lessac-medium",
    "Russian": "ru/ru_RU/irina/medium/ru_RU-irina-medium",
}
_piper_cache = {}


def _level(data):
    a = array.array("h")
    a.frombytes(data[: len(data) // 2 * 2][-3200:])
    return sum(abs(x) for x in a[::4]) / max(len(a) // 4, 1) / 32768 if a else 0.0


class Recorder:
    """Mic capture. Linux: `arecord` (alsa-utils, on every Pi OS). Windows: sounddevice if installed."""

    def __init__(self, rate=16000):
        self.rate, self.data, self.levels = rate, bytearray(), deque([0.0] * 24, maxlen=24)
        self.proc = self.stream = None

    def start(self):
        if not IS_WIN and shutil.which("arecord"):
            self.proc = subprocess.Popen(["arecord", "-q", "-f", "S16_LE", "-r", str(self.rate), "-c", "1",
                                          "-t", "raw"], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
            threading.Thread(target=self._pump, daemon=True).start()
            return None
        try:
            import sounddevice as sd
        except (ImportError, OSError):
            return ("no recorder: install alsa-utils (sudo apt install alsa-utils)" if not IS_WIN
                    else "voice input needs: pip install sounddevice (run install.ps1 again)")
        self.stream = sd.RawInputStream(samplerate=self.rate, channels=1, dtype="int16",
                                        callback=lambda d, f, t, s: self._add(bytes(d)))
        self.stream.start()
        return None

    def _pump(self):
        while self.proc and self.proc.poll() is None:
            chunk = self.proc.stdout.read(1600)
            if not chunk:
                break
            self._add(chunk)

    def _add(self, chunk):
        self.data += chunk
        self.levels.append(_level(chunk))

    def stop(self):
        if self.proc:
            self.proc.terminate()
            self.proc.wait(timeout=2)
        if self.stream:
            self.stream.stop()
            self.stream.close()

    def wav(self, max_seconds=60):
        pcm = bytes(self.data[: self.rate * 2 * max_seconds])
        if len(pcm) < self.rate * 2 * 0.4:
            return None
        buf = io.BytesIO()
        with wave.open(buf, "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(self.rate)
            w.writeframes(pcm)
        return buf.getvalue()


def record_wav():
    """Record until Enter (send) or Esc (cancel). Returns WAV bytes or None."""
    flush_input()
    rec = Recorder()
    try:
        err = rec.start()
    except Exception as e:
        err = f"microphone error: {e}"
    if err:
        console.print(f"[{WARN}]✗ {err}[/]")
        return None
    kb = KeyBindings()

    @kb.add("enter")
    @kb.add("c-space")
    @kb.add("f2")
    def _send(e):
        e.app.exit(result=True)

    @kb.add("escape", eager=True)
    @kb.add("c-c")
    def _cancel(e):
        e.app.exit(result=False)

    t0 = time.monotonic()
    bars = " ▁▂▃▄▅▆▇█"

    def render():
        t = time.monotonic() - t0
        dot = "●" if int(t * 2) % 2 == 0 else "○"
        meter = "".join(bars[min(8, int(lv * 120))] for lv in list(rec.levels))
        return [("class:rec", f" {dot} REC "), ("", f"{t:4.1f}s  "), ("class:meter", meter),
                ("class:hint", "   enter send · esc cancel")]

    app = Application(layout=Layout(Window(FormattedTextControl(render, show_cursor=False), height=1)),
                      key_bindings=kb, style=STYLE, full_screen=False, erase_when_done=True,
                      refresh_interval=0.1)
    try:
        ok = app.run()
    finally:
        rec.stop()
    return rec.wav() if ok else None


def speakable(text):
    text = re.sub(r"```.*?```", " (code) ", text, flags=re.S)
    text = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", text)
    text = re.sub(r"[`*_#>|~]", "", text)
    text = re.sub(r"\s+", " ", text).strip()
    return text[:700]


def piper_voice(lang):
    from piper import PiperVoice

    vid = PIPER_VOICES.get(lang, PIPER_VOICES["English"])
    if vid in _piper_cache:
        return _piper_cache[vid]
    vdir = DATA_DIR / "voices"
    vdir.mkdir(parents=True, exist_ok=True)
    model = vdir / (vid.rsplit("/", 1)[1] + ".onnx")
    if not model.exists():
        base = f"https://huggingface.co/rhasspy/piper-voices/resolve/main/{vid}"
        with Thinking(f"Downloading {lang} voice (once, ~60 MB)"):
            for suffix in (".onnx.json", ".onnx"):
                final = model.with_name(model.name.replace(".onnx", suffix))
                tmp = final.with_name(final.name + ".part")
                urllib.request.urlretrieve(base + suffix, tmp)
                tmp.replace(final)
    _piper_cache[vid] = PiperVoice.load(str(model))
    return _piper_cache[vid]


def _play_wav(path, seconds):
    """Play a WAV file and wait; ctrl+c stops it."""
    if IS_WIN:
        import winsound
        winsound.PlaySound(str(path), winsound.SND_FILENAME | winsound.SND_ASYNC)
        try:
            time.sleep(seconds + 0.2)
        except KeyboardInterrupt:
            winsound.PlaySound(None, 0)
        return
    p = subprocess.Popen(["aplay", "-q", str(path)], stderr=subprocess.DEVNULL)
    try:
        p.wait()
    except KeyboardInterrupt:
        p.terminate()


def _run_tts(cmd):
    p = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        with Thinking("Speaking"):
            p.wait()
    except KeyboardInterrupt:
        p.terminate()


def speak(text):
    """Piper if installed (best), else what the OS already has: espeak-ng on Linux, SAPI on Windows."""
    text = speakable(text)
    if not text:
        return
    lang = "Russian" if re.search(r"[А-Яа-яЁё]", text) else "English"
    try:
        voice = piper_voice(lang)
    except ImportError:
        voice = None
    except Exception as e:
        tool_out(f"piper voice unavailable ({str(e)[:80]}), using system voice", style=WARN)
        voice = None
    if voice:
        with Thinking("Synthesizing"):
            pcm = b"".join(c.audio_int16_bytes for c in voice.synthesize(text))
        rate = voice.config.sample_rate
        with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as f:
            with wave.open(f, "wb") as w:
                w.setnchannels(1)
                w.setsampwidth(2)
                w.setframerate(rate)
                w.writeframes(pcm)
        try:
            with Thinking("Speaking"):
                _play_wav(f.name, len(pcm) / 2 / rate)
        finally:
            os.unlink(f.name)
        return
    if IS_WIN:
        ps = ("Add-Type -AssemblyName System.Speech; $s = New-Object System.Speech.Synthesis.SpeechSynthesizer; "
              "$v = $s.GetInstalledVoices() | ? { $_.VoiceInfo.Culture.Name -like '" +
              ("ru*" if lang == "Russian" else "en*") + "' } | select -First 1; "
              "if ($v) { $s.SelectVoice($v.VoiceInfo.Name) }; $s.Speak([Console]::In.ReadToEnd())")
        p = subprocess.Popen(["powershell", "-NoProfile", "-Command", ps], stdin=subprocess.PIPE,
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                             creationflags=subprocess.CREATE_NO_WINDOW)
        p.stdin.write(text.encode("utf-8"))
        p.stdin.close()
        try:
            with Thinking("Speaking"):
                p.wait()
        except KeyboardInterrupt:
            p.terminate()
        return
    engine = shutil.which("espeak-ng") or shutil.which("espeak")
    if not engine:
        console.print(f"[{WARN}]✗ no voice: sudo apt install espeak-ng[/]")
        return
    _run_tts([engine, "-v", "ru" if lang == "Russian" else "en-us", "-s", "160", text])


# ───────────────────────────── learning ─────────────────────────────
# Every command the agent runs successfully is saved with its one-line explanation.
# /learn shows the cheatsheet and quizzes you on it (mixed with Linux basics).

LEARN_FILE = DATA_DIR / "learned.json"
CHEATSHEET = DATA_DIR / "cheatsheet.md"

LINUX_BASICS = [
    ("ls -la", "list all files, including hidden ones, with details"),
    ("cd ~", "go to your home folder"),
    ("pwd", "show which folder you are in"),
    ("cp -r src dst", "copy a folder with everything inside"),
    ("mv old new", "move or rename a file"),
    ("mkdir -p a/b/c", "create nested folders in one go"),
    ("cat file.txt", "print a file to the screen"),
    ("nano file.txt", "edit a file in a simple terminal editor"),
    ("sudo apt update", "refresh the list of available packages"),
    ("sudo apt install -y htop", "install a program (here: htop)"),
    ("df -h", "show free disk space"),
    ("free -h", "show RAM usage"),
    ("htop", "interactive view of running processes"),
    ("ps aux | grep python", "find running python processes"),
    ("kill 1234", "stop the process with id 1234"),
    ("chmod +x script.sh", "make a script executable"),
    ("ip a", "show network interfaces and IP addresses"),
    ("ping -c 4 1.1.1.1", "check if the internet works"),
    ("ssh pi@192.168.1.20", "log in to another computer over the network"),
    ("systemctl status ssh", "check whether a service is running"),
    ("journalctl -n 50 --no-pager", "show the last 50 system log lines"),
    ("vcgencmd measure_temp", "Raspberry Pi CPU temperature"),
    ("vcgencmd get_throttled", "check the Pi for under-voltage / throttling"),
    ("pinout", "draw the Raspberry Pi GPIO pin map"),
    ("lsusb", "list connected USB devices"),
    ("nmcli device wifi list", "list nearby Wi-Fi networks"),
    ("uname -a", "show kernel and system info"),
    ("history", "show commands you typed before"),
    ("grep -ri wifi /etc", "search for text inside files"),
    ("find ~ -name '*.py'", "find files by name"),
    ("tar -xzf file.tar.gz", "unpack a .tar.gz archive"),
    ("sudo reboot", "restart the computer"),
]


def learned():
    try:
        return json.loads(LEARN_FILE.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return []


def learn_add(cmd, why):
    cmd = cmd.strip()
    if not cmd or not why or "\n" in cmd or len(cmd) > 160:
        return
    items = learned()
    for it in items:
        if it["cmd"] == cmd:
            it["count"] = it.get("count", 1) + 1
            break
    else:
        items.append({"cmd": cmd, "why": why.strip(), "os": "windows" if IS_WIN else "linux",
                      "date": datetime.now().strftime("%Y-%m-%d"), "count": 1})
    items = items[-500:]
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    LEARN_FILE.write_text(json.dumps(items, indent=1, ensure_ascii=False), encoding="utf-8")
    lines = ["# vyxlm cheatsheet", "", "Commands the agent ran for you, with what they do.", ""]
    for osname in ("linux", "windows"):
        group = [i for i in items if i["os"] == osname]
        if group:
            lines += [f"## {'Linux (bash)' if osname == 'linux' else 'Windows (PowerShell)'}", ""]
            lines += [f"- `{i['cmd']}` — {i['why']}" for i in group] + [""]
    CHEATSHEET.write_text("\n".join(lines), encoding="utf-8")


def quiz(rounds=5):
    mine = learned()
    pool = [{"cmd": c, "why": w} for c, w in LINUX_BASICS] + mine
    picks = random.sample(mine, min(3, len(mine)))
    rest = [p for p in pool if p not in picks]
    picks += random.sample(rest, rounds - len(picks))
    random.shuffle(picks)
    score = asked = 0
    for i, q in enumerate(picks, 1):
        wrong = random.sample(list(dict.fromkeys(p["cmd"] for p in pool if p["cmd"] != q["cmd"])), 3)
        opts = wrong + [q["cmd"]]
        random.shuffle(opts)
        c = choose(opts, title=f"Quiz {i}/{len(picks)} · score {score}", body=f"Which command: {q['why']}?")
        if c is None:
            break
        asked += 1
        if opts[c] == q["cmd"]:
            score += 1
            tool_line("correct", q["cmd"], mark="✓", style="green")
        else:
            tool_line("nope", f"{opts[c]}  →  answer: {q['cmd']}", mark="✗", style="red")
    if asked:
        verdict = "perfect!" if score == asked else "keep going" if score < asked / 2 else "nice"
        tool_line("score", f"{score}/{asked} · {verdict}", mark="◆", style=ACCENT)


def show_cheatsheet():
    items = sorted(learned(), key=lambda i: -i.get("count", 1))[:40]
    if not items:
        tool_out("empty for now — every command the agent runs for you lands here")
        return
    g = Table.grid(padding=(0, 2))
    g.add_column(style=ACCENT, no_wrap=True, max_width=48)
    g.add_column(style=DIM)
    for it in items:
        g.add_row(it["cmd"], it["why"])
    console.print(g)
    tool_out(f"file: {CHEATSHEET}")


# ───────────────────────────── shell undo ─────────────────────────────
# Before a command that changes things, copy the files it names and note installed packages and services.
# /undo then puts them back: files from the copies, packages and services with apt / systemctl.

SNAP_DIR = DATA_DIR / "snapshots"
SNAP_MAX = 50 * 2**20  # bytes copied per command at most
RISKY_RE = re.compile(r"\b(apt|apt-get|aptitude|dpkg|pip3?|systemctl|rm|rmdir|mv|cp|chmod|chown|sed|tee|truncate|ln|"
                      r"raspi-config|nmcli|crontab|useradd|usermod|mkdir|touch|unzip|tar|git|Remove-Item|Move-Item|"
                      r"Set-Content|Out-File|New-Item|Copy-Item)\b|>")
PKG_RE = re.compile(r"\b(apt|apt-get|aptitude|dpkg)\b")
UNIT_RE = re.compile(r"\bsystemctl\s+(?:--\S+\s+)*(?:enable|disable|start|stop|restart|mask|unmask)\s+"
                     r"(?:--now\s+)?([\w@.\-]+)")


def _cmd_paths(command, cwd):
    """Files and folders a command names (arguments and > targets), as absolute paths."""
    try:
        toks = shlex.split(re.sub(r">+", " > ", command), posix=not IS_WIN)
    except ValueError:
        toks = command.split()
    out, home, prev = [], os.path.expanduser("~"), ""
    for t in toks:
        t, after_redirect, prev = t.strip("'\""), prev == ">", t
        if not t or t.startswith("-") or re.match(r"^[a-zA-Z][\w+.-]*://", t) or t in (">", "|", "&&", "||", ";"):
            continue
        if not (after_redirect or re.search(r"[/\\~]|^\.", t) or re.match(r"^[\w-]+\.[A-Za-z0-9]{1,8}$", t)
                or os.path.exists(os.path.join(cwd, t))):
            continue  # a plain word (apt, install, nano) is not a path; file.ext, ./x, /x and > targets are
        p = os.path.normpath(os.path.join(cwd, os.path.expanduser(t)))
        if p in ("/", home) or p.startswith(("/proc", "/sys", "/dev", "/run")) or p in out:
            continue
        out.append(p)
    return out[:20]


def _tree_size(p, cap):
    total = 0
    if not os.path.isdir(p) or os.path.islink(p):
        return os.lstat(p).st_size
    for root, _, files in os.walk(p):
        for f in files:
            try:
                total += os.lstat(os.path.join(root, f)).st_size
            except OSError:
                pass
            if total > cap:
                return None
    return total


def _pkgs():
    out = run_quiet(["dpkg-query", "-W", "-f=${Package} ${Status}\n"]) or ""
    return {ln.split()[0] for ln in out.splitlines() if ln.endswith(" installed")}


def _unit_state(unit):
    def q(*a):
        r = subprocess.run(["systemctl", *a, unit], capture_output=True, text=True, errors="replace")
        return r.stdout.strip()
    return q("is-enabled"), q("is-active")


def _writable(path):
    parent = os.path.dirname(path) or "."
    return os.access(parent, os.W_OK) and (not os.path.lexists(path) or os.access(path, os.W_OK))


class Snapshot:
    def __init__(self, command, cwd):
        self.command, self.files, self.skipped = command, {}, []
        self.dir = SNAP_DIR / f"{datetime.now():%Y%m%d-%H%M%S}-{uuid.uuid4().hex[:6]}"
        budget = SNAP_MAX
        for p in _cmd_paths(command, cwd):
            if not os.path.lexists(p):
                self.files[p] = None
                continue
            try:
                size = _tree_size(p, budget)
                if size is None:
                    raise OSError("too big")
                dst = self.dir / str(len(self.files))
                self.dir.mkdir(parents=True, exist_ok=True)
                if os.path.isdir(p) and not os.path.islink(p):
                    shutil.copytree(p, dst, symlinks=True)
                else:
                    shutil.copy2(p, dst, follow_symlinks=False)
                self.files[p] = str(dst)
                budget -= size
            except OSError as e:
                self.skipped.append(f"{short_path(p)} ({'too big' if str(e) == 'too big' else 'unreadable'})")
        linux = not IS_WIN
        self.pkgs = _pkgs() if linux and PKG_RE.search(command) and shutil.which("dpkg-query") else None
        self.units = {u: _unit_state(u) for u in UNIT_RE.findall(command)} if linux else {}
        old = sorted(SNAP_DIR.glob("*")) if SNAP_DIR.exists() else []
        for d in old[:-20]:  # keep the last 20
            shutil.rmtree(d, ignore_errors=True)

    def finish(self):
        """After the command: what /undo would do. None if nothing changed."""
        steps, script = [], []
        for p, b in self.files.items():
            if b is None:
                if os.path.lexists(p):
                    steps.append(("delete", p))
            elif not os.path.lexists(p) or os.path.isdir(b) or not os.path.isfile(p) or \
                    not filecmp.cmp(p, b, shallow=False):
                steps.append(("restore", p))
        for kind, p in steps:
            if not _writable(p) and not IS_WIN:  # root-owned: the undo runs these with sudo
                q = shlex.quote(p)
                script.append(f"sudo rm -rf -- {q}" if kind == "delete" else
                              f"sudo rm -rf -- {q} && sudo cp -a {shlex.quote(self.files[p])} {q}")
        notes = [f"{'delete' if k == 'delete' else 'restore'} {short_path(p)}" for k, p in steps]
        if self.pkgs is not None:
            now = _pkgs()
            added, removed = sorted(now - self.pkgs), sorted(self.pkgs - now)
            if added:
                script.append("sudo apt-get remove -y " + " ".join(added))
                notes.append("remove packages: " + " ".join(added))
            if removed:
                script.append("sudo apt-get install -y " + " ".join(removed))
                notes.append("reinstall packages: " + " ".join(removed))
        for u, (en, act) in self.units.items():
            en2, act2 = _unit_state(u)
            if en2 != en and en in ("enabled", "disabled"):
                script.append(f"sudo systemctl {en[:-1]} {u}")
                notes.append(f"{en[:-1]} {u} again")
            if act2 != act and act in ("active", "inactive"):
                script.append(f"sudo systemctl {'start' if act == 'active' else 'stop'} {u}")
                notes.append(f"{'start' if act == 'active' else 'stop'} {u} again")
        if not notes:
            shutil.rmtree(self.dir, ignore_errors=True)
            return None
        return {"kind": "shell", "cmd": self.command, "steps": steps, "files": self.files, "script": script,
                "notes": notes, "skipped": self.skipped}


def undo_files(entry):
    """The part of a shell undo Python can do itself (files we may write). Returns what it did."""
    done = []
    for kind, p in entry["steps"]:
        if not _writable(p) and not IS_WIN:
            continue  # done by the sudo script
        if os.path.isdir(p) and not os.path.islink(p):
            shutil.rmtree(p)
        elif os.path.lexists(p):
            os.remove(p)
        if kind == "restore":
            b = entry["files"][p]
            shutil.copytree(b, p, symlinks=True) if os.path.isdir(b) else shutil.copy2(b, p, follow_symlinks=False)
        done.append(p)
    return done


# ───────────────────────────── reflexes ─────────────────────────────
# Rules in plain words ("if the CPU is over 75 °C, tell me on Discord"), stored as data and checked by a small
# local loop. No model call at run time unless an action is "ask".

REFLEX_FILE = DATA_DIR / "reflexes.json"
WHEN = {"temp_above": "CPU temperature above value °C", "temp_below": "CPU temperature below value °C",
        "cpu_above": "CPU load above value %", "battery_below": "battery below value %",
        "disk_above": "disk use above value %", "gpio_low": "GPIO pin reads 0 (a button wired to GND is pressed)",
        "gpio_high": "GPIO pin reads 1", "wifi_lost": "Wi-Fi disconnects", "wifi_back": "Wi-Fi connects",
        "daily": "every day at value (HH:MM)", "every": "every value minutes", "start": "when vyxlm starts"}
THEN = {"notify": "message to the user (terminal, web UI, Discord DM): text",
        "speak": "say text aloud", "shell": "run command (approved once, when the reflex is added)",
        "gpio": "set pin to value (0/1)", "ask": "give text to the agent as a request (uses the model)"}
REFLEX_OUT = {"notify": None, "ask": None}  # set by the terminal chat or by serve()


def reflexes_load():
    try:
        rules = json.loads(REFLEX_FILE.read_text(encoding="utf-8"))
        return rules if isinstance(rules, list) else []
    except (OSError, ValueError):
        return []


def reflexes_save(rules):
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    REFLEX_FILE.write_text(json.dumps(rules, indent=2, ensure_ascii=False), encoding="utf-8")


def reflex_text(r):
    w = r.get("when", {})
    cond = {"temp_above": "temp > {v}°C", "temp_below": "temp < {v}°C", "cpu_above": "cpu > {v}%",
            "battery_below": "battery < {v}%", "disk_above": "disk > {v}%", "gpio_low": "GPIO{p} = 0",
            "gpio_high": "GPIO{p} = 1", "wifi_lost": "wifi lost", "wifi_back": "wifi back",
            "daily": "daily {v}", "every": "every {v} min", "start": "on start"}.get(w.get("type"), "?")
    acts = []
    for a in r.get("then", []):
        t = a.get("type")
        acts.append(f"{t} {a.get('command') or a.get('text') or ''}".strip() if t != "gpio" else
                    f"gpio GPIO{a.get('pin')}={a.get('value')}")
    return f"when {cond.format(v=w.get('value'), p=w.get('pin'))} → " + " · ".join(acts)


def reflex_notify(text):
    if REFLEX_OUT["notify"]:
        REFLEX_OUT["notify"](text)
    else:
        console.print(Text.assemble(("⚡ ", f"bold {WARN}"), text))


class ReflexEngine:
    """Background loop: edge-triggered (fires when a condition becomes true), with a per-rule cooldown."""

    def __init__(self):
        self.prev, self.last, self.pins, self.tick = {}, {}, {}, 0
        self.sampler, self.t0, self.mtime, self.rules = Sampler(), time.time(), None, []
        threading.Thread(target=self.loop, daemon=True).start()

    def reading(self, rule, cache):
        w = rule.get("when", {})
        t, v = w.get("type"), w.get("value")
        try:
            if t in ("temp_above", "temp_below"):
                temp = cache.setdefault("temp", self.sampler.temp())
                return temp is not None and (temp > float(v) if t == "temp_above" else temp < float(v))
            if t == "cpu_above":
                return cache.setdefault("cpu", self.sampler.cpu()) > float(v)
            if t == "battery_below":
                bat = cache.setdefault("bat", self.sampler.battery())
                return bool(bat) and bat[0] < float(v)
            if t == "disk_above":
                du = cache.setdefault("disk", shutil.disk_usage("/"))
                return 100 * du.used / du.total > float(v)
            if t in ("wifi_lost", "wifi_back"):
                ssid = cache.setdefault("wifi", self.sampler.wifi()[0])
                return (ssid is None) == (t == "wifi_lost")
            if t == "daily":
                return datetime.now().strftime("%H:%M") == str(v).zfill(5)
            if t == "every":
                return time.time() - self.last.get(rule["name"], self.t0) >= float(v) * 60
            if t == "start":
                return rule["name"] not in self.last
            if t in ("gpio_low", "gpio_high"):
                pin = int(w["pin"])
                if pin not in self.pins:
                    from gpiozero import DigitalInputDevice
                    self.pins[pin] = DigitalInputDevice(pin, pull_up=t == "gpio_low")
                return self.pins[pin].value == (0 if t == "gpio_low" else 1)
        except Exception:
            return False
        return False

    def loop(self):
        while True:
            time.sleep(0.25)
            try:
                m = REFLEX_FILE.stat().st_mtime if REFLEX_FILE.exists() else None
                if m != self.mtime:
                    self.mtime, self.rules = m, reflexes_load()
                self.tick += 1
                cache, slow = {}, self.tick % 8 == 1  # sensors every 2 s, buttons every 0.25 s
                for r in self.rules:
                    if not r.get("on", True) or not r.get("name"):
                        continue
                    if not slow and not r.get("when", {}).get("type", "").startswith("gpio"):
                        continue
                    now = self.reading(r, cache)
                    was, self.prev[r["name"]] = self.prev.get(r["name"]), now
                    cool = float(r.get("cooldown", 60))
                    edge = now and (not was or r["when"].get("type") == "every")
                    if edge and time.time() - self.last.get(r["name"], 0) >= cool:
                        self.last[r["name"]] = time.time()
                        threading.Thread(target=self.fire, args=(r,), daemon=True).start()
            except Exception as e:
                console.print(Text(f"  reflexes: {e}", style=FAINT))

    @staticmethod
    def fire(r):
        for a in r.get("then", []):
            t = a.get("type")
            try:
                if t == "notify":
                    reflex_notify(f"{r['name']}: {a.get('text', '')}")
                elif t == "speak":
                    speak(a.get("text", ""))
                elif t == "gpio":
                    gpio_tool("write", int(a["pin"]), int(a.get("value", 1)))
                elif t == "shell":
                    argv = ["powershell", "-NoProfile", "-Command", a["command"]] if IS_WIN else \
                        ["bash", "-c", a["command"].replace("sudo ", "sudo -n ")]
                    p = subprocess.run(argv, capture_output=True, text=True, errors="replace", timeout=120,
                                       stdin=subprocess.DEVNULL)
                    out = (p.stdout + p.stderr).strip().splitlines()
                    reflex_notify(f"{r['name']}: ran `{a['command']}` → exit {p.returncode}" +
                                  (f" · {out[-1][:120]}" if out else ""))
                elif t == "ask" and REFLEX_OUT["ask"]:
                    REFLEX_OUT["ask"](a.get("text", ""))
            except Exception as e:
                reflex_notify(f"{r['name']}: {t} failed: {e}")


# ───────────────────────────── cameras ─────────────────────────────

def deck_camera():
    """The Pi camera's capture command, if one is installed."""
    return None if IS_WIN else next((c for c in ("rpicam-still", "libcamera-still") if shutil.which(c)), None)


def deck_photo():
    cmd = deck_camera()
    if not cmd:
        raise RuntimeError("no camera on the deck (rpicam-still not found)")
    out = Path(tempfile.gettempdir()) / f"liagent-{uuid.uuid4().hex[:8]}.jpg"
    try:
        r = subprocess.run([cmd, "-n", "-t", "1000", "--width", "1280", "--height", "960", "-o", str(out)],
                           capture_output=True, text=True, timeout=30)
        if r.returncode or not out.exists():
            raise RuntimeError((r.stderr or "camera failed").strip().splitlines()[-1][:200])
        return out.read_bytes()
    finally:
        out.unlink(missing_ok=True)


def image_part(jpeg):
    return {"type": "image_url", "image_url": {"url": "data:image/jpeg;base64," + base64.b64encode(jpeg).decode()}}


def has_images(msgs):
    return any(isinstance(m.get("content"), list) and any(p.get("type") == "image_url" for p in m["content"])
               for m in msgs)


def strip_images(msgs, keep_last=0):
    """Copies of msgs where photos (all but the last keep_last ones) become a short text note."""
    out, seen = [], 0
    for m in reversed(msgs):
        if isinstance(m.get("content"), list) and any(p.get("type") == "image_url" for p in m["content"]):
            seen += 1
            if seen > keep_last:
                m = dict(m, content=" ".join(p.get("text", "") for p in m["content"] if p.get("type") == "text") +
                         " [photo no longer attached]")
        out.append(m)
    return out[::-1]


# ───────────────────────────── deck mesh ─────────────────────────────
# Decks with the same mesh key find each other on the LAN (UDP broadcast) and ask each other questions over
# their web servers. Requests are signed with the key. A deck only runs actions that need permission for
# another deck if "trust" is on; read-only things (status, files, apps list) always work.

MESH_PORT = 48765
MESH = {"peers": {}, "listening": False}  # name -> {"addr": "ip:port", "seen": t}


def mesh_id(key):
    return hashlib.sha256(("liagent-mesh:" + key).encode()).hexdigest()[:12]


def mesh_sign(key, ts, body):
    return hmac.new(key.encode(), f"{ts}.".encode() + body, hashlib.sha256).hexdigest()


def mesh_listen(cfg):
    """Collect announcements from decks with our key. One listener per machine; fine if the port is taken."""
    if MESH["listening"] or not cfg.get("mesh_key"):
        return
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        s.bind(("", MESH_PORT))
    except OSError:
        return
    MESH["listening"] = True

    def loop():
        me = socket.gethostname()
        while True:
            try:
                data, (ip, _) = s.recvfrom(2048)
                m = json.loads(data)
                if m.get("id") == mesh_id(cfg.get("mesh_key", "")) and m.get("name") != me:
                    MESH["peers"][m["name"]] = {"addr": f"{ip}:{int(m['port'])}", "seen": time.time()}
            except (OSError, ValueError, KeyError, TypeError):
                pass

    threading.Thread(target=loop, daemon=True).start()


def mesh_announce(cfg, port, stop):
    def loop():
        while not stop.wait(0):
            msg = json.dumps({"liagent": VERSION, "name": socket.gethostname(), "port": port,
                              "id": mesh_id(cfg["mesh_key"])}).encode()
            try:
                with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
                    s.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
                    s.sendto(msg, ("255.255.255.255", MESH_PORT))
            except OSError:
                pass
            stop.wait(20)

    if cfg.get("mesh_key"):
        threading.Thread(target=loop, daemon=True).start()


def mesh_peers(cfg):
    peers = {n: p["addr"] for n, p in MESH["peers"].items() if time.time() - p["seen"] < 90}
    peers.update(cfg.get("mesh_peers", {}))  # added by address (e.g. over Tailscale, where broadcast can't reach)
    return peers


def mesh_ask(cfg, name, question, timeout=240):
    peers = mesh_peers(cfg)
    addr = peers.get(name) or next((a for n, a in peers.items() if n.lower() == name.lower()), None)
    if not addr:
        return f"No deck called '{name}'. Known decks: {', '.join(peers) or 'none'}."
    body = json.dumps({"from": socket.gethostname(), "text": question}).encode()
    ts = str(int(time.time()))
    req = urllib.request.Request(f"http://{addr}/api/peer", data=body, method="POST", headers={
        "Content-Type": "application/json", "X-Liagent-Ts": ts, "X-Liagent-Mesh": mesh_sign(cfg["mesh_key"], ts, body)})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.loads(r.read()).get("reply") or "(no reply)"
    except urllib.error.HTTPError as e:
        return {401: "That deck rejected the request: different mesh key.", 409: "That deck is busy, try later."}.get(
            e.code, f"That deck answered HTTP {e.code}.")
    except (urllib.error.URLError, OSError) as e:
        return f"Could not reach {name} at {addr}: {getattr(e, 'reason', e)}. Is it running vyxlm --serve?"


# ───────────────────────────── tool schemas ─────────────────────────────

def fn(name, description, props=None, required=None):
    return {"type": "function", "function": {
        "name": name, "description": description,
        "parameters": {"type": "object", "properties": props or {}, "required": required or []},
    }}


TOOLS = [
    fn("system_status", "Computer status: CPU temperature, load, RAM, disk, battery, Wi-Fi, IP, "
                        "throttling / under-voltage."),
    fn("run_shell", f"Run a {SHELL_NAME} command and wait for it to finish. The user approves it first. "
                    "No stdin: interactive programs (editors, top, less, password prompts) do not work. "
                    "GUI apps, games and servers must be started with open_app instead, or this will hang. "
                    "The working directory persists between calls (cd works).",
       {"command": {"type": "string", "description": f"{SHELL_NAME} command"},
        "why": {"type": "string", "description": "A few words, in the user's language: what the command does"}},
       ["command", "why"]),
    fn("read_file", "Read a text file.",
       {"path": {"type": "string"}}, ["path"]),
    fn("write_file", "Write a text file (create/overwrite or append). The user approves it first.",
       {"path": {"type": "string"}, "content": {"type": "string"},
        "append": {"type": "boolean", "description": "true = append to the end"}},
       ["path", "content"]),
    fn("list_dir", "List a directory.",
       {"path": {"type": "string", "description": "Path, default is the current directory"}}),
    fn("list_apps", "Search installed GUI applications. Use before open_app to get the exact id.",
       {"query": {"type": "string", "description": "Search word, e.g. 'browser', 'chrome', 'files'"}}),
    fn("open_app", "Open something on screen in the background without waiting: an app id from list_apps, "
                   "a file/folder path, a URL, or a command such as 'python game.py'.",
       {"target": {"type": "string"}}, ["target"]),
    fn("gpio", "Control Raspberry Pi 5 GPIO pins (BCM numbering, e.g. 17 = physical pin 11). "
               "read = read input; write = output 0/1; pwm = brightness 0..1; blink = blink `value` times; "
               "release = free the pin. Writes need user approval.",
       {"action": {"type": "string", "enum": ["read", "write", "pwm", "blink", "release"]},
        "pin": {"type": "integer", "description": "BCM number 0..27"},
        "value": {"type": "number"},
        "pull": {"type": "string", "enum": ["up", "down"], "description": "pull resistor for read"}},
       ["action", "pin"]),
]
TOOLS += [
    fn("camera", "Take a photo and look at it: the deck's Pi camera, or the user's phone (through the web UI or "
                 "Discord, they take it). Use it to see things: wiring on a breadboard, a screen, a device's LEDs.",
       {"source": {"type": "string", "enum": ["deck", "phone"]},
        "why": {"type": "string", "description": "What to photograph, in the user's language"}}, ["source", "why"]),
    fn("add_reflex", "Add a reflex: a rule the deck checks by itself, without the model. Use for 'if/when/every ...' "
                     "requests. when.type: " + "; ".join(f"{k} = {v}" for k, v in WHEN.items()) +
                     ". then[].type: " + "; ".join(f"{k} = {v}" for k, v in THEN.items()) + ".",
       {"name": {"type": "string", "description": "short unique name"},
        "when": {"type": "object", "properties": {"type": {"type": "string", "enum": list(WHEN)},
                                                  "value": {"type": "string"}, "pin": {"type": "integer"}},
                 "required": ["type"]},
        "then": {"type": "array", "items": {"type": "object", "properties": {
            "type": {"type": "string", "enum": list(THEN)}, "text": {"type": "string"},
            "command": {"type": "string"}, "pin": {"type": "integer"}, "value": {"type": "integer"}},
            "required": ["type"]}},
        "cooldown": {"type": "integer", "description": "seconds before it can fire again, default 60"}},
       ["name", "when", "then"]),
    fn("list_reflexes", "List the deck's reflexes."),
    fn("remove_reflex", "Delete a reflex by name.", {"name": {"type": "string"}}, ["name"]),
    fn("list_decks", "Other vyxlm decks this one can talk to (same mesh key)."),
    fn("ask_deck", "Ask another deck's agent something (e.g. its temperature, or to do a task there). "
                   "Returns its answer.",
       {"name": {"type": "string"}, "question": {"type": "string"}}, ["name", "question"]),
]
if IS_WIN:  # no GPIO on a PC
    TOOLS = [t for t in TOOLS if t["function"]["name"] != "gpio"]


# ───────────────────────────── memory ─────────────────────────────
# Lasting facts about the user and their deck, injected into every system prompt.

MEMORY_FILE = DATA_DIR / "memory.json"
MAX_FACTS = 60


def memory_load():
    try:
        return json.loads(MEMORY_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []


def memory_save(facts):
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    MEMORY_FILE.write_text(json.dumps(facts[-MAX_FACTS:], indent=1, ensure_ascii=False), encoding="utf-8")


TOOLS += [
    fn("remember", "Save a lasting fact about the user, their device or their preferences, so you still know it in "
                   "future sessions (e.g. 'LED is wired to GPIO17', 'screen is 5 inch 800x480', 'prefers short "
                   "answers'). Only durable facts, not one-off tasks. Never save passwords or keys.",
       {"facts": {"type": "array", "items": {"type": "string"},
                  "description": "Every new fact from the message, one short sentence each, in the user's language"}},
       ["facts"]),
    fn("forget", "Delete remembered facts containing this text (the user says something changed or asks to forget).",
       {"text": {"type": "string"}}, ["text"]),
]


# ───────────────────────────── self-learning ─────────────────────────────
# Skills: recipes for tasks that worked, so next time it does them right away instead of figuring them out again.
# Lessons: "X failed on this deck, Y works" — mistakes it should not repeat. Both are plain JSON on the deck,
# found by word overlap (no embeddings, no extra model calls).

SKILLS_FILE = DATA_DIR / "skills.json"
LESSONS_FILE = DATA_DIR / "lessons.json"
MAX_SKILLS, MAX_LESSONS = 80, 40
WORD_RE = re.compile(r"[\w\-]{3,}", re.UNICODE)


def _json_list(path):
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, list) else []
    except (OSError, ValueError):
        return []


def _json_save(path, items):
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(items, indent=1, ensure_ascii=False), encoding="utf-8")


def skills_load():
    return _json_list(SKILLS_FILE)


def lessons_load():
    return _json_list(LESSONS_FILE)


def _words(text):
    # crude stemming: the first 5 letters, so "wifi"/"wi-fi", "подключи"/"подключение" still meet
    return {w.lower().replace("-", "")[:5] for w in WORD_RE.findall(text or "")}


def skills_match(text, limit=2):
    """Skills whose name / trigger share words with the request, best first."""
    want = _words(text)
    if not want:
        return []
    scored = []
    for s in skills_load():
        have = _words(s["name"] + " " + s.get("when", ""))
        hit = len(want & have)
        if hit >= 2 or (hit == 1 and len(have) <= 3):
            scored.append((hit, s.get("uses", 0), s))
    scored.sort(key=lambda x: (-x[0], -x[1]))
    return [s for _, _, s in scored[:limit]]


TOOLS += [
    fn("save_skill", "Save a skill: a recipe for a task you just finished successfully, so next time you do it "
                     "right away. Save it when the task took several steps, worked, and is likely to come up again "
                     "(setting something up, fixing a recurring problem, a routine). Not for one-off questions. "
                     "Same name = update the recipe.",
       {"name": {"type": "string", "description": "short name, e.g. 'connect to hidden wifi'"},
        "when": {"type": "string", "description": "when to use it, with the words the user would say"},
        "steps": {"type": "array", "items": {"type": "string"},
                  "description": "what worked, in order: exact commands and the checks between them"}},
       ["name", "when", "steps"]),
    fn("save_lesson", "Save a lesson after a mistake: something failed on this deck and you found what works "
                      "(a missing package, a wrong path, a flag this OS lacks). One short line each.",
       {"mistake": {"type": "string", "description": "what failed, e.g. 'vcgencmd: command not found on Kali'"},
        "fix": {"type": "string", "description": "what works instead"}},
       ["mistake", "fix"]),
    fn("use_skill", "Load the full steps of a skill you learned earlier (the names are in the system prompt).",
       {"name": {"type": "string"}}, ["name"]),
    fn("web_search", "Search the web (DuckDuckGo). Use it for error messages, docs, how-tos and anything recent "
                     "you are not sure about. Returns titles, links and snippets; read a page with read_url.",
       {"query": {"type": "string"}}, ["query"]),
    fn("read_url", "Read a web page as plain text (docs, a README, a forum answer).",
       {"url": {"type": "string"}}, ["url"]),
]


# ───────────────────────────── web ─────────────────────────────

WEB_UA = f"{NAME}/{VERSION} (+https://github.com/Kuloka/vyxlm)"


class _Text(html.parser.HTMLParser):
    """HTML → readable text: drops scripts/styles/nav, keeps line breaks at block ends."""
    SKIP = {"script", "style", "noscript", "svg", "nav", "footer", "header", "form", "button", "iframe"}
    BLOCK = {"p", "div", "br", "li", "tr", "h1", "h2", "h3", "h4", "h5", "h6", "pre", "section", "article", "td"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.out, self.skip, self.title, self._in_title = [], 0, "", False

    def handle_starttag(self, tag, attrs):
        if tag in self.SKIP:
            self.skip += 1
        elif tag == "title":
            self._in_title = True
        elif tag in self.BLOCK:
            self.out.append("\n")
        if tag == "li":
            self.out.append("- ")

    def handle_endtag(self, tag):
        if tag in self.SKIP:
            self.skip = max(0, self.skip - 1)
        elif tag == "title":
            self._in_title = False
        elif tag in self.BLOCK:
            self.out.append("\n")

    def handle_data(self, data):
        if self._in_title:
            self.title += data
        elif not self.skip:
            self.out.append(data)

    def text(self):
        lines = (re.sub(r"[ \t\r\f\v]+", " ", ln).strip() for ln in "".join(self.out).split("\n"))
        return re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()


def http_get(url, data=None, timeout=15):
    req = urllib.request.Request(url, data=data, headers={"User-Agent": WEB_UA, "Accept-Language": "en,ru;q=0.8"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        raw = r.read(3_000_000)
        charset = r.headers.get_content_charset() or "utf-8"
        return raw.decode(charset, errors="replace"), r.headers.get_content_type()


def _untag(s):
    return html.unescape(re.sub(r"<[^>]+>", "", s or "")).strip()


def web_search(query, n=6):
    """DuckDuckGo Lite: plain HTML, no key, no JavaScript."""
    page, _ = http_get("https://lite.duckduckgo.com/lite/?" + urllib.parse.urlencode({"q": query}))
    results = []
    for chunk in re.split(r"(?=<a[^>]*class='result-link')", page)[1:]:
        m = re.match(r"""<a[^>]*href="([^"]+)"[^>]*>(.*?)</a>""", chunk, re.S)
        if not m:
            continue
        href, title = html.unescape(m.group(1)), m.group(2)
        if "uddg=" in href:  # DuckDuckGo redirect link → the real address
            href = urllib.parse.unquote(href.split("uddg=")[1].split("&")[0])
        if "duckduckgo.com/y.js" in href or not href.startswith("http"):  # ads
            continue
        snip = re.search(r"class='result-snippet'[^>]*>(.*?)</td>", chunk, re.S)
        results.append((_untag(title), href, re.sub(r"\s+", " ", _untag(snip.group(1))) if snip else ""))
        if len(results) >= n:
            break
    return results


def read_url(url):
    if not re.match(r"https?://", url):
        url = "https://" + url
    body, ctype = http_get(url)
    if ctype in ("text/plain", "text/markdown", "application/json") or not re.search(r"<html|<body|<p[ >]", body[:5000], re.I):
        return "", body.strip()
    p = _Text()
    p.feed(body)
    return p.title.strip(), p.text()


# ───────────────────────────── live screens: shared bits ─────────────────────────────

FX = {"on": True}  # animations; /fx toggles, off by default on single-core Pis


class RawKeys:
    """Non-blocking 'was any key pressed?' for full-screen views."""

    def __enter__(self):
        self.old = None
        if not IS_WIN and sys.stdin.isatty():
            import termios
            import tty
            self.fd = sys.stdin.fileno()
            self.old = termios.tcgetattr(self.fd)
            tty.setcbreak(self.fd)
        return self

    def __exit__(self, *exc):
        if self.old is not None:
            import termios
            termios.tcsetattr(self.fd, termios.TCSADRAIN, self.old)

    def pressed(self):
        if IS_WIN:
            import msvcrt
            hit = False
            while msvcrt.kbhit():
                msvcrt.getwch()
                hit = True
            return hit
        import select
        if select.select([sys.stdin], [], [], 0)[0]:
            os.read(sys.stdin.fileno(), 64)
            return True
        return False

    def wait(self, seconds):
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            if self.pressed():
                return True
            time.sleep(0.04)
        return False


def run_text(cmd, timeout=15):
    """Run a system tool and decode its output (Windows tools print in the OEM code page)."""
    try:
        extra = {"creationflags": subprocess.CREATE_NO_WINDOW} if IS_WIN else {}
        r = subprocess.run(cmd, capture_output=True, timeout=timeout, **extra)
    except (OSError, subprocess.SubprocessError):
        return None, ""
    enc = "oem" if IS_WIN else "utf-8"
    return r.returncode, (r.stdout + r.stderr).decode(enc, errors="replace")


def signal_bars(pct):
    n = 0 if pct is None else 1 + min(3, int(pct) // 26)
    return "▂▄▆█"[:n] + "·" * (4 - n)


# ───────────────────────────── wi-fi ─────────────────────────────

def wifi_current():
    """(ssid, signal %) of the active connection."""
    if IS_WIN:
        _, out = run_text(["netsh", "wlan", "show", "interfaces"])
        ssid = re.search(r"^\s*SSID\s*:\s*(.+)$", out, re.M)
        sig = re.search(r":\s*(\d+)\s*%", out)
        return (ssid.group(1).strip() if ssid else None), (int(sig.group(1)) if sig else None)
    ssid = run_quiet(["iwgetid", "-r"]) or None
    sig = None
    for line in (read_sys("/proc/net/wireless") or "").splitlines()[2:]:
        parts = line.split()
        if len(parts) > 2:
            sig = min(100, int(float(parts[2].rstrip(".")) * 100 / 70))
    return ssid, sig


def wifi_scan():
    """[(ssid, signal, secured, in_use)] strongest first, or (None, error)."""
    nets = {}
    if IS_WIN:
        _, now = run_text(["netsh", "wlan", "show", "interfaces"])
        cur = re.search(r"^\s*SSID\s*:\s*(.+)$", now, re.M)
        cur = cur.group(1).strip() if cur else None
        code, out = run_text(["netsh", "wlan", "show", "networks", "mode=bssid"])
        if code is None:
            return None, "netsh not available"
        for blk in re.split(r"^SSID \d+\s*:", out, flags=re.M)[1:]:
            ssid = blk.splitlines()[0].strip()
            sig = max([int(x) for x in re.findall(r":\s*(\d+)\s*%", blk)] or [0])
            if ssid:
                nets[ssid] = (ssid, sig, bool(re.search(r"WPA|WEP", blk)), ssid == cur)
    else:
        if not shutil.which("nmcli"):
            return None, ("nmcli not found — this system doesn't use NetworkManager. "
                          "Use: sudo raspi-config → System Options → Wireless LAN")
        code, out = run_text(["nmcli", "-t", "-f", "IN-USE,SIGNAL,SECURITY,SSID", "device", "wifi", "list",
                              "--rescan", "yes"], timeout=30)
        if code != 0:
            return None, out.strip()[:200] or "scan failed"
        for line in out.splitlines():
            parts = re.split(r"(?<!\\):", line, maxsplit=3)
            if len(parts) < 4 or not parts[3]:
                continue
            ssid = parts[3].replace("\\:", ":")
            sig = int(parts[1]) if parts[1].isdigit() else 0
            if ssid not in nets or sig > nets[ssid][1]:
                nets[ssid] = (ssid, sig, parts[2] not in ("", "--"), parts[0] == "*")
    return sorted(nets.values(), key=lambda n: (not n[3], -n[1])), None


def _xml(s):
    return s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace('"', "&quot;")


def wifi_connect(ssid, password=None):
    """Returns (ok, message). The password goes straight to the OS — never to the AI."""
    if IS_WIN:
        _, profiles = run_text(["netsh", "wlan", "show", "profiles"])
        known = re.search(rf":\s*{re.escape(ssid)}\s*$", profiles, re.M)
        if not known:
            auth = ("<authEncryption><authentication>WPA2PSK</authentication><encryption>AES</encryption>"
                    "<useOneX>false</useOneX></authEncryption><sharedKey><keyType>passPhrase</keyType>"
                    f"<protected>false</protected><keyMaterial>{_xml(password)}</keyMaterial></sharedKey>"
                    if password else "<authEncryption><authentication>open</authentication><encryption>none"
                                     "</encryption><useOneX>false</useOneX></authEncryption>")
            xml = (f'<?xml version="1.0"?><WLANProfile xmlns="http://www.microsoft.com/networking/WLAN/profile/v1">'
                   f"<name>{_xml(ssid)}</name><SSIDConfig><SSID><name>{_xml(ssid)}</name></SSID></SSIDConfig>"
                   "<connectionType>ESS</connectionType><connectionMode>auto</connectionMode><MSM><security>"
                   f"{auth}</security></MSM></WLANProfile>")
            with tempfile.NamedTemporaryFile("w", suffix=".xml", delete=False, encoding="utf-8") as f:
                f.write(xml)
            try:
                code, out = run_text(["netsh", "wlan", "add", "profile", f"filename={f.name}", "user=current"])
            finally:
                os.unlink(f.name)
            if code != 0:
                return False, out.strip()[:200]
        code, out = run_text(["netsh", "wlan", "connect", f"name={ssid}", f"ssid={ssid}"])
        if code != 0:
            return False, out.strip()[:200]
        for _ in range(12):
            time.sleep(1)
            if wifi_current()[0] == ssid:
                return True, f"connected to {ssid}"
        return False, "the network did not accept the connection (wrong password?)"
    cmd = ["nmcli", "device", "wifi", "connect", ssid] + (["password", password] if password else [])
    code, out = run_text(cmd, timeout=45)
    if code != 0 and "not authorized" in out.lower():
        code, out = run_text(["sudo", "-n"] + cmd, timeout=45)
    return code == 0, out.strip().splitlines()[-1][:200] if out.strip() else ("ok" if code == 0 else "failed")


def wifi_known(ssid):
    if IS_WIN:
        _, profiles = run_text(["netsh", "wlan", "show", "profiles"])
        return bool(re.search(rf":\s*{re.escape(ssid)}\s*$", profiles, re.M))
    _, out = run_text(["nmcli", "-t", "-f", "NAME", "connection", "show"])
    return ssid in out.splitlines()


def wifi_disconnect():
    if IS_WIN:
        return run_text(["netsh", "wlan", "disconnect"])[0] == 0
    _, devs = run_text(["nmcli", "-t", "-f", "DEVICE,TYPE", "device"])
    dev = next((d.split(":")[0] for d in devs.splitlines() if d.endswith(":wifi")), "wlan0")
    code, out = run_text(["nmcli", "device", "disconnect", dev])
    if code != 0 and "not authorized" in out.lower():
        code, _ = run_text(["sudo", "-n", "nmcli", "device", "disconnect", dev])
    return code == 0


def wifi_menu():
    while True:
        with Thinking("Scanning the airwaves"):
            nets, err = wifi_scan()
        if err:
            console.print(f"[{WARN}]✗ {err}[/]")
            return
        opts = [f"{signal_bars(s)} {s:>3}%  {ssid}" + ("  · wpa" if sec else "  · open") +
                ("   ✓ connected" if cur else "") for ssid, s, sec, cur in nets]
        opts += ["↻ rescan", "⏏ disconnect"]
        c = choose(opts, title=f"Wi-Fi · {len(nets)} networks",
                   hint="↑↓ move · enter connect · esc close · the password never goes to the AI")
        if c is None:
            return
        if c == len(nets):
            continue
        if c == len(nets) + 1:
            tool_line("Wi-Fi", "disconnected" if wifi_disconnect() else "could not disconnect", mark="⏏")
            return
        ssid, _, secured, current = nets[c]
        if current:
            tool_out(f"already connected to {ssid}")
            return
        password = None
        if secured and not wifi_known(ssid):
            password = text_input(f"password for {ssid}", password=True)
            if not password:
                return
        with Thinking(f"Connecting to {ssid}"):
            ok, msg = wifi_connect(ssid, password)
        tool_line("Wi-Fi", msg, mark="✓" if ok else "✗", style="green" if ok else "red")
        return


# ───────────────────────────── HUD ─────────────────────────────

SPARK = "▁▂▃▄▅▆▇█"


def _spark(vals, lo, hi, style):
    out = Text()
    for v in vals:
        out.append(SPARK[max(0, min(7, int((v - lo) / max(hi - lo, 1e-9) * 7.99)))], style=style)
    return out


def _bar(frac, width=22, high_is_good=False):
    frac = max(0.0, min(1.0, frac))
    n = int(round(frac * width))
    level = (1 - frac) if high_is_good else frac
    col = "green" if level < 0.6 else WARN if level < 0.85 else "red"
    return Text("█" * n, style=col) + Text("░" * (width - n), style="grey23")


def _rate(b):
    for unit in ("B", "KB", "MB", "GB"):
        if b < 1024 or unit == "GB":
            return f"{b:.0f} {unit}/s" if unit == "B" else f"{b:.1f} {unit}/s"
        b /= 1024


class Sampler:
    def __init__(self):
        self._cpu = self._net = None
        self._wifi = (0.0, (None, None))

    def cpu(self):
        if IS_WIN:
            try:
                import psutil
                return psutil.cpu_percent(None)
            except ImportError:
                return 0.0
        idle, total = _cpu_times()
        prev, self._cpu = self._cpu, (idle, total)
        return 0.0 if not prev else max(0.0, 100 * (1 - (idle - prev[0]) / max(total - prev[1], 1)))

    def net(self):
        now = time.monotonic()
        rx = tx = 0
        if IS_WIN:
            try:
                import psutil
                c = psutil.net_io_counters()
                rx, tx = c.bytes_recv, c.bytes_sent
            except ImportError:
                pass
        else:
            for line in (read_sys("/proc/net/dev") or "").splitlines()[2:]:
                name, _, data = line.partition(":")
                f = data.split()
                if name.strip() != "lo" and len(f) >= 9:
                    rx, tx = rx + int(f[0]), tx + int(f[8])
        prev, self._net = self._net, (now, rx, tx)
        if not prev:
            return 0.0, 0.0
        dt = max(now - prev[0], 1e-3)
        return max(0, rx - prev[1]) / dt, max(0, tx - prev[2]) / dt

    def mem(self):
        if IS_WIN:
            try:
                import psutil
                vm = psutil.virtual_memory()
                return vm.used / 2**30, vm.total / 2**30
            except ImportError:
                return 0.0, 1.0
        mem = {}
        for line in (read_sys("/proc/meminfo") or "").splitlines():
            k, _, v = line.partition(":")
            mem[k] = int(v.split()[0]) / 2**20 if v.strip() else 0
        total = mem.get("MemTotal", 1) or 1
        return total - mem.get("MemAvailable", 0), total

    @staticmethod
    def temp():
        t = read_sys("/sys/class/thermal/thermal_zone0/temp")
        return int(t) / 1000 if t and t.isdigit() else None

    @staticmethod
    def battery():
        if IS_WIN:
            try:
                import psutil
                b = psutil.sensors_battery()
                return (b.percent, "charging" if b.power_plugged else "on battery") if b else None
            except Exception:
                return None
        for ps in Path("/sys/class/power_supply").glob("*"):
            cap = read_sys(ps / "capacity")
            if read_sys(ps / "type") == "Battery" and cap and cap.isdigit():
                return int(cap), (read_sys(ps / "status") or "").lower()
        return None

    def wifi(self):
        if time.monotonic() - self._wifi[0] > 5:
            self._wifi = (time.monotonic(), wifi_current())
        return self._wifi[1]


def hud():
    s = Sampler()
    info = system_status()
    hist = {k: deque(maxlen=36) for k in ("cpu", "temp", "net")}
    s.cpu()
    s.net()
    t0, up0 = time.monotonic(), info.get("uptime_min") or 0

    def frame():
        cpu, (rx, tx), temp = s.cpu(), s.net(), s.temp()
        hist["cpu"].append(cpu)
        hist["net"].append(rx + tx)
        g = Table.grid(padding=(0, 2))
        g.add_column(style=f"bold {ACCENT2}", no_wrap=True, width=5)
        g.add_column(no_wrap=True)
        ccol = "green" if cpu < 60 else WARN if cpu < 85 else "red"
        g.add_row("CPU", Text(f"{cpu:5.1f}%  ", style=f"bold {ccol}") + _spark(hist["cpu"], 0, 100, ACCENT) +
                  Text(f"  {info.get('cpu_mhz') or ''}{' MHz' if info.get('cpu_mhz') else ''}", style=FAINT))
        if temp is not None:
            hist["temp"].append(temp)
            tcol = "green" if temp < 60 else WARN if temp < 75 else "red"
            g.add_row("TEMP", Text(f"{temp:5.1f}°C ", style=f"bold {tcol}") + _spark(hist["temp"], 30, 85, tcol))
        used, total = s.mem()
        g.add_row("RAM", _bar(used / total) + Text(f"  {used:.1f}/{total:.1f} GB", style=DIM))
        du = shutil.disk_usage("/")
        g.add_row("DISK", _bar(du.used / du.total) + Text(f"  {du.used / 2**30:.0f}/{du.total / 2**30:.0f} GB",
                                                           style=DIM))
        bat = s.battery()
        if bat:
            g.add_row("BAT", _bar(bat[0] / 100, high_is_good=True) + Text(f"  {bat[0]:.0f}% {bat[1]}", style=DIM))
        peak = max(hist["net"]) or 1
        g.add_row("NET", Text(f"↓ {_rate(rx):>10}  ↑ {_rate(tx):>10}  ", style="bold") +
                  _spark(hist["net"], 0, peak, GLOW))
        ssid, sig = s.wifi()
        g.add_row("WIFI", Text(f"{ssid}  {signal_bars(sig)} {sig if sig is not None else '?'}%", style="bold")
                  if ssid else Text("not connected", style=DIM))
        if info.get("ip"):
            g.add_row("IP", Text("  ".join(f"{k} {v}" for k, v in list(info["ip"].items())[:3]), style=DIM))
        up = up0 + int((time.monotonic() - t0) / 60)
        load = "  load " + " ".join(f"{x:.2f}" for x in os.getloadavg()) if hasattr(os, "getloadavg") else ""
        g.add_row("UP", Text(f"{up // 1440}d {up % 1440 // 60}h {up % 60}m{load}", style=DIM))
        if info.get("throttled"):
            bad = info["throttled"]["undervoltage_now"] or info["throttled"]["throttled_now"]
            g.add_row("PWR", Text("UNDER-VOLTAGE / THROTTLED" if bad else "ok", style="bold red" if bad else "green"))
        title = gradient(" VYXLM HUD ") + Text(f" {info.get('hostname', '')} · {datetime.now():%H:%M:%S} ",
                                                  style=DIM)
        return Panel(g, title=title, title_align="left", subtitle=Text(" any key to exit ", style=FAINT),
                     subtitle_align="right", box=box.ROUNDED, border_style=BORDER, padding=(1, 2), expand=False)

    with RawKeys() as keys, Live(frame(), console=console, screen=True, auto_refresh=False) as live:
        try:
            while not keys.wait(1.0):
                live.update(frame(), refresh=True)
        except KeyboardInterrupt:
            pass


# ───────────────────────────── eye candy ─────────────────────────────

RAIN_CHARS = "0123456789ABCDEF<>/\\|{}[]=+*#$%&@:;"


def rain():
    fps = 15 if (os.cpu_count() or 1) > 1 else 6
    w, h = console.size.width - 1, console.size.height - 1
    heads = [random.randint(-h, h) for _ in range(w)]
    speed = [random.choice((1, 1, 1, 2)) for _ in range(w)]
    trail = [random.randint(5, max(6, h * 2 // 3)) for _ in range(w)]
    cells = [[random.choice(RAIN_CHARS) for _ in range(w)] for _ in range(h)]
    fade = [blend(ACCENT, "#000000", k / 14) for k in range(12)]
    with RawKeys() as keys, Live(console=console, screen=True, auto_refresh=False) as live:
        try:
            while not keys.pressed():
                rows = []
                for y in range(h):
                    t, gap = Text(no_wrap=True, overflow="crop"), 0
                    for x in range(w):
                        d = heads[x] - y
                        if 0 <= d < trail[x]:
                            if gap:
                                t.append(" " * gap)
                                gap = 0
                            t.append(cells[y][x], "bold white" if d == 0 else fade[min(11, d * 12 // trail[x])])
                        else:
                            gap += 1
                    rows.append(t)
                live.update(Text("\n").join(rows), refresh=True)
                for x in range(w):
                    heads[x] += speed[x]
                    if heads[x] - trail[x] > h:
                        heads[x], trail[x] = random.randint(-h // 2, 0), random.randint(5, max(6, h * 2 // 3))
                for _ in range(max(1, w // 4)):
                    cells[random.randrange(h)][random.randrange(w)] = random.choice(RAIN_CHARS)
                time.sleep(1 / fps)
        except KeyboardInterrupt:
            pass


def plural(n, word):
    return f"{n} {word}{'' if n == 1 else 's'}"


def boot_tasks(agent):
    """What gets loaded while the tree grows. Each returns the text for its line in the checklist."""
    def link():
        u = urllib.parse.urlparse(agent.base_url or "")
        if not u.hostname:
            return "no address", False
        t0 = time.monotonic()
        try:
            socket.create_connection((u.hostname, u.port or (443 if u.scheme == "https" else 80)), timeout=2.5).close()
        except OSError:
            return f"{agent.provider} · unreachable (offline?)", False
        return f"{agent.provider} · {agent.model} · {int((time.monotonic() - t0) * 1000)} ms", True

    def store():
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        return " · ".join([plural(len(memory_load()), "fact"), plural(len(skills_load()), "skill"),
                           plural(len(lessons_load()), "lesson"), plural(len(learned()), "command")]), True

    def reflexes():
        ReflexEngine()
        mesh_listen(agent.cfg)
        n = len(reflexes_load())
        return plural(n, "rule") + (" · mesh on" if MESH["listening"] else ""), True

    tools = "shell · files · apps · web · " + ("" if IS_WIN else "gpio · ") + "voice · wifi"
    return [("link", link), ("memory", store), ("reflexes", reflexes), ("tools", lambda: (tools, True))]


def boot_load(tasks, status):
    for name, fn in tasks:
        status["now"] = name
        try:
            status["done"].append((name, *fn()))
        except Exception as e:  # a broken extra must not stop the chat from starting
            status["done"].append((name, f"failed: {e}", False))
    status["now"] = None


class FlyIn:
    """Boot animation: every cell of the logo flies in from a random spot on the screen and lands in place,
    white while it moves. Precomputed; frame(t) only places the cells."""
    FLIGHT, SPREAD = 1.3, 0.7  # seconds one cell flies; the latest start

    def __init__(self, w, h):
        self.w, self.h = w, h
        x0, y0 = (w - len(LOGO[0])) // 2, (h - len(LOGO)) // 2
        self.cells = [(random.uniform(0, w - 1), random.uniform(0, h - 1), x0 + i, y0 + y,
                       random.uniform(0, self.SPREAD), ch, logo_color(i))
                      for y, line in enumerate(LOGO) for i, ch in enumerate(line) if ch != " "]
        self.end = self.SPREAD + self.FLIGHT

    def frame(self, t, status=None):
        grid = [[(" ", "")] * self.w for _ in range(self.h)]
        for sx, sy, tx, ty, start, ch, col in self.cells:
            p = min(1.0, max(0.0, (t - start) / self.FLIGHT))
            e = 1 - (1 - p) ** 3
            x, y = round(sx + (tx - sx) * e), round(sy + (ty - sy) * e)
            if 0 <= x < self.w and 0 <= y < self.h:
                grid[y][x] = (ch, col if p >= 1 else blend("#ffffff", col, e))
        rows = []
        for row in grid:
            line = Text("  ", no_wrap=True)
            for ch, style in row:
                line.append(ch, f"bold {style}" if style else None)
            rows.append(line)
        if status is not None:
            rows.append(Text("  ") + status)
        return Text("\n").join(rows)


def boot_status(status, t):
    if status["now"] is None:
        return Text("ready", style=ACCENT)
    return Text.assemble((f"0x{int(t * 29) * 48271 % 65536:04x} ", ACCENT), (status["now"], DIM))


def boot_sequence(agent):
    """Fly-in boot: the logo's pixels land in place while the extras load in the background, then the checklist.
    Skipped with /fx off, on a narrow screen or when not on a terminal; any key skips it."""
    status = {"now": "…", "done": []}
    tasks = boot_tasks(agent)
    w, h = min(console.size.width - 4, max(56, len(LOGO[0]) + 8)), 9
    if FX["on"] and console.is_terminal and w >= len(LOGO[0]) + 4 and console.size.height >= h + 3:
        loader = threading.Thread(target=boot_load, args=(tasks, status), daemon=True)
        loader.start()
        anim = FlyIn(w, h)
        fps = 30 if (os.cpu_count() or 1) > 1 else 10
        t0 = time.monotonic()
        with RawKeys() as keys, Live(console=console, transient=True, auto_refresh=False) as live:
            try:
                while True:
                    t = time.monotonic() - t0
                    if keys.pressed():
                        t0 -= max(0, anim.end - t)  # jump to the landed logo, still waiting for the loader
                        t = time.monotonic() - t0
                    live.update(anim.frame(t, boot_status(status, t)), refresh=True)
                    if t >= anim.end + 0.25 and status["now"] is None:
                        break
                    time.sleep(1 / fps)
            except KeyboardInterrupt:
                pass
        loader.join()
    else:
        boot_load(tasks, status)
    welcome(agent)
    for name, val, ok in status["done"]:
        console.print(Text.assemble(("  ", ""), ("◆ " if ok else "× ", ACCENT if ok else "#d16969"),
                                    (f"{name:<10}", FAINT), (val, DIM if ok else "#d16969")))
    console.print()


# ───────────────────────────── agent ─────────────────────────────

class Agent:
    def __init__(self):
        self.cfg = load_config()
        apply_theme(self.cfg.get("theme", "mono"))
        FX["on"] = self.cfg.get("fx", (os.cpu_count() or 1) > 1)
        ICONS["style"] = self.cfg.get("icons", ICONS["style"])
        self.tokens = 0       # tokens used this session
        self.ctx = 0          # size of the last prompt
        self.tpm = None       # (remaining, limit) tokens/minute from rate-limit headers
        self.messages = []
        self.allowed = set()  # "don't ask again" keys for this session
        self.undo_stack = []  # (path, previous bytes or None if the file was new)
        self.sudo_pw = None   # sudo password for this session only (Kali etc.); never stored or sent anywhere
        self.notes = []       # things to tell the model with the next user message (e.g. an /undo)
        self.cwd = str(Path.home())
        self.stop = threading.Event()  # set by the web UI / Discord "stop" button
        self.photos = []          # photos taken during this step, sent to the model after the tool results
        self.saw_wiring = False   # a photo was taken this session (GPIO safety check)
        self.wiring_asked = set()
        self.preapproved = False  # internal actions (/undo's sudo script) skip the permission menu
        self.style_hint = None    # set while a small device is asking: short plain answers
        self.override, self.override_until = None, 0.0  # fallback provider while the main one is limited
        self.routed = None        # x-routed-via from routers like FreeLLMAPI
        self.client = None
        self.connect()

    # -- provider --
    @property
    def provider(self):
        return self.override or self.cfg.get("provider", "groq")

    @property
    def model(self):
        return self.cfg["models"].get(self.provider) or PROVIDERS[self.provider]["model"] or "(none — /model)"

    @property
    def base_url(self):
        return self.cfg.get("base_urls", {}).get(self.provider) or PROVIDERS[self.provider]["base_url"]

    def key_for(self, name):
        p = PROVIDERS[name]
        if not p["env_key"]:
            return "ollama"
        return os.environ.get(p["env_key"]) or self.cfg["keys"].get(name)

    def api_key(self):
        return self.key_for(self.provider)

    def ask_key(self):
        if prompt_key(self.cfg, self.provider):
            self.connect()

    def connect(self):
        if self.provider not in PROVIDERS:
            self.cfg["provider"] = "groq"
        if not self.api_key() and self.provider != "custom":
            if not self.cfg.get("keys") and sys.stdin.isatty():  # first run: pick any provider, not just Groq
                pick_provider(self.cfg)
            else:
                self.ask_key()
        self.client = LLM(self.base_url or "http://localhost", self.api_key() or "none")

    def setup_provider(self, name=None):
        """Provider → (base URL) → key → model, all inside the terminal."""
        names = list(PROVIDERS)
        if name not in PROVIDERS:
            opts = [f"{n:<13} {PROVIDERS[n]['about']}" + ("   ✓ key" if PROVIDERS[n]["env_key"] and self.key_for(n)
                                                         else "") for n in names]
            c = choose(opts, title="Provider", start=names.index(self.provider))
            if c is None:
                return
            name = names[c]
        p = PROVIDERS[name]
        if name == "freellmapi":
            if not freellmapi_ready(self.cfg):
                return
        elif name in URL_PROVIDERS:
            url = text_input("base URL (e.g. http://host:8000/v1)",
                             default=self.cfg.get("base_urls", {}).get(name) or p["base_url"] or "")
            if not url:
                return
            self.cfg.setdefault("base_urls", {})[name] = url
        if p["env_key"]:
            if self.key_for(name):
                c = choose(["Keep the saved key", "Enter a new key"], title=f"{name} · API key")
                if c is None:
                    return
                if c == 1 and not prompt_key(self.cfg, name):
                    return
            elif not prompt_key(self.cfg, name) and name != "custom":
                return
        self.cfg["provider"] = name
        self.override = None
        save_config(self.cfg)
        self.connect()
        tool_line("provider", f"{self.provider} · {self.base_url}")
        self.pick_model()

    def count_tokens(self):
        u = self.client.last_usage or {}
        self.tokens += int(u.get("total_tokens") or 0)
        self.ctx = int(u.get("prompt_tokens") or self.ctx)
        h = self.client.last_headers
        self.routed = h.get("x-routed-via")
        rem, lim = h.get("x-ratelimit-remaining-tokens"), h.get("x-ratelimit-limit-tokens")
        self.tpm = (int(rem), int(lim)) if rem and lim and rem.isdigit() and lim.isdigit() else None

    def toolbar(self):
        parts = [("class:bottom-toolbar", f" {self.provider} · "), ("class:bottom-toolbar.accent", self.model)]
        if self.override:
            parts.append(("class:bottom-toolbar.warn", "  ↻ fallback"))
        if self.routed:
            parts.append(("class:bottom-toolbar", f"  via {self.routed}"))
        if self.cfg.get("auto_approve"):
            parts.append(("class:bottom-toolbar.warn", "  ⚡ yolo"))
        if self.cfg.get("speak"):
            parts.append(("class:bottom-toolbar.accent", "  ♪ speak"))
        if self.tokens:
            fmt = lambda n: f"{n / 1000:.1f}k" if n >= 1000 else str(n)
            tok = f"  ◈ {fmt(self.tokens)} tok · ctx {fmt(self.ctx)}"
            if self.tpm:
                tok += f" · {fmt(self.tpm[0])}/{fmt(self.tpm[1])} per min"
            low = self.tpm and self.tpm[0] < self.tpm[1] * 0.2
            parts.append(("class:bottom-toolbar.warn" if low else "class:bottom-toolbar", tok))
        parts.append(("class:bottom-toolbar", f"   {short_path(self.cwd)}   / commands"))
        return parts

    # -- prompt --
    def reply_lang(self):
        """Language of the user's latest message (models drift otherwise)."""
        for m in reversed(self.messages):
            if m["role"] == "user" and isinstance(m["content"], str):  # skip photo messages
                t = m["content"]
                if re.search(r"[А-Яа-яЁё]", t):
                    return "Russian"
                if re.search(r"[A-Za-z]", t):
                    return "English"
                return None
        return None

    @staticmethod
    def memory_block():
        facts = memory_load()
        rule = ("\n- When the user tells you a lasting fact about themselves, their device or their preferences, "
                "save it with the remember tool (briefly mention it). Use forget when a fact becomes wrong.")
        if not facts:
            return rule
        return rule + "\n\nWhat you remember from earlier sessions:\n" + "\n".join(f"- {f['text']}" for f in facts)

    def learning_block(self):
        """Self-learning: lessons always, skill names always, the full recipe of skills that fit this request."""
        out = ("\n\nSelf-learning:\n- After a multi-step task that worked and may come up again, save it with "
               "save_skill (one line to the user, e.g. 'saved as a skill'). When something failed and you found "
               "the fix, save it with save_lesson. If a saved skill or lesson turned out wrong, save the corrected "
               "one under the same name / mistake.")
        lessons = [x for x in lessons_load() if x.get("os") in (None, "windows" if IS_WIN else "linux")]
        if lessons:
            out += "\n\nLessons from earlier mistakes on this machine (follow them):\n" + "\n".join(
                f"- {x['mistake']} → {x['fix']}" for x in lessons[-25:])
        skills = skills_load()
        if skills:
            out += "\n\nSkills you learned (load one with use_skill): " + "; ".join(
                f"{s['name']} ({s.get('when', '')[:60]})" for s in skills[-40:])
        ask = next((m["content"] for m in reversed(self.messages)
                    if m["role"] == "user" and isinstance(m["content"], str)), "")
        for s in skills_match(ask):
            out += f"\n\nThis request looks like your skill '{s['name']}'. What worked last time:\n" + "\n".join(
                f"{i}. {st}" for i, st in enumerate(s["steps"], 1))
        return out

    def system_prompt(self):
        head = (f"User: {getpass.getuser()}, host: {socket.gethostname()}. Now: {datetime.now():%Y-%m-%d %H:%M}. "
                f"Working directory for commands: {self.cwd}.")
        lang = self.reply_lang()
        if lang:
            head += (f"\nIMPORTANT: the user's latest message is in {lang}. Reply in {lang}, and write tool "
                     f"'why' fields in {lang}, even if earlier messages used another language.")
        common = """
Style:
- Reply in the language the user writes in. Never mix in other languages or scripts (no Chinese characters).
- Be brief: 1-3 sentences unless asked for detail. No preamble, don't restate tool output - just the point.

Behaviour:
- If a tool can do it, do it yourself instead of telling the user which command to type.
- Don't ask "should I do X?" in text before acting: the app shows the user a permission menu for every
  risky action. Just call the tool.
- GUI programs, games and anything long-running: start with open_app (e.g. "python C:/path/game.py"),
  never run_shell - run_shell blocks until the program exits.
- Destructive actions (deleting folders, formatting, system config) only when explicitly asked, with a warning.
- If a tool fails, figure out why and retry differently. Never invent command output.
- An error you don't recognise, or something recent / version-specific: web_search it before guessing.
- If the user declined an action, don't repeat it - follow their comment or ask."""
        if IS_WIN:
            return f"""You are {NAME}, an AI agent in a terminal. Right now you run on the user's Windows PC
(a test build while they assemble a Raspberry Pi 5 cyberdeck). {head}
Commands run in Windows PowerShell 5.1 (not bash): Get-ChildItem, Get-Process, Get-NetIPAddress, winget, etc.
No admin rights - if needed, tell the user. Install apps with
`winget install --id <id> -e --accept-source-agreements --accept-package-agreements`.
To open an app: list_apps, then open_app with the id. Files, folders, URLs and `ms-settings:` also go to open_app.
The user is learning Linux / Raspberry Pi: answer questions about them, but commands here are PowerShell.
{common}{self.memory_block()}{self.learning_block()}"""
        distro = os_name()
        kali = ("\nThis is Kali Linux: no raspi-config, vcgencmd may be missing; manage Wi-Fi with nmcli, services "
                "with systemctl. Don't run offensive security tools against networks or devices the user doesn't "
                "own.") if "kali" in distro.lower() else ""
        return f"""You are {NAME}, an AI agent in the terminal of a home-built cyberdeck.
Hardware: {read_sys("/proc/device-tree/model") or platform.machine()}. OS: {distro}. Desktop: {desktop_session()}.
{head}{kali}
The user is new to Linux: explain new concepts in one simple sentence.
Install software with `sudo apt install -y ...` (use `apt-cache search` first if unsure of the package name).
Use sudo normally when needed: if it wants a password, the app asks the user for it itself (it never reaches you).
Non-interactive commands only: `top -bn1`, `apt -y`, `systemctl --no-pager`, `journalctl --no-pager -n 50`.
To open an app: list_apps, then open_app with the id. Files and URLs also go to open_app.
GPIO uses BCM numbering. Remind about a resistor for LEDs (220-330 ohm) and that pins are 3.3 V, not 5 V.
{common}{self.memory_block()}{self.learning_block()}"""

    # -- history --
    def trimmed(self):
        msgs = self.messages[-MAX_HISTORY:]
        while msgs and msgs[0]["role"] != "user":  # never start in the middle of a tool exchange
            msgs = msgs[1:]
        return strip_images(msgs, keep_last=1)  # old photos cost a lot of tokens

    def repair(self):
        """After an interrupt: give every pending tool call a result so the history stays valid."""
        for i in range(len(self.messages) - 1, -1, -1):
            m = self.messages[i]
            if m["role"] == "assistant" and m.get("tool_calls"):
                done = {x.get("tool_call_id") for x in self.messages[i + 1:] if x["role"] == "tool"}
                for tc in m["tool_calls"]:
                    if tc["id"] not in done:
                        self.messages.append({"role": "tool", "tool_call_id": tc["id"],
                                              "content": "Interrupted by the user."})
                return
            if m["role"] == "user":
                return

    # -- llm call --
    def call_llm(self):
        system = self.system_prompt() + (f"\n\n{self.style_hint}" if self.style_hint else "")
        msgs = [{"role": "system", "content": system}] + self.trimmed()
        tried = set()
        for attempt in range(3 + len(PROVIDERS)):
            try:
                with Thinking() as th:
                    kw = dict(model=self.model, messages=msgs, tools=TOOLS, tool_choice="auto", max_tokens=4096)
                    if self.cfg.get("no_stream"):
                        msg = self.client.chat(**kw)
                    else:
                        msg = self.client.chat_stream(on_event=lambda k, d: (self.check_stop(), self.on_stream(th, k, d)),
                                                       **kw)
                self.count_tokens()
                return msg
            except APIError as e:
                # Groq returns 400 'tool_use_failed' when a model emits a malformed tool call — retry once.
                if e.status == 400 and attempt == 0 and "tool_use_failed" in e.message:
                    continue
                # a provider that can't stream: remember and fall back to plain requests
                if e.status in (400, 422) and "stream" in e.message.lower() and not self.cfg.get("no_stream"):
                    self.cfg["no_stream"] = True
                    save_config(self.cfg)
                    continue
                nxt = self.fallback_to(e, tried)
                if nxt:
                    continue
                if e.status in (400, 404, 415, 422) and has_images(msgs):
                    self.messages[:] = strip_images(self.messages)
                    fail(f"[{WARN}]✗ This model can't look at photos.[/] Pick a vision model with [{ACCENT}]/model[/] "
                         "(e.g. meta-llama/llama-4-scout-17b-16e-instruct on groq, any gemini), then ask again.")
                elif e.status == 401:
                    fail(f"[red]✗ Invalid API key.[/] Set a new one: [{ACCENT}]/key[/]")
                elif e.status == 404:
                    fail(f"[red]✗ Model '{self.model}' not found.[/] Pick another: [{ACCENT}]/model[/]")
                elif e.status == 429:
                    fail(f"[{WARN}]✗ Rate limited. Wait a minute (or /clear to send fewer tokens).[/]")
                elif e.status == 0 and self.provider == "ollama":
                    fail("[red]✗ Ollama is not responding.[/] Start it: [cyan]sudo systemctl start ollama[/]")
                elif e.status == 0:
                    fail(f"[red]✗ No connection.[/] Offline? Switch: [{ACCENT}]/provider[/] → ollama")
                else:
                    fail(f"[red]✗ API error {e.status}:[/] {e.message[:300]}")
                return None
            except (KeyError, IndexError, ValueError) as e:
                fail(f"[red]✗ Unexpected reply from the provider:[/] {e}")
                return None
        return None

    def fallback_chain(self, offline=False):
        """Other providers to try, in /provider order: ones with a saved key, plus local Ollama when offline."""
        main = self.cfg.get("provider", "groq")
        out = [n for n in PROVIDERS if n not in (main, "custom", "ollama") and n not in URL_PROVIDERS
               and PROVIDERS[n]["env_key"] and self.key_for(n)]
        if offline and main != "ollama":
            try:
                socket.create_connection(("127.0.0.1", 11434), 0.3).close()
                out.append("ollama")
            except OSError:
                pass
        return out

    def fallback_to(self, e, tried):
        """On a rate limit, an empty quota, a server error or no network: switch to the next provider."""
        msg = e.message.lower()
        limited = e.status in (0, 402, 408, 413, 429) or e.status >= 500 or \
            (e.status in (400, 403) and any(w in msg for w in ("quota", "rate limit", "credit", "insufficient")))
        if not limited or not self.cfg.get("fallback", True):
            return None
        tried.add(self.provider)
        nxt = next((n for n in self.fallback_chain(offline=e.status == 0) if n not in tried), None)
        if not nxt:
            return None
        why = {0: "no connection", 402: "out of credit", 413: "request too big", 429: "rate limited"}.get(
            e.status, "quota" if e.status in (400, 403) else f"error {e.status}")
        old = self.provider
        self.override, self.override_until = nxt, time.monotonic() + 60
        self.connect()
        tool_line("fallback", f"{old}: {why} → {nxt} · {self.model}", mark="↻", style=WARN)
        return nxt

    @staticmethod
    def on_stream(th, kind, data):
        """Turn stream events into spinner phases: Thinking → Writing → Editing file.py (+N lines)."""
        if kind == "text":
            th.set("Writing")
        elif kind == "tool":
            name, args = data["function"]["name"], data["function"]["arguments"]
            if name == "write_file":
                m = re.search(r'"path"\s*:\s*"((?:[^"\\]|\\.)*)"', args)
                fname = os.path.basename(m.group(1).replace("\\\\", "\\")) if m else "file"
                lines = args.split('"content"', 1)[1].count("\\n") + 1 if '"content"' in args else 0
                th.set(f"Editing {fname}", f"+{lines} lines" if lines else "", lang_badge(fname) if m else None)
            elif name == "run_shell":
                th.set("Preparing command")
            elif name:
                th.set(f"Calling {name}")

    def turn(self, text):
        TURN["t0"] = time.monotonic()
        try:
            self._turn(text)
        finally:
            TURN["t0"] = None

    def _turn(self, text):
        if self.override and time.monotonic() > self.override_until:
            self.override = None
            self.connect()
        sent = text
        if self.notes:
            sent = "[" + " ".join(self.notes) + "]\n" + text
            self.notes.clear()
        self.messages.append({"role": "user", "content": sent})
        self.trace = []  # (tool name, worked?) this turn: feeds the self-learning nudge
        try:
            for _ in range(MAX_TOOL_STEPS):
                self.check_stop()
                msg = self.call_llm()
                if msg is None:
                    return
                content = msg.get("content")
                if isinstance(content, list):  # some providers return content parts
                    content = "".join(p.get("text", "") for p in content if isinstance(p, dict))
                calls = msg.get("tool_calls") or []
                if content and not CJK.search(text):
                    content = CJK.sub("", content)
                entry = {"role": "assistant", "content": content or None}
                if calls:
                    entry["tool_calls"] = [
                        {"id": tc["id"], "type": "function",
                         "function": {"name": tc["function"]["name"], "arguments": tc["function"].get("arguments") or "{}"}}
                        for tc in calls
                    ]
                self.messages.append(entry)
                if content and content.strip():
                    say(content)
                if not calls:
                    if self.cfg.get("speak") and content and not remote():
                        speak(content)
                    self.reflect()
                    return
                for tc in entry["tool_calls"]:
                    self.check_stop()
                    result = self.exec_tool(tc["function"]["name"], tc["function"]["arguments"])
                    self.messages.append({"role": "tool", "tool_call_id": tc["id"], "content": clip(result)})
                if self.photos:
                    self.messages.append({"role": "user", "content": [
                        {"type": "text", "text": "[the photo(s) from the camera tool]"}, *self.photos]})
                    self.photos = []
            fail(f"[{WARN}]Too many steps in a row — paused. Say 'continue' to go on.[/]")
        except KeyboardInterrupt:
            self.repair()
            emit("tool", name="stopped", arg="", mark="⏹", bad=False)
            console.print(Text("⏹ interrupted", style=DIM))

    def check_stop(self):
        if self.stop.is_set():
            self.stop.clear()
            raise KeyboardInterrupt

    # -- permissions --
    def permit(self, title, body, allow_key, allow_label):
        """Returns (allowed: bool, feedback: str|None)."""
        if self.preapproved or self.cfg.get("auto_approve") or allow_key in self.allowed:
            return True, None
        origin = (REMOTE.hub.origin or "") if remote() else ""
        if origin.startswith("peer:") and not self.cfg.get("mesh_trust"):
            return False, "This deck doesn't run actions for other decks (mesh trust is off). Only read-only tools."
        if origin.startswith("dev:") and not self.cfg.get("devices_trust"):
            return False, "Devices only get read-only answers here (device trust is off). Say it can't be done."
        if remote():
            c = REMOTE.hub.ask(title, body, ["Yes", "Always", "No"])
            self.check_stop()
            if c == 1:
                self.allowed.add(allow_key)
            return c in (0, 1), None
        c = choose(["Yes", allow_label, "No, and tell it what to do instead"], title=title, body=body)
        if c == 0:
            return True, None
        if c == 1:
            self.allowed.add(allow_key)
            return True, None
        if c == 2:
            try:
                fb = PromptSession(style=STYLE).prompt([("class:prompt", "  what should it do instead? › ")]).strip()
            except (EOFError, KeyboardInterrupt):
                fb = ""
            return False, fb or None
        return False, None

    @staticmethod
    def denied(feedback):
        tool_line("declined", "", mark="✗", style="red")
        msg = "The user declined this action."
        return msg + (f" Their comment: {feedback}" if feedback else " Ask them how to proceed.")

    def exec_tool(self, name, raw_args):
        try:
            args = json.loads(raw_args or "{}")
            if not isinstance(args, dict):
                raise ValueError("arguments must be an object")
        except (json.JSONDecodeError, ValueError) as e:
            return f"Error: invalid JSON arguments ({e})"
        handler = getattr(self, f"tool_{name}", None)
        if handler is None:
            return f"Error: no tool named {name}"
        try:
            result = handler(**args)
        except TypeError as e:
            result = f"Argument error: {e}"
        except Exception as e:
            tool_out(f"{type(e).__name__}: {e}", style="red")
            result = f"Error: {type(e).__name__}: {e}"
        text = str(result)
        worked = not text.startswith(("Error", "Argument error", "The user declined", "Timed out")) and \
            not (text.startswith("exit code ") and not text.startswith("exit code 0"))
        getattr(self, "trace", []).append((name, worked))
        return result

    def reflect(self):
        """End of a turn: if it struggled and then made it, or did a long job, remind the model (with the next
        message, no extra call) to keep what it learned. Skipped when it already saved something."""
        trace, self.trace = getattr(self, "trace", []), []
        if remote() and (REMOTE.hub.origin or "").startswith(("peer:", "dev:")):
            return
        names = [n for n, _ in trace]
        if {"save_skill", "save_lesson"} & set(names):
            return
        oks = [w for n, w in trace if n not in ("remember", "forget", "use_skill")]
        first_fail = next((i for i, w in enumerate(oks) if not w), None)
        if first_fail is not None and any(oks[first_fail + 1:]):
            self.notes.append("Self-check: in your last task something failed and then you found what works. "
                              "If that is worth knowing next time, save it with save_lesson first.")
        elif len(oks) >= 3 and all(oks[-2:]):
            self.notes.append("Self-check: your last task took several steps and worked. If it may come up again, "
                              "save it with save_skill first.")

    def path(self, p):
        p = Path(os.path.expanduser(p or "."))
        return p if p.is_absolute() else Path(self.cwd) / p

    # -- tools --
    def tool_system_status(self):
        with Thinking("Scanning system"):
            s = system_status()
        temp = f"{s['cpu_temp_c']}°C · " if s.get("cpu_temp_c") is not None else ""
        tool_line("system", f"{temp}cpu {s['cpu_percent']}% · ram {s['ram']}")
        return json.dumps(s, ensure_ascii=False)

    def sudo_password(self):
        """'' if sudo needs no password (Pi OS), the password if verified, False if the user gave up."""
        if self.sudo_pw is not None:
            return self.sudo_pw
        quiet = {"capture_output": True, "start_new_session": True}
        if subprocess.run(["sudo", "-n", "true"], stdin=subprocess.DEVNULL, **quiet).returncode == 0:
            self.sudo_pw = ""
            return ""
        for _ in range(3):
            pw = text_input(f"sudo password for {getpass.getuser()} (stays on this device)", password=True)
            if not pw:
                return False
            if subprocess.run(["sudo", "-S", "-p", "", "-v"], input=(pw + "\n").encode(), **quiet).returncode == 0:
                self.sudo_pw = pw
                return pw
            tool_out("wrong password, try again", style=WARN)
        return False

    def tool_run_shell(self, command, why=""):
        words = command.split()
        first = " ".join(words[:2]) if words and words[0] in ("sudo", "bash", "sh", "powershell", "cmd", "env") \
            else (words[0] if words else "")
        ok, fb = self.permit(f"Shell · {why}" if why else "Shell", command,
                             f"shell:{first}", f"Yes, and don't ask again for '{first}' this session")
        if not ok:
            return self.denied(fb)
        tool_line("Shell", command.replace("\n", " ⏎ ")[:150])
        original, pw, askpass, env = command, "", None, gui_env()
        if not IS_WIN and SUDO_RE.search(command):
            pw = self.sudo_password()
            if pw is False:
                return "The user did not enter the sudo password, so the command was not run."
            if pw:
                # sudo -A asks a throwaway owner-only script, and only when it really needs the password —
                # it never goes through the command's stdin, env or output
                fd, askpass = tempfile.mkstemp(prefix="vyxlm-askpass-", suffix=".sh")
                os.write(fd, f"#!/bin/sh\ncat <<'__LIAGENT_PW__'\n{pw}\n__LIAGENT_PW__\n".encode())
                os.close(fd)
                os.chmod(askpass, 0o700)
                command = SUDO_RE.sub(r"\1sudo -A", command)
                env["SUDO_ASKPASS"] = askpass
        snap = None
        if RISKY_RE.search(original) and not self.preapproved:
            try:
                snap = Snapshot(original, self.cwd)
            except Exception as e:
                tool_out(f"no undo snapshot: {e}", style=FAINT)
        marker = "__NYX_CWD__"
        if IS_WIN:
            script = ("[Console]::OutputEncoding = [Text.Encoding]::UTF8; $OutputEncoding = [Text.Encoding]::UTF8\n"
                      "$ProgressPreference = 'SilentlyContinue'\n"
                      f"{command}\n$__rc = $LASTEXITCODE\n"
                      f'Write-Output "`n{marker}$((Get-Location).ProviderPath)"; exit $__rc')
            argv = ["powershell", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-Command", script]
            # own hidden console: progress bars etc. can't paint over our screen
            isolate = {"creationflags": subprocess.CREATE_NO_WINDOW}
        else:
            script = f'{command}\n__rc=$?; printf "\\n{marker}%s" "$PWD"; exit $__rc'
            argv = ["bash", "-c", script]
            # no controlling tty: nothing can write to /dev/tty or hang on a password prompt
            isolate = {"start_new_session": True}
        try:
            with Thinking("Running"):
                r = subprocess.run(argv, cwd=self.cwd, capture_output=True, text=True, encoding="utf-8",
                                   errors="replace", stdin=subprocess.DEVNULL, timeout=SHELL_TIMEOUT, env=env,
                                   **isolate)
        except subprocess.TimeoutExpired as e:
            out = e.stdout if isinstance(e.stdout, str) else ""
            out = out.replace(pw, "******") if pw else out
            self.remember_snapshot(snap)
            tool_out(f"timed out after {SHELL_TIMEOUT}s", style=WARN)
            return f"Timed out after {SHELL_TIMEOUT}s — the command did not finish (maybe waiting for input, or it is a GUI/long-running program: use open_app for those).\n{out or ''}"
        finally:
            if askpass:
                os.unlink(askpass)
        self.remember_snapshot(snap)
        out = r.stdout or ""
        if pw:  # belt and braces: the password must never reach the screen log or the model
            out, r.stderr = out.replace(pw, "******"), (r.stderr or "").replace(pw, "******")
        if marker in out:
            out, _, newcwd = out.rpartition(marker)
            if os.path.isdir(newcwd.strip()):
                self.cwd = newcwd.strip()
        combined = out.strip("\n").rstrip()
        if (r.stderr or "").strip():
            combined += f"\n[stderr]\n{r.stderr.rstrip()}"
        if r.returncode == 0:
            tool_out(combined or "(empty)")
            try:
                if not self.preapproved:
                    learn_add(original, why)
            except OSError:
                pass
        else:
            tool_out(f"exit {r.returncode}\n{combined}", style="#ff6b6b")
        return f"exit code {r.returncode}\n{combined or '(no output)'}"

    def tool_read_file(self, path):
        p = self.path(path)
        if p.stat().st_size > 2_000_000:
            return "File is over 2 MB — use run_shell with head/tail/grep (Select-String on Windows)."
        text = p.read_text(errors="replace")
        tool_line("Read", f"{short_path(str(p))}  ({len(text.splitlines())} lines)")
        return text

    def tool_write_file(self, path, content, append=False):
        p = self.path(path)
        old = p.read_text(encoding="utf-8", errors="replace") if p.is_file() else None
        new = (old or "") + content if append else content
        diff, added, removed = line_diff(old or "", new)
        verb = "Append" if append else ("Edit" if old is not None else "Create")
        body = "\n".join(diff)
        ok, fb = self.permit(f"{verb} · {short_path(str(p))}  +{added} −{removed}", body,
                             "write", "Yes, and don't ask again for files this session")
        if not ok:
            return self.denied(fb)
        self.undo_stack.append((str(p), p.read_bytes() if p.is_file() else None))
        p.parent.mkdir(parents=True, exist_ok=True)
        with open(p, "a" if append else "w", encoding="utf-8") as f:
            f.write(content)
        edit_line(verb, p, added, removed)
        if old is not None:
            show_diff(diff)
        return f"OK, wrote {len(content)} chars to {p} (+{added} -{removed} lines)"

    def tool_list_dir(self, path="."):
        p = self.path(path)
        items = []
        for c in sorted(p.iterdir(), key=lambda x: (not x.is_dir(), x.name.lower()))[:300]:
            try:
                items.append(f"{c.name}/" if c.is_dir() else f"{c.name}  ({c.stat().st_size} B)")
            except OSError:
                items.append(c.name)
        tool_line("List", f"{short_path(str(p))}  ({len(items)} items)")
        return f"{p}:\n" + ("\n".join(items) or "(empty)")

    def tool_list_apps(self, query=""):
        res = list_apps(query)
        tool_line("Apps", f"'{query}'  ({0 if res.startswith('Nothing') else len(res.splitlines())} found)")
        return res

    def tool_open_app(self, target):
        t = target.strip().strip('"')
        entries = desktop_entries()
        by_lower = {k.lower(): v for k, v in entries.items()}
        entry = by_lower.get(re.sub(r"\.(desktop|lnk)$", "", t.lower()))
        is_url = re.match(r"^[a-zA-Z][\w+.-]+:", t)  # 2+ chars so "C:\..." is not a URL
        if IS_WIN and (is_url or self.path(t).exists() or entry):
            what = entry["exec"] if entry else (t if is_url else str(self.path(t)))
            os.startfile(what)
            tool_line("Open", entry["name"] if entry else t)
            return f"Opened: {what}"
        if is_url:
            cmd = ["xdg-open", t]
        elif self.path(t).exists():
            cmd = ["xdg-open", str(self.path(t))]
        elif entry:
            cmd = shlex.split(re.sub(r"%[a-zA-Z]", "", entry["exec"]))
            if entry["terminal"]:
                cmd = terminal_wrap(cmd)
        else:
            try:
                cmd = shlex.split(t, posix=not IS_WIN)
            except ValueError as e:
                return f"Could not parse command: {e}"
            if not cmd or not shutil.which(cmd[0]):
                return f"'{t}' not found. Call list_apps to find the right id."
            ok, fb = self.permit("Launch", t, f"open:{cmd[0]}", f"Yes, and don't ask again for '{cmd[0]}' this session")
            if not ok:
                return self.denied(fb)
        launch(cmd)
        tool_line("Open", entry["name"] if entry else t)
        return f"Launched: {' '.join(cmd)}"

    def tool_gpio(self, action, pin, value=None, pull="down"):
        pin = int(pin)
        if not 0 <= pin <= 27:
            return "Pin must be BCM 0..27"
        desc = f"GPIO{pin} · {action}" + (f" {value}" if value is not None else "")
        if action in ("write", "pwm", "blink") and self.cfg.get("wiring_check", True) and not self.saw_wiring \
                and pin not in self.wiring_asked and self.camera_ok():
            self.wiring_asked.add(pin)
            tool_line("GPIO", f"GPIO{pin}: checking the wiring first", mark="◇")
            return (f"Safety rule: before driving GPIO{pin} for the first time, look at the wiring. Call camera "
                    f"(source deck or phone) with why='photo of the breadboard / wiring for GPIO{pin}'. Check: LED "
                    "long leg to the pin, a 220-330 ohm resistor in series, the short leg to GND, nothing joins 5V "
                    "to a GPIO pin. Tell the user what you see. If it looks right, retry this gpio call; if not, "
                    "don't: explain how to fix it. If the user can't take a photo, just retry.")
        if action in ("write", "pwm", "blink"):
            ok, fb = self.permit("GPIO", desc, "gpio", "Yes, and don't ask again for GPIO this session")
            if not ok:
                return self.denied(fb)
        res = gpio_tool(action, pin, value, pull or "down")
        tool_line("GPIO", res)
        return res

    def tool_remember(self, facts=None, fact=None):
        new = [facts] if isinstance(facts, str) else list(facts or [])
        new += [fact] if fact else []
        stored = memory_load()
        known = {f["text"].lower() for f in stored}
        saved = []
        for item in (str(x).strip() for x in new):
            if item and item.lower() not in known:
                stored.append({"text": item, "date": datetime.now().strftime("%Y-%m-%d")})
                known.add(item.lower())
                saved.append(item)
                tool_line("Remember", item, mark="✦", style=ACCENT2)
        memory_save(stored)
        return f"Saved {len(saved)} fact(s): {saved}" if saved else "Nothing new to save."

    def tool_forget(self, text):
        facts = memory_load()
        keep = [f for f in facts if text.lower() not in f["text"].lower()]
        memory_save(keep)
        tool_line("Forget", f"'{text}' · {len(facts) - len(keep)} removed", mark="✧", style=ACCENT2)
        return f"Removed {len(facts) - len(keep)} fact(s)."

    # -- self-learning --
    def tool_save_skill(self, name, when, steps):
        steps = [steps] if isinstance(steps, str) else [str(x).strip() for x in steps or [] if str(x).strip()]
        name = str(name).strip()[:60]
        if not name or not steps:
            return "Error: a skill needs a name and at least one step."
        skills = skills_load()
        old = next((s for s in skills if s["name"].lower() == name.lower()), None)
        entry = {"name": name, "when": str(when).strip()[:200], "steps": steps[:20],
                 "os": "windows" if IS_WIN else "linux", "date": datetime.now().strftime("%Y-%m-%d"),
                 "uses": old.get("uses", 0) if old else 0}
        skills = [s for s in skills if s is not old] + [entry]
        _json_save(SKILLS_FILE, skills[-MAX_SKILLS:])
        tool_line("Skill", f"{name} · {plural(len(steps), 'step')}" + (" · updated" if old else ""), mark="✦",
                  style=ACCENT)
        return f"Skill '{name}' {'updated' if old else 'saved'}."

    def tool_save_lesson(self, mistake, fix):
        mistake, fix = str(mistake).strip()[:200], str(fix).strip()[:200]
        if not mistake or not fix:
            return "Error: a lesson needs both the mistake and the fix."
        osname = "windows" if IS_WIN else "linux"
        lessons = [x for x in lessons_load() if not (x["mistake"].lower() == mistake.lower() and x.get("os") == osname)]
        lessons.append({"mistake": mistake, "fix": fix, "os": osname, "date": datetime.now().strftime("%Y-%m-%d")})
        _json_save(LESSONS_FILE, lessons[-MAX_LESSONS:])
        tool_line("Lesson", f"{mistake[:50]} → {fix[:50]}", mark="✦", style=ACCENT2)
        return "Lesson saved."

    def tool_use_skill(self, name):
        skills = skills_load()
        s = next((x for x in skills if x["name"].lower() == name.lower()), None) or \
            next((x for x in skills_match(name, limit=1)), None)
        if not s:
            return "No such skill. Known: " + ", ".join(x["name"] for x in skills) if skills else "No skills yet."
        s["uses"] = s.get("uses", 0) + 1
        _json_save(SKILLS_FILE, skills)
        tool_line("Skill", s["name"], mark="◆", style=ACCENT)
        return f"Skill '{s['name']}' (use when: {s.get('when', '')}). Steps that worked:\n" + "\n".join(
            f"{i}. {st}" for i, st in enumerate(s["steps"], 1))

    def skills_menu(self):
        skills, lessons = skills_load(), lessons_load()
        if skills or lessons:
            g = Table.grid(padding=(0, 2))
            g.add_column(style=ACCENT, no_wrap=True)
            g.add_column()
            g.add_column(style=FAINT, no_wrap=True)
            for s in skills:
                g.add_row("skill", Text.assemble(s["name"], ("  " + s.get("when", "")[:50], FAINT)),
                          f"{plural(len(s['steps']), 'step')} · used {s.get('uses', 0)}×")
            for x in lessons:
                g.add_row(Text("lesson", style=ACCENT2), f"{x['mistake'][:45]} → {x['fix'][:45]}", x.get("date", ""))
            console.print(g)
        else:
            tool_out("nothing yet — it saves a skill after a multi-step task that worked, and a lesson after a "
                     "mistake it fixed")
        c = choose(["Show a skill's steps", "Delete a skill", "Delete a lesson", "Forget all of it", "Close"],
                   title=f"Skills · {plural(len(skills), 'skill')} · {plural(len(lessons), 'lesson')}")
        if c == 0 and skills:
            i = choose([s["name"] for s in skills], title="Which skill?")
            if i is not None:
                for n, st in enumerate(skills[i]["steps"], 1):
                    console.print(Text.assemble((f"  {n}. ", ACCENT), st))
        elif c == 1 and skills:
            i = choose([s["name"] for s in skills], title="Delete which skill?")
            if i is not None:
                _json_save(SKILLS_FILE, skills[:i] + skills[i + 1:])
                tool_line("Skill", f"{skills[i]['name']} · deleted", mark="✧", style=ACCENT2)
        elif c == 2 and lessons:
            i = choose([f"{x['mistake'][:40]} → {x['fix'][:30]}" for x in lessons], title="Delete which lesson?")
            if i is not None:
                _json_save(LESSONS_FILE, lessons[:i] + lessons[i + 1:])
                tool_line("Lesson", "deleted", mark="✧", style=ACCENT2)
        elif c == 3 and (skills or lessons):
            if choose(["Yes, forget all skills and lessons", "No"], title="Forget everything it learned?") == 0:
                _json_save(SKILLS_FILE, [])
                _json_save(LESSONS_FILE, [])
                tool_line("Skills", "cleared", mark="✧", style=ACCENT2)

    # -- web --
    def tool_web_search(self, query):
        tool_line("Search", query, mark="⌕")
        try:
            with Thinking("Searching"):
                results = web_search(query)
        except (OSError, ValueError) as e:
            tool_out(f"search failed: {e}", style=WARN)
            return f"Error: search failed ({e}). Offline? Try read_url on a site you know instead."
        if not results:
            tool_out("no results")
            return "No results (or the search engine refused). Rephrase, or read_url a known site."
        tool_out("\n".join(f"{t[:46]}  {urllib.parse.urlparse(u).hostname or ''}" for t, u, _ in results[:4]))
        return "\n\n".join(f"{t}\n{u}\n{sn}" for t, u, sn in results)

    def tool_read_url(self, url):
        try:
            with Thinking("Reading"):
                title, text = read_url(url)
        except (OSError, ValueError) as e:
            tool_line("Read", f"{url[:70]} · {getattr(e, 'code', '') or type(e).__name__}", mark="✗", style="red")
            hint = " This site blocks automated readers: use the search snippets or another result."                 if getattr(e, "code", 0) in (401, 403, 429) else ""
            return f"Error: could not read {url}: {e}.{hint}"
        tool_line("Read", f"{title[:60] or url[:60]}  ({len(text) // 1000} k chars)", mark="↗")
        return (f"{title}\n\n" if title else "") + text[:12000] + ("\n[… page cut]" if len(text) > 12000 else "")

    def memory_menu(self):
        facts = memory_load()
        if facts:
            g = Table.grid(padding=(0, 2))
            g.add_column(style=ACCENT2, no_wrap=True)
            g.add_column()
            g.add_column(style=FAINT, no_wrap=True)
            for i, f in enumerate(facts, 1):
                g.add_row(f"{i}.", f["text"], f.get("date", ""))
            console.print(g)
        else:
            tool_out("empty — tell it things like \"my LED is on GPIO17\" and it will remember")
        c = choose(["Add a fact", "Forget one", "Forget everything", "Close"],
                   title=f"Memory · {len(facts)} fact{'s' if len(facts) != 1 else ''}")
        if c == 0:
            fact = text_input("fact")
            if fact:
                self.tool_remember([fact])
        elif c == 1 and facts:
            i = choose([f["text"][:70] for f in facts], title="Forget which?")
            if i is not None:
                tool_line("Forget", facts[i]["text"], mark="✧", style=ACCENT2)
                memory_save(facts[:i] + facts[i + 1:])
        elif c == 2 and facts:
            if choose(["Yes, forget everything", "No"], title="Forget all facts?") == 0:
                memory_save([])
                tool_line("Memory", "cleared", mark="✧", style=ACCENT2)

    # -- voice / undo --
    def talk(self, path=""):
        if path:  # /talk some.wav — test voice input without a microphone
            p = self.path(path.strip().strip('"'))
            if not p.is_file():
                console.print(f"[red]✗ no such file: {p}[/]")
                return
            wav, fname = p.read_bytes(), p.name
        else:
            wav, fname = record_wav(), "speech.wav"
        if not wav:
            return
        key = self.key_for("groq")
        if not key or key == "ollama":
            console.print(f"[{WARN}]✗ voice input uses Whisper on Groq (free). Add a key:[/] "
                          f"[{ACCENT}]vyxlm --key groq[/]")
            return
        try:
            with Thinking("Transcribing"):
                text = LLM(PROVIDERS["groq"]["base_url"], key, timeout=60).transcribe(wav, STT_MODEL, fname)
        except Exception as e:
            console.print(f"[red]✗ transcription failed: {e}[/]")
            return
        if not text:
            tool_out("heard nothing")
            return
        console.print(Text.assemble(("❯ ", f"bold {ACCENT}"), (text, "white"), ("  (voice)", FAINT)))
        self.turn(text)

    def undo(self):
        if not self.undo_stack:
            tool_out("nothing to undo — only file writes can be undone, not shell commands")
            return
        if isinstance(self.undo_stack[-1], dict):
            return self.undo_shell(self.undo_stack[-1])
        path, prev = self.undo_stack[-1]
        what = f"restore the previous version of {short_path(path)}" if prev is not None \
            else f"delete {short_path(path)} (it was created by the agent)"
        ok = REMOTE.hub.ask("Undo", what, ["Yes", "No"]) if remote() else \
            choose(["Yes, undo", "No"], title="Undo", body=what)
        if ok != 0:
            return
        p = Path(path)
        if prev is None:
            p.unlink(missing_ok=True)
        else:
            p.write_bytes(prev)
        self.undo_stack.pop()
        self.notes.append(f"Note: I reverted your last change to {path} with /undo.")
        tool_line("undone", short_path(path), mark="↶", style=ACCENT2)

    def remember_snapshot(self, snap):
        if not snap:
            return
        entry = snap.finish()
        if entry:
            self.undo_stack.append(entry)
            tool_line("undo saved", " · ".join(entry["notes"])[:150], mark="↶", style=FAINT)
        if snap.skipped:
            tool_out("not saved for undo: " + ", ".join(snap.skipped), style=WARN)

    def undo_shell(self, entry):
        body = f"$ {entry['cmd']}\n" + "\n".join("· " + n for n in entry["notes"])
        ok = REMOTE.hub.ask("Undo shell command", body, ["Yes", "No"]) if remote() else \
            choose(["Yes, undo", "No"], title="Undo shell command", body=body)
        if ok != 0:
            return
        try:
            undo_files(entry)
        except OSError as e:
            fail(f"[red]✗ undo: {escape(str(e))}[/]")
            return
        if entry["script"]:
            self.preapproved = True
            try:
                res = self.tool_run_shell("\n".join(entry["script"]), why="undo")
            finally:
                self.preapproved = False
            if not res.startswith("exit code 0"):
                fail("[red]✗ undo did not finish[/] — the steps are kept, /undo again after fixing the cause")
                return
        self.undo_stack.pop()
        self.notes.append(f"Note: I undid the shell command `{entry['cmd']}` with /undo ({'; '.join(entry['notes'])}).")
        tool_line("undone", entry["cmd"][:100], mark="↶", style=ACCENT2)

    def camera_ok(self):
        hub = getattr(REMOTE, "hub", None)
        return bool(deck_camera() or (hub and hub.can_photo()))

    def tool_camera(self, source="deck", why=""):
        hub = getattr(REMOTE, "hub", None)
        if source == "phone" or not deck_camera():
            if not hub or not hub.can_photo():
                return ("No camera available. The phone camera works when the user talks to the deck through the "
                        "web UI (/web) or Discord; the deck needs a Pi camera (rpicam-still).")
            jpeg = hub.photo(why)
            if not jpeg:
                return "The user didn't send a photo."
        else:
            ok, fb = self.permit("Camera", why or "take a photo", "camera", "Yes, and don't ask again for the camera")
            if not ok:
                return self.denied(fb)
            with Thinking("Taking a photo"):
                jpeg = deck_photo()
        self.photos.append(image_part(jpeg))
        self.saw_wiring = True
        tool_line("Camera", f"{source} · {len(jpeg) // 1024} KB · {why}")
        return "Photo taken. It is attached in the next message: look at it and describe what matters."

    def tool_add_reflex(self, name, when, then, cooldown=60):
        rule = {"name": str(name)[:40], "when": when, "then": then, "cooldown": int(cooldown or 60), "on": True}
        if when.get("type") not in WHEN or not then or any(a.get("type") not in THEN for a in then):
            return f"Error: when.type must be one of {list(WHEN)}, then[].type one of {list(THEN)}"
        ok, fb = self.permit(f"Reflex · {rule['name']}", reflex_text(rule), "reflex",
                             "Yes, and don't ask again for reflexes this session")
        if not ok:
            return self.denied(fb)
        rules = [r for r in reflexes_load() if r.get("name") != rule["name"]] + [rule]
        reflexes_save(rules)
        tool_line("Reflex", reflex_text(rule), mark="⚡", style=WARN)
        return f"Added. It runs whenever vyxlm is running (chat, --serve or the service). {reflex_text(rule)}"

    def tool_list_reflexes(self):
        rules = reflexes_load()
        tool_line("Reflexes", f"{len(rules)}")
        return "\n".join(f"{r['name']} ({'on' if r.get('on', True) else 'off'}): {reflex_text(r)}" for r in rules) \
            or "No reflexes yet."

    def tool_remove_reflex(self, name):
        rules = reflexes_load()
        keep = [r for r in rules if r.get("name") != name]
        reflexes_save(keep)
        tool_line("Reflex", f"removed {name}", mark="✧")
        return f"Removed {len(rules) - len(keep)}."

    def tool_list_decks(self):
        if not self.cfg.get("mesh_key"):
            return "Deck mesh is not set up: the user runs /mesh on each deck and gives them the same key."
        peers = mesh_peers(self.cfg)
        tool_line("Decks", ", ".join(peers) or "none found")
        return "\n".join(f"{n} at {a}" for n, a in peers.items()) or \
            "No other decks found. They must run vyxlm --serve with the same mesh key, on the same network."

    def tool_ask_deck(self, name, question):
        if not self.cfg.get("mesh_key"):
            return "Deck mesh is not set up (/mesh)."
        with Thinking(f"Asking {name}"):
            reply = mesh_ask(self.cfg, name, question)
        tool_line("Deck", f"{name} · {question[:80]}")
        tool_out(reply)
        return reply

    def reflex_menu(self):
        rules = reflexes_load()
        if not rules:
            tool_out("no reflexes yet — say things like \"if the CPU goes over 75 °C, tell me\" or "
                     "\"when the button on GPIO27 is pressed, say the time\"")
            return
        c = choose([f"{'●' if r.get('on', True) else '○'} {r['name']:<14} {reflex_text(r)}"[:100] for r in rules],
                   title="Reflexes · enter toggles on/off", hint="↑↓ move · enter toggle · esc close")
        if c is not None:
            act = choose(["Turn " + ("off" if rules[c].get("on", True) else "on"), "Delete", "Cancel"],
                         title=rules[c]["name"])
            if act == 0:
                rules[c]["on"] = not rules[c].get("on", True)
            elif act == 1:
                rules.pop(c)
            reflexes_save(rules)

    def mesh_menu(self):
        cfg = self.cfg
        peers = mesh_peers(cfg) if cfg.get("mesh_key") else {}
        c = choose(["Show this deck's mesh key", "Paste the key from another deck", "Add a deck by address",
                    f"Trust actions requested by other decks: {'on' if cfg.get('mesh_trust') else 'off'}"],
                   title=f"Deck mesh · {len(peers)} deck(s): {', '.join(peers) or 'none yet'}")
        if c == 0:
            if not cfg.get("mesh_key"):
                cfg["mesh_key"] = secrets.token_urlsafe(16)
                save_config(cfg)
            tool_line("mesh key", cfg["mesh_key"], mark="◆", style=ACCENT)
            tool_out("give every deck the same key (/mesh → paste); they need vyxlm --serve or the service running")
        elif c == 1:
            k = text_input("mesh key", password=True)
            if k:
                cfg["mesh_key"] = k.strip()
                save_config(cfg)
                tool_line("mesh", "key saved", mark="✓", style="green")
        elif c == 2:
            name, addr = text_input("deck name"), text_input("address (ip:port, e.g. 100.64.0.5:8765)")
            if name and addr:
                cfg.setdefault("mesh_peers", {})[name] = addr
                save_config(cfg)
        elif c == 3:
            cfg["mesh_trust"] = not cfg.get("mesh_trust")
            save_config(cfg)
            tool_line("mesh trust", "on: other decks may ask for actions (you still see them)" if cfg["mesh_trust"]
                      else "off: other decks get read-only answers")
        mesh_listen(cfg)

    def devices_menu(self):
        cfg = self.cfg
        devs = cfg.setdefault("devices", [])
        if not cfg.get("device_key"):
            cfg["device_key"] = secrets.token_urlsafe(9)
            save_config(cfg)
        for d in devs:
            tool_line(d.get("name") or d["type"], " ".join(f"{k}={v}" for k, v in d.items() if k not in ("name",)),
                      mark="●")
        c = choose(["Serial device: calculator via Arduino/ESP32, Bluetooth, Meshtastic, any UART",
                    "LoRa module (RYLR998 / RYLR896): answers over radio, km away, no internet",
                    "GSM modem (SIM800L, SIM7600, LTE stick): answers SMS",
                    "TCP port: netcat, retro computers, microcontrollers",
                    "MQTT broker: smart home, IoT",
                    "Show the device key and examples",
                    f"Let devices run actions (with y/a/n on the device): {'on' if cfg.get('devices_trust') else 'off'}",
                    "Remove a device", "Start the gateways now (ctrl+c stops)"],
                   title=f"Devices · {len(devs)} set up · they run with /web, vyxlm --serve or the service")
        if c is None:
            return
        if c in (0, 1, 2):
            ports = serial_ports()
            if ports:
                i = choose(ports + ["Type a port name"], title="Port")
                if i is None:
                    return
                port = ports[i] if i < len(ports) else text_input("port (e.g. /dev/ttyUSB0, COM3)")
            else:
                port = text_input("port (nothing detected; e.g. /dev/ttyUSB0, /dev/serial0, COM3)")
            if not port:
                return
            b = choose([str(x) for x in SERIAL_BAUDS], title="Speed (baud) · RYLR and SIM800 use 115200")
            if b is None:
                return
            d = {"type": "serial", "port": port, "baud": SERIAL_BAUDS[b], "mode": ("line", "lora", "sms")[c]}
            if c == 0:
                d["width"] = int(text_input("screen width in characters (0 = no wrapping; TI-84: 16, Casio: 21)",
                                            default="0") or 0)
                d["ascii"] = choose(["Latin letters only (most calculators)", "Any characters"], title="Screen") == 0
                d["end"] = text_input("line that ends each answer (empty = none)", default=".")
            elif c == 1:
                d["allow"] = [a for a in re.split(r"[,\s]+", text_input("allowed LoRa addresses, comma separated "
                                                                        "(empty = any)") or "") if a]
                d["pin"] = text_input("PIN the sender writes before each question (recommended, empty = none)")
            else:
                nums = text_input("phone numbers allowed to ask, comma separated (+7999…)")
                d["allow"] = [n for n in re.split(r"[,\s]+", nums or "") if n]
                if not d["allow"]:
                    tool_out("no numbers: nothing would be answered", style=WARN)
                    return
            d["name"] = text_input("name", default=("calc", "lora", "sms")[c]) or ("calc", "lora", "sms")[c]
            devs.append(d)
        elif c == 3:
            devs.append({"type": "tcp", "name": "tcp", "port": int(text_input("port", default="8767") or 8767)})
        elif c == 4:
            url = text_input("broker (mqtt://user:pass@host:1883 or mqtts://…)")
            if not url:
                return
            devs.append({"type": "mqtt", "name": "mqtt", "url": url,
                         "topic": text_input("topic", default=f"liagent/{secrets.token_hex(3)}")})
        elif c == 5:
            ip, port = lan_ips()[0], cfg.get("web_port", 8765)
            tcp = next((d.get("port", 8767) for d in devs if d["type"] == "tcp"), 8767)
            tool_line("device key", cfg["device_key"], mark="◆", style=ACCENT)
            tool_out(f"HTTP  curl 'http://{ip}:{port}/ask?k={cfg['device_key']}&w=16&a=1&q=2%2B2*3'\n"
                     f"TCP   nc {ip} {tcp}   → type the key, then questions\n"
                     "      w = screen width, a=1 = Latin letters only, n = max characters\n"
                     "      wiring and Arduino / ESP32 sketches: DEVICES.md", max_lines=8)
        elif c == 6:
            cfg["devices_trust"] = not cfg.get("devices_trust")
        elif c == 7 and devs:
            i = choose([f"{d.get('name')} · {d['type']}" for d in devs], title="Remove which?")
            if i is not None:
                devs.pop(i)
        elif c == 8:
            save_config(cfg)
            return serve(self, web_port=cfg.get("web_port", 8765))
        save_config(cfg)

    # -- slash commands --
    def pick_model(self):
        ids = []
        try:
            with Thinking("Fetching models"):
                ids = sorted(re.sub(r"^models/", "", m) for m in self.client.models())
        except Exception as e:
            tool_out(f"could not fetch model list: {str(e)[:120] or type(e).__name__}", style=WARN)
        skip = ("whisper", "tts", "guard", "playai", "orpheus", "embed", "distil", "image", "audio", "moderation")
        ids = [i for i in ids if not any(s in i.lower() for s in skip)] or ids
        c = choose_model(ids, self.model, title=f"Model · {self.provider}")
        if c is None:
            return
        name = text_input("model name", default=self.cfg["models"].get(self.provider, "")) if c == TYPE_MODEL else c
        if name:
            self.cfg["models"][self.provider] = name
            save_config(self.cfg)
        tool_line("model", self.model)

    def command(self, line):
        cmd, _, arg = line[1:].partition(" ")
        arg = arg.strip()
        if cmd in ("exit", "quit", "q"):
            raise EOFError
        elif cmd == "help":
            g = Table.grid(padding=(0, 2))
            g.add_column(style=ACCENT, no_wrap=True)
            g.add_column(style=DIM)
            for c, d in COMMANDS.items():
                g.add_row(c, d)
            console.print(g)
            console.print(Text("\nJust type what you need: \"what's the CPU temp?\", \"open the browser\", "
                               "\"why is wifi not working?\"", style=FAINT))
        elif cmd == "status":
            show_status()
        elif cmd == "clear":
            self.messages.clear()
            self.allowed.clear()
            console.clear()
            welcome(self)
        elif cmd == "yolo":
            self.cfg["auto_approve"] = not self.cfg.get("auto_approve")
            save_config(self.cfg)
            if self.cfg["auto_approve"]:
                tool_line("yolo ON", "actions run without asking", mark="⚡", style=WARN)
            else:
                tool_line("yolo off", "asking before actions again")
        elif cmd == "hud":
            hud()
        elif cmd == "wifi":
            wifi_menu()
        elif cmd == "memory":
            self.memory_menu()
        elif cmd == "rain":
            rain()
        elif cmd == "reflexes":
            self.reflex_menu()
        elif cmd == "fallback":
            self.cfg["fallback"] = not self.cfg.get("fallback", True)
            save_config(self.cfg)
            chain = self.fallback_chain()
            tool_line("fallback", ("on · " + (" → ".join([self.cfg.get("provider", "groq")] + chain) if chain else
                                             "add a key for a second provider (vyxlm --key) to have somewhere "
                                             "to switch to")) if self.cfg["fallback"] else "off", mark="↻")
        elif cmd == "mesh":
            self.mesh_menu()
        elif cmd == "devices":
            self.devices_menu()
        elif cmd == "wiring":
            self.cfg["wiring_check"] = not self.cfg.get("wiring_check", True)
            save_config(self.cfg)
            tool_line("wiring check", "on: a photo before the first GPIO write" if self.cfg["wiring_check"] else "off")
        elif cmd == "web":
            serve(self, web_port=int(arg) if arg.isdigit() else self.cfg.get("web_port", 8765))
        elif cmd == "discord":
            if arg == "reset":
                discord_setup(self.cfg, reset=True)
            serve(self, discord=True)
        elif cmd == "icons":
            styles = ["emoji", "nerd", "badge"]
            sample = ["snake.py", "app.js", "main.rs", "run.sh", "index.html", "Main.java"]
            labels = {"emoji": "emoji      🐍 🟨 🦀 🐚 🌐 ☕",
                      "nerd": "nerd font          (real logos; needs a Nerd Font)",
                      "badge": "badge      [py] [js] [rs] — plain colored tags, work everywhere"}
            c = choose([labels[s] for s in styles], title="Language icons",
                       start=styles.index(ICONS["style"]) if ICONS["style"] in styles else 0,
                       hint="↑↓ move · enter select · if a row shows boxes, your font lacks those glyphs")
            if c is None:
                return
            ICONS["style"] = self.cfg["icons"] = styles[c]
            save_config(self.cfg)
            row = Text("  ")
            for f in sample:
                row += lang_badge(f) + Text("   ")
            console.print(row)
            if styles[c] == "nerd":
                tool_out("install a Nerd Font and pick it in your terminal settings: https://www.nerdfonts.com "
                         "(e.g. CaskaydiaCove Nerd Font)")
        elif cmd == "fx":
            FX["on"] = not FX["on"]
            self.cfg["fx"] = FX["on"]
            save_config(self.cfg)
            tool_line("fx", "animations on" if FX["on"] else "animations off (lighter for slow Pis)", mark="✦")
        elif cmd == "talk":
            self.talk(arg)
        elif cmd == "speak":
            self.cfg["speak"] = not self.cfg.get("speak")
            save_config(self.cfg)
            tool_line("speak", "replies are read aloud (offline voice)" if self.cfg["speak"] else "off", mark="♪",
                      style=ACCENT)
        elif cmd == "skills":
            self.skills_menu()
        elif cmd == "learn":
            n = len(learned())
            c = choose(["Quiz me (5 questions)", "Show my cheatsheet", "Open the cheatsheet file"],
                       title=f"Learn · {n} command{'s' if n != 1 else ''} collected")
            if c == 0:
                quiz()
            elif c == 1:
                show_cheatsheet()
            elif c == 2:
                if not CHEATSHEET.exists():
                    tool_out("no cheatsheet yet — ask the agent to do something first")
                else:
                    os.startfile(CHEATSHEET) if IS_WIN else launch(["xdg-open", str(CHEATSHEET)])
        elif cmd == "theme":
            names, old = list(THEMES), THEME
            if arg in THEMES:
                apply_theme(arg)
            else:
                c = choose([f"{n:<12} {THEMES[n]['about']}" for n in names], title="Theme · live preview",
                           start=names.index(old), on_move=lambda i: apply_theme(names[i]))
                apply_theme(names[c] if c is not None else old)
            self.cfg["theme"] = THEME
            save_config(self.cfg)
            console.print(logo_text())
            tool_line("theme", THEME)
        elif cmd == "undo":
            self.undo()
        elif cmd == "key":
            self.ask_key()
        elif cmd in ("provider", "providers"):
            self.setup_provider(arg or None)
        elif cmd in ("model", "models"):
            if arg:
                self.cfg["models"][self.provider] = arg
                save_config(self.cfg)
                tool_line("model", self.model)
            else:
                self.pick_model()
        else:
            console.print(f"Unknown command /{cmd}. [{ACCENT}]/help[/]")


# ───────────────────────────── remote: web UI + Discord ─────────────────────────────
# Both are pure stdlib (http.server, ssl sockets): no new dependencies, a few KB of code.
# One conversation, one turn at a time. Whatever the terminal shows is mirrored as events (see emit()).

class Hub:
    """Runs remote turns one at a time and fans their output out: every event lands in the web UI's log,
    and front-ends (Discord) get it too and pick the ones for turns they started."""

    def __init__(self, agent):
        self.agent = agent
        self.lock = threading.Lock()
        self.cond = threading.Condition()
        self.log = deque(maxlen=500)
        self.seq = 0
        self.pending = {}      # ask id -> {"done": Event, "choice": int|None}
        self.fronts = []       # objects with on_event(ev)
        self.origin = None     # "web" or "discord:<channel id>" while a turn runs
        self.sampler = Sampler()
        self.started = time.time()
        self.clients = 0            # open web UI pages
        self.convos = {}            # origin -> messages, for other decks and devices
        self.shots = {}             # capture id -> {"done": Event, "jpeg": bytes|None}

    @property
    def busy(self):
        return self.lock.locked()

    def publish(self, kind, **data):
        with self.cond:
            self.seq += 1
            ev = dict(data, kind=kind, id=self.seq, origin=self.origin)
            self.log.append(ev)
            self.cond.notify_all()
        for f in list(self.fronts):
            try:
                f.on_event(ev)
            except Exception as e:
                console.print(Text(f"  {type(f).__name__}: {e}", style=FAINT))
        return ev

    def events_after(self, last, timeout=15.0):
        with self.cond:
            if last > self.seq:  # the server restarted under an open page
                last = 0
            if self.seq <= last:
                self.cond.wait(timeout)
            return [e for e in self.log if e["id"] > last]

    def ask(self, title, body, labels, timeout=900):
        """A permission question for whoever is remote. Returns the chosen index, or None (stop / timeout)."""
        aid = uuid.uuid4().hex[:12]
        slot = self.pending[aid] = {"done": threading.Event(), "choice": None}
        self.publish("ask", ask=aid, title=title, body=(body or "")[:3000], options=labels)
        console.print(Text.assemble(("? ", f"bold {WARN}"), (title, "bold"), ("  · answer in the web UI / Discord",
                                                                             FAINT)))
        end = time.monotonic() + timeout
        while not slot["done"].wait(0.4):
            if self.agent.stop.is_set() or time.monotonic() > end:
                break
        self.pending.pop(aid, None)
        c = slot["choice"]
        self.publish("answered", ask=aid, choice=c, label=labels[c] if c is not None else "no answer")
        return c

    def answer(self, aid, choice):
        slot = self.pending.get(str(aid))
        if not slot or slot["done"].is_set() or choice not in (0, 1, 2):
            return False
        slot["choice"] = choice
        slot["done"].set()
        return True

    def stop(self):
        if self.busy:
            self.agent.stop.set()

    def can_photo(self):
        return self.clients > 0 or any(getattr(f, "users", None) for f in self.fronts)

    def photo(self, why, timeout=300):
        """Ask whoever is remote for a photo (web UI camera button or a Discord attachment)."""
        cid = uuid.uuid4().hex[:12]
        slot = self.shots[cid] = {"done": threading.Event(), "jpeg": None}
        self.publish("capture", cap=cid, why=why)
        console.print(Text.assemble(("📷 ", WARN), (why, "bold"), ("  · waiting for a photo", FAINT)))
        end = time.monotonic() + timeout
        while not slot["done"].wait(0.4):
            if self.agent.stop.is_set() or time.monotonic() > end:
                break
        self.shots.pop(cid, None)
        self.publish("captured", cap=cid, ok=bool(slot["jpeg"]))
        return slot["jpeg"]

    def give_photo(self, jpeg, cid=None):
        cid = cid or next(iter(self.shots), None)
        slot = self.shots.get(cid)
        if not slot or slot["done"].is_set():
            return False
        slot["jpeg"] = jpeg or None
        slot["done"].set()
        return True

    def notify(self, text):
        console.print(Text.assemble(("⚡ ", f"bold {WARN}"), text))
        self.publish("notify", text=text)

    def reflex_ask(self, text):
        for _ in range(120):  # wait for a running turn to finish, up to 10 minutes
            if self.run(text, "reflex", "reflex"):
                return
            time.sleep(5)

    def peer(self, sender, text):
        """A question from another deck: run it as a turn and return the reply text."""
        return self.request(f"peer:{sender}", f"deck {sender}", text)

    def request(self, origin, who, text, style=None, timeout=240):
        """Run a turn and wait for it. Returns the reply text, or None if a turn is already running."""
        last = self.seq
        if not self.run(text, origin, who, style):
            return None
        end, replies = time.monotonic() + timeout, []
        while time.monotonic() < end:
            evs = self.events_after(last, 2)
            if evs:
                last = evs[-1]["id"]
            for e in evs:
                if e.get("origin") != origin:
                    continue
                if e["kind"] in ("say", "error"):
                    replies.append(e["text"])
                elif e["kind"] == "done":
                    return "\n\n".join(replies) or "(no reply)"
        self.stop()
        return "\n\n".join(replies) or "(timed out)"

    def run(self, text, origin, who="", style=None):
        """Start a turn in the background. False if one is already running."""
        text = text.strip()[:8000]
        if not text or not self.lock.acquire(blocking=False):
            return False

        def work():
            REMOTE.hub, self.origin = self, origin
            self.agent.stop.clear()
            # other decks and devices get their own short conversation each, not the user's chat
            saved = self.agent.messages if origin.startswith(("peer:", "dev:")) else None
            if saved is not None:
                self.agent.messages = self.convos.setdefault(origin, [])[-20:]
            self.agent.style_hint = style
            try:
                self.publish("user", text=text, who=who)
                src = who or origin.split(":")[0]
                console.print(Text.assemble(("❯ ", f"bold {ACCENT}"), (text, "white"), (f"  ({src})", FAINT)))
                self.command(text) if text.startswith("/") else self.agent.turn(text)
            except Exception as e:
                fail(f"[red]✗ {type(e).__name__}:[/] {escape(str(e))}")
            finally:
                self.agent.style_hint = None
                if saved is not None:
                    self.convos[origin] = self.agent.messages[-20:]
                    self.agent.messages = saved
                self.publish("done")
                self.origin = REMOTE.hub = None
                self.agent.stop.clear()
                self.lock.release()
                console.print()

        threading.Thread(target=work, daemon=True).start()
        return True

    def command(self, line):
        cmd, _, arg = line[1:].partition(" ")
        a = self.agent
        if cmd == "clear":
            a.messages.clear()
            a.allowed.clear()
            with self.cond:
                self.log.clear()
            self.publish("clear")
        elif cmd == "status":
            s = system_status()
            say("```\n" + "\n".join(f"{k:<12} {v}" for k, v in s.items() if v not in (None, {}, [])) + "\n```")
        elif cmd in ("model", "models") and arg.strip():
            a.cfg["models"][a.provider] = arg.strip()
            save_config(a.cfg)
            tool_line("model", a.model)
        elif cmd in ("model", "models"):
            with Thinking("Fetching models"):
                ids = sorted(re.sub(r"^models/", "", m) for m in a.client.models())
            say(f"Current: `{a.model}`. Switch with `/model <name>`.\n```\n" + "\n".join(ids[:80]) +
                (f"\n… +{len(ids) - 80} more" if len(ids) > 80 else "") + "\n```")
        elif cmd == "undo":
            a.undo()
        elif cmd == "reflexes":
            rules = reflexes_load()
            say("\n".join(f"- **{r['name']}** {'' if r.get('on', True) else '(off) '}{reflex_text(r)}" for r in rules)
                or "No reflexes yet. Say things like \"if the CPU goes over 75 °C, tell me\".")
        elif cmd == "memory":
            facts = memory_load()
            say("\n".join(f"- {f['text']}" for f in facts) if facts else
                "Nothing remembered yet. Tell it things like \"my LED is on GPIO17\".")
        elif cmd == "skills":
            sk, ls = skills_load(), lessons_load()
            say("\n".join([f"- **{x['name']}** — {x.get('when', '')}" for x in sk] +
                          [f"- lesson: {x['mistake']} → {x['fix']}" for x in ls]) or
                "Nothing learned yet: it saves a skill after a multi-step task that worked, and a lesson after a "
                "mistake it fixed.")
        elif cmd == "learn":
            items = sorted(learned(), key=lambda i: -i.get("count", 1))[:30]
            say("```\n" + "\n".join(f"{i['cmd'][:60]:<60}  # {i['why']}" for i in items) + "\n```" if items else
                "Empty for now: every command the agent runs for you lands here.")
        elif cmd == "yolo":
            on = not a.cfg.get("auto_approve")
            if on and self.ask("Turn on yolo?", "Every command will run without asking, until /yolo again.",
                               ["Yes", "No"]) != 0:
                return
            a.cfg["auto_approve"] = on
            save_config(a.cfg)
            tool_line("yolo", "on: actions run without asking" if on else "off: asking again", mark="⚡" if on else "◇")
        else:
            say("Commands here: " + " · ".join(f"`{c}`" for c in REMOTE_COMMANDS) + " · `stop` stops a reply.\n"
                "`/provider`, `/key`, `/wifi` and the rest only on the deck itself.")

    def state(self):
        a, s = self.agent, self.sampler
        used, total = s.mem()
        rx, tx = s.net()
        du = shutil.disk_usage("/")
        ssid, sig = s.wifi()
        bat = s.battery()
        return {"name": NAME, "version": VERSION, "host": socket.gethostname(), "provider": a.provider,
                "model": a.model, "tokens": a.tokens, "yolo": bool(a.cfg.get("auto_approve")), "busy": self.busy,
                "theme": THEMES[THEME], "cpu": round(s.cpu(), 1), "temp": s.temp(), "mem": [used, total],
                "disk": [du.used / 2**30, du.total / 2**30], "net": [rx, tx], "wifi": [ssid, sig],
                "bat": list(bat) if bat else None, "cwd": short_path(a.cwd), "cmds": REMOTE_COMMANDS, "logo": LOGO}


REMOTE_COMMANDS = {
    "/status": "system status",
    "/models": "list models",
    "/model": "switch model: /model <name>",
    "/memory": "what it remembers",
    "/learn": "your command cheatsheet",
    "/skills": "what it taught itself",
    "/undo": "revert the last file change",
    "/yolo": "toggle auto-approve",
    "/reflexes": "if-then rules",
    "/clear": "new conversation",
    "/help": "help",
}


def escape(s):
    return s.replace("[", r"\[")


QR_SPEC = [(19, 1, 7), (34, 1, 10), (55, 1, 15), (80, 1, 20), (108, 1, 26),  # level L, versions 1-9:
           (68, 2, 18), (78, 2, 20), (97, 2, 24), (116, 2, 30)]              # (data per block, blocks, ec)
QR_ALIGN = [[], [6, 18], [6, 22], [6, 26], [6, 30], [6, 34], [6, 22, 38], [6, 24, 42], [6, 26, 46]]
QR_MASKS = [lambda r, c: (r + c) % 2 == 0, lambda r, c: r % 2 == 0, lambda r, c: c % 3 == 0,
            lambda r, c: (r + c) % 3 == 0, lambda r, c: (r // 2 + c // 3) % 2 == 0,
            lambda r, c: r * c % 2 + r * c % 3 == 0, lambda r, c: (r * c % 2 + r * c % 3) % 2 == 0,
            lambda r, c: ((r + c) % 2 + r * c % 3) % 2 == 0]


def qr_matrix(text):
    """A QR code (byte mode, error correction L, up to ~220 bytes) as rows of booleans, True = dark."""
    data = text.encode()
    ver = next((v for v, (dc, nb, _) in enumerate(QR_SPEC, 1) if len(data) + 2 <= dc * nb), None)
    if ver is None:
        raise ValueError("too long for a QR code")
    dc, nb, ec = QR_SPEC[ver - 1]
    bits = [0, 1, 0, 0] + [len(data) >> i & 1 for i in range(7, -1, -1)]
    for b in data:
        bits += [b >> i & 1 for i in range(7, -1, -1)]
    bits += [0] * min(4, dc * nb * 8 - len(bits))
    bits += [0] * (-len(bits) % 8)
    words = [int("".join(map(str, bits[i:i + 8])), 2) for i in range(0, len(bits), 8)]
    words += [(0xEC, 0x11)[i % 2] for i in range(dc * nb - len(words))]
    # Reed-Solomon over GF(256)
    exp, log, x = [0] * 512, [0] * 256, 1
    for i in range(255):
        exp[i], log[x] = x, i
        x = x << 1 ^ (0x11D if x & 0x80 else 0)
    exp[255:] = exp[:257]
    gen = [1]
    for i in range(ec):
        gen = [a ^ (exp[log[b] + i] if b else 0) for a, b in zip(gen + [0], [0] + gen)]

    def rs(msg):
        rem = [0] * ec
        for m in msg:
            f, rem = m ^ rem[0], rem[1:] + [0]
            if f:
                rem = [r ^ (exp[log[g] + log[f]] if g else 0) for r, g in zip(rem, gen[1:])]
        return rem

    blocks = [words[i * dc:(i + 1) * dc] for i in range(nb)]
    ecs = [rs(b) for b in blocks]
    final = [b[i] for i in range(dc) for b in blocks] + [e[i] for i in range(ec) for e in ecs]
    n = 17 + 4 * ver
    M = [[None] * n for _ in range(n)]
    for r0, c0 in ((0, 0), (0, n - 7), (n - 7, 0)):  # finders + separators
        for dr in range(-1, 8):
            for dc_ in range(-1, 8):
                if 0 <= r0 + dr < n and 0 <= c0 + dc_ < n:
                    M[r0 + dr][c0 + dc_] = 0 <= dr <= 6 and 0 <= dc_ <= 6 and (
                        dr in (0, 6) or dc_ in (0, 6) or (2 <= dr <= 4 and 2 <= dc_ <= 4))
    for i in range(8, n - 8):
        M[6][i] = M[i][6] = i % 2 == 0
    al = QR_ALIGN[ver - 1]
    for r in al:
        for c in al:
            if (r, c) not in ((6, 6), (6, al[-1]), (al[-1], 6)):
                for dr in range(-2, 3):
                    for dc_ in range(-2, 3):
                        M[r + dr][c + dc_] = max(abs(dr), abs(dc_)) != 1
    M[n - 8][8] = True
    for i in [*range(9), *range(n - 8, n)]:  # reserve the format areas
        for r, c in ((8, i), (i, 8)):
            M[r][c] = False if M[r][c] is None else M[r][c]
    if ver >= 7:
        rem = ver
        for _ in range(12):
            rem = rem << 1 ^ (rem >> 11) * 0x1F25
        vb = ver << 12 | rem
        for i in range(18):
            M[i // 3][n - 11 + i % 3] = M[n - 11 + i % 3][i // 3] = bool(vb >> i & 1)
    free = [(r, c) for r in range(n) for c in range(n) if M[r][c] is None]
    order, c, up = [], n - 1, True
    while c > 0:
        c -= c == 6
        for r in (range(n - 1, -1, -1) if up else range(n)):
            order += [(r, cc) for cc in (c, c - 1) if M[r][cc] is None]
        up, c = not up, c - 2
    for i, (r, cc) in enumerate(order):
        M[r][cc] = i < len(final) * 8 and bool(final[i >> 3] >> (7 - (i & 7)) & 1)

    def with_mask(k):
        G = [row[:] for row in M]
        for r, cc in free:
            G[r][cc] ^= QR_MASKS[k](r, cc)
        d = 1 << 3 | k
        rem = d
        for _ in range(10):
            rem = rem << 1 ^ (rem >> 9) * 0x537
        fb = (d << 10 | rem) ^ 0x5412
        bit = [bool(fb >> i & 1) for i in range(15)]
        for i in range(6):
            G[i][8] = bit[i]
        G[7][8], G[8][8], G[8][7] = bit[6], bit[7], bit[8]
        for i in range(9, 15):
            G[8][14 - i] = bit[i]
        for i in range(8):
            G[8][n - 1 - i] = bit[i]
        for i in range(8, 15):
            G[n - 15 + i][8] = bit[i]
        G[n - 8][8] = True
        return G

    def penalty(G):
        p = 0
        for line in G + [list(col) for col in zip(*G)]:
            run = 1
            for a, b in zip(line, line[1:] + [None]):
                if a == b:
                    run += 1
                else:
                    p += run - 2 if run >= 5 else 0
                    run = 1
        p += 3 * sum(G[r][c] == G[r][c + 1] == G[r + 1][c] == G[r + 1][c + 1]
                     for r in range(n - 1) for c in range(n - 1))
        dark = sum(map(sum, G)) * 100 / (n * n)
        return p + 10 * int(abs(dark - 50) // 5)

    return min((with_mask(k) for k in range(8)), key=penalty)


def qr_text(text):
    """The QR code drawn with half blocks: two module rows per terminal line, light modules as █."""
    m = qr_matrix(text)
    w, q = len(m) + 4, [[False] * (len(m) + 4)] * 2
    g = q + [[False] * 2 + row + [False] * 2 for row in m] + q + [[False] * w]
    return "\n".join("".join(" ▀▄█"[(not a) + 2 * (not b)] for a, b in zip(g[r], g[r + 1]))
                     for r in range(0, len(g) - 1, 2))


def lan_ips():
    ips = []
    try:  # the address the default route uses (no packet is sent)
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as u:
            u.connect(("10.255.255.255", 1))
            ips.append(u.getsockname()[0])
    except OSError:
        pass
    if not IS_WIN:
        for line in (run_quiet(["ip", "-4", "-o", "addr", "show"]) or "").splitlines():
            p = line.split()
            if len(p) > 3 and p[1] != "lo" and p[3].split("/")[0] not in ips:
                ips.append(p[3].split("/")[0])
    return ips or ["127.0.0.1"]


# ── web UI ──

class WebHandler(http.server.BaseHTTPRequestHandler):
    hub = None
    token = ""
    protocol_version = "HTTP/1.1"

    def log_message(self, *a):
        pass

    def _send(self, code, body=b"", ctype="application/json", extra=()):
        if isinstance(body, str):
            body = body.encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Frame-Options", "DENY")
        for k, v in extra:
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def _json(self, obj, code=200):
        self._send(code, json.dumps(obj, ensure_ascii=False))

    def _authed(self):
        m = re.search(r"(?:^|;\s*)liagent=([\w-]+)", self.headers.get("Cookie", ""))
        return bool(m) and hmac.compare_digest(m.group(1), self.token)

    def do_GET(self):
        u = urllib.parse.urlsplit(self.path)
        q = urllib.parse.parse_qs(u.query)
        if u.path == "/ask":
            return self.device_ask(q, "")
        if u.path == "/" and q.get("t") and hmac.compare_digest(q["t"][0], self.token):
            return self._send(303, extra=[("Location", "/"), (
                "Set-Cookie", f"liagent={self.token}; Path=/; HttpOnly; SameSite=Strict; Max-Age=31536000")])
        if not self._authed():
            return self._send(401, LOCKED_HTML, "text/html; charset=utf-8")
        if u.path == "/":
            self._send(200, WEB_HTML, "text/html; charset=utf-8",
                       [("Content-Security-Policy", "default-src 'self'; style-src 'unsafe-inline'; "
                                                    "script-src 'unsafe-inline'; img-src 'self' data:")])
        elif u.path == "/api/state":
            self._json(self.hub.state())
        elif u.path == "/api/events":
            self.events(int((q.get("after") or ["0"])[0] or 0))
        else:
            self._send(404, "{}")

    def events(self, last):
        self.hub.clients += 1
        try:
            self._events(last)
        finally:
            self.hub.clients -= 1

    def _events(self, last):
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Connection", "close")
        self.end_headers()
        self.close_connection = True
        try:
            while True:
                evs = self.hub.events_after(last)
                out = "".join(f"data: {json.dumps(e, ensure_ascii=False)}\n\n" for e in evs) or ": ping\n\n"
                if evs:
                    last = evs[-1]["id"]
                self.wfile.write(out.encode())
                self.wfile.flush()
        except (OSError, ValueError):
            pass

    def do_POST(self):
        u = urllib.parse.urlsplit(self.path)
        if u.path == "/api/peer":
            return self.peer()
        if u.path == "/ask":
            n = int(self.headers.get("Content-Length") or 0)
            return self.device_ask(urllib.parse.parse_qs(u.query), self.rfile.read(min(n, 8192)).decode("utf-8", "replace"))
        # the custom header can't be sent cross-site without a CORS preflight we never answer: no CSRF
        if not self._authed() or self.headers.get("X-Liagent") != "1":
            return self._send(401, "{}")
        n = int(self.headers.get("Content-Length") or 0)
        try:
            body = json.loads(self.rfile.read(min(n, 12 * 2**20)) or b"{}")
        except ValueError:
            return self._send(400, "{}")
        path, hub = urllib.parse.urlsplit(self.path).path, self.hub
        if path == "/api/send":
            ok = hub.run(str(body.get("text", "")), "web", "web")
            self._json({"ok": ok, "busy": not ok}, 200 if ok else 409)
        elif path == "/api/answer":
            self._json({"ok": hub.answer(body.get("ask"), body.get("choice"))})
        elif path == "/api/stop":
            hub.stop()
            self._json({"ok": True})
        elif path == "/api/photo":
            try:
                jpeg = base64.b64decode(str(body.get("data", "")).split(",")[-1]) if body.get("data") else None
            except ValueError:
                jpeg = None
            self._json({"ok": hub.give_photo(jpeg, body.get("cap"))})
        else:
            self._send(404, "{}")


def _peer(self):
    """POST /api/peer from another deck: signed with the shared mesh key, no cookie."""
    key = self.hub.agent.cfg.get("mesh_key")
    n = int(self.headers.get("Content-Length") or 0)
    raw = self.rfile.read(min(n, 65536))
    ts = self.headers.get("X-Liagent-Ts", "0")
    good = key and ts.isdigit() and abs(time.time() - int(ts)) < 120 and \
        hmac.compare_digest(self.headers.get("X-Liagent-Mesh", ""), mesh_sign(key, ts, raw))
    if not good:
        return self._send(401, "{}")
    try:
        body = json.loads(raw)
        sender = re.sub(r"[^\w.-]", "", str(body["from"]))[:40] or "deck"
        text = str(body["text"])[:4000]
    except (ValueError, KeyError, TypeError):
        return self._send(400, "{}")
    reply = self.hub.peer(sender, text)
    if reply is None:
        return self._send(409, "{}")
    self._json({"reply": reply})


WebHandler.peer = _peer


def _device_ask(self, q, body):
    """/ask?q=...&k=KEY[&w=16&a=1&n=200] → the answer as plain text. For ESP32/ESP8266 and other gadgets."""
    key = self.hub.agent.cfg.get("device_key")
    given = (q.get("k") or [self.headers.get("X-Liagent-Key", "")])[0]
    if not key or not hmac.compare_digest(given, key):
        return self._send(401, "wrong key\n", "text/plain; charset=utf-8")
    text = (q.get("q") or [body])[0].strip()
    if not text:
        return self._send(400, "empty question\n", "text/plain; charset=utf-8")
    conf = {"name": (q.get("name") or ["http"])[0][:30], "type": "http", "width": int((q.get("w") or ["0"])[0] or 0),
            "ascii": (q.get("a") or ["0"])[0] == "1", "limit": int((q.get("n") or ["0"])[0] or 0)}
    reply = self.hub.request(f"dev:http-{conf['name']}", conf["name"], text, device_style(conf))
    if reply is None:
        return self._send(409, "BUSY\n", "text/plain; charset=utf-8")
    enc = "ascii" if conf["ascii"] else "utf-8"
    out = fit(reply, conf["width"], conf["ascii"], conf["limit"]) + "\n"
    self._send(200, out.encode(enc, "replace"), f"text/plain; charset={enc}")


WebHandler.device_ask = _device_ask


class WebServer(http.server.ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = not IS_WIN  # on Windows this lets two servers share a port


def start_web(hub, port):
    cfg = hub.agent.cfg
    if not cfg.get("web_token"):
        cfg["web_token"] = secrets.token_urlsafe(12)
        save_config(cfg)
    handler = type("Handler", (WebHandler,), {"hub": hub, "token": cfg["web_token"]})
    srv = WebServer(("0.0.0.0", port), handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, [f"http://{ip}:{port}/?t={cfg['web_token']}" for ip in lan_ips()]


# ── Discord ──

class WSClosed(ConnectionError):
    def __init__(self, code, reason=""):
        super().__init__(f"websocket closed {code} {reason}")
        self.code = code


class WebSocket:
    """Just enough RFC 6455 for the Discord gateway: TLS, masked client frames, text, ping/pong, close."""

    def __init__(self, url, timeout=30):
        u = urllib.parse.urlsplit(url)
        raw = socket.create_connection((u.hostname, u.port or 443), timeout=timeout)
        self.sock = ssl.create_default_context().wrap_socket(raw, server_hostname=u.hostname)
        self.buf, self.wlock = b"", threading.Lock()
        key = base64.b64encode(os.urandom(16)).decode()
        self.sock.sendall((f"GET {u.path or '/'}?{u.query} HTTP/1.1\r\nHost: {u.hostname}\r\nUpgrade: websocket\r\n"
                           f"Connection: Upgrade\r\nSec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n"
                           f"User-Agent: {NAME}/{VERSION}\r\n\r\n").encode())
        while b"\r\n\r\n" not in self.buf:
            self._fill()
        head, _, self.buf = self.buf.partition(b"\r\n\r\n")
        if b" 101 " not in head.split(b"\r\n")[0] + b" ":
            raise ConnectionError(head.split(b"\r\n")[0].decode(errors="replace"))

    def _fill(self):
        d = self.sock.recv(65536)
        if not d:
            raise WSClosed(1006, "connection lost")
        self.buf += d

    def _read(self, n):
        while len(self.buf) < n:
            self._fill()
        out, self.buf = self.buf[:n], self.buf[n:]
        return out

    def send(self, data, op=1):
        data = data.encode() if isinstance(data, str) else data
        n, mask = len(data), os.urandom(4)
        head = bytes([0x80 | op]) + (bytes([0x80 | n]) if n < 126 else bytes([0xFE]) + n.to_bytes(2, "big")
                                     if n < 65536 else bytes([0xFF]) + n.to_bytes(8, "big"))
        masked = (int.from_bytes(data, "big") ^ int.from_bytes((mask * (n // 4 + 1))[:n], "big")).to_bytes(n, "big")
        with self.wlock:
            self.sock.sendall(head + mask + masked)

    def recv(self):
        parts = []
        while True:
            b0, b1 = self._read(2)
            op, n = b0 & 0x0F, b1 & 0x7F
            n = int.from_bytes(self._read(2 if n == 126 else 8), "big") if n >= 126 else n
            mask = self._read(4) if b1 & 0x80 else None
            data = self._read(n)
            if mask:
                data = bytes(c ^ mask[i % 4] for i, c in enumerate(data))
            if op == 8:
                raise WSClosed(int.from_bytes(data[:2], "big") if len(data) >= 2 else 1005,
                               data[2:].decode(errors="replace"))
            if op == 9:
                self.send(data, 10)
            elif op in (0, 1, 2):
                parts.append(data)
                if b0 & 0x80:
                    return b"".join(parts).decode("utf-8")

    def close(self):
        try:
            self.send(b"\x03\xe8", 8)
        except OSError:
            pass
        self.sock.close()


DISCORD_API = "https://discord.com/api/v10"
DISCORD_INTENTS = (1 << 9) | (1 << 12)  # guild + DM messages; content arrives for DMs and @mentions without the
#                                         privileged Message Content intent, so no portal switch is needed
DISCORD_PERMS = 1024 | 2048 | 65536     # view channel, send messages, read history


def discord_api(token, method, path, body=None):
    req = urllib.request.Request(DISCORD_API + path, method=method,
                                 data=None if body is None else json.dumps(body).encode(),
                                 headers={"Authorization": f"Bot {token}", "Content-Type": "application/json",
                                          "User-Agent": f"DiscordBot (https://github.com/Kuloka/vyxlm, {VERSION})"})
    for attempt in range(3):
        try:
            with urllib.request.urlopen(req, timeout=20) as r:
                raw = r.read()
            return json.loads(raw) if raw else None
        except urllib.error.HTTPError as e:
            raw = e.read().decode("utf-8", "replace")
            if e.code == 429 and attempt < 2:
                try:
                    time.sleep(min(float(json.loads(raw).get("retry_after", 1)), 15))
                except ValueError:
                    time.sleep(2)
                continue
            raise APIError(e.code, raw[:200])
        except (urllib.error.URLError, OSError) as e:
            if attempt == 2:
                raise APIError(0, str(getattr(e, "reason", e)))
            time.sleep(2)


def discord_chunks(text, n=1900):
    """Split for Discord's 2000-char limit without breaking ``` code blocks."""
    out, cur, fence = [], "", None
    lines = []
    for line in text.split("\n"):
        lines += [line[i:i + n] for i in range(0, len(line), n)] or [""]
    for line in lines:
        if cur and len(cur) + len(line) + 5 > n:
            out.append(cur + ("\n```" if fence else ""))
            cur = fence or ""
        cur = f"{cur}\n{line}" if cur else line
        if line.lstrip().startswith("```"):
            fence = None if fence else line.strip()
    if cur.strip():
        out.append(cur)
    return out


def tick(s):
    return s.replace("`", "ˋ")


class Discord:
    def __init__(self, hub):
        self.hub, self.cfg = hub, hub.agent.cfg
        conf = self.cfg.setdefault("discord", {})
        self.token, self.users = conf["token"], set(conf.get("users", []))
        self.code, self.tries = f"{secrets.randbelow(10**6):06d}", 0   # pairing code, shown on the deck only
        self.me, self.alive, self.ws = None, True, None
        self.buf, self.asks, self.typed, self.dms = [], {}, 0.0, {}

    def api(self, method, path, body=None):
        return discord_api(self.token, method, path, body)

    def post(self, channel, text):
        for part in discord_chunks(text) or ["…"]:
            self.api("POST", f"/channels/{channel}/messages", {"content": part, "allowed_mentions": {"parse": []}})

    # -- turn output → messages --
    def flush(self, channel, extra=""):
        text = "\n".join(self.buf + ([extra] if extra else []))
        self.buf = []
        if text.strip():
            self.post(channel, text)

    def dm(self, text):
        for uid in list(self.users):
            try:
                if uid not in self.dms:
                    self.dms[uid] = self.api("POST", "/users/@me/channels", {"recipient_id": uid})["id"]
                self.post(self.dms[uid], text)
            except Exception as e:
                console.print(Text(f"  discord dm: {e}", style=FAINT))

    def on_event(self, ev):
        origin, k = ev.get("origin") or "", ev["kind"]
        if k == "notify":
            return self.dm(f"⚡ {ev['text']}")
        if origin == "reflex" and k in ("say", "error"):
            return self.dm(("⚡ " if k == "say" else "⚠️ ") + ev["text"])
        if k == "capture" and not origin.startswith("discord:") and not self.hub.clients:
            return self.dm(f"📷 {ev['why']} — send a photo here (or `skip`)")
        if not origin.startswith("discord:"):
            return
        ch, k = origin.split(":", 1)[1], ev["kind"]
        if k == "busy" and time.monotonic() - self.typed > 8:
            self.typed = time.monotonic()
            self.api("POST", f"/channels/{ch}/typing")
        elif k == "tool":
            self.buf.append(f"{'❌' if ev.get('bad') else ev['mark']} **{tick(ev['name'])}**" +
                            (f"  `{tick(ev['arg'][:180])}`" if ev.get("arg") else ""))
        elif k == "out":
            lines = ev["text"].splitlines()
            body = "\n".join(lines[:12]) + (f"\n… +{len(lines) - 12} lines" if len(lines) > 12 else "")
            self.buf.append(f"```\n{tick(body[:900])}\n```")
        elif k == "diff":
            self.buf.append("```diff\n" + tick("\n".join(ev["lines"][:14])[:900]) + "\n```")
        elif k == "say":
            self.flush(ch, ev["text"])
        elif k == "error":
            self.flush(ch, f"⚠️ {ev['text']}")
        elif k == "ask":
            self.flush(ch)
            row = [{"type": 2, "style": s, "label": lab, "custom_id": f"lia:{ev['ask']}:{i}"}
                   for i, (lab, s) in enumerate(zip(ev["options"], (3, 1, 4) if len(ev["options"]) == 3 else (3, 4)))]
            text = f"🔐 **{tick(ev['title'])}**\n```\n{tick(ev['body'][:1500])}\n```"
            msg = self.api("POST", f"/channels/{ch}/messages", {
                "content": text, "components": [{"type": 1, "components": row}], "allowed_mentions": {"parse": []}})
            self.asks[ev["ask"]] = (ch, msg["id"], text)
        elif k == "answered" and ev["ask"] in self.asks:
            ch2, mid, text = self.asks.pop(ev["ask"])
            self.api("PATCH", f"/channels/{ch2}/messages/{mid}", {"content": f"{text}\n→ **{ev['label']}**",
                                                                   "components": []})
        elif k == "capture":
            self.flush(ch, f"📷 {ev['why']} — send a photo here (or `skip`)")
        elif k == "done":
            self.flush(ch)

    # -- gateway --
    def run(self):
        delay = 2
        while self.alive:
            try:
                self.session()
                delay = 2
            except WSClosed as e:
                if e.code in (4004, 4010, 4011, 4012, 4013, 4014):
                    fail(f"[red]✗ discord: closed with {e.code}[/] — " +
                         ("bad token: vyxlm --discord reset" if e.code == 4004 else "can't reconnect"))
                    return
            except Exception as e:
                if self.alive:
                    console.print(Text(f"  discord: {type(e).__name__}: {e} — reconnecting in {delay}s", style=FAINT))
            if self.alive:
                time.sleep(delay)
                delay = min(delay * 2, 60)

    def session(self):
        ws = self.ws = WebSocket("wss://gateway.discord.gg/?v=10&encoding=json")
        hello = json.loads(ws.recv())
        every = hello["d"]["heartbeat_interval"] / 1000
        ws.sock.settimeout(every + 20)  # silence longer than a heartbeat cycle = dead link
        seq, stop = [None], threading.Event()

        def beat():
            wait = every * random.random()
            while not stop.wait(wait):
                try:
                    ws.send(json.dumps({"op": 1, "d": seq[0]}))
                except OSError:
                    return
                wait = every

        threading.Thread(target=beat, daemon=True).start()
        ws.send(json.dumps({"op": 2, "d": {"token": self.token, "intents": DISCORD_INTENTS,
                                           "properties": {"os": sys.platform, "browser": NAME, "device": NAME}}}))
        try:
            while self.alive:
                msg = json.loads(ws.recv())
                seq[0] = msg.get("s") if msg.get("s") is not None else seq[0]
                if msg["op"] == 1:
                    ws.send(json.dumps({"op": 1, "d": seq[0]}))
                elif msg["op"] in (7, 9):
                    return
                elif msg["op"] == 0:
                    threading.Thread(target=self.dispatch, args=(msg["t"], msg["d"]), daemon=True).start()
        finally:
            stop.set()
            ws.close()

    def dispatch(self, kind, d):
        try:
            if kind == "READY":
                self.me = d["user"]
                tool_line("discord", f"online as {self.me['username']}", mark="●", style="green")
            elif kind == "MESSAGE_CREATE":
                self.message(d)
            elif kind == "INTERACTION_CREATE" and d.get("type") == 3:
                self.button(d)
        except Exception as e:
            console.print(Text(f"  discord {kind}: {type(e).__name__}: {e}", style=FAINT))

    def message(self, d):
        a = d["author"]
        if a.get("bot") or not self.me:
            return
        text, ch, uid = d.get("content", ""), d["channel_id"], a["id"]
        if d.get("guild_id"):  # in servers only when @mentioned
            if not any(m["id"] == self.me["id"] for m in d.get("mentions", [])):
                return
            text = re.sub(rf"<@!?{self.me['id']}>", "", text)
        text = text.strip()
        if uid not in self.users:
            guess = re.sub(r"\D", "", text)
            if self.code and len(guess) == 6 and hmac.compare_digest(guess, self.code):
                self.users.add(uid)
                self.cfg["discord"]["users"] = sorted(self.users)
                save_config(self.cfg)
                self.code = None
                tool_line("discord", f"paired with {a['username']}", mark="✓", style="green")
                self.post(ch, f"✅ Paired with **{tick(socket.gethostname())}**. Just write what you need. "
                              "`stop` stops a reply, `/status` · `/clear` · `/model <name>`.")
            elif len(guess) == 6 and self.code:
                self.tries += 1
                if self.tries >= 5:
                    self.code = None
                    tool_line("discord", "5 wrong pairing codes — pairing off until restart", mark="!", style=WARN)
                self.post(ch, "❌ Wrong code.")
            elif not d.get("guild_id"):
                self.post(ch, "🔒 This deck isn't paired with you. Send the 6-digit code shown on the deck.")
            return
        if self.hub.shots:  # the agent is waiting for a photo
            img = next((x for x in d.get("attachments", []) if (x.get("content_type") or "").startswith("image/")), None)
            if img or text.lower() in ("skip", "пропустить", "нет"):
                jpeg = None
                if img and img.get("size", 0) <= 6 * 2**20:
                    with urllib.request.urlopen(urllib.request.Request(img["url"], headers={
                            "User-Agent": f"{NAME}/{VERSION}"}), timeout=30) as r:
                        jpeg = r.read()
                elif img:
                    return self.post(ch, "📷 That photo is over 6 MB — send a smaller one.")
                self.hub.give_photo(jpeg)
                return
        if text.lower() in ("stop", "/stop", "стоп"):
            self.hub.stop()
            return self.post(ch, "⏹ stopping…" if self.hub.busy else "nothing to stop")
        if not text:
            return self.post(ch, "👋 Write what you need: `cpu temp?`, `free disk space`, `/status`")
        if not self.hub.run(text, f"discord:{ch}", a.get("global_name") or a["username"]):
            self.post(ch, "⏳ Busy with another request — wait, or say `stop`.")

    def button(self, d):
        user = (d.get("member") or {}).get("user") or d.get("user") or {}
        reply = f"/interactions/{d['id']}/{d['token']}/callback"
        if user.get("id") not in self.users:
            return self.api("POST", reply, {"type": 4, "data": {"content": "Not your deck.", "flags": 64}})
        self.api("POST", reply, {"type": 6})  # ack; the message is updated by the "answered" event
        _, aid, choice = d["data"]["custom_id"].split(":")
        if not self.hub.answer(aid, int(choice)) and d.get("message"):
            self.api("PATCH", f"/channels/{d['channel_id']}/messages/{d['message']['id']}",
                     {"content": d["message"]["content"] + "\n→ *expired*", "components": []})


def discord_setup(cfg, reset=False):
    """Token → check it → invite link. Returns True when a working token is saved."""
    conf = cfg.setdefault("discord", {})
    if reset:
        conf.clear()
    if not conf.get("token"):
        console.print(Panel(Text.assemble(
            ("1. ", ACCENT), "discord.com/developers/applications → New Application\n",
            ("2. ", ACCENT), "Bot → Reset Token → copy it\n",
            ("3. ", ACCENT), "paste it below (hidden). It stays in this deck's config file."),
            title="Discord bot", border_style=BORDER, box=box.ROUNDED, expand=False))
        token = text_input("bot token", password=True)
        if not token:
            return False
        conf["token"] = token
    try:
        with Thinking("Checking the token"):
            me = discord_api(conf["token"], "GET", "/users/@me")
    except APIError as e:
        fail(f"[red]✗ discord said {e.status}[/] — " + ("wrong token" if e.status == 401 else escape(e.message)))
        if e.status == 401:
            conf.pop("token", None)
            save_config(cfg)
        return False
    conf["app_id"] = me["id"]
    save_config(cfg)
    return True


# ── devices: calculators, microcontrollers, radios, SMS ──
# Anything that can send a line of text can ask the deck: a serial port (USB, GPIO UART, Bluetooth rfcomm), a
# LoRa module or GSM modem on that port, a raw TCP socket, an HTTP GET, or MQTT. Answers are fitted to the
# device: plain text, wrapped to its screen, ASCII if it can't show more. Devices get read-only tools unless
# "devices_trust" is on; then permission questions go to the device itself (y / a / n).

TRANSLIT = dict(zip("абвгдеёжзийклмнопрстуфхцчшщъыьэюя",
                    "a b v g d e e zh z i y k l m n o p r s t u f h ts ch sh sch _ y _ e yu ya".split()))
SERIAL_BAUDS = [9600, 115200, 57600, 38400, 19200, 4800, 2400]


def to_ascii(s):
    for a, b in (("°C", "C"), ("°", " deg"), ("—", "-"), ("–", "-"), ("…", "..."), ("→", "->"), ("·", "-"), ("×", "x"),
                 ("≈", "~"), ("≤", "<="), ("≥", ">="), ("«", '"'), ("»", '"'), ("№", "No")):
        s = s.replace(a, b)
    out = []
    for ch in s:
        t = TRANSLIT.get(ch.lower())
        out.append(ch if t is None else "" if t == "_" else t.capitalize() if ch != ch.lower() else t)
    return unicodedata.normalize("NFKD", "".join(out)).encode("ascii", "ignore").decode()


def fit(text, width=0, ascii_only=False, limit=0):
    """Make a reply readable on a small screen."""
    t = re.sub(r"```\w*\n?", "", text)
    t = re.sub(r"\*\*|__|`|^#+\s*", "", t, flags=re.M)
    t = re.sub(r"^\s*[-*•]\s+", "- ", t, flags=re.M)
    t = re.sub(r"\n\s*\n+", "\n", t).strip()
    if ascii_only:
        t = to_ascii(t)
    if width:
        t = "\n".join(w for line in t.split("\n") for w in (textwrap.wrap(line, width) or [""]))
    if limit and len(t) > limit:
        t = t[:max(1, limit - 2)].rstrip() + ".."
    return t


def device_style(conf):
    limit = int(conf.get("limit") or 0) or (int(conf.get("width") or 0) * 8) or 400
    return (f"IMPORTANT: this request comes from a small device ({conf.get('name', 'device')}, "
            f"{conf.get('type', '')} link). Reply in at most {limit} characters of plain text: no markdown, no "
            "lists unless asked, no preamble. Answer in the user's language as usual (the link transliterates "
            "it if the screen needs that).")


class DeviceLink:
    """One device conversation over a line-based byte stream (serial port or TCP connection)."""

    def __init__(self, hub, conf, write, origin=None):
        self.hub, self.conf, self.write_raw = hub, conf, write
        self.origin = origin or f"dev:{conf.get('name', 'device')}"
        self.pending, self.buf = None, b""

    def write(self, text):
        enc = "ascii" if self.conf.get("ascii") else "utf-8"
        self.write_raw(text.encode(enc, "replace"))

    def send(self, text, *_):
        c = self.conf
        body = fit(text, int(c.get("width") or 0), bool(c.get("ascii")), int(c.get("limit") or 0))
        end = c.get("end", ".")
        self.write(body.replace("\n", "\r\n") + "\r\n" + (end + "\r\n" if end else ""))

    def feed(self, data):
        """Bytes in → complete lines handled."""
        self.buf += data
        while True:
            m = re.search(rb"\r\n|\n|\r", self.buf)
            if not m:
                if len(self.buf) > 4096:
                    self.buf = b""
                return
            line, self.buf = self.buf[:m.start()], self.buf[m.end():]
            self.line(line.decode("utf-8", "replace").strip())

    def on_event(self, ev):
        if ev.get("origin") == self.origin and ev["kind"] == "ask":
            self.pending = ev["ask"]
            self.send(f"ALLOW? {ev['title']}: {ev['body'][:100]} (y/a/n)")

    def line(self, text, sender=None):
        if not text:
            return
        if self.pending:
            self.hub.answer(self.pending, {"y": 0, "a": 1}.get(text[:1].lower(), 2))
            self.pending = None
            return
        if text.lower() in ("stop", "/stop"):
            self.hub.stop()
            return
        threading.Thread(target=self.ask, args=(text, sender), daemon=True).start()

    def ask(self, text, sender=None):
        origin = f"{self.origin}:{sender}" if sender else self.origin
        reply = self.hub.request(origin, self.conf.get("name", "device"), text, device_style(self.conf))
        self.send("BUSY, try again in a minute" if reply is None else reply, sender)


class LoraLink(DeviceLink):
    """REYAX RYLR998 / RYLR896 and similar AT-command LoRa modules: +RCV=addr,len,data,rssi,snr in,
    AT+SEND=addr,len,data out. Optional allow-list of addresses and a PIN in front of each message."""

    def line(self, text, sender=None):
        m = re.match(r"\+RCV=(\d+),(\d+),(.*),(-?\d+),(-?\d+)$", text)
        if not m:
            return  # +OK, +READY, +ERR
        addr, data = m.group(1), m.group(3)
        allow, pin = self.conf.get("allow") or [], self.conf.get("pin")
        if allow and addr not in allow:
            return
        if pin:
            if not data.startswith(pin + " "):
                return
            data = data[len(pin) + 1:]
        DeviceLink.line(self, data.strip(), addr)

    def send(self, text, addr=None):
        if addr is None:
            return
        body = fit(text, 0, True, int(self.conf.get("limit") or 480))
        for i in range(0, len(body), 200):  # the module takes up to 240 bytes per packet
            part = body[i:i + 200].replace("\n", " ")
            self.write(f"AT+SEND={addr},{len(part.encode())},{part}\r\n")
            time.sleep(1.5)  # airtime


class SmsLink(DeviceLink):
    """GSM modems (SIM800L, SIM7600, USB LTE sticks) in text mode: answers SMS from allowed numbers."""

    def __init__(self, *a, **k):
        super().__init__(*a, **k)
        self.sender = None
        self.lock = threading.Lock()

    def start(self):
        for cmd in ("AT", "ATE0", "AT+CMGF=1", 'AT+CSCS="GSM"', "AT+CNMI=2,2,0,0,0"):
            self.write(cmd + "\r")
            time.sleep(0.5)

    def line(self, text, sender=None):
        m = re.match(r'\+CMT:\s*"([^"]+)"', text)
        if m:
            self.sender = m.group(1)
            return
        if self.sender and text and not text.startswith(("OK", "+", "AT", ">")):
            num, self.sender = self.sender, None
            allow = [re.sub(r"\D", "", a) for a in self.conf.get("allow") or []]
            if re.sub(r"\D", "", num) not in allow:
                console.print(Text(f"  sms from {num} ignored (not in the allow list)", style=FAINT))
                return
            DeviceLink.line(self, text, num)

    def send(self, text, num=None):
        if not num:
            return
        body = fit(text, 0, True, int(self.conf.get("limit") or 459))
        with self.lock:
            for i in range(0, len(body), 153):
                self.write(f'AT+CMGS="{num}"\r')
                time.sleep(0.8)
                self.write(body[i:i + 153] + "\x1a")
                time.sleep(4)


def serial_ports():
    if IS_WIN:
        try:
            import winreg
            k = winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"HARDWARE\DEVICEMAP\SERIALCOMM")
            return sorted(winreg.EnumValue(k, i)[1] for i in range(winreg.QueryInfoKey(k)[1]))
        except OSError:
            return []
    pats = ("ttyUSB*", "ttyACM*", "serial*", "ttyAMA*", "rfcomm*", "ttyS0")
    return sorted({str(p) for pat in pats for p in Path("/dev").glob(pat)})


def open_serial(port, baud):
    """Raw 8N1 serial port without pyserial. Returns (read() -> bytes, write(bytes), close())."""
    if IS_WIN:
        subprocess.run(f"mode {port}: BAUD={baud} PARITY=n DATA=8 STOP=1 to=off dtr=on rts=on", shell=True,
                       capture_output=True)
        f = open(rf"\\.\{port}", "r+b", buffering=0)
        return (lambda: f.read(1)), f.write, f.close
    import termios
    import tty
    fd = os.open(port, os.O_RDWR | os.O_NOCTTY)
    tty.setraw(fd)
    a = termios.tcgetattr(fd)
    a[4] = a[5] = getattr(termios, f"B{baud}")
    a[2] |= termios.CLOCAL | termios.CREAD
    a[6][termios.VMIN], a[6][termios.VTIME] = 1, 0
    termios.tcsetattr(fd, termios.TCSANOW, a)
    return (lambda: os.read(fd, 256)), (lambda b: os.write(fd, b)), (lambda: os.close(fd))


class SerialGateway:
    def __init__(self, hub, conf):
        self.hub, self.conf, self.alive, self.close = hub, conf, True, None
        threading.Thread(target=self.run, daemon=True).start()

    def run(self):
        c, warned = self.conf, False
        while self.alive:
            try:
                read, write, self.close = open_serial(c["port"], int(c.get("baud", 9600)))
                cls = {"lora": LoraLink, "sms": SmsLink}.get(c.get("mode"), DeviceLink)
                link = cls(self.hub, c, write)
                self.hub.fronts.append(link)
                tool_line("device", f"{c.get('name')} on {c['port']} ({c.get('mode', 'line')})", mark="●", style="green")
                warned = False
                if isinstance(link, SmsLink):
                    link.start()
                try:
                    while self.alive:
                        data = read()
                        if not data:
                            raise OSError("port closed")
                        link.feed(data)
                finally:
                    self.hub.fronts.remove(link)
                    self.close()
            except (OSError, ValueError, AttributeError) as e:
                if self.alive and not warned:
                    tool_line("device", f"{c.get('name')}: {c['port']} — {e}; retrying every 5 s", mark="○",
                              style=FAINT)
                    warned = True
            time.sleep(5)

    def shutdown(self):
        self.alive = False
        if self.close:
            try:
                self.close()
            except OSError:
                pass


class TcpGateway:
    """Line protocol over TCP: `nc deck 8767`, then the device key on the first line, then questions."""

    def __init__(self, hub, conf):
        hub_, key = hub, hub.agent.cfg.get("device_key", "")

        class Handler(socketserver.StreamRequestHandler):
            def handle(self):
                sock, ip = self.request, self.client_address[0]
                sock.sendall(b"liagent: send the device key\r\n")
                first = self.rfile.readline(200).decode(errors="replace").strip()
                if not key or not hmac.compare_digest(re.sub(r"^AUTH ", "", first).strip(), key):
                    sock.sendall(b"wrong key\r\n")
                    return
                c = dict(conf, name=conf.get("name") or f"tcp-{ip}")
                link = DeviceLink(hub_, c, sock.sendall, origin=f"dev:tcp-{ip}-{self.client_address[1]}")
                hub_.fronts.append(link)
                sock.sendall(b"ok, ask away\r\n")
                try:
                    while True:
                        data = sock.recv(256)
                        if not data:
                            return
                        link.feed(data)
                except OSError:
                    pass
                finally:
                    hub_.fronts.remove(link)

        class Server(socketserver.ThreadingTCPServer):
            daemon_threads, allow_reuse_address = True, not IS_WIN

        self.srv = Server(("0.0.0.0", int(conf.get("port", 8767))), Handler)
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()

    def shutdown(self):
        self.srv.shutdown()
        self.srv.server_close()


class MqttGateway:
    """Minimal MQTT 3.1.1 client (QoS 0): questions on <topic>/ask, answers on <topic>/answer.
    A payload can be plain text, or JSON {"q": "...", "reply_to": "topic", "width": 16, "ascii": true}."""

    def __init__(self, hub, conf):
        self.hub, self.conf, self.alive, self.sock = hub, conf, True, None
        self.wlock = threading.Lock()
        threading.Thread(target=self.run, daemon=True).start()

    def pkt(self, t, body=b""):
        n, rl = len(body), b""
        while True:
            b, n = n % 128, n // 128
            rl += bytes([b | (0x80 if n else 0)])
            if not n:
                break
        with self.wlock:
            self.sock.sendall(bytes([t]) + rl + body)

    def read_pkt(self, f):
        h = f.read(1)
        if not h:
            raise OSError("broker closed the connection")
        n, mult = 0, 1
        while True:
            b = f.read(1)[0]
            n += (b & 0x7F) * mult
            mult *= 128
            if not b & 0x80:
                break
        return h[0], f.read(n)

    def run(self):
        while self.alive:
            try:
                self.session()
            except (OSError, ValueError, IndexError) as e:
                if self.alive:
                    tool_line("mqtt", f"{e} — reconnecting in 10 s", mark="○", style=FAINT)
            time.sleep(10)

    def session(self):
        u = urllib.parse.urlsplit(self.conf["url"])
        tls = u.scheme in ("mqtts", "ssl")
        raw = socket.create_connection((u.hostname, u.port or (8883 if tls else 1883)), timeout=90)
        self.sock = ssl.create_default_context().wrap_socket(raw, server_hostname=u.hostname) if tls else raw
        f = self.sock.makefile("rb")
        s = lambda x: len(x).to_bytes(2, "big") + x  # noqa: E731
        user, pw = (urllib.parse.unquote(u.username or "")).encode(), (urllib.parse.unquote(u.password or "")).encode()
        flags = 0x02 | (0x80 if user else 0) | (0x40 if pw else 0)
        cid = f"liagent-{uuid.uuid4().hex[:8]}".encode()
        self.pkt(0x10, s(b"MQTT") + bytes([4, flags]) + (60).to_bytes(2, "big") + s(cid) +
                 (s(user) if user else b"") + (s(pw) if pw else b""))
        t, body = self.read_pkt(f)
        if t >> 4 != 2 or body[1] != 0:
            raise OSError(f"broker refused the connection (code {body[1] if len(body) > 1 else '?'})")
        base = self.conf.get("topic", "liagent").rstrip("/")
        self.pkt(0x82, (1).to_bytes(2, "big") + s(f"{base}/ask".encode()) + b"\x00")
        tool_line("mqtt", f"{u.hostname} · {base}/ask → {base}/answer", mark="●", style="green")
        stop = threading.Event()

        def ping():
            while not stop.wait(30):
                try:
                    self.pkt(0xC0)
                except OSError:
                    return

        threading.Thread(target=ping, daemon=True).start()
        try:
            while self.alive:
                t, body = self.read_pkt(f)
                if t >> 4 != 3:
                    continue
                tl = int.from_bytes(body[:2], "big")
                i = 2 + tl + (2 if (t >> 1) & 3 else 0)
                if (t >> 1) & 3 == 1:
                    self.pkt(0x40, body[2 + tl:i])  # PUBACK
                threading.Thread(target=self.handle, args=(body[i:].decode("utf-8", "replace"), base),
                                 daemon=True).start()
        finally:
            stop.set()
            self.sock.close()

    def handle(self, payload, base):
        conf, q, reply_to = dict(self.conf), payload.strip(), f"{base}/answer"
        if q.startswith("{"):
            try:
                j = json.loads(q)
                q, reply_to = str(j.get("q", "")), j.get("reply_to") or reply_to
                conf.update({k: j[k] for k in ("width", "ascii", "limit") if k in j})
            except ValueError:
                pass
        if not q:
            return
        reply = self.hub.request(f"dev:mqtt-{conf.get('name', 'mqtt')}", "mqtt", q, device_style(conf))
        text = fit(reply or "BUSY", int(conf.get("width") or 0), bool(conf.get("ascii")), int(conf.get("limit") or 0))
        s = lambda x: len(x).to_bytes(2, "big") + x  # noqa: E731
        self.pkt(0x30, s(reply_to.encode()) + text.encode())

    def shutdown(self):
        self.alive = False
        if self.sock:
            try:
                self.sock.close()
            except OSError:
                pass


def start_devices(hub, cfg):
    """Start every configured gateway. Returns (objects with shutdown(), summary lines)."""
    running, rows = [], []
    for d in cfg.get("devices", []):
        try:
            if d.get("type") == "serial":
                running.append(SerialGateway(hub, d))
                rows.append(f"{d.get('name')}: {d['port']} {d.get('mode', 'line')}")
            elif d.get("type") == "tcp":
                running.append(TcpGateway(hub, d))
                rows.append(f"tcp :{d.get('port', 8767)}")
            elif d.get("type") == "mqtt":
                running.append(MqttGateway(hub, d))
                rows.append(f"mqtt {urllib.parse.urlsplit(d['url']).hostname} {d.get('topic')}")
        except (OSError, KeyError, ValueError) as e:
            fail(f"[red]✗ device {escape(str(d.get('name') or d.get('type')))}:[/] {escape(str(e))}")
    return running, rows


def serve(agent, web_port=None, discord=False):
    """Run the web UI and/or the Discord bot until ctrl+c. The terminal shows everything they do."""
    hub, srv, bot = Hub(agent), None, None
    rows = []
    if web_port:
        try:
            srv, urls = start_web(hub, web_port)
        except OSError as e:
            fail(f"[red]✗ web UI: port {web_port} — {escape(str(e))}[/]  try: vyxlm --web 8080")
            return
        rows += [("web", urls[0])] + [("", u) for u in urls[1:3]]
    if discord:
        if not discord_setup(agent.cfg):
            if not srv:
                return
        else:
            bot = Discord(hub)
            hub.fronts.append(bot)
            threading.Thread(target=bot.run, daemon=True).start()
            app = agent.cfg["discord"]["app_id"]
            rows.append(("invite", f"https://discord.com/oauth2/authorize?client_id={app}&scope=bot"
                                   f"&permissions={DISCORD_PERMS}"))
            rows.append(("pair", Text.assemble("DM the bot ", (bot.code, f"bold {WARN}"),
                                               (f"  ({len(bot.users)} paired)" if bot.users else "", FAINT))))
    devices, dev_rows = start_devices(hub, agent.cfg)
    if dev_rows:
        rows.append(("devices", " · ".join(dev_rows)))
    if srv and agent.cfg.get("device_key"):
        rows.append(("http", f"{urls[0].split('/?')[0]}/ask?k=…&q=…  (key: /devices)"))
    if not rows:
        return
    old_out = dict(REFLEX_OUT)
    REFLEX_OUT.update(notify=hub.notify, ask=lambda t: threading.Thread(target=hub.reflex_ask, args=(t,),
                                                                         daemon=True).start())
    mesh_stop = threading.Event()
    if srv and agent.cfg.get("mesh_key"):
        mesh_listen(agent.cfg)
        mesh_announce(agent.cfg, web_port, mesh_stop)
        rows.append(("mesh", f"on · {len(mesh_peers(agent.cfg))} other deck(s) known"))
    g = Table.grid(padding=(0, 2))
    g.add_column(style=f"bold {ACCENT2}", no_wrap=True)
    g.add_column(overflow="fold")
    for k, v in rows:
        g.add_row(k, v)
    console.print(Panel(g, title=Text("remote", style=f"bold {ACCENT}"), border_style=BORDER, box=box.ROUNDED,
                        subtitle=Text("ctrl+c to stop", style=FAINT), expand=False))
    if srv:
        if console.is_terminal and not agent.cfg.get("no_qr"):
            for line in qr_text(urls[0]).split("\n"):
                console.print(Text("  ") + Text(line, style="#f0f0f0 on #000000"), no_wrap=True, crop=False)
        console.print(Text("  scan with the phone camera (same Wi-Fi). The link holds a secret: don't share it",
                           style=FAINT))
    console.print()
    try:
        while True:
            time.sleep(0.5)
    except KeyboardInterrupt:
        pass
    finally:
        REFLEX_OUT.update(old_out)
        mesh_stop.set()
        for d in devices:
            d.shutdown()
        agent.stop.set()
        if bot:
            bot.alive = False
            if bot.ws:
                bot.ws.close()
        if srv:
            srv.shutdown()
            srv.server_close()
        hub.lock.acquire(timeout=5)
        agent.stop.clear()
        tool_line("remote", "off", mark="○")


def install_service(args):
    """A systemd user service so the deck answers on Discord / the web from boot, no terminal needed."""
    if IS_WIN:
        console.print("systemd services are Linux-only. On Windows run: vyxlm --serve")
        return
    unit_dir = Path.home() / ".config" / "systemd" / "user"
    unit_dir.mkdir(parents=True, exist_ok=True)
    exe = shutil.which("vyxlm") or f"{sys.executable} {Path(__file__).resolve()}"
    (unit_dir / "vyxlm.service").write_text(
        f"[Unit]\nDescription={NAME} remote (web UI + Discord)\nAfter=network-online.target\n\n"
        f"[Service]\nExecStart={exe} --serve {' '.join(args)}\nRestart=on-failure\nRestartSec=10\n"
        f"Environment=PYTHONUNBUFFERED=1\n\n[Install]\nWantedBy=default.target\n")
    if (unit_dir / "liagent.service").exists():  # the service from before the rename would hold the same port
        run_quiet(["systemctl", "--user", "disable", "--now", "liagent"])
        (unit_dir / "liagent.service").unlink()
    for cmd in (["systemctl", "--user", "daemon-reload"], ["systemctl", "--user", "enable", "--now", "vyxlm"]):
        r = subprocess.run(cmd, capture_output=True, text=True)
        if r.returncode:
            fail(f"[red]✗ {' '.join(cmd)}:[/] {escape(r.stderr.strip())}")
            return
    tool_line("service", "vyxlm --serve runs in the background now", mark="✓", style="green")
    tool_out("logs: journalctl --user -u vyxlm -f   ·   stop: systemctl --user disable --now vyxlm\n"
             f"start at boot without logging in: sudo loginctl enable-linger {getpass.getuser()}")


LOCKED_HTML = """<!doctype html><meta charset=utf-8><meta name=viewport content="width=device-width">
<title>vyxlm</title><body style="background:#0b0908;color:#aaa;font:15px ui-monospace,monospace;padding:2em">
<p style="color:#e23b4e">◆ vyxlm</p><p>Locked. Open the link the deck printed (it ends with <b>?t=…</b>).</p>"""


WEB_HTML = r"""<!doctype html><html lang=en><head><meta charset=utf-8>
<meta name=viewport content="width=device-width,initial-scale=1,viewport-fit=cover">
<meta name=theme-color content="#070707"><title>vyxlm</title>
<style>
:root{--a:#e23b4e;--bg:#070707;--t:#cfcfcf;--d:#666;--l:#1f1f1f}
*{box-sizing:border-box}html,body{height:100%;margin:0}
body{background:var(--bg);color:var(--t);font:14px/1.6 ui-monospace,"JetBrains Mono","Cascadia Code",Menlo,Consolas,monospace;
display:flex;flex-direction:column}
.w{width:100%;max-width:820px;margin:0 auto;padding:0 16px}
header{display:flex;justify-content:space-between;padding:10px 0;color:var(--d)}header b{color:var(--t);font-weight:600}
main{flex:1;overflow-y:auto;overflow-x:hidden}#log{display:flex;flex-direction:column;gap:14px;padding:8px 16px 16px}
.hi{color:var(--d);margin-top:18vh;text-align:center}.hi pre{display:inline-block;margin:0 0 14px;padding:0;border:0;background:none;color:var(--a);line-height:1.15;text-align:left;white-space:pre}
#log>div{animation:in .2s ease-out}@keyframes in{from{opacity:0;transform:translateY(4px)}}
.typing{white-space:pre-wrap}.ai pre{position:relative}.cp{all:unset;position:absolute;top:4px;right:8px;color:var(--d);font-size:12px;cursor:pointer;opacity:0}.ai pre:hover .cp{opacity:1}.cp:hover{color:var(--t)}
.u{border-left:2px solid var(--a);padding:2px 0 2px 12px;color:#f0f0f0;white-space:pre-wrap;word-break:break-word}
.u small{color:var(--d);margin-left:8px}
.ai{word-break:break-word}.ai p{margin:0 0 .5em}.ai p:last-child{margin:0}.ai ul{margin:0 0 .5em;padding-left:2ch}
.ai h3{font-size:14px;margin:0 0 .3em}.ai b{color:#fff}
code{color:#e8e8e8;background:#1a1a1a;padding:0 4px;border-radius:3px}
pre{margin:4px 0;padding:8px 12px;background:#111;border:1px solid var(--l);border-radius:4px;overflow-x:auto;
white-space:pre-wrap;word-break:break-all}pre code{background:none;padding:0}
.tl{color:var(--d)}.tl b{color:#a8a8a8;font-weight:500}.bad,.bad b{color:#d16969}
.out pre,.diff pre{margin:2px 0 0;color:var(--d);background:none;border:0;border-left:1px solid var(--l);
border-radius:0;padding:0 0 0 12px;max-height:16em;overflow:auto}
details summary{color:var(--d);cursor:pointer;list-style:none;padding-left:13px}details summary:hover{color:var(--t)}
.diff .p{color:#7fb77e}.diff .m{color:#d16969}
.err{color:#d16969}.nt{color:var(--a)}
.ask{border:1px solid var(--l);border-radius:4px;padding:10px 12px}.ask .t{color:#fff}
.ask pre{background:none;border:0;padding:4px 0;margin:0;color:var(--t)}
.btns{display:flex;gap:18px;margin-top:4px}.btns button{all:unset;cursor:pointer;color:var(--d)}
.btns button:hover,.btns button:focus{color:var(--t)}.btns button kbd{color:var(--a)}
.ask.done{color:var(--d)}.ask.done .t{color:var(--d)}.res{color:var(--d)}
#busy{color:var(--d);height:22px;visibility:hidden}#busy.on{visibility:visible}#busy i{font-style:normal;color:var(--a)}
footer{padding-bottom:calc(8px + env(safe-area-inset-bottom))}
form{display:flex;gap:10px;align-items:flex-start;border:1px solid var(--l);border-radius:4px;padding:9px 12px}
form:focus-within{border-color:#3a3a3a}form span{color:var(--a)}
textarea{flex:1;resize:none;max-height:160px;background:none;border:0;outline:none;color:var(--t);font:inherit;padding:0;caret-color:var(--a)}
#st{display:flex;justify-content:space-between;gap:12px;color:var(--d);font-size:12px;padding:6px 2px 0;white-space:nowrap;
overflow:hidden}#st span{overflow:hidden;text-overflow:ellipsis}
kbd{font:inherit}
#menu{display:none;border:1px solid var(--l);border-radius:4px;margin-bottom:6px;padding:4px 0}
#menu div{display:flex;gap:2ch;padding:1px 12px;cursor:pointer}#menu div.on{background:#1a1a1a}
#menu b{color:var(--t);font-weight:500;min-width:9ch}#menu span{color:var(--d)}
</style></head><body>
<header class=w><span><b>vyxlm</b> <span id=ver></span></span><span id=host></span></header>
<main id=m><div class=w id=log></div></main>
<footer class=w><div id=busy><i>●</i> <span id=bl></span> <span id=bt></span> · esc to stop</div>
<div id=menu></div><form id=f><span>&gt;</span><textarea id=q rows=1 autocomplete=off autofocus></textarea></form>
<div id=st><span id=s1></span><span id=s2></span></div></footer>
<script>
const $=s=>document.querySelector(s),log=$('#log'),main=$('#m'),E=s=>String(s??'').replace(/[&<>"']/g,c=>'&#'+c.charCodeAt(0)+';');
const post=(u,b)=>fetch(u,{method:'POST',headers:{'Content-Type':'application/json','X-Liagent':'1'},body:JSON.stringify(b||{})});
const boot=Date.now(),hint='ask your deck anything · <b>/</b> for commands';let cam=null,logo='',cpuh=[],last=0,t0=0,busy=false,ask=null,keys='',cmds={},sel=0,hits=[],hist=JSON.parse(localStorage.lh||'[]'),hp=-1;
function md(s){return String(s).split(/```[^\n]*\n?/).map((p,i)=>{if(i%2)return'<pre><code>'+E(p.replace(/\n$/,''))+'</code></pre>';
const h=E(p).replace(/`([^`\n]+)`/g,'<code>$1</code>').replace(/\*\*([^*\n]+)\*\*/g,'<b>$1</b>');
return h.split(/\n{2,}/).map(b=>{const L=b.split('\n').filter(l=>l.trim());if(L.length&&L.every(l=>/^\s*[-*•] /.test(l)))
return'<ul>'+L.map(l=>'<li>'+l.replace(/^\s*[-*•] /,'')+'</li>').join('')+'</ul>';
if(/^#{1,4} /.test(b))return'<h3>'+b.replace(/^#+ /,'')+'</h3>';return b.trim()?'<p>'+b.trim().replace(/\n/g,'<br>')+'</p>':''}).join('')}).join('')}
function hello(t){log.innerHTML='<div class=hi id=hi><pre>'+E(logo)+'</pre><div>'+t+'</div></div>'}
function copy(t){if(navigator.clipboard&&isSecureContext)return navigator.clipboard.writeText(t);const a=document.createElement('textarea');a.value=t;document.body.appendChild(a);a.select();document.execCommand('copy');a.remove()}
function deco(d){d.querySelectorAll('pre').forEach(p=>{const b=document.createElement('button');b.className='cp';b.textContent='copy';b.onclick=()=>{copy(p.querySelector('code')?.textContent||'');b.textContent='copied';setTimeout(()=>b.textContent='copy',1200)};p.appendChild(b)})}
function type(d,t){const n=Math.max(1,Math.min(28,t.length/6|0));let k=0;d.classList.add('typing');const tm=setInterval(()=>{const near=main.scrollHeight-main.scrollTop-main.clientHeight<150;if(++k>=n){clearInterval(tm);d.classList.remove('typing');d.innerHTML=md(t);deco(d)}else d.textContent=t.slice(0,t.length*k/n|0)+'▌';if(near)main.scrollTop=main.scrollHeight},22)}
function add(html,cls){$('#hi')?.remove();const d=document.createElement('div');d.className=cls||'';d.innerHTML=html;
const near=main.scrollHeight-main.scrollTop-main.clientHeight<150;log.appendChild(d);if(near)main.scrollTop=main.scrollHeight;return d}
function answer(i){if(ask)post('/api/answer',{ask,choice:i})}
function shoot(cap,f){const r=new FileReader();r.onload=()=>{const im=new Image();im.onload=()=>{const k=Math.min(1,1280/Math.max(im.width,im.height)),
c=document.createElement('canvas');c.width=im.width*k|0;c.height=im.height*k|0;c.getContext('2d').drawImage(im,0,0,c.width,c.height);
post('/api/photo',{cap,data:c.toDataURL('image/jpeg',.82)})};im.src=r.result};r.readAsDataURL(f)}
function ev(e){last=Math.max(last,e.id);const k=e.kind;
if(k=='user')add(E(e.text)+(e.who&&e.who!='web'?'<small>'+E(e.who)+'</small>':''),'u');
else if(k=='say'){if(Date.now()-boot>1500)type(add('','ai'),e.text);else deco(add(md(e.text),'ai'))}
else if(k=='tool')add(E(e.mark)+' <b>'+E(e.name)+'</b>  '+E(e.arg),'tl'+(e.bad?' bad':''));
else if(k=='out'){const l=e.text.split('\n');add(l.length>4?'<details><summary>'+(l.length)+' lines of output</summary><pre>'+E(e.text)+'</pre></details>'
:'<pre>'+E(e.text)+'</pre>','out'+(e.bad?' bad':''))}
else if(k=='diff')add('<pre>'+e.lines.map(l=>'<span class='+(l[0]=='+'?'p':l[0]=='-'?'m':'')+'>'+E(l)+'</span>').join('\n')+'</pre>','diff');
else if(k=='error')add(E(e.text),'err');
else if(k=='ask'){ask=e.ask;keys=e.options.map(o=>o[0].toLowerCase()).join('');
const d=add('<div class=t>'+E(e.title)+'</div>'+(e.body?'<pre>'+E(e.body)+'</pre>':'')+'<div class=btns>'+
e.options.map((o,i)=>'<button data-i='+i+'><kbd>'+keys[i]+'</kbd> '+E(o.toLowerCase())+'</button>').join('')+'</div>','ask');d.id='a'+e.ask;
d.querySelectorAll('button').forEach(b=>b.onclick=()=>answer(+b.dataset.i))}
else if(k=='capture'){const d=add('<div class=t>camera · '+E(e.why)+'</div><div class=btns><button><kbd>c</kbd> take photo</button>'+
'<button><kbd>s</kbd> skip</button></div><input type=file accept="image/*" capture=environment hidden>','ask');d.id='c'+e.cap;
const [b1,b2]=d.querySelectorAll('button'),fi=d.querySelector('input');b1.onclick=()=>fi.click();
b2.onclick=()=>post('/api/photo',{cap:e.cap});fi.onchange=()=>fi.files[0]&&shoot(e.cap,fi.files[0]);cam=e.cap}
else if(k=='captured'){if(cam==e.cap)cam=null;const d=$('#c'+e.cap);if(d){d.classList.add('done');
d.querySelector('.btns').outerHTML='<div class=res>→ '+(e.ok?'photo sent':'no photo')+'</div>'}}
else if(k=='notify')add('⚡ '+E(e.text),'tl nt');
else if(k=='answered'){if(ask==e.ask)ask=null;const d=$('#a'+e.ask);if(d){d.classList.add('done');d.querySelector('.btns').outerHTML='<div class=res>→ '+E(e.label.toLowerCase())+'</div>'}}
else if(k=='busy'){busy=true;$('#busy').classList.add('on');$('#bl').textContent=e.label;t0=t0||Date.now()}
else if(k=='done'){busy=false;$('#busy').classList.remove('on');t0=0}
else if(k=='clear')hello('new conversation')}
setInterval(()=>{if(busy)$('#busy i').textContent='⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏'[(Date.now()/80|0)%10]},80);
setInterval(()=>{if(t0)$('#bt').textContent=Math.round((Date.now()-t0)/1e3)+'s'},500);
function connect(){const s=new EventSource('/api/events?after='+last);s.onmessage=m=>ev(JSON.parse(m.data));
s.onerror=()=>{$('#s2').textContent='reconnecting…';s.close();setTimeout(connect,2000)}}
const kb=b=>b>1e6?(b/1e6).toFixed(1)+'M':b>1e3?Math.round(b/1e3)+'K':Math.round(b)+'B';
async function state(){try{const s=await(await fetch('/api/state')).json();
document.documentElement.style.setProperty('--a',s.theme.accent);$('#ver').textContent='v'+s.version;$('#host').textContent=s.host;
$('#s1').textContent=s.provider+' · '+s.model+(s.yolo?' · yolo':'');cmds=s.cmds||{};
cpuh.push(s.cpu);cpuh=cpuh.slice(-12);if(!logo&&s.logo){logo=s.logo.join('\n');if($('#hi')||!log.children.length)hello(hint)}
$('#s2').textContent=['cpu '+cpuh.map(v=>'▁▂▃▄▅▆▇█'[Math.min(7,v/12.5|0)]).join('')+' '+Math.round(s.cpu)+'%',s.temp!=null?Math.round(s.temp)+'°C':'','ram '+s.mem[0].toFixed(1)+'/'+s.mem[1].toFixed(1)+'G',
s.bat?'bat '+Math.round(s.bat[0])+'%':'','↓'+kb(s.net[0])+' ↑'+kb(s.net[1])].filter(Boolean).join('  ')}catch(e){$('#s2').textContent='offline'}}
const q=$('#q');async function send(t){t=t.trim();if(!t)return;const r=await post('/api/send',{text:t});
if(r.status==409)$('#s2').textContent='busy: wait, or esc to stop';else if(r.ok){
if(hist[0]!=t){hist.unshift(t);hist=hist.slice(0,50);localStorage.lh=JSON.stringify(hist)}hp=-1;q.value='';grow();menu()}}
function grow(){q.style.height='';q.style.height=q.scrollHeight+'px'}
function menu(){const v=q.value,m=$('#menu');hits=/^\/\S*$/.test(v)?Object.entries(cmds).filter(([c])=>c.startsWith(v)):[];
if(!hits.length){m.style.display='none';return}sel=Math.min(sel,hits.length-1);m.style.display='block';
m.innerHTML=hits.map(([c,d],i)=>'<div class="'+(i==sel?'on':'')+'" data-i='+i+'><b>'+E(c)+'</b><span>'+E(d)+'</span></div>').join('');
m.querySelectorAll('div').forEach(x=>x.onmousedown=e=>{e.preventDefault();pick(+x.dataset.i,true)})}
function pick(i,go){const c=hits[i][0],arg=/<|:/.test(hits[i][1]);q.value=c+(arg?' ':'');sel=0;menu();q.focus();if(go&&!arg)send(c)}
$('#f').onsubmit=e=>{e.preventDefault();send(q.value)};
q.onkeydown=e=>{const open=hits.length&&$('#menu').style.display!='none';
if(open&&(e.key=='ArrowDown'||e.key=='ArrowUp')){e.preventDefault();sel=(sel+(e.key=='ArrowDown'?1:hits.length-1))%hits.length;menu();return}
if(open&&(e.key=='Tab'||e.key=='Enter')){e.preventDefault();pick(sel,e.key=='Enter');return}
if(open&&e.key=='Escape'){e.stopPropagation();hits=[];$('#menu').style.display='none';return}
if(!open&&e.key=='ArrowUp'&&q.selectionStart==0&&hp<hist.length-1){e.preventDefault();q.value=hist[++hp];grow();return}
if(!open&&e.key=='ArrowDown'&&hp>=0&&q.selectionStart==q.value.length){e.preventDefault();q.value=--hp<0?'':hist[hp];grow();return}
if(e.key=='Enter'&&!e.shiftKey&&!e.isComposing){e.preventDefault();send(q.value)}};
q.oninput=()=>{grow();sel=0;menu()};
document.onkeydown=e=>{if(e.key=='Escape'&&busy){post('/api/stop');return}
if(cam&&!ask&&(e.key=='c'||e.key=='s')&&(document.activeElement!=q||!q.value)){e.preventDefault();const d=$('#c'+cam);d&&d.querySelectorAll('button')[e.key=='c'?0:1].click();return}
if(ask&&e.key&&e.key.length==1&&keys.includes(e.key)&&(document.activeElement!=q||!q.value)){e.preventDefault();answer(keys.indexOf(e.key))}};
connect();state();setInterval(state,3000);
</script></body></html>"""



def welcome(agent):
    logo = logo_text()
    info = Text.assemble(
        (NAME, f"bold {ACCENT}"), (f" v{VERSION}", FAINT), ("\n", ""),
        (f"{agent.provider} · ", DIM), (agent.model, ACCENT2), ("\n", ""),
        (short_path(agent.cwd), FAINT),
    )
    g = Table.grid(padding=(0, 3))
    g.add_row(Text(""), logo, info)
    console.print()
    console.print(g)
    console.print(Text("  " + "─" * min(60, console.size.width - 4), style="#262626"))
    console.print(Text("  / commands · tab complete · ctrl+c stop · ctrl+d quit", style=FAINT))
    if IS_WIN:
        console.print(Text("  windows mode: PowerShell instead of bash, no GPIO", style=FAINT))
    console.print()


def main():
    args = sys.argv[1:]
    if args and args[0] in ("-h", "--help"):
        console.print("vyxlm                 start the chat\n"
                      "vyxlm --key [name]    pick a provider (menu) or name one, and set its key\n"
                      "vyxlm --web [port]    web UI for your phone (default port 8765)\n"
                      "vyxlm --discord       Discord bot (first run asks for the token; 'reset' for a new one)\n"
                      "vyxlm --serve [port]  web UI + Discord + devices (if set up), no chat in the terminal\n"
                      "vyxlm --service       run --serve in the background from boot (systemd)\n"
                      f"providers: {', '.join(PROVIDERS)}", markup=False, soft_wrap=True)
        return
    if args and args[0] == "--key":
        cfg = load_config()
        if len(args) > 1 and args[1] not in PROVIDERS:
            console.print(f"unknown provider '{args[1]}'. Providers: {', '.join(PROVIDERS)}", markup=False)
            return
        pick_provider(cfg, args[1] if len(args) > 1 else None)
        return
    if args and args[0] == "--service":
        install_service(args[1:])
        return
    if args and args[0] in ("--web", "--discord", "--serve"):
        mode, rest = args[0], args[1:]
        cfg = load_config()
        prov = cfg.get("provider", "groq")
        env = PROVIDERS.get(prov, {}).get("env_key")
        if not sys.stdin.isatty() and env and not (os.environ.get(env) or cfg.get("keys", {}).get(prov)):
            console.print("No API key and no terminal to ask for one: run `vyxlm --key` first.")
            sys.exit(1)
        if mode == "--discord" and rest[:1] == ["reset"]:
            discord_setup(cfg, reset=True)
        agent = Agent()
        welcome(agent)
        port = int(rest[0]) if mode in ("--web", "--serve") and rest[:1] and rest[0].isdigit() else cfg.get("web_port", 8765)
        ReflexEngine()
        mesh_listen(agent.cfg)
        serve(agent, web_port=port if mode in ("--web", "--serve") else None,
              discord=mode == "--discord" or (mode == "--serve" and bool(agent.cfg.get("discord", {}).get("token"))))
        return
    agent = Agent()
    boot_sequence(agent)
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    keys = KeyBindings()

    @keys.add("c-space")
    @keys.add("f2")
    def _talk(e):  # push-to-talk from an empty prompt
        if not e.current_buffer.text:
            e.app.exit(result="/talk")

    asks = deque()

    def above_prompt(text):  # print over the idle prompt without breaking it
        app = session.app
        r = Text.assemble(("⚡ ", f"bold {WARN}"), text)
        if app.is_running and app.loop:
            app.loop.call_soon_threadsafe(lambda: run_in_terminal(lambda: console.print(r)))
        else:
            console.print(r)

    def reflex_ask(text):  # run it now if the prompt is idle and empty, else after the current turn
        asks.append(text)
        app = session.app
        if app.is_running and app.loop and not app.current_buffer.text:
            app.loop.call_soon_threadsafe(lambda: app.exit(result=""))

    REFLEX_OUT.update(notify=above_prompt, ask=reflex_ask)
    session = PromptSession(
        history=FileHistory(str(DATA_DIR / "input_history")),
        completer=SlashCompleter(), complete_while_typing=True,
        style=STYLE, bottom_toolbar=agent.toolbar, key_bindings=keys,
    )
    while True:
        while asks:
            text = asks.popleft()
            console.print(Text.assemble(("⚡ reflex ", f"bold {WARN}"), (text, "white")))
            try:
                agent.turn(text)
            except KeyboardInterrupt:
                pass
            console.print()
        try:
            line = session.prompt([("class:prompt", "❯ ")]).strip()
        except KeyboardInterrupt:
            continue
        except EOFError:
            break
        if not line:
            continue
        try:
            if line.startswith("/"):
                agent.command(line)
            else:
                agent.turn(line)
        except KeyboardInterrupt:
            console.print(Text("⏹ interrupted", style=DIM))
        except EOFError:
            break
        console.print()
    for dev in _gpio.values():
        dev.close()
    console.print(Text("vyxlm offline.", style=FAINT))


if __name__ == "__main__":
    main()
