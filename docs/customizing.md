# Customizing

Everything the company runs on is a plain file in your repo. This guide covers the changes people make most: gates, protected files, process depth, and the team itself. Edit, commit, done; no rebuild step exists.

> Unsure what a term means? The [Glossary](glossary.md) defines the company's vocabulary.

| I want to... | Edit | Section |
|---|---|---|
| Add or change a test gate | `company/gates.config` | [Gates](#add-or-change-gates) |
| Protect a file from agent edits | `company/frozen-surfaces.json` | [Protect a file](#protect-freeze-a-file) |
| Give a request more or less process | say it, or `company/METHOD.md` | [Tune process](#tune-how-much-process-a-request-gets) |
| Change a role's instructions or model | `.claude/agents/<role>.md` | [Change the team](#change-the-team) |
| Undo a founding default | `company/frozen-surfaces.json`, `CLAUDE.md` | [Founding defaults](#adjust-the-founding-defaults) |
| See or manage pinned witnesses | `python3 .claude/hooks/witness_check.py` | [The record](#work-with-the-record-witnesses-decisions-releases) |
| Record or supersede a decision | `company/adr/` | [The record](#work-with-the-record-witnesses-decisions-releases) |
| Change the release readiness bar | `company/RELEASE.md` | [The record](#work-with-the-record-witnesses-decisions-releases) |
| Change the enforcement itself | `.claude/hooks/` | [Enforcement](#change-the-enforcement-itself) |

## Add or change gates

Gates live in `company/gates.config`:

```json
{
  "gates": [
    { "name": "lint", "command": "npm run lint", "blocking": true },
    { "name": "tests", "command": "npm test", "blocking": true }
  ]
}
```

Rules that keep the ladder useful:

- Order cheap to expensive (lint before tests before build) so failures surface fast
- Every command must exit non-zero on failure, or the gate cannot block anything
- Add gates you intend to keep. There is no non-blocking mode, because a warnable gate becomes a skippable gate

To rebuild the config from your project automatically, run:

```bash
python3 .claude/hooks/gates_detect.py --write
```

It detects package scripts, pytest, Go, Cargo, and Makefiles, and only replaces placeholder entries; gates you wrote by hand are kept.

## Protect (freeze) a file

Add an entry to `company/frozen-surfaces.json`:

```json
{
  "surfaces": [
    { "pattern": "src/db/schema.*", "why": "single source of truth for data shapes", "change_via": "CR" }
  ]
}
```

Patterns match against the file path and its basename. From then on, an undeclared change to a matching project surface is blocked at commit, and the block message points the agent to the change-request process. The unrecoverable baseline (`.env`, evidence records, witnesses, accepted ADRs) is blocked mid-flight. Good candidates for `surfaces[]`: schemas, shipped migrations, payment code, generated files, and anything with exactly one legitimate writer.

`.env` files and the gate stamp are protected out of the box. Dependency lockfiles warn rather than block.

## Tune how much process a request gets

The CEO sizes each request automatically: `quick`, `feature`, `program`, or `hotfix`. The sizing rules live in `company/METHOD.md` under "Ceremony scales with the task". Two useful overrides:

- Say the class in your request ("treat this as a quick fix") and the CEO will honor it
- For a production fire, say hotfix. Hooks log instead of block, and the process catches up afterward

If features in your project keep getting more ceremony than they deserve, edit the class table in `METHOD.md`; it is canon, and the agents follow it.

## Change the team

Each role is one markdown file in `.claude/agents/`. The file's frontmatter sets the model and tool access; the body is the role's standing instructions.

- **Adjust a role**: edit its file. Keep instructions short and explain why a rule exists; agents follow reasons better than bare orders.
- **Add a role**: copy the closest existing file, rename it, and describe when it should be used in the `description` field. The CEO dispatches based on that description.
- [Configure models by harness](#model-routing) and run `claude-company render` to apply the changes.

- **Dispatch feed, not a commit gate**: `company/provenance.json` still lists verifier and builder roles so the session pin can name them. A fresh install ships it. Deleting it just empties that roster; it no longer arms a commit-blocking enforcer. An `update` never creates the file if a project lacks it.

Two roles are load-bearing; change them carefully. `tech-lead` is the only agent allowed to spawn other agents, and `developer` carries the working rules every builder inherits.

## Adjust the founding defaults

During self-onboarding the company freezes migration and schema files, wires detected gates, and records its choices for your veto. If it froze something you need fluid, remove the entry from `frozen-surfaces.json`. If it missed a convention your team cares about, add it to your project's `CLAUDE.md`; every agent reads that file first.

## Work with the record: witnesses, decisions, releases

Three surfaces the company keeps to hold its own history honest. Each is a plain file, but two of them are sealed against hand-edits on purpose.

- **Witnesses** (`company/witnesses.json`) pin every shipped fix to the lines that must not silently disappear. The registry is checksum-sealed, so you never edit it by hand - you add or remove witnesses through the CLI, which recomputes the seal:

  ```bash
  python3 .claude/hooks/witness_check.py --check                          # verify all still hold
  python3 .claude/hooks/witness_check.py --add --file F --contains S --task T --why W
  python3 .claude/hooks/witness_check.py --remove W-003 --why "line retired"
  ```

- **Architecture decisions** live in `company/adr/`, one file per decision, written from `company/templates/ADR-TEMPLATE.md`. An ADR marked `Status: accepted` is frozen by a guard: you supersede it with a new record rather than editing it. The index in `company/adr/README.md` lists every decision and the next free number.

- **Release** is in `company/RELEASE.md`. The owner ships with `gh release create` tagged `vX.Y.Z` matching `package.json`; `release.yml` publishes to npm via OIDC. There is no local `npm publish` and no `/release` skill.

## Run on opencode instead of, or alongside, Claude Code

The company is harness-agnostic. Pick your harnesses at install time:

```bash
npx claude-company install --harness=claude,opencode /path/to/project
```

In the interactive installer it is a checkbox on the Options screen, pre-checked when an `opencode` binary is found.

**What every harness shares.** `.claude/hooks/` and `.claude/skills/` install no matter what you select. The guards are one implementation - the opencode adapter shells out to the same Python scripts rather than reimplementing a single rule - and opencode reads `.claude/skills/` natively, so your skills work there with no copy. `CLAUDE.md` is your canon on both.

**What opencode adds.** `.opencode/` holds the adapter plus a generated view of your roles and skills: `agent/*.md` mirror `.claude/agents/` with the frontmatter translated, and `command/*.md` give each skill a `/slash` affordance. All of it is generated - edit the source under `.claude/` and re-render with `npx claude-company render`. Do that after any change to a role or a skill, or the two harnesses drift: your customized role on Claude Code, the shipped one on opencode.

### Model routing

The CEO uses the active session. Edit a role under `roles` in the file for
the harness you want to change. For example, these auditor entries can all
be active in one checkout.

| Harness | File | Example auditor entry |
| --- | --- | --- |
| Claude Code | `company/models/claude.json` | `"auditor": "opus"` |
| Codex | `company/models/codex.json` | `"auditor": {"model": "gpt-6.2-sol", "model_reasoning_effort": "xhigh"}` |
| OpenCode | `company/models/opencode.json` | `"auditor": "openai/gpt-6.2-sol"` |

Claude Code also reads `builtins` for roles such as Explore. OpenCode
defaults each role to `"inherit"`, which leaves the model selection to the
session. To pin a model, use an available `provider/model` ID.

Apply one harness or omit `--harness` to render all installed profiles.
Restart the affected client after rendering.

```bash
claude-company render --harness=codex
claude-company render --check
python3 .claude/hooks/guard_models.py --check
```

Install and update import settings from legacy `company/models.json` when
the corresponding split file is absent. They leave the old file untouched.
Existing split files take precedence. Run `claude-company update --check`
to preview the migration. The shared Claude Code profiles always install
alongside the selected harnesses.

### OpenCode conventions

Canon: opencode's automatic walk reads `CLAUDE.md` only when there is no `AGENTS.md`. You do not have to do anything about that - the generated `.opencode/opencode.json` names `CLAUDE.md` in its `instructions` array, and instruction files are combined with `AGENTS.md` rather than replaced by it, so your canon reaches opencode sessions whether or not the project has an `AGENTS.md`. If you delete that line from `opencode.json`, and the project has an `AGENTS.md`, the canon silently stops arriving.

Nesting: opencode caps subagent depth at 1 by default, which would strip the task tool from every lead session - a tech-lead could describe its crew but never dispatch it. The generated config sets `subagent_depth: 2`, exactly the one nested level the hierarchy needs (CEO -> tech-lead -> developer/qa-engineer). Developers stay terminal: they carry no task permission, so their sessions have no spawn tool at all.

Background subagents: opencode's `task(background=true)` needs `OPENCODE_EXPERIMENTAL_BACKGROUND_SUBAGENTS=true` in the environment BEFORE opencode starts - project config cannot enable it later. When you select the opencode harness, the installer wires that flag for every launch context it can reach: your shell profile (`.zshrc`, `.bashrc`, or `.profile`) for terminal launches, `launchctl setenv` for GUI-spawned processes on macOS (covers the current login; refresh by re-running install after a reboot), and, from WSL, the Windows user environment via PowerShell interop when Windows-side opencode drives the same checkout. Pass `--no-background-subagents-env` to skip all of it. Restart your shell after installing, or one-shot it with `OPENCODE_EXPERIMENTAL_BACKGROUND_SUBAGENTS=true opencode`.

If something is not being enforced, trace it rather than guessing:

```bash
COMPANY_HARNESS_DEBUG=/tmp/harness.log opencode run --agent build "..."
```

That logs plugin load, every tool decision, and every guard chain. A harness that silently does nothing looks exactly like one that is working, which is the failure mode this flag exists for.

## Change the enforcement itself

The hooks are readable Python in `.claude/hooks/`, wired in `.claude/settings.json`, with tests in `tests/hooks/`. If you change a hook, run the suite:

```bash
bash tests/hooks/run_tests.sh
```

One caution: the hooks are the part of the system that keeps the rest honest. Weakening them quietly turns every other promise in this repo back into hope.
