#!/usr/bin/env python3
"""Mechanical model-routing enforcement for claude-company.

Each harness reads its own role configuration under company/models/.
This guard checks for drift in three modes:

  a) PreToolUse (Task|Agent): a subagent spawn whose `model` override
     contradicts the manifest for that role -> BLOCK.
  b) PreToolUse (Edit|Write|MultiEdit) on .claude/agents/<role>.md: a
     frontmatter `model:` edit that contradicts the manifest -> BLOCK.
  c) --check CLI: compare every agent frontmatter `model:` against the
     manifest, and assert the shipped hook wiring in .claude/settings.json
     (EXPECTED_WIRING); exit 0 on full agreement, 1 on any mismatch or missing
     binding. For CI / gates.

Hotfix mode (ANY active-task entry with type=hotfix) bypasses the PreToolUse
modes with a logged BYPASS. Everything fails open: a missing/unreadable
manifest, an unknown role, or any internal error allows the action.
"""

import glob
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _common as c  # noqa: E402

HOOK = "guard_models"

MODEL_LINE = re.compile(r"^model:\s*(\S+)", re.MULTILINE)

SPAWN_TYPE_FIELDS = ("subagent_type", "agent_type", "type")

# FR-HP-25: the expected hook wiring, transcribed from the shipped
# .claude/settings.json. Rows are (event, tools, hook filename). `tools` is
# None for the events that carry no matcher; otherwise it is a tuple and EVERY
# tool named in it must be covered, so un-wiring a single alternative of a
# matcher (say dropping Write from "Edit|Write|MultiEdit") is still caught.
#
# WHY THIS GATE EXISTS: a fork of this codebase un-wired a hook while its own
# doctrine still cited that hook as a live integrity point. Nothing caught it,
# because no CODE had changed - so no test could fail. This table is the
# mechanical answer to that class of drift: enforcement cannot ship as code
# without teeth.
#
# OQ-HP-02 assumption: there is NO exemption knob for this assertion. A
# missing binding is a red gate and a change request, never a config opt-out.
EDIT_TOOLS = ("Edit", "Write", "MultiEdit")
SPAWN_TOOLS = ("Task", "Agent")

# FR-ASR-21: provenance bindings removed; empty Stop/PostToolUse omitted
# (OQ-ASR-09 assumption).
EXPECTED_WIRING = [
    ("PreToolUse", EDIT_TOOLS, "guard_frozen.py"),
    ("PreToolUse", EDIT_TOOLS, "guard_spec.py"),
    ("PreToolUse", EDIT_TOOLS, "guard_tests.py"),
    ("PreToolUse", EDIT_TOOLS, "no_slop.py"),
    ("PreToolUse", EDIT_TOOLS, "guard_models.py"),
    ("PreToolUse", SPAWN_TOOLS, "guard_models.py"),
    ("PreToolUse", ("Bash",), "guard_commit.py"),
    ("PreToolUse", ("Bash",), "guard_secrets.py"),
    ("PreToolUse", ("Bash",), "guard_tests.py"),
    ("UserPromptSubmit", None, "context_pin.py"),
    ("SessionStart", None, "session_start.py"),
]

WIRING_FIXIT = (
    "re-run `claude-company update` to restore the shipped hook bindings in "
    ".claude/settings.json"
)


def load_manifest(root, harness="claude"):
    """Return the requested harness roles or None if unavailable."""
    cfg = c.model_config(root, harness)
    if not isinstance(cfg, dict):
        return None
    roles = cfg.get("roles")
    if not isinstance(roles, dict):
        return None
    return roles


def load_builtins(root):
    """Return {type: model} from company/models/claude.json `builtins`, or None.

    Mirrors load_manifest and fails open (None) on a missing/malformed/
    unreadable file or section. Keys starting with '$' (e.g. "$comment") are
    dropped so they are never treated as a spawnable type, and only string
    model values are kept.
    """
    cfg = c.model_config(root, "claude")
    if not isinstance(cfg, dict):
        return None
    builtins = cfg.get("builtins")
    if not isinstance(builtins, dict):
        return None
    return {
        k: v for k, v in builtins.items()
        if not k.startswith("$") and isinstance(v, str)
    }


def hotfix_bypass(root, target):
    """FR-MST-07: ANY entry of type hotfix bypasses the PreToolUse modes.

    Logs the BYPASS naming the responsible hotfix entry (the slug is appended
    only once a second entry exists, per BR-MST-02) and returns True. Returns
    False without logging when no entry is a hotfix.
    """
    tasks = c.active_tasks(root)
    hf = c.hotfix_entry(tasks)
    if hf is None:
        return False
    c.log_bypass(root, HOOK, target, c.qualify_reason("hotfix mode", tasks, hf))
    return True


