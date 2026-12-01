#!/usr/bin/env bash
# liagent installer for Raspberry Pi OS (Bookworm or newer)
set -e
DIR="$(cd "$(dirname "$0")" && pwd)"

echo ">> system packages (venv, GPIO)"
sudo apt-get update
sudo apt-get install -y python3-venv python3-gpiozero python3-lgpio wireless-tools libportaudio2 || true

echo ">> virtual environment"
# --system-site-packages: so gpiozero/lgpio from apt are visible inside the venv
python3 -m venv --system-site-packages "$DIR/.venv"
"$DIR/.venv/bin/pip" install --upgrade pip -q
"$DIR/.venv/bin/pip" install -r "$DIR/requirements.txt" -q

echo ">> voice (optional)"
"$DIR/.venv/bin/pip" install -r "$DIR/requirements-voice.txt" -q || echo "   voice packages failed - everything else works"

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
echo "Done! Set your key:  liagent --key"
echo "Run:                 liagent"
echo "Offline mode (optional):"
echo "  curl -fsSL https://ollama.com/install.sh | sh && ollama pull qwen2.5:3b"
echo "  then inside liagent: /provider -> ollama"
