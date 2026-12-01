#!/usr/bin/env python3
"""liagent — terminal AI agent for a Raspberry Pi 5 cyberdeck (also runs on Windows for testing).

Talks to any OpenAI-compatible API (Groq by default, Ollama for offline use)
and can run shell commands, read/write files, show system status, open apps
and drive GPIO pins. Anything that changes the system asks for permission.
"""
import configparser
import getpass
import json
import math
import os
import platform
import random
import re
import shlex
import shutil
import socket
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

from openai import (
    APIConnectionError,
    APIStatusError,
    AuthenticationError,
    BadRequestError,
    NotFoundError,
    OpenAI,
    RateLimitError,
)
from prompt_toolkit import PromptSession
from prompt_toolkit.application import Application
from prompt_toolkit.completion import Completer, Completion
from prompt_toolkit.history import FileHistory
from prompt_toolkit.key_binding import KeyBindings
from prompt_toolkit.layout import Layout, Window
from prompt_toolkit.layout.controls import FormattedTextControl
from prompt_toolkit.styles import Style
from rich import box
from rich.console import Console
from rich.live import Live
from rich.markdown import Markdown
from rich.panel import Panel
from rich.table import Table
from rich.text import Text

NAME = "liagent"
VERSION = "0.3"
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
    "mistral": _p("https://api.mistral.ai/v1", "mistral-small-latest", "MISTRAL_API_KEY",
                  "https://console.mistral.ai/api-keys", "free tier, EU"),
    "openai": _p("https://api.openai.com/v1", "gpt-5-mini", "OPENAI_API_KEY",
                 "https://platform.openai.com/api-keys", "paid"),
    "deepseek": _p("https://api.deepseek.com/v1", "deepseek-chat", "DEEPSEEK_API_KEY",
                   "https://platform.deepseek.com/api_keys", "paid, cheap"),
    "ollama": _p("http://localhost:11434/v1", "qwen2.5:3b", None, None, "local, works offline"),
    "custom": _p(None, "", "CUSTOM_API_KEY", None, "any OpenAI-compatible URL"),
}

MAX_TOOL_STEPS = 15        # tool calls per one user message
MAX_HISTORY = 40           # messages kept in context (Groq free tier has small TPM limits)
MAX_TOOL_OUTPUT = 6000     # chars of tool output sent back to the model
SHELL_TIMEOUT = 90         # seconds

# ── palette ──
PINK, VIOLET, CYAN, AMBER = "#ff4fd8", "#b388ff", "#00e5ff", "#ffb000"
DIM, FAINT = "grey58", "grey39"

console = Console(highlight=False)

PT_STYLE = Style.from_dict({
    "prompt": f"fg:{PINK} bold",
    "bottom-toolbar": f"noreverse fg:#6c6c6c",
    "bottom-toolbar.accent": f"noreverse fg:{VIOLET}",
    "bottom-toolbar.warn": f"noreverse fg:{AMBER} bold",
    "box": f"fg:{AMBER}",
    "boxtitle": f"fg:{AMBER} bold",
    "body": "fg:#e4e4e4",
    "sel": f"fg:{PINK} bold",
    "opt": "fg:#bcbcbc",
    "hint": "fg:#6c6c6c",
    "completion-menu": "bg:#16121f fg:#bcbcbc",
    "completion-menu.completion.current": f"bg:#3a1f5d fg:#ffffff bold",
    "completion-menu.meta.completion": "bg:#16121f fg:#6c6c6c",
    "completion-menu.meta.completion.current": "bg:#3a1f5d fg:#d0d0d0",
})

_GLYPHS = {"L": ("█  ", "█▄▄"), "I": ("█", "█"), "A": ("▄▀█", "█▀█"), "G": ("█▀▀", "█▄█"),
           "E": ("█▀▀", "██▄"), "N": ("█▄ █", "█ ▀█"), "T": ("▀█▀", " █ ")}
LOGO = [" ".join(_GLYPHS[c][row] for c in "LIAGENT") for row in (0, 1)]