def role_from_agent_path(rel):
    """Return the role for a .claude/agents/<role>.md path, else None."""
    norm = (rel or "").replace("\\", "/")
    if "/.claude/agents/" in ("/" + norm) and norm.endswith(".md"):
        return os.path.splitext(os.path.basename(norm))[0]
    return None


def new_text(tool_name, tool_input):
    if tool_name == "Write":
        return tool_input.get("content", "") or ""
    if tool_name == "Edit":
        return tool_input.get("new_string", "") or ""
    parts = []
    for edit in tool_input.get("edits", []) or []:
        parts.append(edit.get("new_string", "") or "")
    return "\n".join(parts)


def handle_spawn(root, tool_input, roles, builtins):
    role = None
    for field in SPAWN_TYPE_FIELDS:
        val = tool_input.get(field)
        if val:
            role = val
            break
    if role is None:
        return  # no spawn type -> allow
    if role in roles:
        # OQ-MRA-02 assumption: roles governs on any collision - a type present
        # in both `roles` and `builtins` is decided here, by the roles branch.
        handle_role_spawn(root, tool_input, roles, role)
        return
    # Not a manifest role. A built-in agent type has no .claude/agents
    # frontmatter to inherit from, so a bare spawn would silently take the
    # SESSION model - require an explicit matching override.
    if builtins is None:
        return  # no builtins section -> builtin enforcement inert (fail open)
    if role not in builtins:
        return  # unknown type -> allow
    pin = builtins[role]
    override = tool_input.get("model")
    if override == pin:
        return  # FR-ASR-07 / BR-ASR-05: explicit matching override -> allow
    if hotfix_bypass(root, "spawn " + role):
        return
    if not override:
        c.block(
            root, HOOK, "spawn " + role,
            "builtin spawn no override (pin {})".format(pin),
            "BLOCKED: spawning built-in '{}' with no model override would "
            "inherit the session model - built-in agent types have no "
            "company/models/claude.json frontmatter pin to fall back on.\n"
            "Fix: pass model: '{}'".format(role, pin),
        )
    c.block(
        root, HOOK, "spawn " + role,
        "builtin spawn override {} != pin {}".format(override, pin),
        "BLOCKED: spawning built-in '{}' with model '{}' contradicts "
        "company/models/claude.json (built-in pin: '{}').\n"
        "Fix: pass model: '{}'".format(role, override, pin, pin),
    )


def handle_role_spawn(root, tool_input, roles, role, codex=False):
    override = tool_input.get("model")
    if not override:
        return  # no override -> role inherits the manifest model, allow
    want = roles[role]
    if override == want:
        return  # matches the routing decision, allow
    if hotfix_bypass(root, "spawn " + role):
        return
    if codex:
        reason = "Codex session model"
        fix = "Drop the model override so the agent inherits the session model."
    else:
        reason = "company/models/claude.json"
        fix = ("drop the model override, or change company/models/claude.json "
               "deliberately (that is the routing decision record).")
    c.block(
        root, HOOK, "spawn " + role,
        "spawn override {} != manifest {}".format(override, want),
        "BLOCKED: spawning '{}' with model '{}' contradicts {} "
        "(routing decision: '{}').\nFix: {}".format(
            role, override, reason, want, fix),
    )


def handle_frontmatter_edit(root, tool_name, tool_input, roles):
    file_path = tool_input.get("file_path") or ""
    rel = c.rel_path(root, file_path)
    role = role_from_agent_path(rel)
    if role is None or role not in roles:
        return  # not a manifest role -> allow
    text = new_text(tool_name, tool_input)
    m = MODEL_LINE.search(text)
    if not m:
        return  # edit does not touch a model line -> allow
    new_model = m.group(1)
    want = roles[role]
    if new_model == want:
        return
    if hotfix_bypass(root, rel):
        return
    c.block(
        root, HOOK, rel,
        "frontmatter model {} != manifest {}".format(new_model, want),
        "BLOCKED: setting '{}' model to '{}' contradicts company/models/claude.json "
        "(routing decision: '{}').\n"
        "Fix: update company/models/claude.json first (deliberate routing change), "
        "then this edit passes.".format(role, new_model, want),
    )


