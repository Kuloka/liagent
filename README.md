<p align="center"><img src="banner.svg" alt="liagent — terminal AI agent for Raspberry Pi cyberdecks" width="100%"></p>

# liagent

Terminal AI agent for Raspberry Pi cyberdecks. Runs on **every Pi** (Zero … 5, 32/64-bit) with Raspberry Pi OS, Kali or any Debian: one Python file,
two pure-Python dependencies, ~23 MB installed, ~40 MB RAM. Also runs on Windows for testing.

**Does:** shell commands (each one behind a yes / always / no menu) · files with diffs and `/undo` · system
status · opens apps, files and URLs · GPIO · Wi-Fi · voice in and out · remembers facts about your deck ·
saves every command it runs into a cheatsheet and quizzes you on it.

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
| `/clear` `/yolo` `/exit` | new chat · run without asking (careful) · quit |

## Notes
- Keys live in `~/.config/deck-agent/config.json` (Pi) or `%APPDATA%\deck-agent\config.json` (Windows), never in git.
- Voice input: `arecord` + Whisper on Groq (needs a Groq key). Voice output: Piper on 64-bit, `espeak-ng` otherwise.
  No mic? `/talk samples/en_cpu_temp.wav`.
- GPIO uses BCM numbering (GPIO17 = pin 11), 3.3 V. Use a 220–330 Ω resistor for LEDs.
- Offline: `curl -fsSL https://ollama.com/install.sh | sh && ollama pull qwen2.5:3b`, then `/provider` → ollama.