VERBS = [
    "Hacking the mainframe", "Rerouting packets", "Overclocking", "Decrypting", "Compiling thoughts",
    "Jacking in", "Pinging the void", "Scanning frequencies", "Soldering logic", "Spinning up neurons",
    "Defragmenting", "Tracing routes", "Booting brain.exe", "Calibrating reality", "Bending spacetime",
    "Reticulating splines", "Warming up the GPU", "Consulting the oracle",
]

COMMANDS = {
    "/model": "pick a model",
    "/provider": "switch provider + API key",
    "/status": "system status",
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


def gradient(s, c1=PINK, c2=CYAN):
    out = Text()
    n = max(len(s) - 1, 1)
    for i, ch in enumerate(s):
        out.append(ch, style=f"bold {blend(c1, c2, i / n)}")
    return out


def short_path(p):
    home = str(Path.home())
    return "~" + p[len(home):] if p.startswith(home) else p


class Thinking:
    """Pulsing diamond + shimmering label. Use as a context manager."""
    FRAMES = "⋄◇◈◆◈◇"

    def __init__(self, label=None):
        self.label = label or random.choice(VERBS)
        self.t0 = time.monotonic()

    def __rich__(self):
        t = time.monotonic() - self.t0
        glyph = self.FRAMES[int(t * 9) % len(self.FRAMES)]
        color = blend(PINK, CYAN, (1 + math.sin(t * 3)) / 2)
        lab = Text()
        hl = (t * 18) % (len(self.label) + 12) - 6
        for i, ch in enumerate(self.label):
            d = abs(i - hl)
            lab.append(ch, style="bold white" if d < 1.2 else f"bold {color}" if d < 3.5 else PINK)
        return Text.assemble((glyph, f"bold {color}"), " ", lab, ("…", PINK),
                             (f"  ({int(t)}s · ctrl+c to stop)", FAINT))

    def __enter__(self):
        self.live = Live(self, console=console, refresh_per_second=24, transient=True)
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
    try:
        from prompt_toolkit.application.current import get_app_session
        from prompt_toolkit.input.typeahead import clear_typeahead
        clear_typeahead(get_app_session().input)
    except Exception:
        pass


def choose(options, title=None, body=None, start=0, hint="↑↓ move · enter select · esc cancel"):
    """Inline arrow-key picker. Returns the chosen index, or None on esc / ctrl+c."""
    flush_input()
    state = {"i": max(0, min(start, len(options) - 1))}
    kb = KeyBindings()

    @kb.add("up")
    @kb.add("s-tab")
    def _up(e):
        state["i"] = (state["i"] - 1) % len(options)

    @kb.add("down")
    @kb.add("tab")
    def _down(e):
        state["i"] = (state["i"] + 1) % len(options)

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
                out += [("class:box", "│ "), ("class:body", line), ("", "\n")]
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
        key_bindings=kb, style=PT_STYLE, full_screen=False, erase_when_done=True,
    )
    return app.run()


CJK = re.compile(r"[\u3000-\u303f\u3040-\u30ff\u3400-\u4dbf\u4e00-\u9fff\uac00-\ud7af\uff00-\uffef]+")


def say(text):
    g = Table.grid(padding=(0, 1))
    g.add_column(width=1, no_wrap=True)
    g.add_column()
    g.add_row(Text("◆", style=PINK), Markdown(text))
    console.print(g)


def tool_line(name, arg="", mark="◇", style=CYAN):
    console.print(Text.assemble((f"{mark} ", style), (name, "bold"), (f"  {arg}" if arg else "", "grey70")))


def tool_out(text, max_lines=4, style=DIM):
    lines = text.rstrip().splitlines() or ["(empty)"]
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
    flush_input()
    try:
        return PromptSession(style=PT_STYLE).prompt(
            [("class:prompt", f"  {label} › ")], default=default, is_password=password).strip()
    except (EOFError, KeyboardInterrupt):
        return None