def check_spawn_wiring(root):
    """Assert .claude/settings.json wires guard_models on the Task spawn tool.

    Passes when some PreToolUse group has a matcher covering the Task tool -
    "Task" is one of its "|"-separated alternatives (the shipped matcher is
    "Task|Agent") - and one of that group's hooks runs a command referencing
    guard_models.py. Only the project settings.json counts; settings.local.json
    is ignored. Returns (ok, fixit_message).
    """
    fixit = (
        "spawn enforcement is not wired: .claude/settings.json has no "
        "PreToolUse matcher covering the Task spawn tool that runs "
        "guard_models.py - re-run `claude-company install` or `update` to "
        "re-add it."
    )
    settings = c.read_json_file(
        os.path.join(root, ".claude", "settings.json")
    )
    if not isinstance(settings, dict):
        return False, fixit
    hooks = settings.get("hooks")
    if not isinstance(hooks, dict):
        return False, fixit
    groups = hooks.get("PreToolUse")
    if not isinstance(groups, list):
        return False, fixit
    for group in groups:
        if not isinstance(group, dict):
            continue
        matcher = group.get("matcher") or ""
        if "Task" not in matcher.split("|"):
            continue
        for h in group.get("hooks") or []:
            if isinstance(h, dict) and "guard_models.py" in (
                h.get("command") or ""
            ):
                return True, ""
    return False, fixit


def group_covers(group, tool, filename):
    """True iff `group` runs `filename` for `tool` (None tool = no matcher).

    Same matcher semantics as check_spawn_wiring: a tool is covered when it is
    one of the "|"-separated alternatives of the group's matcher.
    """
    if not isinstance(group, dict):
        return False
    if tool is not None and tool not in (group.get("matcher") or "").split("|"):
        return False
    for h in group.get("hooks") or []:
        if isinstance(h, dict) and filename in (h.get("command") or ""):
            return True
    return False


def check_full_wiring(root):
    """Assert every EXPECTED_WIRING row is bound in .claude/settings.json.

    A SUBSET assertion, never an equality one: extra hooks and extra groups are
    allowed. A row is checked only when .claude/hooks/<filename> exists in this
    project, so an older install that simply does not have a newer hook is not
    failed for it. Only the project settings.json counts - settings.local.json
    is ignored. Returns (ok, [one line per missing binding]).

    A project whose settings.json is missing or unreadable IS un-wired: every
    row whose hook is on disk is then reported missing. That is deliberate -
    --check is a CLI gate, not a hook, so it fails loud rather than open.
    """
    settings = c.read_json_file(
        os.path.join(root, ".claude", "settings.json")
    )
    hooks_cfg = settings.get("hooks") if isinstance(settings, dict) else None
    if not isinstance(hooks_cfg, dict):
        hooks_cfg = {}
    hooks_dir = os.path.join(root, ".claude", "hooks")
    missing = []
    for event, tools, filename in EXPECTED_WIRING:
        if not os.path.exists(os.path.join(hooks_dir, filename)):
            continue  # hook not installed here - nothing to wire
        groups = hooks_cfg.get(event)
        if not isinstance(groups, list):
            groups = []
        for tool in (tools if tools is not None else (None,)):
            if any(group_covers(g, tool, filename) for g in groups):
                continue
            missing.append(
                "{} ({}) does not run {}".format(
                    event, tool if tool else "no matcher", filename
                )
            )
    return not missing, missing


CODEX_PIN = re.compile(r"""(?m)^[ \t]*["']?(model|model_reasoning_effort)["']?[ \t]*=[ \t]*(.*)$""")


def codex_route(roles, role):
    route = roles.get(role)
    if not isinstance(route, dict) or not all(
            isinstance(route.get(key), str) and route[key].strip()
            for key in ("model", "model_reasoning_effort")):
        raise ValueError("missing Codex model or effort for " + role + " in company/models/codex.json")
    return route["model"], route["model_reasoning_effort"]


def codex_profile_error(root, role, model, effort):
    """Check the actual selected profile, including bare spawns with no overrides."""
    path = os.path.join(root, ".codex/agents", role + ".toml")
    try:
        with open(path, encoding="utf-8") as f:
            text = f.read()
        try:
            import tomllib
        except ImportError:  # Python 3.8-3.10, generated TOML uses simple string keys
            header = text.partition("developer_instructions")[0]
            profile = {}
            for key, value in CODEX_PIN.findall(header):
                if key in profile:
                    return "duplicate " + key + " in " + path
                profile[key] = value.strip().strip("\"'")
        else:
            profile = tomllib.loads(text)
            if profile.get("name") != role:
                return "wrong Codex role name in " + path
    except (OSError, ValueError) as exc:
        return "invalid Codex profile {}: {}".format(path, exc)
    if (profile.get("model"), profile.get("model_reasoning_effort")) != (model, effort):
        return "{} must use {} at {} per company/models/codex.json".format(path, model, effort)
    return None


