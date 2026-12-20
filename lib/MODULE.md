# lib/ - the claude-company CLI runtime

Zero-dependency Node (>= 16, stdlib only) plus python3/bash helpers that back the
`claude-company` CLI. This directory is packed into the npm tarball; it is
machinery, not `company/` canon (the dual-nature rule does not apply here).

## Files

| File | Role |
|---|---|
| `install-tui.js` | The `install` subcommand: interactive TUI + plain driver. A front end over `install.sh` (the engine). Exports `run`, `helpText`, and `_shared` (preflight `PROBES`, `validateTarget`, `expandUser`, exit codes) reused by `update.js`. |
| `update.js` | The `update` subcommand driver: a self-update currency check, then preflight + target validation (reused from `install-tui._shared`) + win32 guard + flag parsing, then execs `../update.sh`. Owns the CLI contract (flags, exit codes, report framing); the engine owns file dispositions. |
| `manifest.py` | python3 3.8 stdlib. Single sha256 hashing / manifest read-write authority. Shared by `install.sh` (emit `company/state/install-manifest.json`) and `update.sh` (read baseline, rebuild post-apply). No timestamp or env-varying field - the manifest must be byte-identical across two installs (the bin-vs-bare parity tripwire). |
| `payload_paths.sh` | bash 3.2. `cc_overwrite_relpaths <SRC_ROOT> [HARNESSES]` prints the project-relative paths of the overwrite set - exactly what `install.sh` copies in place. The single enumeration both install emission and update planning consume, so they can never drift. `HARNESSES` defaults to `claude`; the `.opencode/` tree joins the set only when opencode is selected, so the manifest describes what was actually installed. |
| `merge-models.py` | Migrates per-harness routing, stages profiles for install and update, and syncs Claude Code frontmatter during render. |
| `render-codex.js` | Generates Codex profiles and skills from the shared prompts and `company/models/codex.json`. |
| `render-opencode.js` | node, no dependencies. Generates `.opencode/` from `.claude/` (FR-HA-02, FR-HA-03). `--check` is the drift gate. NEVER writes to `.claude/` - that one-way direction is what makes the Claude side impossible to regress through this path, and `tests/harness/test_render.mjs` asserts it by fingerprinting `.claude/` around a render. |

## Contracts that must not drift

- `payload_paths.sh` must list exactly the files `install.sh` copies via
  `copy_overwrite` / `copy_tree_overwrite`. A file listed here but not copied by
  install would be "restored" by update into a tree install never placed; a file
  copied by install but missing here would fall outside provenance. The
  `update --check` after a fresh install asserting all-`unchanged` is the tripwire.
- The manifest is deterministic: `json.dumps(obj, indent=2, sort_keys=True) + "\n"`,
  no timestamp. A `generated_at` field breaks the parity suite.
- `update` never forks install's preflight/target logic - it imports `_shared`.
- Self-update FAILS OPEN, always. Before touching the project, `update` makes one
  optional HTTPS GET to `<CC_REGISTRY_URL || registry.npmjs.org>/claude-company/latest`
  (timeout `CC_REGISTRY_TIMEOUT_MS || 2000`ms); a strictly-newer version hands off
  once via `npx -y claude-company@<latest> update <args>` with `CC_SELFUPDATE_DONE=1`
  set, and the child's exit code is returned verbatim. Any failure - offline,
  timeout, bad JSON, npx absent, spawn error - prints one WARN line and proceeds
  with the current CLI; the check never adds a new nonzero exit of its own. The
  driver never runs `npm install -g` (guidance line only when npx is absent).
  `--no-self-update` skips the whole step, network included; `--check` resolves
  and reports staleness but never re-execs; `CC_SELFUPDATE_DONE` makes the handed-off
  child skip re-checking. Version compare mirrors `manifest.py` `_vercmp`.
- Test seams (never touch the live registry): `CC_LATEST_VERSION` (bypasses the
  network, is the resolved answer), `CC_REGISTRY_URL`, `CC_REGISTRY_TIMEOUT_MS`,
  `CC_SELFUPDATE_DONE`. Node stdlib only (`https`, `child_process`, `fs`).

## Changelog

- Added `update.js`, `manifest.py`, `payload_paths.sh`; exported `_shared` from
  `install-tui.js` for the `update` subcommand (workstream cli-update).
- 2026-08-23 (#133): added `render-opencode.js`; `cc_overwrite_relpaths` gained
  an optional `HARNESSES` argument. The default stays `claude`, so an existing
  scripted install produces byte-for-byte the tree it produced before opencode
  support existed.
- 2026-08-24 (harness-e2e): `renderConfig()` now emits `subagent_depth: 2` -
  opencode's default of 1 strips the task tool from lead sessions, so a
  tech-lead could never dispatch its crew. `payload_paths.sh` gained
  `wire_background_subagents_env` (shared by install and update so they cannot
  drift): shell-profile export plus, best-effort, launchctl setenv for
  GUI-spawned macOS processes and the Windows user environment via PowerShell
  interop under WSL. install's `--no-background-subagents-env` opts out. The
  flag must be in the process env before opencode starts: verified live that
  project config and plugins cannot enable it after launch.