def prompt_key(cfg, provider):
    """Ask for an API key with hidden input and save it. Returns True if saved."""
    p = PROVIDERS[provider]
    if not p["env_key"]:
        console.print(f"[{DIM}]This provider needs no key.[/]")
        return False
    if p["key_url"]:
        console.print(Text.assemble(("  get a key: ", FAINT), (p["key_url"], CYAN)))
    key = text_input(f"{provider} API key", password=True)
    if not key:
        console.print(f"[{AMBER}]Empty — nothing saved.[/]")
        return False
    cfg.setdefault("keys", {})[provider] = key
    save_config(cfg)
    tool_line("key saved", f"{provider} …{key[-4:]}", mark="✓", style="green")
    return True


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
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=5)
        return r.stdout.strip() if r.returncode == 0 else None
    except (OSError, subprocess.SubprocessError):
        return None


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


# ───────────────────────────── system status ─────────────────────────────

def system_status():
    import psutil

    s = {}
    s["model"] = read_sys("/proc/device-tree/model") or platform.machine()
    osr = read_sys("/etc/os-release") or ""
    m = re.search(r'PRETTY_NAME="([^"]+)"', osr)
    s["os"] = m.group(1) if m else platform.platform()
    s["kernel"] = platform.release()
    s["hostname"] = socket.gethostname()
    s["uptime_min"] = int((time.time() - psutil.boot_time()) / 60)

    t = read_sys("/sys/class/thermal/thermal_zone0/temp")
    s["cpu_temp_c"] = round(int(t) / 1000, 1) if t and t.isdigit() else None
    s["cpu_percent"] = psutil.cpu_percent(interval=0.4)
    freq = psutil.cpu_freq()
    s["cpu_mhz"] = int(freq.current) if freq else None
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
    fan = None
    for p in Path("/sys/devices/platform/cooling_fan/hwmon").glob("*/fan1_input"):
        fan = read_sys(p)
    if fan and fan.isdigit():
        s["fan_rpm"] = int(fan)

    vm = psutil.virtual_memory()
    s["ram"] = f"{vm.used / 2**30:.1f}/{vm.total / 2**30:.1f} GB ({vm.percent}%)"
    sw = psutil.swap_memory()
    s["swap"] = f"{sw.used / 2**30:.1f}/{sw.total / 2**30:.1f} GB"
    du = psutil.disk_usage("/")
    s["disk_root"] = f"{du.used / 2**30:.1f}/{du.total / 2**30:.1f} GB ({du.percent}%)"

    bat = None
    try:
        bat = psutil.sensors_battery()
    except Exception:
        pass
    if bat:
        s["battery"] = f"{bat.percent:.0f}% {'(charging)' if bat.power_plugged else '(on battery)'}"
    else:
        s["battery"] = "not found"

    if IS_WIN:
        out = run_quiet(["netsh", "wlan", "show", "interfaces"]) or ""
        m = re.search(r"^\s*SSID\s*:\s*(.+)$", out, re.M)
        s["wifi_ssid"] = m.group(1).strip() if m else None
    else:
        s["wifi_ssid"] = run_quiet(["iwgetid", "-r"]) or None
    ips = {}
    for iface, addrs in psutil.net_if_addrs().items():
        if iface == "lo" or "Loopback" in iface:
            continue
        for a in addrs:
            if a.family == socket.AF_INET and not a.address.startswith("169.254."):
                ips[iface] = a.address
    s["ip"] = ips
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
        col = "green" if temp < 60 else AMBER if temp < 75 else "red"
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
    g.add_column(style=VIOLET, no_wrap=True)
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
        return "gpiozero is not installed. Run install.sh or: sudo apt install python3-gpiozero python3-lgpio"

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
if IS_WIN:  # no GPIO on a PC
    TOOLS = [t for t in TOOLS if t["function"]["name"] != "gpio"]


# ───────────────────────────── agent ─────────────────────────────

