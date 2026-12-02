#!/usr/bin/env node
// `npx liagent`: runs agent.py with Python 3.8+. If rich + prompt_toolkit aren't installed, the first run makes
// a private venv for them (~12 MB, once). Nothing else is downloaded.
"use strict";
const { spawnSync } = require("child_process");
const fs = require("fs");
const os = require("os");
const path = require("path");

const WIN = process.platform === "win32";
const AGENT = path.join(__dirname, "..", "agent.py");
const DATA = WIN ? process.env.LOCALAPPDATA || os.homedir()
  : process.env.XDG_DATA_HOME || path.join(os.homedir(), ".local", "share");
const VENV = path.join(DATA, "liagent", "npm-venv");
const VPY = WIN ? path.join(VENV, "Scripts", "python.exe") : path.join(VENV, "bin", "python");

const ok = (cmd, args) => spawnSync(cmd, args, { stdio: "ignore" }).status === 0;
const run = (cmd, args) => spawnSync(cmd, args, { stdio: "inherit" });
const hasDeps = (py) => ok(py[0], [...py.slice(1), "-c", "import rich, prompt_toolkit"]);

function findPython() {
  if (process.env.LIAGENT_PYTHON) return [process.env.LIAGENT_PYTHON]; // e.g. a specific python3.11
  const candidates = WIN ? [["py", "-3"], ["python"], ["python3"]] : [["python3"], ["python"]];
  return candidates.find((c) => ok(c[0], [...c.slice(1), "-c", "import sys; sys.exit(sys.version_info < (3, 8))"]));
}

function fail(msg) {
  console.error("liagent: " + msg);
  process.exit(1);
}

let py = fs.existsSync(VPY) && hasDeps([VPY]) ? [VPY] : findPython();
if (!py) fail("needs Python 3.8+ — https://www.python.org/downloads/ (Raspberry Pi: sudo apt install python3)");
if (!hasDeps(py)) {
  console.error(`liagent: first run — installing rich + prompt_toolkit into ${VENV} (~12 MB, once)…`);
  // --system-site-packages: apt's gpiozero / lgpio stay visible for GPIO on a Pi
  if (run(py[0], [...py.slice(1), "-m", "venv", "--system-site-packages", VENV]).status !== 0) {
    fail("could not create a venv. On Debian / Raspberry Pi OS: sudo apt install python3-venv, " +
      "or install the .deb: https://github.com/Kuloka/liagent#install");
  }
  const pkgs = ["rich>=13", "prompt_toolkit>=3", ...(WIN ? ["psutil"] : [])];
  if (run(VPY, ["-m", "pip", "install", "-q", "--disable-pip-version-check", ...pkgs]).status !== 0) {
    fail("pip install failed (offline?). Run it again, or install the .deb.");
  }
  py = [VPY];
}

// ctrl+c belongs to the agent (it stops a reply); keep this wrapper alive until the agent exits
process.on("SIGINT", () => {});
const r = run(py[0], [...py.slice(1), AGENT, ...process.argv.slice(2)]);
process.exit(r.status === null ? 1 : r.status);
