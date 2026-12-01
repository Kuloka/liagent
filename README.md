<p align="center"><img src="banner.svg" alt="liagent — terminal AI agent for Raspberry Pi cyberdecks" width="100%"></p>

# liagent

Terminal AI agent for Raspberry Pi cyberdecks (also runs on Windows for testing).

**Runs on every Raspberry Pi** — Zero, Zero 2, 1, 2, 3, 4, 5, 32- or 64-bit. One Python file, two pure-Python
dependencies (`rich`, `prompt_toolkit`), nothing to compile. ~23 MB installed, ~40 MB RAM, starts in a
fraction of a second. The heavy thinking happens at the provider; voice uses tools Pi OS already has.

It can:
- **chat and explain Linux** in plain words
- **run commands**: every risky action shows a menu (yes / yes, don't ask again / no, do this instead)
- **show system status**: CPU temp, load, RAM, disk, battery, Wi-Fi, under-voltage
- **read and write files**
- **open apps, files and websites** on screen ("open the browser", "open my Downloads")
- **GPIO**: read buttons, switch/blink LEDs, PWM
- **voice**: press `ctrl+space` (or `F2`, or `/talk`), speak, press Enter. `/speak` reads replies aloud,
  offline. No mic? `/talk samples/en_cpu_temp.wav` feeds a recording instead (see [samples/](samples/))
- **learn Linux as you go**: every command it runs for you is saved with a one-line explanation.
  `/learn` shows your cheatsheet and quizzes you on it, mixed with Linux basics
- **/undo**: revert the last file it wrote or created
- **see it code**: file edits show a language badge, `+added −removed` and a colored diff; the spinner switches to
  `Editing snake.py +42 lines` while the model writes (live with providers that stream tool calls), and its clock
  keeps running for the whole turn
- **memory**: tell it lasting facts ("my LED is on GPIO17") and it remembers them across sessions; `/memory` to view or forget
- **/hud**: full-screen live dashboard — CPU and temperature graphs, RAM, disk, battery, network speed, Wi-Fi signal
- **/wifi**: scan networks and connect from a menu; the password goes to the OS, never to the AI
- **token meter** in the status bar: tokens used, context size, and the provider's per-minute limit
- **eye candy**: glitchy boot sequence, typewriter replies, `/rain` screensaver, `/theme` colors; `/fx` turns animations off

Brain: any OpenAI-compatible provider — Groq (default), Cerebras, Gemini, OpenRouter, Mistral, OpenAI,
DeepSeek, a custom URL, or Ollama for fully offline use. Switch with `/provider`; it asks for the key in the terminal.

## Install on the Pi

1. Copy the `deck-agent` folder to the Pi (USB stick, or from Windows over the network):
   ```
   scp -r deck-agent pi@<pi-ip>:~/
   ```
2. On the Pi:
   ```
   cd ~/deck-agent
   bash install.sh
   ```
3. Open a new terminal:
   ```
   liagent --key
   liagent
   ```
   Get a free key at https://console.groq.com/keys

## Install on Windows

```
powershell -ExecutionPolicy Bypass -File install.ps1
```
Then in a **new** terminal: `liagent --key`, then `liagent`.
On Windows commands run in PowerShell, apps come from the Start Menu, and there is no GPIO.

## Commands

Type `/` to get the menu.

| Command | What it does |
|---|---|
| `/model` | pick a model from a list |
| `/provider` | switch provider, enter its key, pick a model |
| `/talk` | voice input (also `ctrl+space` / `F2` on an empty prompt) |
| `/speak` | read replies aloud on/off |
| `/learn` | quiz + your command cheatsheet |
| `/undo` | revert the last file change |
| `/hud` | live system dashboard |
| `/wifi` | scan and connect to Wi-Fi |
| `/memory` | what it remembers about you |
| `/rain` | screensaver (any key exits) |
| `/fx` | animations on/off |
| `/icons` | language icons: emoji, Nerd Font logos, or plain colored tags |
| `/theme` | colors: ember, matrix, amber, ice, blood, mono, neon (live preview) |
| `/status` | system status, no AI involved |
| `/clear` | new conversation |
| `/yolo` | run actions without asking (careful) |
| `/key` | change the API key |
| `/exit` or Ctrl+D | quit |

Ctrl+C stops the agent mid-answer.

## Offline mode

```
curl -fsSL https://ollama.com/install.sh | sh
ollama pull qwen2.5:3b
```
Then `/provider` → ollama. On a Pi 5 it is slower and less smart than Groq, but needs no network.

## Notes

- The key is stored in `~/.config/deck-agent/config.json` (Pi) or `%APPDATA%\deck-agent\config.json` (Windows).
- GPIO uses BCM numbering (GPIO17 = physical pin 11). Pins are 3.3 V; use a 220–330 Ω resistor for an LED.
  Pins are reset when liagent exits.
- The agent replies in the language you write in.
- Voice input records with `arecord` and transcribes with Whisper on Groq, so it needs a Groq key
  (`liagent --key groq`) even if you chat via another provider.
- Voice output is offline: Piper (natural voice, 64-bit Pis, installed automatically on aarch64) or
  `espeak-ng` (robotic but tiny, every Pi). On Windows: Piper if installed, else the built-in Windows voice.
- `samples/` holds short test commands in English and Russian, generated with Piper TTS for this project.
- Free Groq has a tokens-per-minute limit. If you see "rate limited", wait a bit or `/clear`.
