#!/usr/bin/env bash
# liagent installer for Raspberry Pi OS — any Pi (Zero/1/2/3/4/5, 32- or 64-bit), Bullseye or newer.
# Core needs only pure-Python packages; nothing has to be compiled.
set -e
DIR="$(cd "$(dirname "$0")" && pwd)"

if ! python3 -c 'import sys; sys.exit(sys.version_info < (3, 8))'; then
  echo "liagent needs Python 3.8+ (Raspberry Pi OS Bullseye or newer)."; exit 1
fi

echo ">> system packages"
sudo apt-get update
# python3-rich / prompt-toolkit from apt save a pip download on slow Pis;
# alsa-utils (arecord/aplay) + espeak-ng = voice without any heavy libraries.
sudo apt-get install -y python3-venv python3-gpiozero python3-lgpio python3-rich python3-prompt-toolkit \
  wireless-tools alsa-utils espeak-ng || \
sudo apt-get install -y python3-venv python3-gpiozero alsa-utils espeak-ng || true

echo ">> virtual environment"
# --system-site-packages: apt's gpiozero/lgpio/rich are visible inside the venv
python3 -m venv --system-site-packages "$DIR/.venv"
"$DIR/.venv/bin/pip" install -q -r "$DIR/requirements.txt"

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
