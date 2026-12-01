# liagent on a Raspberry Pi

Any Pi (Zero … 5) with a Debian-based OS: **Raspberry Pi OS** (Bullseye+), **Kali Linux**, Ubuntu, DietPi.
Needs internet. Kali differences are marked **Kali**.

## 1. Build the bundle (on your PC)
```
python pack_pi.py
```
Creates `../liagent-pi.tar.gz`: the committed code plus your Groq key (`groq.key`).
**It contains your key, so don't share it.** The key is never committed to git.

## 2. Copy it to the Pi
Find the Pi's IP with `hostname -I` (on the Pi), then from your PC:
```
scp ../liagent-pi.tar.gz <user>@<pi-ip>:~
```
No SSH? Pi OS: `sudo raspi-config` → Interface Options → SSH. **Kali:** `sudo systemctl enable --now ssh`
(default user `kali`). Or copy the file over USB.

## 3. Install (on the Pi)
```bash
tar -xzf ~/liagent-pi.tar.gz -C ~ && bash ~/liagent/install.sh
```
Takes ~2 min on a Pi 5 and 10–20 min on a Zero. The key is imported automatically (`Groq key imported`)
and `groq.key` is deleted. Without a bundled key, run `liagent --key` afterwards.

**Kali:** the installer asks for your sudo password, installs the GPIO libraries with pip, and sets up GPIO
access. **Log out and back in once** for GPIO to work. Inside liagent, the first command that needs `sudo`
asks for the password in a hidden field. It stays in memory for that session only and never reaches the AI.

## 4. Run
```bash
source ~/.bashrc
liagent
```

## First checks
| Command | Expect |
|---|---|
| `/status` | temperature, power, Wi-Fi |
| `/hud` | live dashboard (any key exits) |
| `/talk ~/liagent/samples/en_cpu_temp.wav` | voice input without a mic |
| `/speak`, then ask anything | spoken reply (HDMI or 3.5 mm audio) |
| `/wifi` | list of networks |
| "blink the LED on GPIO17" | LED + 220–330 Ω resistor between pin 11 and GND |

## Troubleshooting
| Problem | Fix |
|---|---|
| `liagent: command not found` | open a new terminal or `source ~/.bashrc` |
| `Invalid API key` | `liagent --key` |
| No sound | Pi OS: `sudo raspi-config` → System Options → Audio. **Kali:** `alsamixer` (F6 picks the card) |
| Mic silent | `arecord -l` — is the USB mic listed? |
| GPIO: permission denied | log out and back in (the installer added you to the `gpio` group) |
| `/wifi`: nmcli not found | older Pi OS: `sudo raspi-config` → System Options → Wireless LAN |
| No temperature in `/status` on Kali | normal if `vcgencmd` is missing; `/hud` reads it from the kernel |
| Slow on a Zero | `/fx` turns animations off |

## Update
Rebuild with `python pack_pi.py`, copy it again, repeat step 3. Settings, memory and the cheatsheet are kept.

## Start on boot (deck screen only)
```bash
echo '[ -z "$SSH_TTY" ] && liagent' >> ~/.bashrc
```
Starts liagent in the deck's terminal, but not when you log in over SSH.
