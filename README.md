<p align="center"><img src="banner.svg" alt="vyxlm — terminal AI agent for Raspberry Pi cyberdecks" width="100%"></p>

<p align="center">
  <a href="https://github.com/Kuloka/vyxlm/releases/latest"><img alt="release" src="https://img.shields.io/github/v/release/Kuloka/vyxlm?style=flat-square&labelColor=111111&color=e23b4e"></a>
  <a href="https://www.npmjs.com/package/vyxlm"><img alt="npm" src="https://img.shields.io/npm/v/vyxlm?style=flat-square&labelColor=111111&color=e23b4e&label=npx%20vyxlm"></a>
  <img alt="one python file" src="https://img.shields.io/badge/one%20python%20file-~240%20KB-e23b4e?style=flat-square&labelColor=111111">
  <a href="LICENSE"><img alt="MIT" src="https://img.shields.io/badge/license-MIT-e23b4e?style=flat-square&labelColor=111111"></a>
  <a href="https://github.com/Kuloka/vyxlm/stargazers"><img alt="stars" src="https://img.shields.io/github/stars/Kuloka/vyxlm?style=flat-square&labelColor=111111&color=e23b4e"></a>
</p>

# vyxlm

<p align="center"><img src="boot.gif" alt="vyxlm starting: the pixels of the logo fly in while the provider, memory and reflexes load" width="576"></p>

<p align="center"><sub>The real boot screen: the logo lands while vyxlm checks the provider and loads memory and reflexes. Any key skips it, <code>/fx</code> turns it off.</sub></p>

If vyxlm is useful on your deck, a star helps other deck builders find it.

Terminal AI agent for Raspberry Pi cyberdecks. Runs on **every Pi** (Zero … 5, 32/64-bit) with Raspberry Pi OS, Kali or any Debian: one Python file,
two pure-Python dependencies (~12 MB with theirs). Also runs on Windows for testing.

