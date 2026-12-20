# 0.6.0 - Independent model settings for each harness

Claude Code, Codex and OpenCode can now use different models for the same role. The CEO continues to use the active session settings.

## Upgrading from 0.5.x

Run these commands in an existing project to preview and apply the migration.

```bash
npx claude-company@0.6.0 update . --check
npx claude-company@0.6.0 update .
```

**Configuration change.** Existing projects must update before using the new renderer. Install and update import the previous settings from `company/models.json` when a split file is absent. The original file stays on disk. Once the new files exist, make future routing changes there. Update any scripts that edit the old path.

| Configuration | Controls |
| --- | --- |
| `company/models/claude.json` | Claude Code role aliases and built-in model pins |
| `company/models/codex.json` | Codex model and reasoning effort per role |
| `company/models/opencode.json` | OpenCode session inheritance or an explicit provider/model ID per role |

The default pins are unchanged. Codex uses GPT-6.2 Sol at xhigh for the auditor. OpenCode inherits the session model unless configured otherwise.

## Applying a change

After editing the JSON, render the affected profiles and restart the client. For example, to apply and check the Codex profiles alone, run

```bash
npx claude-company@0.6.0 render . --harness=codex
npx claude-company@0.6.0 render . --harness=codex --check
```

Omit `--harness` to render all installed harnesses. See the [model routing guide](https://github.com/devmesh-in/claude-company/blob/v0.6.0/docs/customizing.md#model-routing) for examples.
