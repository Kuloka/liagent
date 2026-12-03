#!/usr/bin/env node
// `npx vyxlm`: runs agent.py with Python 3.8+. vyxlm uses the Python standard library only, so there is
// nothing to install.
"use strict";
const { spawnSync } = require("child_process");
const path = require("path");

const WIN = process.platform === "win32";
const fs = require("fs");
// the packed build (packaging/pack.py, ~70 KB) when published, the source in a git checkout
const PACKED = path.join(__dirname, "..", "dist", "vyxlm.py");
const AGENT = fs.existsSync(PACKED) ? PACKED : path.join(__dirname, "..", "agent.py");
const ok = (cmd, args) => spawnSync(cmd, args, { stdio: "ignore" }).status === 0;

function findPython() {
  if (process.env.VYXLM_PYTHON) return [process.env.VYXLM_PYTHON]; // e.g. a specific python3.11
  const candidates = WIN ? [["py", "-3"], ["python"], ["python3"]] : [["python3"], ["python"]];
  return candidates.find((c) => ok(c[0], [...c.slice(1), "-c", "import sys; sys.exit(sys.version_info < (3, 8))"]));
}

const py = findPython();
if (!py) {
  console.error("vyxlm: needs Python 3.8+ — https://www.python.org/downloads/ (Raspberry Pi: sudo apt install python3)");
  process.exit(1);
}
// ctrl+c belongs to the agent (it stops a reply); keep this wrapper alive until the agent exits
process.on("SIGINT", () => {});
const r = spawnSync(py[0], [...py.slice(1), AGENT, ...process.argv.slice(2)], { stdio: "inherit" });
process.exit(r.status === null ? 1 : r.status);
