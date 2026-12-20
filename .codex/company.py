#!/usr/bin/env python3
"""Codex command hook. Translate to the project's existing guard protocol."""
import fnmatch
import json
import os
from pathlib import Path
import re
import subprocess
import sys


def project():
    here = Path(__file__).resolve().parent.parent
    # Linked worktrees share the main checkout's task fallback and audit log.
    if (here / ".git").is_file():
        common = subprocess.check_output(
            ["git", "-C", str(here), "rev-parse", "--git-common-dir"], text=True)
        main = (here / common.strip()).resolve().parent
        if (main / ".codex/company.py").is_file():
            return main
    return here


HEADER = re.compile(r"^\*\*\* (Add|Delete|Update) File: (.+)$")
MOVE = "*** Move to: "


def patch_edits(command):
    """Yield one guard input per path, including deletes and BOTH ends of moves."""
    lines = command.strip().split("\n")
    if lines[0].strip() != "*** Begin Patch" or lines[-1].strip() != "*** End Patch":
        raise ValueError("expected an apply_patch envelope")
    i = 1
    while i < len(lines) - 1:
        header = HEADER.fullmatch(lines[i].strip())
        if not header:
            raise ValueError("unrecognized patch header")
        action, path = header.groups()
        i += 1
        dest = None
        if action == "Update" and lines[i].strip().startswith(MOVE):
            dest = lines[i].strip()[len(MOVE):]
            i += 1
        added, removed = [], []
        while i < len(lines) - 1 and not HEADER.fullmatch(lines[i].strip()):
            line = lines[i]
            if line.startswith("+"):
                added.append(line[1:])
            elif line.startswith("-"):
                removed.append(line[1:])
            elif line.startswith("***") and line.strip() != "*** End of File":
                raise ValueError("unrecognized patch directive")
            i += 1
        text = "\n".join(added)
        if action == "Add":
            yield "Write", {"file_path": path, "content": text}
        else:
            yield "Edit", {"file_path": path, "new_string": text,
                           "old_string": "\n".join(removed), "removes_file": bool(dest) or action == "Delete"}
        if dest:
            yield "Write", {"file_path": dest, "content": text}


def denied(settings, action, path, cwd):
    absolute = os.path.abspath(os.path.join(cwd, path))
    actions = ("Edit", "Write") if action == "Edit" else ("Read",)
    candidates = {absolute, os.path.realpath(absolute)}
    paths = [common.rel_path(str(ROOT), candidate) for candidate in candidates]
    for rule in settings.get("permissions", {}).get("deny", []):
        match = re.fullmatch(r"(Read|Edit|Write)\((.+)\)", rule)
        if not match or match[1] not in actions:
            continue
        pattern = match[2]
        if pattern.startswith("./"):
            pattern = pattern[2:]
        for rel in paths:
            if fnmatch.fnmatchcase(rel, pattern):
                common.block(str(ROOT), "codex", rel, rule, "BLOCKED by " + rule)


def run_chain(event, tool, args, payload, settings):
    # Only run shipped scripts. Never evaluate arbitrary settings commands.
    groups = settings["hooks"][event]
    for name, tools, script in models.EXPECTED_WIRING:
        if name != event or (tools and tool not in tools):
            continue
        if not (GUARDS / script).is_file() or not any(
                models.group_covers(group, tool, script) for group in groups):
            raise ValueError("missing company hook binding for " + script)
        if tool == "Agent" and script == "guard_models.py":
            models.handle_codex_spawn(str(ROOT), args, payload["model"])
            continue
        result = subprocess.run(
            [sys.executable, str(GUARDS / script)],
            input=json.dumps(dict(payload, tool_name=tool, tool_input=args)),
            text=True, capture_output=True, env=dict(os.environ, CLAUDE_PROJECT_DIR=str(ROOT)))
        if result.stderr:
            print(result.stderr.rstrip(), file=sys.stderr)
        if result.returncode:
            if not result.stderr:
                print("Company guard failed: " + script, file=sys.stderr)
            sys.exit(2)
        if result.stdout.strip():
            yield result.stdout.strip()
        if result.stderr.strip():
            yield result.stderr.strip()


def dispatch(payload):
    event = payload["hook_event_name"]
    settings = json.loads((ROOT / ".claude/settings.json").read_text())
    if event in ("SessionStart", "UserPromptSubmit"):
        yield from run_chain(event, None, {}, payload, settings)
        return
    if event != "PreToolUse":
        raise ValueError("unrecognized event")
    tool = payload["tool_name"]
    args = payload["tool_input"]
    cwd = payload.get("cwd") or str(ROOT)
    if tool == "apply_patch":
        for mapped, edit in patch_edits(args["command"]):
            path = os.path.abspath(os.path.join(cwd, edit["file_path"]))
            edit["file_path"] = path
            denied(settings, "Edit", path, cwd)
            rel = common.rel_path(str(ROOT), path)
            if (rel.startswith(".codex/agents/") and rel.endswith(".toml")
                    and Path(rel).stem in (models.load_manifest(str(ROOT), "codex") or {})):
                # Profiles are generated. Change routing in the manifest and
                # re-render so writes, removals and moves cannot drop a pin.
                if (mapped == "Write" or edit.get("removes_file")
                        or models.CODEX_PIN.search(edit.get("old_string", ""))
                        or models.CODEX_PIN.search(edit.get("new_string", ""))):
                    if not models.hotfix_bypass(str(ROOT), rel):
                        common.block(str(ROOT), "guard_models", rel, "Codex role pin",
                                     "BLOCKED: change model and effort in company/models/codex.json "
                                     "and run claude-company render.")
            yield from run_chain(event, mapped, edit, payload, settings)
    elif tool in ("spawn_agent", "Agent"):
        yield from run_chain(event, "Agent", args, payload, settings)
    elif tool == "Bash":
        # Also catch direct shell references to paths denied by project rules.
        command = args["command"]
        for word in common.tokens(command):
            if word and "\n" not in word:
                denied(settings, "Read", word.strip(";|&<>"), cwd)
        yield from run_chain(event, "Bash", args, payload, settings)
    elif tool == "view_image":
        denied(settings, "Read", args["path"], cwd)
    else:
        raise ValueError("unexpected tool " + tool)


if __name__ == "__main__":
    try:
        ROOT = project()
        GUARDS = ROOT / ".claude/hooks"
        sys.path.insert(0, str(GUARDS))
        import _common as common
        import guard_models as models

        data = json.load(sys.stdin)
        context = "\n".join(dispatch(data))
        if context:
            print(json.dumps({"hookSpecificOutput": {
                "hookEventName": data["hook_event_name"], "additionalContext": context}}))
    except Exception as exc:
        print("Company hook error: " + str(exc), file=sys.stderr)
        sys.exit(2)
