#!/usr/bin/env bash
# liagent installer for a Raspberry Pi — any model (Zero … 5, 32/64-bit) on any Debian-based OS:
# Raspberry Pi OS (Bullseye+), Kali Linux, Ubuntu, DietPi… Core needs only pure-Python packages.
set -e
DIR="$(cd "$(dirname "$0")" && pwd)"

if ! python3 -c 'import sys; sys.exit(sys.version_info < (3, 8))'; then
  echo "liagent needs Python 3.8+."; exit 1
fi

echo ">> system packages for $(. /etc/os-release 2>/dev/null; echo "${PRETTY_NAME:-this system}")"
sudo apt-get update
# Only ask apt for packages this distro actually has (Kali has no python3-lgpio, etc.).
# rich/prompt-toolkit from apt save a pip download; alsa-utils + espeak-ng = voice without heavy libraries.
WANT="python3-venv python3-gpiozero python3-lgpio python3-rich python3-prompt-toolkit wireless-tools alsa-utils espeak-ng"
HAVE=""
for p in $WANT; do apt-cache show "$p" >/dev/null 2>&1 && HAVE="$HAVE $p"; done
# shellcheck disable=SC2086
sudo apt-get install -y $HAVE || echo "   some packages failed to install - continuing"

echo ">> virtual environment"
# --system-site-packages: apt's gpiozero/lgpio/rich are visible inside the venv
python3 -m venv --system-site-packages "$DIR/.venv"
"$DIR/.venv/bin/pip" install -q -r "$DIR/requirements.txt"

if ls /dev/gpiochip* >/dev/null 2>&1; then
  if ! "$DIR/.venv/bin/python" -c "import gpiozero, lgpio" 2>/dev/null; then
    echo ">> GPIO libraries (pip)"
    "$DIR/.venv/bin/pip" install -q gpiozero lgpio || echo "   GPIO libraries failed - everything else works"
  fi
  if [ ! -w /dev/gpiochip0 ]; then
    # Raspberry Pi OS does this out of the box; Kali and others don't
    echo ">> GPIO access for $USER"
    sudo groupadd -f gpio
    echo 'SUBSYSTEM=="gpio", KERNEL=="gpiochip*", GROUP="gpio", MODE="0660"' | \
      sudo tee /etc/udev/rules.d/60-liagent-gpio.rules >/dev/null
    sudo usermod -aG gpio "$USER"
    sudo udevadm control --reload-rules && sudo udevadm trigger --subsystem-match=gpio || true
    echo "   GPIO works after you log out and back in (or reboot)"
  fi
fi

ARCH="$(uname -m)"
if [ "$ARCH" = "aarch64" ] && [ "${LIAGENT_NO_PIPER:-0}" != "1" ]; then
  echo ">> nicer offline voice (64-bit only, ~100 MB; skip with LIAGENT_NO_PIPER=1)"
  "$DIR/.venv/bin/pip" install -q -r "$DIR/requirements-voice.txt" || echo "   piper failed - espeak-ng voice is used instead"
fi

if [ -f "$DIR/groq.key" ]; then
  # key shipped by pack_pi.py: store it in the config (owner-only) and delete the file
  mkdir -p "$HOME/.config/deck-agent"
  "$DIR/.venv/bin/python" - "$DIR/groq.key" "$HOME/.config/deck-agent/config.json" <<'PY'
import json, os, sys
key, path = open(sys.argv[1]).read().strip(), sys.argv[2]
try:
    cfg = json.load(open(path))
except (OSError, ValueError):
    cfg = {}
cfg.setdefault("keys", {})["groq"] = key
cfg.setdefault("provider", "groq")
with open(path, "w") as f:
    json.dump(cfg, f, indent=2)
os.chmod(path, 0o600)
PY
  rm -f "$DIR/groq.key"
  echo ">> Groq key imported"
fi

echo ">> command 'liagent'"
mkdir -p "$HOME/.local/bin"
cat > "$HOME/.local/bin/liagent" <<EOS
#!/usr/bin/env bash
# lgpio drops helper files in the working dir; keep them out of the user's folders
export LG_WD="\${XDG_RUNTIME_DIR:-/tmp}"
exec "$DIR/.venv/bin/python" "$DIR/agent.py" "\$@"
EOS
chmod +x "$HOME/.local/bin/liagent"

if ! echo "$PATH" | grep -q "$HOME/.local/bin"; then
  echo 'export PATH="$HOME/.local/bin:$PATH"' >> "$HOME/.bashrc"
  echo ">> added ~/.local/bin to PATH - open a new terminal"
fi

echo
echo "Done! Run:  liagent"
[ -f "$HOME/.config/deck-agent/config.json" ] || echo "Set your key first:  liagent --key"
echo "Test voice without a mic:  /talk $DIR/samples/en_cpu_temp.wav"
