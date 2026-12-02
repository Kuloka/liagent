<p align="center"><img src="banner.svg" alt="liagent — terminal AI agent for Raspberry Pi cyberdecks" width="100%"></p>

# liagent

Terminal AI agent for Raspberry Pi cyberdecks. Runs on **every Pi** (Zero … 5, 32/64-bit) with Raspberry Pi OS, Kali or any Debian: one Python file,
two pure-Python dependencies, ~23 MB installed, ~40 MB RAM. Also runs on Windows for testing.

**Does:** shell commands (each one behind a yes / always / no menu) · files with diffs and `/undo` · system
status · opens apps, files and URLs · GPIO · Wi-Fi · voice in and out · remembers facts about your deck ·
saves every command it runs into a cheatsheet and quizzes you on it · a web UI for your phone and a Discord bot.

**Brain:** any OpenAI-compatible provider: Groq (default, free key), Cerebras, Gemini, OpenRouter, Mistral,
OpenAI, DeepSeek, a custom URL, or Ollama offline.

## Install
- **Raspberry Pi:**
  ```bash
  wget https://github.com/Kuloka/liagent/releases/latest/download/liagent_all.deb
  sudo apt install ./liagent_all.deb && liagent --key && liagent
  ```
  Details, Kali notes and troubleshooting: **[PI.md](PI.md)**
- **Windows:** `powershell -ExecutionPolicy Bypass -File install.ps1`, then in a new terminal `liagent --key`, `liagent`

## Commands
Type `/` for the menu. Ctrl+C stops a reply, Ctrl+D quits.

| | |
|---|---|
| `/model` `/provider` `/key` | pick a model (folders + search) · switch provider and key |
| `/talk` (ctrl+space, F2) `/speak` | voice input · read replies aloud (offline) |
| `/hud` `/status` `/wifi` | live dashboard · status snapshot · scan and connect |
| `/memory` `/learn` `/undo` | remembered facts · cheatsheet and quiz · revert the last file change |
| `/theme` `/icons` `/fx` `/rain` | colors · language icons (emoji / Nerd Font / tags) · animations · screensaver |
| `/web` `/discord` | control the deck from your phone or from Discord (below) |
| `/clear` `/yolo` `/exit` | new chat · run without asking (careful) · quit |

## Remote: phone and Discord
Pure standard library, no extra packages. Same agent, same permission questions, now with buttons.

- **Web UI:** `liagent --web` (or `/web`) prints a link like `http://192.168.1.20:8765/?t=…` and a QR code.
  Scan it with a phone on the same Wi-Fi to get a plain monospace chat with a one-line status bar (cpu, temp,
  ram, net). Type `/` for the command menu, use ↑ for history, answer permission questions with `y` / `a` / `n`,
  and press Esc to stop a reply.
- **Remote commands** (web and Discord): `/status` `/models` `/model <name>` `/memory` `/learn` `/undo`
  `/yolo` `/clear`.
  The `?t=` part is a secret, so don't share the link.
- **Discord bot:** `liagent --discord` (or `/discord`). The first run asks for a bot token
  (discord.com/developers → New Application → Bot → Reset Token) and prints an invite link. Add the bot to your
  server, then DM it the 6-digit pairing code shown on the deck. After that it answers your DMs and your
  @mentions, and ignores everyone else. Say `stop` to stop a reply.
- **Both, always on:** `liagent --serve` runs both without the terminal chat, and `liagent --service` installs it
  as a systemd user service that starts at boot.
- Remote users can't type the sudo password. It's only entered on the deck.

## Notes
- Keys live in `~/.config/deck-agent/config.json` (Pi) or `%APPDATA%\deck-agent\config.json` (Windows), never in git.
- Voice input: `arecord` + Whisper on Groq (needs a Groq key). Voice output: Piper on 64-bit, `espeak-ng` otherwise.
  No mic? `/talk samples/en_cpu_temp.wav`.
- GPIO uses BCM numbering (GPIO17 = pin 11), 3.3 V. Use a 220–330 Ω resistor for LEDs.
- Offline: `curl -fsSL https://ollama.com/install.sh | sh && ollama pull qwen2.5:3b`, then `/provider` → ollama.