def handle_codex_spawn(root, args, session_model):
    roles = load_manifest(root, "codex")
    if roles is None:
        raise ValueError("Missing or invalid company/models/codex.json")
    selected = args.get("agent_type") or args.get("subagent_type")
    task = (args.get("task_name") or "").replace("_", "-")
    role = selected or (task if task in roles else "default")
    if role not in roles:
        if role in agent_names(root):
            raise ValueError("Missing route for " + role + " in company/models/codex.json")
        handle_role_spawn(root, args, {role: session_model}, role, codex=True)
        return
    model, effort = codex_route(roles, role)
    error = codex_profile_error(root, role, model, effort)
    override = args.get("model")
    level = args.get("reasoning_effort") or args.get("model_reasoning_effort")
    if not error and (override or not selected) and override != model:
        error = "spawn override {} != manifest {}".format(override, model)
    if not error and (level or not selected) and level != effort:
        error = "reasoning effort {} != manifest {}".format(level, effort)
    if error and not hotfix_bypass(root, "spawn " + role):
        c.block(root, HOOK, "spawn " + role, error,
                "BLOCKED: {} requires {} at {}. {}. Use the named profile "
                "without overrides or regenerate it with claude-company render.".format(
                    role, model, effort, error))


def agent_names(root):
    """Shared prompt sources determine the roles each installed harness renders."""
    return {os.path.splitext(os.path.basename(p))[0]
            for p in glob.glob(os.path.join(root, ".claude/agents", "*.md"))}


def codex_errors(root):
    """Validate installed Codex routing and the outer hook bindings."""
    adapter = ".codex/company.py"
    manifest = c.read_json_file(os.path.join(root, "company/state/install-manifest.json"))
    installed = os.path.isfile(os.path.join(root, adapter))
    if not installed and (not isinstance(manifest, dict) or adapter not in manifest.get("files", {})):
        return
    if not installed:
        yield "missing " + adapter
    print("\nCodex routing (CEO inherits the current session)")
    roles = load_manifest(root, "codex") or {}
    if not roles:
        yield "Missing or invalid company/models/codex.json"
    for role in sorted(set(roles) | agent_names(root)):
        try:
            model, effort = codex_route(roles, role)
            error = codex_profile_error(root, role, model, effort)
            print("{:<20} {:<16} {:<8} {}".format(role, model, effort, "XX" if error else "ok"))
        except ValueError as exc:
            error = str(exc)
        if error:
            yield error
    config = c.read_json_file(os.path.join(root, ".codex/hooks.json")) or {}
    expected = {"SessionStart": [None], "UserPromptSubmit": [None],
                "PreToolUse": ["Bash", "apply_patch", "spawn_agent", "view_image"]}
    for event, tools in expected.items():
        groups = config.get("hooks", {}).get(event, [])
        for tool in tools:
            if not any(
                (not group.get("matcher") or (tool and re.search(group["matcher"], tool)))
                and any(h.get("type") == "command" and adapter in h.get("command", "")
                        and not h.get("async") for h in group.get("hooks", []))
                for group in groups
            ):
                yield "missing Codex binding for {} {}".format(event, tool or "")


def opencode_errors(root):
    if not os.path.isfile(os.path.join(root, ".opencode/plugin/company-harness.js")):
        return
    roles = load_manifest(root, "opencode")
    if not roles:
        yield "Missing or invalid company/models/opencode.json"
        return
    print("\nOpenCode routing")
    for role in sorted(set(roles) | agent_names(root)):
        wanted = roles.get(role)
        if not isinstance(wanted, str) or (wanted != "inherit" and "/" not in wanted):
            yield "Missing or invalid route for " + role + " in company/models/opencode.json"
            continue
        path = os.path.join(root, ".opencode/agent", role + ".md")
        if not os.path.isfile(path):
            yield "missing " + path
            continue
        with open(path, encoding="utf-8") as f:
            header = f.read().partition("\n---\n")[0]
        pins = MODEL_LINE.findall(header)
        actual = pins[0].strip("\"'") if pins else "inherit"
        ok = len(pins) <= 1 and actual == wanted
        print("{:<20} {}  {}".format(role, actual, "ok" if ok else "XX"))
        if not ok:
            yield "{} must use {} per company/models/opencode.json".format(path, wanted)


