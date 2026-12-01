#!/usr/bin/env python3
"""Build liagent-pi.tar.gz for a Raspberry Pi: every committed file (from git, so LF line endings)
plus your Groq key as groq.key. install.sh imports the key and deletes that file.

    python pack_pi.py            -> ../liagent-pi.tar.gz
    python pack_pi.py out.tgz

The archive contains your key: copy it to your Pi, don't share it. The key is never committed.
"""
import io
import json
import os
import subprocess
import sys
import tarfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent


def git(*args):
    return subprocess.run(["git", *args], cwd=HERE, capture_output=True, check=True).stdout


def groq_key():
    if os.environ.get("GROQ_API_KEY"):
        return os.environ["GROQ_API_KEY"]
    base = Path(os.environ["APPDATA"]) if sys.platform == "win32" else Path.home() / ".config"
    conf = base / "deck-agent" / "config.json"
    try:
        return json.loads(conf.read_text(encoding="utf-8")).get("keys", {}).get("groq")
    except (OSError, ValueError):
        return None


def add(tar, name, data, mode):
    info = tarfile.TarInfo(f"liagent/{name}")
    info.size, info.mode, info.mtime = len(data), mode, int(time.time())
    tar.addfile(info, io.BytesIO(data))


def main():
    out = Path(sys.argv[1]) if len(sys.argv) > 1 else HERE.parent / "liagent-pi.tar.gz"
    if git("status", "--porcelain").strip():
        print("note: uncommitted changes are NOT included — the archive is built from the last commit")
    files = [f for f in git("ls-files").decode().splitlines() if f]
    key = groq_key()
    with tarfile.open(out, "w:gz") as tar:
        for f in files:
            add(tar, f, git("show", f"HEAD:{f}"), 0o755 if f.endswith((".sh", ".py")) else 0o644)
        if key:
            add(tar, "groq.key", key.encode() + b"\n", 0o600)
    print(f"{out}  ({out.stat().st_size // 1024} KB, {len(files)} files, groq key: {'yes' if key else 'NO'})")


if __name__ == "__main__":
    main()
