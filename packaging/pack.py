#!/usr/bin/env python3
"""Pack agent.py into one self-extracting file, the way an SFX archive works:

    python packaging/pack.py [agent.py] [out.py]      (default: dist/vyxlm.py)

Comments and docstrings go, the rest is xz-compressed and stored as raw bytes in a latin-1 string (no base64:
that would add a quarter). On start the file unpacks itself in memory and runs; nothing is written to disk.
The agent sees __packed__ = (packed size, unpacked size) and shows both in its boot animation.
"""
import io
import lzma
import sys
import tokenize
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

LOADER = """#!/usr/bin/env python3
# -*- coding: latin-1 -*-
# {name} {version}, packed: xz, {packed} bytes here, {size} unpacked. Source: https://github.com/Kuloka/vyxlm
import lzma
__packed__ = (0, 0)
_x = '{payload}'
_s = lzma.decompress(_x.encode('latin-1'))
__packed__ = ({packed}, len(_s))
del _x
exec(compile(_s, __file__, 'exec'))
"""


def strip(src):
    """Drop comments and shrink docstrings to "" (keeps every body valid). The code itself stays byte-identical."""
    out, prev = [], tokenize.NEWLINE
    for tok in tokenize.tokenize(io.BytesIO(src).readline):
        if tok.type == tokenize.COMMENT:
            continue
        if tok.type == tokenize.STRING and prev in (tokenize.NEWLINE, tokenize.INDENT, tokenize.DEDENT, tokenize.ENCODING) \
                and tok.string.lstrip("rbuRBU")[:3] in ('"""', "'''"):
            tok = tok._replace(string='""')
        if tok.type not in (tokenize.NL, tokenize.COMMENT):
            prev = tok.type
        out.append(tok)
    code = tokenize.untokenize(out)
    return b"\n".join(line.rstrip() for line in code.splitlines()) + b"\n"


def escape(data):
    """Raw bytes → the body of a single-quoted latin-1 string literal."""
    table = {0: "\\x00", 10: "\\n", 13: "\\r", 39: "\\'", 92: "\\\\"}
    return "".join(table.get(b, chr(b)) for b in data)


def pack(src):
    import re
    code = strip(src)
    compile(code, "agent.py", "exec")  # stripped source must still be valid
    version = re.search(rb'VERSION = "([^"]+)"', src).group(1).decode()
    name = re.search(rb'NAME = "([^"]+)"', src).group(1).decode()
    blob = lzma.compress(code, preset=9 | lzma.PRESET_EXTREME)
    body = escape(blob)
    packed = 0
    for _ in range(3):  # the header holds its own size; settle the digits
        out = LOADER.format(name=name, version=version, payload=body, packed=packed, size=len(code)).encode("latin-1")
        packed = len(out)
    assert lzma.decompress(blob) == code
    return out, len(src), len(code)


def main():
    src_path = Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / "agent.py"
    out_path = Path(sys.argv[2]) if len(sys.argv) > 2 else ROOT / "dist" / "vyxlm.py"
    out, raw, code = pack(src_path.read_bytes())
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_bytes(out)
    print(f"{out_path}: {raw // 1024} KB -> {code // 1024} KB stripped -> {len(out) // 1024} KB packed "
          f"({len(out) * 100 // raw}%)")


if __name__ == "__main__":
    main()