def run_check(root):
    """Compare every agent frontmatter against the manifest. Exit 0/1.

    FR-MRA-06: this frontmatter/agent-file comparison is based ONLY on `roles`.
    Built-in types live in the separate `builtins` section and never demand a
    .claude/agents/<type>.md file, so their absence is never a mismatch here.
    """
    roles = load_manifest(root)
    if roles is None:
        print("company/models/claude.json missing or unreadable")
        return 1
    agents_dir = os.path.join(root, ".claude", "agents")
    rows = []  # (role, frontmatter, manifest, ok)
    mismatches = []
    seen = set()
    for path in sorted(glob.glob(os.path.join(agents_dir, "*.md"))):
        role = os.path.splitext(os.path.basename(path))[0]
        seen.add(role)
        try:
            with open(path) as f:
                declared = MODEL_LINE.search(f.read())
        except Exception:
            declared = None
        fm = declared.group(1) if declared else "(none)"
        want = roles.get(role, "(not in manifest)")
        ok = role in roles and declared is not None and fm == roles[role]
        rows.append((role, fm, want, ok))
        if not ok:
            if role not in roles:
                mismatches.append(
                    "{}: has frontmatter model but no manifest entry".format(role)
                )
            elif declared is None:
                mismatches.append(
                    "{}: no frontmatter model declared "
                    "(manifest wants {})".format(role, roles[role])
                )
            else:
                mismatches.append(
                    "{}: frontmatter {} != manifest {}".format(
                        role, fm, roles[role]
                    )
                )
    for role in sorted(roles):
        if role not in seen:
            rows.append((role, "(no agent file)", roles[role], False))
            mismatches.append(
                "{}: in manifest but no .claude/agents/{}.md".format(role, role)
            )

    width = max([len(r[0]) for r in rows] + [4])
    if os.path.isfile(os.path.join(root, ".codex/company.py")):
        print("Claude Code routing")
    print("{}  {:<8}  {}".format("role".ljust(width), "frontmat", "manifest"))
    for role, fm, want, ok in rows:
        mark = "ok" if ok else "XX"
        print("{}  {:<8}  {}  {}".format(role.ljust(width), fm, want, mark))
    if mismatches:
        print("\nmismatches:")
        for m in mismatches:
            print("  - " + m)

    # LOUD wiring assertion (FR-MRA-07), gated on builtins presence.
    # OQ-MRA-04 assumption: guard_models asserts only its OWN enforcement
    # wiring. Old manifests without a `builtins` section (load_builtins ->
    # None) skip this entirely and behave exactly as before.
    wiring_ok = True
    if load_builtins(root) is not None:
        wiring_ok, fixit = check_spawn_wiring(root)
        if not wiring_ok:
            print("\nspawn wiring:")
            print("  - " + fixit)

    # FR-HP-25: the full hook-wiring assertion. Additive to the spawn-wiring
    # one above and NOT gated on the builtins section - an install that has a
    # hook on disk but does not run it is un-wired regardless of its manifest.
    full_ok, missing_wiring = check_full_wiring(root)
    if not full_ok:
        print("\nhook wiring:")
        for line in missing_wiring:
            print("  - " + line)
        print("  fix: " + WIRING_FIXIT)

    routing_errors = list(codex_errors(root)) + list(opencode_errors(root))
    for error in routing_errors:
        print("  - " + error)
    if mismatches or not wiring_ok or not full_ok or routing_errors:
        return 1
    print("\nall agent models agree with the harness configurations")
    return 0


def main():
    if "--check" in sys.argv[1:]:
        try:
            sys.exit(run_check(c.project_root(None)))
        except SystemExit:
            raise
        except Exception:
            # --check is a gate; a crash should not read as agreement.
            print("guard_models --check errored", file=sys.stderr)
            sys.exit(1)

    payload = c.read_stdin_json()
    if payload is None:
        sys.exit(0)
    tool_name = payload.get("tool_name")
    root = c.project_root(payload)
    tool_input = payload.get("tool_input") or {}

    try:
        roles = load_manifest(root)
        if roles is None:
            sys.exit(0)  # no manifest -> fail open
        if tool_name in ("Task", "Agent"):
            handle_spawn(root, tool_input, roles, load_builtins(root))
        elif tool_name in ("Edit", "Write", "MultiEdit"):
            handle_frontmatter_edit(root, tool_name, tool_input, roles)
    except SystemExit:
        raise
    except Exception:
        sys.exit(0)

    sys.exit(0)


if __name__ == "__main__":
    main()