> **Zero-dependency edition:** the same agent with its own terminal UI on the standard library, packed into one
> self-extracting file like an SFX archive: **~80 KB installed**. Get it as `vyxlm-zero_all.deb` from the releases, `npx vyxlm@zero`, or the
> [`zero-deps`](https://github.com/Kuloka/vyxlm/tree/zero-deps) branch.

**Does:** shell commands (each one behind a yes / always / no menu) · files with diffs and `/undo` · system
status · opens apps, files and URLs · searches and reads the web · GPIO · Wi-Fi · voice in and out · remembers
facts about your deck · **teaches itself skills and learns from its mistakes** · saves every command it runs into a
cheatsheet and quizzes you on it · a web UI for your phone and a Discord bot.

**Brain:** any OpenAI-compatible provider: Groq (default, free key), Cerebras, Gemini, OpenRouter, Pollinations, CoArena, NVIDIA NIM, Hugging Face, Z.ai (GLM), Requesty, Mistral,
OpenAI, DeepSeek, a [FreeLLMAPI](https://github.com/tashfeenahmed/freellmapi) router, a custom URL, or Ollama offline.
**Fallback:** when a provider hits its rate limit, runs out of quota, fails or the network drops, vyxlm retries the same request with the next provider you have a key for (or local Ollama when offline) and goes back to the main one a minute later. `/fallback` turns it off.

## Install
- **Raspberry Pi:**
  ```bash
  wget https://github.com/Kuloka/vyxlm/releases/latest/download/vyxlm_all.deb
  sudo apt install ./vyxlm_all.deb && vyxlm --key && vyxlm
  ```
  Details, Kali notes and troubleshooting: **[PI.md](PI.md)**
- **Anywhere with Node.js and Python 3.8+:** `npx vyxlm` (the first run puts its two Python libraries in a private venv)
- **Windows:** `powershell -ExecutionPolicy Bypass -File install.ps1`, then in a new terminal `vyxlm --key`, `vyxlm`

## Commands
Type `/` for the menu. Ctrl+C stops a reply, Ctrl+D quits.

| | |
|---|---|
| `/model` `/provider` `/key` | pick a model (folders + search) · switch provider and key |
| `/talk` (ctrl+space, F2) `/speak` | voice input · read replies aloud (offline) |
| `/hud` `/status` `/wifi` | live dashboard · status snapshot · scan and connect |
| `/memory` `/skills` `/learn` | remembered facts · skills and lessons it taught itself · cheatsheet and quiz |
| `/undo` | undo the last file change *or shell command* |
| `/reflexes` `/mesh` `/wiring` | if-then rules · your other decks · photo check before GPIO (below) |
| `/devices` | calculators, Arduino / ESP32, LoRa, SMS, MQTT can ask the deck ([DEVICES.md](DEVICES.md)) |
| `/theme` `/icons` `/fx` `/rain` | colors (default `mono`) · language icons (emoji / Nerd Font / tags) · animations · screensaver |
| `/web` `/discord` | control the deck from your phone or from Discord (below) |
| `/clear` `/yolo` `/exit` | new chat · run without asking (careful) · quit |

## What makes it different
- **It teaches itself.** When a task takes several steps and works ("connect to the hidden Wi-Fi", "set up the
  fan on GPIO14"), it saves the recipe as a *skill*. Next time you ask anything close, the recipe is already in
  front of it, so it does the job in one go instead of figuring it out again. When something fails and it finds
  the fix (`vcgencmd` missing on Kali → read `/sys/class/thermal`), it saves a *lesson* and doesn't repeat the
  mistake. All of it stays on the deck as plain JSON: no extra model calls, no embeddings. `/skills` shows and
  edits what it learned.
- **Looks things up.** An error it doesn't know, or something newer than the model: it searches the web
  (DuckDuckGo, no key) and reads the pages.
- **Undo for shell commands.** Before a command that changes things (`apt`, `rm`, `mv`, `systemctl`, `>` …) it
  copies the files the command names (up to 50 MB) and notes installed packages and service states. `/undo`
  puts them back: files from the copies, packages with `apt-get`, services with `systemctl`.
- **Reflexes.** Say "if the CPU goes over 75 °C, tell me on Discord" or "when the button on GPIO27 is pressed,
  say the time". The model turns it into a rule once. After that a small local loop checks it, with no model
  calls and no internet. Triggers: temperature, CPU, battery, disk, a GPIO button, Wi-Fi lost or back, a daily
  time, every N minutes. Actions: notify (terminal, web, Discord DM), speak, shell, GPIO, or a request to the agent.
- **Your phone is the deck's camera.** "Look at my breadboard": the web UI shows a *take photo* button (or the
  bot asks for a photo in Discord), and the model sees it. A Pi camera works too (`rpicam-still`). You need a
  model that can see images, e.g. `meta-llama/llama-4-scout-17b-16e-instruct` on Groq or any Gemini.
- **Wiring check before GPIO.** Before it first drives a pin, it asks for a photo of the breadboard and checks the
  LED polarity, the resistor and the GND wire. If the wiring is wrong it won't switch the pin on. `/wiring` turns
  this off.
- **Ask from anything.** A modded calculator, an Arduino with an LCD, an ESP32, a LoRa radio a few km away, a
  push-button phone over SMS, Home Assistant over MQTT. The answer is fitted to the device's screen: short plain
  text, wrapped, transliterated to Latin if needed. Wiring and sketches: [DEVICES.md](DEVICES.md).
- **Deck mesh.** Decks with the same key (`/mesh`) find each other on the network, and you can say "ask the
  garage deck how hot it is". A deck answers others with read-only tools only, unless you turn on trust.

## Remote: phone and Discord
Pure standard library, no extra packages. Same agent, same permission questions, now with buttons.

- **Web UI:** `vyxlm --web` (or `/web`) prints a link like `http://192.168.1.20:8765/?t=…` and a QR code.
  Scan it with a phone on the same Wi-Fi to get a plain monospace chat with a one-line status bar (cpu, temp,
  ram, net). Type `/` for the command menu, use ↑ for history, answer permission questions with `y` / `a` / `n`,
  and press Esc to stop a reply. The `?t=` part is a secret, so don't share the link.
- **Remote commands** (web and Discord): `/status` `/models` `/model <name>` `/memory` `/skills` `/learn` `/undo`
  `/yolo` `/reflexes` `/clear`.
- **Discord bot:** `vyxlm --discord` (or `/discord`). The first run asks for a bot token
  (discord.com/developers → New Application → Bot → Reset Token) and prints an invite link. Add the bot to your
  server, then DM it the 6-digit pairing code shown on the deck. After that it answers your DMs and your
  @mentions, and ignores everyone else. Say `stop` to stop a reply.
- **Both, always on:** `vyxlm --serve` runs both without the terminal chat, and `vyxlm --service` installs it
  as a systemd user service that starts at boot.
- Remote users can't type the sudo password. It's only entered on the deck.

## How far away does it work?
| Way | Range | What you need |
|---|---|---|
| Web UI over Wi-Fi | your home network: ~20–50 m indoors, up to ~100 m outside | nothing extra |
| Discord | anywhere both have internet | the deck online (home Wi-Fi, phone hotspot or a USB LTE modem) |
| Web UI over [Tailscale](https://tailscale.com) | anywhere both have internet | Tailscale on the deck and the phone (free): `curl -fsSL https://tailscale.com/install.sh \| sh && sudo tailscale up`, then open `http://<deck's 100.x address>:8765/?t=…` |
| LoRa radio (RYLR998) | 1–5 km in town, more in line of sight, **no internet** | two modules, see [DEVICES.md](DEVICES.md) |
| SMS via a GSM modem | anywhere with mobile coverage | a SIM800L / LTE stick on the deck |
| Deck mesh across places | anywhere, over Tailscale | `/mesh` → *Add a deck by address* with the 100.x address (broadcast discovery only works on one network) |

A few km from home, take Discord or Tailscale. The deck needs internet where it is: home Wi-Fi if it stays
home, or your phone's hotspot if you carry it. Don't open the web UI port on your router: it's plain HTTP.
Tailscale encrypts the connection for you.

## Notes
- Keys live in `~/.config/deck-agent/config.json` (Pi) or `%APPDATA%\deck-agent\config.json` (Windows), never in git.
- Voice input: `arecord` + Whisper on Groq (needs a Groq key). Voice output: Piper on 64-bit, `espeak-ng` otherwise.
  No mic? `/talk samples/en_cpu_temp.wav`.
- GPIO uses BCM numbering (GPIO17 = pin 11), 3.3 V. Use a 220–330 Ω resistor for LEDs.
- Offline: `curl -fsSL https://ollama.com/install.sh | sh && ollama pull qwen2.5:3b`, then `/provider` → ollama.
