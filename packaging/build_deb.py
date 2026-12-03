#!/usr/bin/env python3
"""Build vyxlm_all.deb from the last git commit, in pure Python (no dpkg needed — works on Windows and in CI).

    python packaging/build_deb.py [out_dir]

The package is architecture-independent: it installs agent.py into /usr/lib/vyxlm and a `vyxlm` command,
and needs nothing but python3: vyxlm uses the standard library only. No API key is ever included.
"""
import gzip
import hashlib
import lzma
import io
import re
import subprocess
import sys
import tarfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from pack import pack  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
NOW = int(time.time())

CONTROL = """Package: vyxlm
Version: {version}
Architecture: all
Maintainer: Kuloka <282323404+Kuloka@users.noreply.github.com>
Depends: python3 (>= 3.8)
Replaces: liagent
Conflicts: liagent
Provides: liagent
Recommends: alsa-utils, espeak-ng, wireless-tools, python3-gpiozero
Suggests: python3-lgpio, python3-psutil
Section: utils
Priority: optional
Homepage: https://github.com/Kuloka/vyxlm
Installed-Size: {size_kb}
Description: terminal AI agent for Raspberry Pi cyberdecks
 Chat with an AI in the terminal that runs shell commands (each behind a
 yes/no menu), edits files with diffs and undo, shows a live system HUD,
 manages Wi-Fi and GPIO, talks and listens, and teaches Linux as it goes.
 Works with any OpenAI-compatible provider (Groq, Gemini, OpenRouter,
 Ollama offline, ...). Runs on every Raspberry Pi.
"""

LAUNCHER = """#!/bin/sh
# lgpio drops helper files in the working dir; keep them out of the user's folders
export LG_WD="${XDG_RUNTIME_DIR:-/tmp}"
exec python3 /usr/lib/vyxlm/agent.py "$@"
"""

# GPIO access for the installing user. Raspberry Pi OS ships its own rules; Kali & co. don't.
POSTINST = """#!/bin/sh
set -e
if [ "$1" = "configure" ] && ls /dev/gpiochip* >/dev/null 2>&1; then
  getent group gpio >/dev/null || groupadd --system gpio
  if ! grep -rqs gpiochip /etc/udev/rules.d /lib/udev/rules.d /usr/lib/udev/rules.d; then
    echo 'SUBSYSTEM=="gpio", KERNEL=="gpiochip*", GROUP="gpio", MODE="0660"' > /etc/udev/rules.d/60-vyxlm-gpio.rules
    udevadm control --reload-rules >/dev/null 2>&1 || true
    udevadm trigger --subsystem-match=gpio >/dev/null 2>&1 || true
  fi
  if [ -n "$SUDO_USER" ] && [ "$SUDO_USER" != "root" ] && ! id -nG "$SUDO_USER" | grep -qw gpio; then
    usermod -aG gpio "$SUDO_USER" && echo "vyxlm: added $SUDO_USER to the gpio group (log in again for GPIO)"
  fi
fi
echo "vyxlm installed. Set a key:  vyxlm --key     Run:  vyxlm"
exit 0
"""

POSTRM = """#!/bin/sh
set -e
if [ "$1" = "purge" ]; then rm -f /etc/udev/rules.d/60-vyxlm-gpio.rules; fi
exit 0
"""

COPYRIGHT = """Format: https://www.debian.org/doc/packaging-manuals/copyright-format/1.0/
Upstream-Name: vyxlm
Source: https://github.com/Kuloka/vyxlm

Files: *
Copyright: Kuloka
License: MIT
"""


def git_show(path):
    return subprocess.run(["git", "show", f"HEAD:{path}"], cwd=ROOT, capture_output=True, check=True).stdout


def tar_xz(entries):
    """entries: list of (path, bytes|None for dir, mode). Owned by root, like a real package."""
    raw = io.BytesIO()
    with tarfile.open(fileobj=raw, mode="w", format=tarfile.GNU_FORMAT) as tar:
        for path, data, mode in entries:
            info = tarfile.TarInfo("./" + path if path else ".")
            info.uid = info.gid = 0
            info.uname = info.gname = "root"
            info.mtime = NOW
            info.mode = mode
            if data is None:
                info.type = tarfile.DIRTYPE
                tar.addfile(info)
            else:
                info.size = len(data)
                tar.addfile(info, io.BytesIO(data))
    return lzma.compress(raw.getvalue(), preset=9 | lzma.PRESET_EXTREME)  # xz: ~30% smaller than gzip


def ar_member(name, data):
    header = f"{name:<16}{NOW:<12}{0:<6}{0:<6}{100644:<8}{len(data):<10}`\n".encode()
    return header + data + (b"\n" if len(data) % 2 else b"")


def main():
    out_dir = Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / "dist"
    out_dir.mkdir(parents=True, exist_ok=True)
    agent = git_show("agent.py")
    version = re.search(rb'VERSION = "([^"]+)"', agent).group(1).decode()
    packed, raw, _ = pack(agent)  # self-extracting: about a quarter of the source
    doc = lambda name: gzip.compress(git_show(name), 9, mtime=NOW)  # noqa: E731  (Debian ships docs gzipped)
    files = {"usr/lib/vyxlm/agent.py": (packed, 0o644),
             "usr/bin/vyxlm": (LAUNCHER.encode(), 0o755),
             "usr/share/doc/vyxlm/copyright": (COPYRIGHT.encode(), 0o644),
             "usr/share/doc/vyxlm/README.md.gz": (doc("README.md"), 0o644),
             "usr/share/doc/vyxlm/DEVICES.md.gz": (doc("DEVICES.md"), 0o644)}
    # the voice samples stay out of this edition: /talk takes any .wav you record

    dirs = sorted({str(Path(p).parent).replace("\\", "/") for p in files} |
                  {"usr", "usr/lib", "usr/share", "usr/share/doc", "usr/bin"})
    dirs = sorted({d for p in dirs for d in [("/".join(p.split("/")[:i + 1])) for i in range(len(p.split("/")))]})
    data_entries = [("", None, 0o755)] + [(d, None, 0o755) for d in dirs] + \
                   [(p, d, m) for p, (d, m) in sorted(files.items())]
    size_kb = sum(len(d) for d, _ in files.values()) // 1024 + 1
    md5sums = "".join(f"{hashlib.md5(d).hexdigest()}  {p}\n" for p, (d, _) in sorted(files.items()))
    control_entries = [("", None, 0o755),
                       ("control", CONTROL.format(version=version, size_kb=size_kb).encode(), 0o644),
                       ("md5sums", md5sums.encode(), 0o644),
                       ("postinst", POSTINST.encode(), 0o755),
                       ("postrm", POSTRM.encode(), 0o755)]

    deb = b"!<arch>\n" + ar_member("debian-binary", b"2.0\n") + \
        ar_member("control.tar.xz", tar_xz(control_entries)) + ar_member("data.tar.xz", tar_xz(data_entries))
    out = out_dir / ("vyxlm-zero_all.deb" if "zero" in version else "vyxlm_all.deb")
    out.write_bytes(deb)
    print(f"{out}  v{version}  {len(deb) // 1024} KB, {size_kb} KB installed  ({len(files)} files; agent {raw // 1024} KB packed "
          f"to {len(packed) // 1024} KB)")


if __name__ == "__main__":
    main()
