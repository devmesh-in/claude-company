# Run the company with Codex

Select Codex at install time. The default install still targets Claude Code.
The Codex harness uses Python 3.8+, Git and Bash. The interactive installer
needs Node 16+ and the Playwright MCP server needs a compatible Node and npx.
The integration suite runs Codex CLI 0.179.0.

```bash
git clone https://github.com/devmesh-in/claude-company.git
cd claude-company
bash install.sh --harness=codex /path/to/project
cd /path/to/project
codex --subagents
```

The Node equivalent is `node bin/claude-company.js install --plain --harness=codex /path/to/project`.
To include opencode too, pass `--harness=codex,opencode`.

**Trust the project and review the commands in `/hooks` before working.**
Codex skips untrusted project hooks. Review again if a definition changes.
See the [Codex hooks guide](https://developers.openai.com/codex/hooks/).
The installer leaves personal Codex settings and trust decisions alone.

| In Codex | What happens |
| --- | --- |
| `$company-init` | Adopt the existing codebase or found a project. Set up real verification commands. |
| `$company <request>` | Plan, staff, implement, verify and integrate. |
| `$lean-company <request>` | Explicitly select the small-change workflow. |
| `$brainstorm <topic>` | Explore alternatives and produce an options memo. |

## How enforcement works

`AGENTS.md` points to the shared project canon in `CLAUDE.md` and the runbook
in `COMPANY.md`. Keep `.claude/` in the repo. It contains the shared Python
guards, settings, roles and skill sources. Claude Code itself is optional.

| Codex event or tool | Checks and context |
| --- | --- |
| SessionStart | Resume digest, active work and gate status |
| UserPromptSubmit | Active-task context and execution reminders |
| apply_patch | Check each add, edit, delete and both paths of a move for frozen surfaces, brief, test scope, writing quality and model routing. One denial blocks the entire patch. |
| Bash, including exec_command | Protected branches, merge stamp, staged secrets and test removals |
| spawn_agent | Reject model and reasoning overrides that conflict with the role. |
| view_image, shell path arguments and patches | Check direct paths against the project deny rules. |

The CEO uses your active session settings. Codex reads the seven named
profiles from `.codex/agents/`. Their defaults come from
`company/models/codex.json`.

| Role | Model | Reasoning effort |
| --- | --- | --- |
| CEO | Inherit | Inherit |
| Architect | `gpt-6.3-astra` | xhigh |
| Tech lead | `gpt-6.2-sol` | high |
| Developer | `gpt-6.2-sol` | medium |
| QA engineer | `gpt-6.1-terra` | high |
| Auditor | `gpt-6.2-sol` | xhigh |
| Docs librarian | `gpt-6-luna` | medium |
| Ideation strategist | `gpt-6.3-astra` | high |

To customize a role, edit its entry under `roles` in `company/models/codex.json`,
run `claude-company render --harness=codex` and restart Codex. Model availability depends on
your account. Use named roles so Codex applies the pins automatically.

Role-specific editing and delegation limits are instructions in Codex.
Subagents share their parent's sandbox. The CEO can dispatch a lead's crew
directly when nested delegation is unavailable. Playwright is configured in
`.codex/config.toml` for browser QA.

Use `apply_patch` for file changes. A program running inside a shell or an
MCP server can perform file operations that the patch hook never sees.
Shell path checking covers direct arguments and cannot interpret arbitrary
programs. Keep the Codex sandbox and approvals appropriate to the project.
The company checks are workflow guards. They require local command hooks.

## Verify and maintain

In the target project, run `python3 .claude/hooks/guard_models.py --check`
to verify role and hook wiring, then `bash company/run-gates.sh` after
onboarding. A fresh install has placeholder gates. Merges onto main or
master require a fresh green stamp once the gates are configured. The shared
hotfix rules, test scope and worktree task state apply. Inspect
`company/state/adherence.log` for decisions.

From the installer checkout, run the following commands against your target.

```bash
bash update.sh --check /path/to/project
bash update.sh /path/to/project
node bin/claude-company.js render /path/to/project --check
```

Update detects installed harnesses, merges project hooks and instructions,
keeps existing settings and preserves local payload edits for review.
Upgrades import existing pins from the legacy `company/models.json` once.
Maintain role and skill text in `.claude/`. After customizing it, run
`node bin/claude-company.js render /path/to/project` and restart Codex.
Install writes the shipped role and skill filenames in place. Use update
for an existing installation with local changes.

To verify the integration, run `npm run test:codex` from the checkout. The
suite drives a real Codex CLI against a local scripted Responses server
in a disposable project and home. It verifies the outgoing model and effort
for each of the seven roles. It also exercises discovery, context injection,
tool denials, successful writes, worktrees, merge stamps, install and update.
It needs no API key. Browser QA and model judgment are outside the fixture.
