# 0.6.0 - Codex support

Run the company in Codex with the same project guards, task state and merge gates used by Claude Code.

## Get started

From your project directory, run

```bash
npx claude-company@0.6.0 install . --harness=codex
codex --subagents
```

Trust the project, review and approve the company commands in `/hooks`, then run `$company-init`. Codex skips untrusted hooks.

## What's new

- Four Codex skills cover onboarding, delivery, small changes and brainstorming.
- The CEO inherits your active session settings. Seven agent profiles set model and reasoning effort by role. The auditor uses GPT-6.2 Sol at xhigh. Customize routing in `company/models.json`.
- The Codex adapter checks patches, shell commands and agent launches. It also loads the session digest and active task reminders. Use `apply_patch` for edits because shell programs and MCP servers can write files outside the patch hook.
- The installer merges project settings, hooks and instructions. Updates detect installed harnesses. Existing Claude Code and opencode projects can opt in with the install command above.
- The installer now includes the brainstorming playbook, and linked worktrees outside the main checkout get the same path checks.

See the [Codex guide](https://github.com/devmesh-in/claude-company/blob/v0.6.0/docs/codex.md) for setup, coverage and customization.
