<p align="center"><img src="logo.svg" width="128" alt="liagent logo"></p>

# liagent

Terminal AI agent for a Raspberry Pi 5 cyberdeck (also runs on Windows for testing).

It can:
- **chat and explain Linux** in plain words
- **run commands**: every risky action shows a menu (yes / yes, don't ask again / no, do this instead)
- **show system status**: CPU temp, load, RAM, disk, battery, Wi-Fi, under-voltage
- **read and write files**
- **open apps, files and websites** on screen ("open the browser", "open my Downloads")
- **GPIO**: read buttons, switch/blink LEDs, PWM
- **voice**: press `ctrl+space` (or `F2`, or `/talk`), speak, press Enter. `/speak` reads replies aloud
  with an offline voice (Piper; English and Russian voices download on first use)
- **learn Linux as you go**: every command it runs for you is saved with a one-line explanation.
  `/learn` shows your cheatsheet and quizzes you on it, mixed with Linux basics
- **/undo**: revert the last file it wrote or created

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
- Voice input uses Whisper on Groq, so it needs a Groq key (`liagent --key groq`) even if you chat via another
  provider. Voice output is fully offline. Voice packages are optional; if they fail to install, the rest works.
- Free Groq has a tokens-per-minute limit. If you see "rate limited", wait a bit or `/clear`.