class Agent:
    def __init__(self):
        self.cfg = load_config()
        self.messages = []
        self.allowed = set()  # "don't ask again" keys for this session
        self.cwd = str(Path.home())
        self.client = None
        self.connect()

    # -- provider --
    @property
    def provider(self):
        return self.cfg.get("provider", "groq")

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
            self.ask_key()
        self.client = OpenAI(base_url=self.base_url or "http://localhost", api_key=self.api_key() or "none",
                             timeout=120, max_retries=2)

    def setup_provider(self, name=None):
        """Provider → (base URL) → key → model, all inside the terminal."""
        names = list(PROVIDERS)
        if name not in PROVIDERS:
            opts = [f"{n:<11} {PROVIDERS[n]['about']}" + ("   ✓ key" if PROVIDERS[n]["env_key"] and self.key_for(n)
                                                         else "") for n in names]
            c = choose(opts, title="Provider", start=names.index(self.provider))
            if c is None:
                return
            name = names[c]
        p = PROVIDERS[name]
        if name == "custom":
            url = text_input("base URL (e.g. http://host:8000/v1)",
                             default=self.cfg.get("base_urls", {}).get("custom", ""))
            if not url:
                return
            self.cfg.setdefault("base_urls", {})["custom"] = url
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
        save_config(self.cfg)
        self.connect()
        tool_line("provider", f"{self.provider} · {self.base_url}")
        self.pick_model()

    def toolbar(self):
        parts = [("class:bottom-toolbar", f" {self.provider} · "), ("class:bottom-toolbar.accent", self.model)]
        if self.cfg.get("auto_approve"):
            parts.append(("class:bottom-toolbar.warn", "  ⚡ yolo"))
        parts.append(("class:bottom-toolbar", f"   {short_path(self.cwd)}   / commands"))
        return parts

    # -- prompt --
    def reply_lang(self):
        """Language of the user's latest message (models drift otherwise)."""
        for m in reversed(self.messages):
            if m["role"] == "user":
                t = m["content"]
                if re.search(r"[А-Яа-яЁё]", t):
                    return "Russian"
                if re.search(r"[A-Za-z]", t):
                    return "English"
                return None
        return None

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
- If the user declined an action, don't repeat it - follow their comment or ask."""
        if IS_WIN:
            return f"""You are {NAME}, an AI agent in a terminal. Right now you run on the user's Windows PC
(a test build while they assemble a Raspberry Pi 5 cyberdeck). {head}
Commands run in Windows PowerShell 5.1 (not bash): Get-ChildItem, Get-Process, Get-NetIPAddress, winget, etc.
No admin rights - if needed, tell the user. Install apps with
`winget install --id <id> -e --accept-source-agreements --accept-package-agreements`.
To open an app: list_apps, then open_app with the id. Files, folders, URLs and `ms-settings:` also go to open_app.
The user is learning Linux / Raspberry Pi: answer questions about them, but commands here are PowerShell.
{common}"""
        return f"""You are {NAME}, an AI agent in the terminal of a home-built cyberdeck running on a Raspberry Pi 5.
OS: Raspberry Pi OS (Debian), Wayland desktop. {head}
The user is new to Linux: explain new concepts in one simple sentence.
Install software with `sudo apt install -y ...` (use `apt-cache search` first if unsure of the package name).
Non-interactive commands only: `top -bn1`, `apt -y`, `systemctl --no-pager`, `journalctl --no-pager -n 50`.
To open an app: list_apps, then open_app with the id. Files and URLs also go to open_app.
GPIO uses BCM numbering. Remind about a resistor for LEDs (220-330 ohm) and that pins are 3.3 V, not 5 V.
{common}"""

    # -- history --
    def trimmed(self):
        msgs = self.messages[-MAX_HISTORY:]
        while msgs and msgs[0]["role"] != "user":  # never start in the middle of a tool exchange
            msgs = msgs[1:]
        return msgs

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
        msgs = [{"role": "system", "content": self.system_prompt()}] + self.trimmed()
        for attempt in range(2):
            try:
                with Thinking():
                    r = self.client.chat.completions.create(
                        model=self.model, messages=msgs, tools=TOOLS, tool_choice="auto", max_tokens=4096,
                    )
                return r.choices[0].message
            except AuthenticationError:
                console.print(f"[red]✗ Invalid API key.[/] Set a new one: [{PINK}]/key[/]")
                return None
            except NotFoundError:
                console.print(f"[red]✗ Model '{self.model}' not found.[/] Pick another: [{PINK}]/model[/]")
                return None
            except RateLimitError:
                console.print(f"[{AMBER}]✗ Rate limited. Wait a minute (or /clear to send fewer tokens).[/]")
                return None
            except BadRequestError as e:
                # Groq returns 400 'tool_use_failed' when a model emits a malformed tool call — retry once.
                if attempt == 0 and "tool_use_failed" in str(e):
                    continue
                console.print(f"[red]✗ Bad request:[/] {e}")
                return None
            except APIConnectionError:
                if self.provider == "ollama":
                    console.print("[red]✗ Ollama is not responding.[/] Start it: [cyan]sudo systemctl start ollama[/]")
                else:
                    console.print(f"[red]✗ No connection.[/] Offline? Switch: [{PINK}]/provider[/] → ollama")
                return None
            except APIStatusError as e:
                console.print(f"[red]✗ API error {e.status_code}:[/] {e.message}")
                return None
        return None

    def turn(self, text):
        self.messages.append({"role": "user", "content": text})
        try:
            for _ in range(MAX_TOOL_STEPS):
                msg = self.call_llm()
                if msg is None:
                    return
                content = msg.content
                if content and not CJK.search(text):
                    content = CJK.sub("", content)
                entry = {"role": "assistant", "content": content or None}
                if msg.tool_calls:
                    entry["tool_calls"] = [
                        {"id": tc.id, "type": "function",
                         "function": {"name": tc.function.name, "arguments": tc.function.arguments}}
                        for tc in msg.tool_calls
                    ]
                self.messages.append(entry)
                if content and content.strip():
                    say(content)
                if not msg.tool_calls:
                    return
                for tc in msg.tool_calls:
                    result = self.exec_tool(tc.function.name, tc.function.arguments)
                    self.messages.append({"role": "tool", "tool_call_id": tc.id, "content": clip(result)})
            console.print(f"[{AMBER}]Too many steps in a row — paused. Say 'continue' to go on.[/]")
        except KeyboardInterrupt:
            self.repair()
            console.print(Text("⏹ interrupted", style=DIM))

    # -- permissions --
    def permit(self, title, body, allow_key, allow_label):
        """Returns (allowed: bool, feedback: str|None)."""
        if self.cfg.get("auto_approve") or allow_key in self.allowed:
            return True, None
        c = choose(["Yes", allow_label, "No, and tell it what to do instead"], title=title, body=body)
        if c == 0:
            return True, None
        if c == 1:
            self.allowed.add(allow_key)
            return True, None
        if c == 2:
            try:
                fb = PromptSession(style=PT_STYLE).prompt([("class:prompt", "  what should it do instead? › ")]).strip()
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
            return handler(**args)
        except TypeError as e:
            return f"Argument error: {e}"
        except Exception as e:
            tool_out(f"{type(e).__name__}: {e}", style="red")
            return f"Error: {type(e).__name__}: {e}"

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

    def tool_run_shell(self, command, why=""):
        words = command.split()
        first = " ".join(words[:2]) if words and words[0] in ("sudo", "bash", "sh", "powershell", "cmd", "env") \
            else (words[0] if words else "")
        ok, fb = self.permit(f"Shell · {why}" if why else "Shell", command,
                             f"shell:{first}", f"Yes, and don't ask again for '{first}' this session")
        if not ok:
            return self.denied(fb)
        tool_line("Shell", command.replace("\n", " ⏎ ")[:150])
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
                                   errors="replace", stdin=subprocess.DEVNULL, timeout=SHELL_TIMEOUT,
                                   env=gui_env(), **isolate)
        except subprocess.TimeoutExpired as e:
            out = e.stdout if isinstance(e.stdout, str) else ""
            tool_out(f"timed out after {SHELL_TIMEOUT}s", style=AMBER)
            return f"Timed out after {SHELL_TIMEOUT}s — the command did not finish (maybe waiting for input, or it is a GUI/long-running program: use open_app for those).\n{out or ''}"
        out = r.stdout or ""
        if marker in out:
            out, _, newcwd = out.rpartition(marker)
            if os.path.isdir(newcwd.strip()):
                self.cwd = newcwd.strip()
        combined = out.strip("\n").rstrip()
        if (r.stderr or "").strip():
            combined += f"\n[stderr]\n{r.stderr.rstrip()}"
        if r.returncode == 0:
            tool_out(combined or "(empty)")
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
        verb = "Append" if append else ("Overwrite" if p.exists() else "Create")
        ok, fb = self.permit(f"{verb} · {short_path(str(p))}", content,
                             "write", "Yes, and don't ask again for files this session")
        if not ok:
            return self.denied(fb)
        p.parent.mkdir(parents=True, exist_ok=True)
        with open(p, "a" if append else "w", encoding="utf-8") as f:
            f.write(content)
        tool_line(verb, f"{short_path(str(p))}  ({len(content.splitlines())} lines)")
        return f"OK, wrote {len(content)} chars to {p}"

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
        entry = by_lower.get(t.lower().removesuffix(".desktop").removesuffix(".lnk"))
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
        if action in ("write", "pwm", "blink"):
            ok, fb = self.permit("GPIO", desc, "gpio", "Yes, and don't ask again for GPIO this session")
            if not ok:
                return self.denied(fb)
        res = gpio_tool(action, pin, value, pull or "down")
        tool_line("GPIO", res)
        return res

    # -- slash commands --
    def pick_model(self):
        ids = []
        try:
            with Thinking("Fetching models"):
                ids = sorted(m.id.removeprefix("models/") for m in self.client.models.list())
        except Exception as e:
            tool_out(f"could not fetch model list: {str(e)[:120]}", style=AMBER)
        skip = ("whisper", "tts", "guard", "playai", "orpheus", "embed", "distil", "image", "audio", "moderation")
        ids = [i for i in ids if not any(s in i.lower() for s in skip)] or ids
        typed = "✎ type a model name…"
        opts = [typed] + ids
        c = choose(opts, title=f"Model · {self.provider}",
                   start=opts.index(self.model) if self.model in ids else (1 if ids else 0))
        if c is None:
            return
        name = text_input("model name", default=self.cfg["models"].get(self.provider, "")) if c == 0 else opts[c]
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
            g.add_column(style=PINK, no_wrap=True)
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
                tool_line("yolo ON", "actions run without asking", mark="⚡", style=AMBER)
            else:
                tool_line("yolo off", "asking before actions again")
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
            console.print(f"Unknown command /{cmd}. [{PINK}]/help[/]")


