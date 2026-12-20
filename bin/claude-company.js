#!/usr/bin/env node
"use strict";

// claude-company - the npm-native CLI entry point.
//
//   npm install -g claude-company   ->   claude-company install .
//   npx claude-company install .
//
// This wrapper owns the subcommand parse (install / help / --version) and hands
// the `install` subcommand off to the Node installer TUI in lib/. The installer
// itself is zero-dependency Node; no Python is needed to launch it (python3 is
// probed inside the installer's preflight, since the enforcement hooks need it).

// Runtime Node floor. `engines` only warns at install time (npm EBADENGINE is
// non-fatal), so enforce >= 16 here where stdlib features we rely on exist.
const MIN_NODE_MAJOR = 16;
const nodeMajor = parseInt(process.versions.node.split(".")[0], 10);
if (nodeMajor < MIN_NODE_MAJOR) {
  process.stderr.write(
    "claude-company requires Node " + MIN_NODE_MAJOR + " or newer (found " +
    process.versions.node + "). Please upgrade Node and try again.\n");
  process.exit(1);
}

const path = require("path");

const ROOT = path.join(__dirname, "..");
const PKG = require(path.join(ROOT, "package.json"));

// --- minimal styling (bold + brand purple), with a dumb-terminal fallback ---

const COLOR = process.env.NO_COLOR === undefined && process.stdout.isTTY === true;

const PURPLE = "\x1b[38;2;139;92;246m";
const BOLD = "\x1b[1m";
const RESET = "\x1b[0m";

function brand(text) {
  return COLOR ? BOLD + PURPLE + text + RESET : text;
}
function bold(text) {
  return COLOR ? BOLD + text + RESET : text;
}

// --- help / version ---------------------------------------------------------

function helpText() {
  return [
    brand("claude-company") + " - " + PKG.description,
    "",
    bold("Usage"),
    "  claude-company install [target] [flags...]   install into a project",
    "  claude-company update [target] [flags...]    refresh an installed project",
    "  claude-company render [target] [--harness=LIST] [--check]   sync profiles and skills",
    "  claude-company --version                      print the version",
    "  claude-company --help                         show this help",
    "",
    bold("Examples"),
    "  # installed globally (npm install -g claude-company):",
    "  claude-company install .",
    "  claude-company install ~/my-project --yes --no-detect-gates",
    "",
    "  # without installing, via npx:",
    "  npx claude-company install .",
    "",
    "The install subcommand forwards all flags to the bundled installer:",
    "  --target DIR, -y/--yes, --plain, --no-color,",
    "  --detect-gates/--no-detect-gates, --orientation/--no-orientation,",
    "  --harness=claude,codex,opencode, --no-background-subagents-env",
    "",
    "The update subcommand forwards: --check, --force, --override, --no-self-update,",
    "  --target DIR, -y/--yes, --plain, --no-color",
    "",
    "Docs: docs/getting-started.md",
  ].join("\n");
}

// --- entry ------------------------------------------------------------------

async function main(argv) {
  const args = argv.slice(2);

  if (args.length === 0) {
    process.stdout.write(helpText() + "\n");
    return 0;
  }

  const first = args[0];

  if (first === "--version" || first === "-v") {
    process.stdout.write(PKG.version + "\n");
    return 0;
  }
  if (first === "--help" || first === "-h" || first === "help") {
    process.stdout.write(helpText() + "\n");
    return 0;
  }
  if (first === "install") {
    // Native Windows cannot run the company: the installer engine is bash and
    // the enforcement hooks run as python3 commands wired through a POSIX
    // shell. WSL works fully; say so instead of failing with a raw error.
    if (process.platform === "win32") {
      process.stderr.write([
        bold("claude-company does not support native Windows yet."),
        "",
        "The installer and the enforcement hooks need a POSIX environment",
        "(bash, python3). It works on macOS, Linux, and Windows via WSL:",
        "",
        "  1. Install WSL:  wsl --install   (then restart the terminal)",
        "  2. Inside WSL:   npx claude-company install /path/to/your/project",
        "",
        "Track native Windows support: " + (PKG.bugs && PKG.bugs.url ? PKG.bugs.url : PKG.homepage),
        "",
      ].join("\n"));
      return 2;
    }
    const installer = require(path.join(ROOT, "lib", "install-tui.js"));
    return await installer.run(args.slice(1));
  }
  if (first === "update") {
    // Same native-Windows story as install: the update engine is bash and the
    // enforcement hooks run as python3 through a POSIX shell. WSL works fully.
    if (process.platform === "win32") {
      process.stderr.write([
        bold("claude-company does not support native Windows yet."),
        "",
        "The updater and the enforcement hooks need a POSIX environment",
        "(bash, python3). It works on macOS, Linux, and Windows via WSL:",
        "",
        "  1. Install WSL:  wsl --install   (then restart the terminal)",
        "  2. Inside WSL:   npx claude-company update /path/to/your/project",
        "",
        "Track native Windows support: " + (PKG.bugs && PKG.bugs.url ? PKG.bugs.url : PKG.homepage),
        "",
      ].join("\n"));
      return 2;
    }
    const updater = require(path.join(ROOT, "lib", "update.js"));
    return await updater.run(args.slice(1));
  }

  if (first === "render") {
    const fs = require("fs");
    const rest = args.slice(1);
    const target = path.resolve(rest.find((a) => !a.startsWith("-")) || ".");
    const check = rest.includes("--check");
    const flag = rest.find((a) => a.startsWith("--harness="));
    const installed = (name) => fs.existsSync(path.join(target, name));
    const markers = {
      claude: ".claude/agents",
      codex: ".codex/company.py",
      opencode: ".opencode/plugin/company-harness.js",
    };
    const selected = flag ? flag.slice("--harness=".length).split(",")
      : Object.keys(markers).filter((name) => installed(markers[name]));
    if (!selected.length) throw new Error("No installed company harness in " + target);
    for (const name of selected) {
      if (!Object.prototype.hasOwnProperty.call(markers, name) || !installed(markers[name])) {
        throw new Error("Unknown or uninstalled harness: " + name);
      }
      if (!installed("company/models/" + name + ".json")) {
        throw new Error("Missing model settings for " + name + ". Run claude-company update first.");
      }
    }
    let code = 0;
    for (const name of new Set(selected)) {
      if (name === "claude") {
        const sync = [path.join(ROOT, "lib/merge-models.py"), "--claude", target];
        if (check) sync.push("--check");
        const result = require("child_process").spawnSync("python3", sync, { stdio: "inherit" });
        if (result.error) throw result.error;
        if (result.status !== 0) code = 1;
      } else if (name === "codex") {
        if (require("../lib/render-codex").render(target, check)) code = 1;
      } else {
        const argv = ["--root", target];
        if (check) argv.push("--check");
        if (require("../lib/render-opencode").main(argv)) code = 1;
      }
      if (code && !check) return code;
    }
    return code;
  }

  // Unknown subcommand.
  process.stderr.write(bold("claude-company: unknown command '" + first + "'") + "\n\n");
  process.stderr.write(helpText() + "\n");
  return 1;
}

main(process.argv)
  .then((code) => {
    process.exitCode = code;
  })
  .catch((err) => {
    process.stderr.write(
      bold("claude-company: unexpected error: ") + (err && err.message) + "\n"
    );
    process.exitCode = 1;
  });
