# liagent on a Raspberry Pi

Any Pi (Zero … 5) with a Debian-based OS: **Raspberry Pi OS** (Bookworm), **Kali Linux**, Ubuntu, DietPi.
Needs internet. Kali differences are marked **Kali**.

## Install (on the Pi)
```bash
wget https://github.com/Kuloka/liagent/releases/latest/download/liagent_all.deb
sudo apt install ./liagent_all.deb
liagent --key
liagent
```
`liagent --key` shows the providers: pick one and paste its key (Groq is free: https://console.groq.com/keys), or pick Ollama to run offline. Over SSH, just paste it.

**Kali:** the package sets up GPIO access and adds you to the `gpio` group. **Log in again once** for GPIO.
Inside liagent, the first command that needs `sudo` asks for your password in a hidden field. It stays in
memory for that session only and never reaches the AI.

## Update
Run the same `wget` and `sudo apt install ./liagent_all.deb`. Settings, keys, memory and the cheatsheet are kept.
Remove with `sudo apt remove liagent`.

## First checks
| Command | Expect |
|---|---|
| `/status` | temperature, power, Wi-Fi |
| `/hud` | live dashboard (any key exits) |
| `/talk /usr/lib/liagent/samples/en_cpu_temp.wav` | voice input without a mic |
| `/speak`, then ask anything | spoken reply (HDMI or 3.5 mm audio) |
| `/wifi` | list of networks |
| "blink the LED on GPIO17" | LED + 220–330 Ω resistor between pin 11 and GND |

## Troubleshooting
| Problem | Fix |
|---|---|
| `Invalid API key` | `liagent --key` |
| No sound | Pi OS: `sudo raspi-config` → System Options → Audio. **Kali:** `alsamixer` (F6 picks the card) |
| Mic silent | `arecord -l` — is the USB mic listed? |
| GPIO: permission denied | log in again (you were added to the `gpio` group) |
| GPIO: gpiozero not installed | `sudo apt install python3-gpiozero python3-lgpio` |
| `/wifi`: nmcli not found | older Pi OS: `sudo raspi-config` → System Options → Wireless LAN |
| No temperature in `/status` on Kali | normal if `vcgencmd` is missing; `/hud` reads it from the kernel |
| Slow on a Zero | `/fx` turns animations off |
| `apt` can't satisfy `python3-rich` (old Bullseye) | use the manual install below |

## Start on boot (deck screen only)
```bash
echo '[ -z "$SSH_TTY" ] && liagent' >> ~/.bashrc
```
Starts liagent in the deck's terminal, but not when you log in over SSH.

## Manual install (offline, old Bullseye, or with the natural Piper voice)
On your PC: `python pack_pi.py` builds `../liagent-pi.tar.gz` (code + your Groq key; **don't share it**).
Copy it to the Pi (`scp ../liagent-pi.tar.gz <user>@<pi-ip>:~` or USB), then on the Pi:
```bash
tar -xzf ~/liagent-pi.tar.gz -C ~ && bash ~/liagent/install.sh
```
The installer imports the key, creates its own Python environment, and on 64-bit Pis adds the Piper voice.