def welcome(agent):
    logo = Text("\n").join(gradient(line) for line in LOGO)
    info = Text.assemble(
        ("terminal agent ", "bold"), (f"v{VERSION}", FAINT), ("\n", ""),
        (f"{agent.provider} · ", DIM), (agent.model, VIOLET), ("\n", ""),
        (short_path(agent.cwd), FAINT),
    )
    g = Table.grid(padding=(0, 3))
    g.add_row(logo, info)
    console.print(Panel(g, box=box.ROUNDED, border_style="#5a2d82", padding=(0, 2), expand=False))
    console.print(Text("  / commands · tab complete · ctrl+c stop · ctrl+d quit", style=FAINT))
    if IS_WIN:
        console.print(Text("  windows mode: PowerShell instead of bash, no GPIO", style=FAINT))
    console.print()


def main():
    args = sys.argv[1:]
    if args and args[0] in ("-h", "--help"):
        console.print("liagent                 start the chat\n"
                      "liagent --key [name]    set an API key (default: groq), hidden input\n"
                      f"providers: {', '.join(PROVIDERS)}")
        return
    if args and args[0] == "--key":
        cfg = load_config()
        provider = args[1] if len(args) > 1 and args[1] in PROVIDERS else "groq"
        prompt_key(cfg, provider)
        return
    agent = Agent()
    welcome(agent)
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    session = PromptSession(
        history=FileHistory(str(DATA_DIR / "input_history")),
        completer=SlashCompleter(), complete_while_typing=True,
        style=PT_STYLE, bottom_toolbar=agent.toolbar,
    )
    while True:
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
    console.print(Text("liagent offline.", style=FAINT))


if __name__ == "__main__":
    main()
