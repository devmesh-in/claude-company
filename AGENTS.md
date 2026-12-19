<!-- claude-company:codex:start -->
## Company workflow in Codex

These instructions apply to Codex sessions only.
Read CLAUDE.md for project conventions and COMPANY.md for the workflow.
Use $company-init for onboarding, $company for delivery, $lean-company for
one small change, and $brainstorm for ideation. Follow the selected skill.
Use apply_patch for file changes and run the shared Python guards and gate
commands from the checkout being changed. Honor protected files in all tools.

For company work, explicitly delegate the roles the skill calls for using
spawn_agent with agent_type and a full spec plus owned paths. If agent_type
is unavailable, include the role instructions from .codex/agents/<role>.toml
in the delegation. Only tech-lead can delegate further, to developer and
qa-engineer. If nested delegation is unavailable the CEO dispatches them.
The CEO keeps the current session model and reasoning effort. Use fresh
context for the independent auditor. Omit overrides when selecting a named
role. Its profile sets the model and reasoning effort from the codex section
of company/models.json. If agent_type is unavailable, use the role name as
task_name and pass the matching model and reasoning_effort explicitly.
Claude model names and tool syntax in shared documents apply only in Claude
Code. Use the equivalent Codex tools here.
<!-- claude-company:codex:end -->
