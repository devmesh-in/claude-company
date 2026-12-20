#!/usr/bin/env python3
"""Subprocess-driven tests for the claude-company enforcement hooks.

Each test builds a throwaway fixture project (some with a real `git init`),
points CLAUDE_PROJECT_DIR at it, feeds a synthetic hook JSON payload on stdin,
and asserts on exit code / stderr / stdout. Run: python3 test_hooks.py
"""

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

HOOKS_DIR = os.path.abspath(
    os.path.join(os.path.dirname(__file__), "..", "..", ".claude", "hooks")
)


def hook_path(name):
    return os.path.join(HOOKS_DIR, name)


def run_hook(name, payload, root, raw_stdin=None):
    env = os.environ.copy()
    env["CLAUDE_PROJECT_DIR"] = root
    stdin = raw_stdin if raw_stdin is not None else json.dumps(payload)
    return subprocess.run(
        [sys.executable, hook_path(name)],
        input=stdin,
        capture_output=True,
        text=True,
        env=env,
    )


def run_cli(name, args, root):
    env = os.environ.copy()
    env["CLAUDE_PROJECT_DIR"] = root
    return subprocess.run(
        [sys.executable, hook_path(name)] + args,
        capture_output=True,
        text=True,
        env=env,
    )


def git(root, *args):
    return subprocess.run(
        ["git", "-C", root] + list(args),
        capture_output=True,
        text=True,
    )


class Base(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp(prefix="cc-hooks-")
        os.makedirs(os.path.join(self.root, "company", "state"), exist_ok=True)

    def tearDown(self):
        shutil.rmtree(self.root, ignore_errors=True)

    def write(self, rel, content):
        path = os.path.join(self.root, rel)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w") as f:
            f.write(content)
        return path

    def set_task(self, obj):
        self.write("company/state/active-task.json", json.dumps(obj))

    def set_tasks(self, *objs):
        self.write("company/state/active-task.json",
                   json.dumps({"version": 2, "tasks": list(objs)}))

    def init_git(self):
        git(self.root, "init")
        git(self.root, "config", "user.email", "t@example.com")
        git(self.root, "config", "user.name", "test")
        git(self.root, "commit", "--allow-empty", "-m", "init")

    def edit_payload(self, tool, file_path, text):
        if tool == "Write":
            ti = {"file_path": file_path, "content": text}
        elif tool == "Edit":
            ti = {"file_path": file_path, "old_string": "x", "new_string": text}
        else:
            ti = {"file_path": file_path, "edits": [{"old_string": "x",
                                                     "new_string": text}]}
        return {"hook_event_name": "PreToolUse", "tool_name": tool,
                "tool_input": ti, "cwd": self.root}

    def bash_payload(self, command):
        return {"hook_event_name": "PreToolUse", "tool_name": "Bash",
                "tool_input": {"command": command}, "cwd": self.root}

    def stamp(self, results):
        r = run_cli("gate_stamp.py", ["--results", json.dumps(results)],
                    self.root)
        self.assertEqual(r.returncode, 0, r.stderr)


class TestGuardFrozen(Base):
    def test_always_list_env_block(self):
        self.set_task({"type": "hotfix"})
        r = run_hook("guard_frozen.py",
                     self.edit_payload("Write", ".env", "SECRET=1"), self.root)
        self.assertEqual(r.returncode, 2, r.stderr)
        self.assertIn("frozen", r.stderr.lower())

    def test_lockfile_warns_not_blocks(self):
        # FR-ASR-08 / BR-ASR-01: lockfiles WARN (exit 0 + WARN log).
        r = run_hook("guard_frozen.py",
                     self.edit_payload("Write", "package-lock.json", "{}"),
                     self.root)
        self.assertEqual(r.returncode, 0, r.stderr)
        log = os.path.join(self.root, "company", "state", "adherence.log")
        self.assertTrue(os.path.exists(log))
        self.assertIn("WARN", open(log).read())

    def test_env_example_allowed(self):
        r = run_hook("guard_frozen.py",
                     self.edit_payload("Write", ".env.example", "SECRET="),
                     self.root)
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_declared_surface_allows_mid_flight(self):
        # FR-ASR-08 / BR-ASR-02: surfaces[] is not blocked mid-flight.
        self.write("company/frozen-surfaces.json", json.dumps({
            "version": 1,
            "surfaces": [{"pattern": "src/core/transitions.*",
                          "why": "single writer of state", "change_via": "CR"}],
            "always": [],
        }))
        r = run_hook("guard_frozen.py",
                     self.edit_payload("Edit", "src/core/transitions.py", "x"),
                     self.root)
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_normal_source_allowed(self):
        r = run_hook("guard_frozen.py",
                     self.edit_payload("Write", "src/util.py", "x = 1"),
                     self.root)
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_tracked_migration_blocked(self):
        self.init_git()
        self.write("migrations/0001_init.py", "old")
        git(self.root, "add", "migrations/0001_init.py")
        git(self.root, "commit", "-m", "add migration")
        r = run_hook("guard_frozen.py",
                     self.edit_payload("Edit", "migrations/0001_init.py", "new"),
                     self.root)
        self.assertEqual(r.returncode, 2, r.stderr)
        self.assertIn("migration", r.stderr.lower())

    def test_untracked_migration_allowed(self):
        self.init_git()
        path = "alembic/versions/0002_new.py"
        self.write(path, "fresh")
        r = run_hook("guard_frozen.py",
                     self.edit_payload("Edit", path, "more"), self.root)
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_accepted_adr_blocked(self):
        self.write("company/adr/ADR-001-thing.md",
                   "# ADR-001: a thing\nStatus: accepted\n\nThe decision.\n")
        r = run_hook("guard_frozen.py",
                     self.edit_payload("Edit", "company/adr/ADR-001-thing.md",
                                       "tampered"),
                     self.root)
        self.assertEqual(r.returncode, 2, r.stderr)
        self.assertIn("accepted", r.stderr.lower())
        self.assertIn("supersede", r.stderr.lower())

    def test_proposed_adr_allowed(self):
        self.write("company/adr/ADR-002-thing.md",
                   "# ADR-002: a thing\nStatus: proposed\n\nDraft.\n")
        r = run_hook("guard_frozen.py",
                     self.edit_payload("Edit", "company/adr/ADR-002-thing.md",
                                       "still drafting"),
                     self.root)
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_new_adr_allowed(self):
        # A brand-new ADR (not yet on disk) must stay writable.
        r = run_hook("guard_frozen.py",
                     self.edit_payload("Write", "company/adr/ADR-003-new.md",
                                       "# ADR-003\nStatus: proposed\n"),
                     self.root)
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_new_adr_born_accepted_blocked(self):
        # #31: minting a pre-accepted ADR via Write bypasses the lifecycle.
        # The file is not on disk, so the incoming content is inspected.
        r = run_hook("guard_frozen.py",
                     self.edit_payload("Write", "company/adr/ADR-004-new.md",
                                       "# ADR-004\nStatus: accepted\n\nX.\n"),
                     self.root)
        self.assertEqual(r.returncode, 2, r.stderr)
        self.assertIn("born proposed", r.stderr.lower())
        self.assertIn("status: proposed", r.stderr.lower())

    def test_new_adr_born_accepted_via_multiedit_blocked(self):
        # OQ-AH-01: MultiEdit over a non-existent ADR is inspected on the
        # combined new_strings (defensive - Edit/MultiEdit normally fail on a
        # missing file, but the guard must not depend on that).
        payload = {"hook_event_name": "PreToolUse", "tool_name": "MultiEdit",
                   "tool_input": {"file_path": "company/adr/ADR-005-new.md",
                                  "edits": [{"old_string": "",
                                             "new_string": "# ADR-005\n"},
                                            {"old_string": "",
                                             "new_string": "Status: accepted\n"}]},
                   "cwd": self.root}
        r = run_hook("guard_frozen.py", payload, self.root)
        self.assertEqual(r.returncode, 2, r.stderr)
        self.assertIn("born proposed", r.stderr.lower())

    def test_ceo_acceptance_flip_allowed(self):
        # The CEO flips an existing PROPOSED ADR to accepted. The on-disk status
        # is proposed (editable), so writing accepted content is allowed - this
        # is the one legitimate moment the status becomes `Status: accepted`.
        self.write("company/adr/ADR-006-thing.md",
                   "# ADR-006: a thing\nStatus: proposed\n\nDraft.\n")
        r = run_hook("guard_frozen.py",
                     self.edit_payload("Write", "company/adr/ADR-006-thing.md",
                                       "# ADR-006: a thing\nStatus: accepted\n"),
                     self.root)
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_adr_template_never_matches(self):
        # The ADR template lives under company/templates/, not company/adr/, so
        # it is outside the clause even when it carries a Status: accepted line.
        r = run_hook("guard_frozen.py",
                     self.edit_payload("Write",
                                       "company/templates/ADR-TEMPLATE.md",
                                       "# ADR-NNN\nStatus: accepted\n"),
                     self.root)
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_non_adr_markdown_unaffected(self):
        # A markdown file outside company/adr/ is not governed by the clause.
        self.write("docs/notes.md", "Status: accepted\n")
        r = run_hook("guard_frozen.py",
                     self.edit_payload("Edit", "docs/notes.md", "x"),
                     self.root)
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_fail_open_garbage(self):
        r = run_hook("guard_frozen.py", None, self.root, raw_stdin="not json{")
        self.assertEqual(r.returncode, 0)


class TestGuardSpec(Base):
    def test_no_brief_blocks_source(self):
        r = run_hook("guard_spec.py",
                     self.edit_payload("Write", "src/app.py", "print(1)"),
                     self.root)
        self.assertEqual(r.returncode, 2, r.stderr)
        self.assertIn("brief", r.stderr.lower())

    def test_valid_brief_allows(self):
        self.write("company/briefs/brief-x.md", "# brief")
        self.set_task({"task": "x", "type": "feature",
                       "brief": "company/briefs/brief-x.md"})
        r = run_hook("guard_spec.py",
                     self.edit_payload("Write", "src/app.py", "print(1)"),
                     self.root)
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_missing_brief_file_blocks(self):
        self.set_task({"task": "x", "type": "feature",
                       "brief": "company/briefs/nope.md"})
        r = run_hook("guard_spec.py",
                     self.edit_payload("Write", "src/app.py", "x"), self.root)
        self.assertEqual(r.returncode, 2)

    def test_hotfix_bypass(self):
        self.set_task({"task": "hf", "type": "hotfix"})
        r = run_hook("guard_spec.py",
                     self.edit_payload("Write", "src/app.py", "x"), self.root)
        self.assertEqual(r.returncode, 0, r.stderr)
        log = os.path.join(self.root, "company", "state", "adherence.log")
        self.assertIn("BYPASS", open(log).read())

    def test_non_source_allowed_without_brief(self):
        for path in ["README.md", "docs/guide.py", "config.yaml",
                     ".gitignore", "company/notes.py"]:
            r = run_hook("guard_spec.py",
                         self.edit_payload("Write", path, "x"), self.root)
            self.assertEqual(r.returncode, 0, "%s: %s" % (path, r.stderr))


class TestGuardTests(Base):
    def test_edit_test_blocked_without_scope(self):
        self.set_task({"task": "x", "type": "feature", "test_scope": False})
        r = run_hook("guard_tests.py",
                     self.edit_payload("Write", "tests/test_x.py", "x"),
                     self.root)
        self.assertEqual(r.returncode, 2, r.stderr)
        self.assertIn("oracle", r.stderr.lower())

    def test_edit_test_allowed_with_scope(self):
        self.set_task({"task": "x", "type": "feature", "test_scope": True})
        r = run_hook("guard_tests.py",
                     self.edit_payload("Write", "tests/test_x.py", "x"),
                     self.root)
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_spec_file_variants_blocked(self):
        self.set_task({"task": "x", "type": "feature"})
        for path in ["src/foo.test.ts", "pkg/foo_test.go",
                     "e2e/flow.spec.js"]:
            r = run_hook("guard_tests.py",
                         self.edit_payload("Write", path, "x"), self.root)
            self.assertEqual(r.returncode, 2, "%s allowed" % path)

    def test_non_test_source_allowed(self):
        r = run_hook("guard_tests.py",
                     self.edit_payload("Write", "src/app.py", "x"), self.root)
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_bash_rm_test_blocked(self):
        self.set_task({"task": "x", "type": "feature"})
        r = run_hook("guard_tests.py",
                     self.bash_payload("rm tests/test_x.py"), self.root)
        self.assertEqual(r.returncode, 2, r.stderr)

    def test_bash_rm_test_allowed_with_scope(self):
        self.set_task({"task": "x", "type": "feature", "test_scope": True})
        r = run_hook("guard_tests.py",
                     self.bash_payload("rm tests/test_x.py"), self.root)
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_bash_rm_nontest_allowed(self):
        r = run_hook("guard_tests.py",
                     self.bash_payload("rm src/app.py"), self.root)
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_fail_open_garbage(self):
        r = run_hook("guard_tests.py", None, self.root, raw_stdin="}{")
        self.assertEqual(r.returncode, 0)


class TestNoSlop(Base):
    def test_em_dash_blocked(self):
        text = "This is great — really great."
        r = run_hook("no_slop.py",
                     self.edit_payload("Write", "docs/x.md", text), self.root)
        self.assertEqual(r.returncode, 2, r.stderr)

    def test_phrase_blocked(self):
        r = run_hook("no_slop.py",
                     self.edit_payload("Write", "docs/x.md",
                                       "This is a paradigm shift for us."),
                     self.root)
        self.assertEqual(r.returncode, 2)

    def test_clean_allowed(self):
        r = run_hook("no_slop.py",
                     self.edit_payload("Write", "src/app.py",
                                       "x = 1  # plain ascii only"),
                     self.root)
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_state_path_skipped(self):
        text = "log line — with em dash"
        r = run_hook("no_slop.py",
                     self.edit_payload("Write",
                                       "company/state/adherence.log", text),
                     self.root)
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_fail_open_garbage(self):
        r = run_hook("no_slop.py", None, self.root, raw_stdin="nope")
        self.assertEqual(r.returncode, 0)


class TestGuardModels(Base):
    MANIFEST = {"version": 1, "roles": {"developer": "opus",
                                        "architect": "opus"}}

    def write_manifest(self, obj=None):
        self.write("company/models.json",
                   json.dumps(obj if obj is not None else self.MANIFEST))

    def spawn_payload(self, tool="Task", **fields):
        return {"hook_event_name": "PreToolUse", "tool_name": tool,
                "tool_input": dict(fields), "cwd": self.root}

    def write_agent(self, role, model):
        self.write(".claude/agents/%s.md" % role,
                   "---\nname: %s\nmodel: %s\n---\nbody\n" % (role, model))

    # --- mode a: spawn override -------------------------------------------
    def test_spawn_override_conflict_blocked(self):
        self.write_manifest()
        r = run_hook("guard_models.py",
                     self.spawn_payload(subagent_type="developer",
                                        model="haiku"), self.root)
        self.assertEqual(r.returncode, 2, r.stderr)
        self.assertIn("developer", r.stderr)
        self.assertIn("haiku", r.stderr)
        self.assertIn("opus", r.stderr)

    def test_spawn_override_matching_allowed(self):
        self.write_manifest()
        r = run_hook("guard_models.py",
                     self.spawn_payload(subagent_type="developer",
                                        model="opus"), self.root)
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_spawn_no_override_allowed(self):
        self.write_manifest()
        r = run_hook("guard_models.py",
                     self.spawn_payload(subagent_type="developer"), self.root)
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_spawn_unknown_type_allowed(self):
        self.write_manifest()
        r = run_hook("guard_models.py",
                     self.spawn_payload(subagent_type="random-helper",
                                        model="haiku"), self.root)
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_spawn_agent_toolname_and_agent_type_field(self):
        # The Agent tool name plus the agent_type fallback field both work.
        self.write_manifest()
        r = run_hook("guard_models.py",
                     self.spawn_payload(tool="Agent", agent_type="architect",
                                        model="sonnet"), self.root)
        self.assertEqual(r.returncode, 2, r.stderr)

    def test_spawn_hotfix_bypass_logs(self):
        self.write_manifest()
        self.set_task({"task": "hf", "type": "hotfix"})
        r = run_hook("guard_models.py",
                     self.spawn_payload(subagent_type="developer",
                                        model="haiku"), self.root)
        self.assertEqual(r.returncode, 0, r.stderr)
        log = os.path.join(self.root, "company", "state", "adherence.log")
        self.assertIn("BYPASS", open(log).read())

    # --- mode b: frontmatter edit -----------------------------------------
    def test_frontmatter_conflict_blocked(self):
        self.write_manifest()
        r = run_hook("guard_models.py",
                     self.edit_payload("Write", ".claude/agents/developer.md",
                                       "---\nname: developer\nmodel: haiku\n"
                                       "---\nbody\n"), self.root)
        self.assertEqual(r.returncode, 2, r.stderr)
        self.assertIn("models/claude.json", r.stderr)

    def test_frontmatter_unchanged_allowed(self):
        self.write_manifest()
        r = run_hook("guard_models.py",
                     self.edit_payload("Write", ".claude/agents/developer.md",
                                       "---\nname: developer\nmodel: opus\n"
                                       "---\nbody\n"), self.root)
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_frontmatter_non_model_edit_allowed(self):
        self.write_manifest()
        r = run_hook("guard_models.py",
                     self.edit_payload("Edit", ".claude/agents/developer.md",
                                       "some prose with no model line"),
                     self.root)
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_frontmatter_role_not_in_manifest_allowed(self):
        self.write_manifest()
        r = run_hook("guard_models.py",
                     self.edit_payload("Write", ".claude/agents/mascot.md",
                                       "---\nmodel: haiku\n---\n"), self.root)
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_frontmatter_unblocks_after_manifest_change(self):
        # Editing models.json first legitimately unblocks the frontmatter edit.
        self.write_manifest({"version": 1, "roles": {"developer": "sonnet"}})
        r = run_hook("guard_models.py",
                     self.edit_payload("Write", ".claude/agents/developer.md",
                                       "---\nmodel: sonnet\n---\n"), self.root)
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_manifest_missing_fail_open(self):
        r = run_hook("guard_models.py",
                     self.spawn_payload(subagent_type="developer",
                                        model="haiku"), self.root)
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_fail_open_garbage(self):
        self.write_manifest()
        r = run_hook("guard_models.py", None, self.root, raw_stdin="}{ nope")
        self.assertEqual(r.returncode, 0)

    # --- mode c: --check CLI ----------------------------------------------
    def test_check_agreement_exits_zero(self):
        self.write_manifest()
        self.write_agent("developer", "opus")
        self.write_agent("architect", "opus")
        r = run_cli("guard_models.py", ["--check"], self.root)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    def test_check_mismatch_exits_one(self):
        self.write_manifest()
        self.write_agent("developer", "haiku")
        self.write_agent("architect", "opus")
        r = run_cli("guard_models.py", ["--check"], self.root)
        self.assertEqual(r.returncode, 1, r.stdout)
        self.assertIn("developer", r.stdout)

    def test_check_missing_declaration_exits_one(self):
        self.write_manifest()
        # architect present, developer file has no model line
        self.write(".claude/agents/developer.md", "---\nname: developer\n---\n")
        self.write_agent("architect", "opus")
        r = run_cli("guard_models.py", ["--check"], self.root)
        self.assertEqual(r.returncode, 1, r.stdout)


class TestGuardModelsBuiltins(Base):
    # Traceability (FR-MRA-13 - this class is the builtins regression suite):
    #   FR-MRA-01 shipped template shape -> test_template_and_doctrine_shipped
    #   FR-MRA-02 load_builtins fail-open -> test_builtin_spawn_no_builtins_section_fail_open
    #   FR-MRA-03 + BR-MRA-01 decision matrix -> bare / wrong-override / matching tests
    #   FR-MRA-04 + BR-MRA-02 roles precedence -> test_roles_win_over_builtins_precedence
    #   FR-MRA-05 hotfix bypass -> test_builtin_spawn_hotfix_bypass_logs
    #   BR-MRA-03 fail-open conditions -> test_builtin_spawn_no_builtins_section_fail_open
    #   FR-MRA-06 check ignores builtins -> test_check_green_with_builtins_and_wiring
    #   FR-MRA-07 + BR-MRA-04 wiring assertion -> test_check_red_when_wiring_missing
    #   FR-MRA-08 shipped wiring regression -> test_repo_settings_wires_guard_models_under_task
    #   FR-MRA-11 / FR-MRA-12 Workflow doctrine -> test_template_and_doctrine_shipped
    #
    # A manifest that opts into builtin enforcement. "developer" appears in
    # BOTH roles and builtins on purpose, to exercise roles-vs-builtins
    # precedence.
    MANIFEST = {
        "version": 1,
        "roles": {"developer": "opus"},
        "builtins": {
            "$comment": "built-in agent types with no frontmatter pin",
            "Explore": "opus",
            "general-purpose": "opus",
            "Plan": "opus",
            "claude": "opus",
            "developer": "opus",
        },
    }

    def write_manifest(self, obj=None):
        self.write("company/models.json",
                   json.dumps(obj if obj is not None else self.MANIFEST))

    def spawn_payload(self, tool="Task", **fields):
        return {"hook_event_name": "PreToolUse", "tool_name": tool,
                "tool_input": dict(fields), "cwd": self.root}

    def write_agent(self, role, model):
        self.write(".claude/agents/%s.md" % role,
                   "---\nname: %s\nmodel: %s\n---\nbody\n" % (role, model))

    def write_settings(self, obj):
        self.write(".claude/settings.json", json.dumps(obj))

    def wired_settings(self):
        # A PreToolUse group whose matcher covers Task and whose hooks run
        # guard_models.py - the shape the installer ships.
        return {"hooks": {"PreToolUse": [
            {"matcher": "Task|Agent", "hooks": [
                {"type": "command",
                 "command": "python3 .claude/hooks/guard_models.py"}]}]}}

    # --- builtin spawn enforcement ----------------------------------------
    def test_builtin_spawn_bare_blocked(self):
        # A builtin type with no model override would inherit the session
        # model - block, and the fix names the required pin.
        self.write_manifest()
        r = run_hook("guard_models.py",
                     self.spawn_payload(subagent_type="Explore"), self.root)
        self.assertEqual(r.returncode, 2, r.stderr)
        self.assertIn("Explore", r.stderr)
        self.assertIn("session model", r.stderr)
        self.assertIn("Fix: pass model: 'opus'", r.stderr)

    def test_builtin_spawn_wrong_override_blocked(self):
        # The near-miss fail-open case: a wrong override must BLOCK (exit 2)
        # and the message names both the override and the required pin. A
        # format-arg mismatch here once made the hook fail open - this pins it.
        self.write_manifest()
        r = run_hook("guard_models.py",
                     self.spawn_payload(subagent_type="Plan", model="haiku"),
                     self.root)
        self.assertEqual(r.returncode, 2, r.stderr)
        self.assertIn("Plan", r.stderr)
        self.assertIn("haiku", r.stderr)
        self.assertIn("Fix: pass model: 'opus'", r.stderr)

    def test_builtin_spawn_matching_override_allowed(self):
        self.write_manifest()
        r = run_hook("guard_models.py",
                     self.spawn_payload(subagent_type="Explore",
                                        model="opus"), self.root)
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_builtin_spawn_hotfix_bypass_logs(self):
        self.write_manifest()
        self.set_task({"task": "hf", "type": "hotfix"})
        r = run_hook("guard_models.py",
                     self.spawn_payload(subagent_type="Explore"), self.root)
        self.assertEqual(r.returncode, 0, r.stderr)
        log = os.path.join(self.root, "company", "state", "adherence.log")
        self.assertIn("BYPASS", open(log).read())

    def test_builtin_spawn_no_builtins_section_fail_open(self):
        # An old manifest without a builtins section leaves builtin
        # enforcement inert - a bare builtin spawn is allowed.
        self.write_manifest({"version": 1, "roles": {"developer": "opus"}})
        r = run_hook("guard_models.py",
                     self.spawn_payload(subagent_type="Explore"), self.root)
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_roles_win_over_builtins_precedence(self):
        # "developer" is in both roles and builtins. The roles branch decides:
        # a bare role spawn inherits the manifest model and is ALLOWED, whereas
        # the builtins branch would have BLOCKED a bare spawn. Exit 0 proves
        # roles governed.
        self.write_manifest()
        r = run_hook("guard_models.py",
                     self.spawn_payload(subagent_type="developer"), self.root)
        self.assertEqual(r.returncode, 0, r.stderr)

    # --- --check wiring assertion -----------------------------------------
    def test_check_green_with_builtins_and_wiring(self):
        self.write_manifest()
        self.write_agent("developer", "opus")
        self.write_settings(self.wired_settings())
        r = run_cli("guard_models.py", ["--check"], self.root)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        # No builtin type is ever demanded as an agent file / reported as a
        # mismatch.
        self.assertNotIn("Explore", r.stdout)
        self.assertNotIn("mismatches", r.stdout)

    def test_check_red_when_wiring_missing(self):
        self.write_manifest()
        self.write_agent("developer", "opus")
        # settings.json present but with no Task-covering guard_models matcher.
        self.write_settings({"hooks": {"PreToolUse": [
            {"matcher": "Edit|Write", "hooks": [
                {"type": "command",
                 "command": "python3 .claude/hooks/guard_frozen.py"}]}]}})
        r = run_cli("guard_models.py", ["--check"], self.root)
        self.assertEqual(r.returncode, 1, r.stdout)
        self.assertIn("spawn wiring", r.stdout)

    def test_repo_settings_wires_guard_models_under_task(self):
        # Regression on THIS repo's shipped settings.json: guard_models.py is
        # registered under a PreToolUse matcher that covers Task. Presence, not
        # position; names parsed from JSON, never hardcoded matcher strings.
        repo_root = os.path.abspath(
            os.path.join(os.path.dirname(__file__), "..", ".."))
        with open(os.path.join(repo_root, ".claude", "settings.json")) as f:
            settings = json.load(f)
        found = False
        for group in settings["hooks"]["PreToolUse"]:
            matcher = group.get("matcher") or ""
            if "Task" not in matcher.split("|"):
                continue
            for h in group.get("hooks") or []:
                if "guard_models.py" in (h.get("command") or ""):
                    found = True
        self.assertTrue(
            found,
            "repo .claude/settings.json must wire guard_models.py under a "
            "Task-covering PreToolUse matcher")

    def test_repo_settings_ships_spawn_depth_env(self):
        # Regression on THIS repo's shipped settings.json: the subagent spawn
        # depth env var must ship at the STRING "2" so every fresh install AND
        # every existing install on its next update carries it. Claude Code
        # 2.1.21 defaulted CLAUDE_CODE_MAX_SUBAGENT_SPAWN_DEPTH to 1, which
        # flattens the org (a tech-lead can no longer spawn its dev/QA). This
        # is the auto-update-era guard: if the template ever ships without the
        # env var, the whole hierarchy silently breaks. Value parsed from JSON.
        repo_root = os.path.abspath(
            os.path.join(os.path.dirname(__file__), "..", ".."))
        with open(os.path.join(repo_root, ".claude", "settings.json")) as f:
            settings = json.load(f)
        env = settings.get("env") or {}
        self.assertEqual(
            env.get("CLAUDE_CODE_MAX_SUBAGENT_SPAWN_DEPTH"), "2",
            "repo .claude/settings.json must ship env "
            "CLAUDE_CODE_MAX_SUBAGENT_SPAWN_DEPTH at the string \"2\"")

    def test_template_and_doctrine_shipped(self):
        # FR-MRA-01: the shipped models.json template pins the four built-in
        # types. FR-MRA-11 / FR-MRA-12: the Workflow-tool doctrine (outside
        # hook enforcement, forbidden by default) is present in METHOD.md and
        # COMPANY.md - both ship in the overwrite payload, so dropping
        # either regresses every install on its next update.
        repo_root = os.path.abspath(
            os.path.join(os.path.dirname(__file__), "..", ".."))
        with open(os.path.join(repo_root, "company", "models", "claude.json")) as f:
            manifest = json.load(f)
        builtins = manifest.get("builtins") or {}
        # The pin must EXIST for guard_models to have anything to enforce.
        # Which tier it names is a routing decision, not a doctrine one -
        # Explore is pinned to sonnet (DECISIONS: read-only fan-out search
        # does not need the top tier), the rest stay opus.
        for builtin_type in ("Explore", "general-purpose", "Plan", "claude"):
            self.assertIn(builtin_type, builtins)
            self.assertIn(builtins[builtin_type],
                          ("opus", "sonnet", "haiku"),
                          "{} pin must name a real model tier".format(
                              builtin_type))
        method = open(os.path.join(repo_root, "company", "METHOD.md")).read()
        orch = open(os.path.join(repo_root, "COMPANY.md")).read()
        for text in (method, orch):
            self.assertIn("Workflow tool", text)
            self.assertIn("FORBIDDEN by default", text)


class TestGateStampAndCommit(Base):
    def configure_gates(self):
        self.write("company/gates.config", json.dumps(
            {"gates": [{"name": "tests"}]}))

    def set_branch(self, name):
        # init_git lands on the git-default branch (master or main depending
        # on the host git config), so pin it explicitly for branch-rule tests.
        git(self.root, "checkout", "-B", name)

    def test_stamp_green_check_passes(self):
        self.init_git()
        self.stamp({"gates": [{"name": "tests", "ok": True}]})
        r = run_cli("gate_stamp.py", ["--check"], self.root)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    def test_stamp_red_check_fails(self):
        self.init_git()
        self.stamp({"gates": [{"name": "tests", "ok": False}]})
        r = run_cli("gate_stamp.py", ["--check"], self.root)
        self.assertEqual(r.returncode, 1)

    def test_stale_stamp_detected(self):
        self.init_git()
        self.stamp({"gates": [{"name": "tests", "ok": True}]})
        # mutate the working tree after stamping -> work hash changes
        self.write("newfile.py", "print(1)")
        git(self.root, "add", "newfile.py")
        r = run_cli("gate_stamp.py", ["--check"], self.root)
        self.assertEqual(r.returncode, 1)
        self.assertIn("stale", r.stdout.lower())

    def test_commit_allowed_when_no_stamp(self):
        # DECISIONS #25: the stamp is not a commit lock.
        self.init_git()
        self.configure_gates()
        r = run_hook("guard_commit.py",
                     self.bash_payload("git commit -m wip"), self.root)
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_commit_allowed_when_green(self):
        self.init_git()
        self.configure_gates()
        self.stamp({"gates": [{"name": "tests", "ok": True}]})
        r = run_hook("guard_commit.py",
                     self.bash_payload("git commit -m done"), self.root)
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_commit_allowed_when_red_stamp(self):
        self.init_git()
        self.configure_gates()
        self.stamp({"gates": [{"name": "tests", "ok": False}]})
        r = run_hook("guard_commit.py",
                     self.bash_payload("git commit -m wip"), self.root)
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_commit_allowed_when_stale_stamp(self):
        self.init_git()
        self.configure_gates()
        self.stamp({"gates": [{"name": "tests", "ok": True}]})
        self.write("newfile.py", "print(1)")
        r = run_hook("guard_commit.py",
                     self.bash_payload("git commit -m wip"), self.root)
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_commit_no_gates_config_does_not_need_a_bypass(self):
        # Stamp does not apply at commit, so there is nothing to bypass.
        self.init_git()
        r = run_hook("guard_commit.py",
                     self.bash_payload("git commit -m x"), self.root)
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_commit_placeholder_only_gates_does_not_need_a_bypass(self):
        self.init_git()
        self.write("company/gates.config", json.dumps({"gates": [
            {"name": "tests", "command": "echo 'CONFIGURE ME' && exit 1",
             "blocking": True},
            {"name": "lint", "command": "echo 'CONFIGURE ME' && exit 1",
             "blocking": True},
        ]}))
        r = run_hook("guard_commit.py",
                     self.bash_payload("git commit -m founding"), self.root)
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_merge_on_main_blocked_when_no_stamp(self):
        self.init_git()
        self.set_branch("main")
        self.configure_gates()
        r = run_hook("guard_commit.py",
                     self.bash_payload("git merge task/x"), self.root)
        self.assertEqual(r.returncode, 2, r.stderr)
        self.assertIn("requires green, fresh gates", r.stderr)
        self.assertIn("merge onto a protected branch", r.stderr)

    def test_merge_on_main_blocked_when_red(self):
        self.init_git()
        self.set_branch("main")
        self.configure_gates()
        self.stamp({"gates": [{"name": "tests", "ok": False}]})
        r = run_hook("guard_commit.py",
                     self.bash_payload("git merge task/x"), self.root)
        self.assertEqual(r.returncode, 2, r.stderr)
        self.assertIn("requires green, fresh gates", r.stderr)

    def test_merge_on_main_blocked_when_stale(self):
        self.init_git()
        self.set_branch("main")
        self.configure_gates()
        self.stamp({"gates": [{"name": "tests", "ok": True}]})
        self.write("newfile.py", "print(1)")
        r = run_hook("guard_commit.py",
                     self.bash_payload("git merge task/x"), self.root)
        self.assertEqual(r.returncode, 2, r.stderr)
        self.assertIn("stale", r.stderr.lower())

    def test_merge_on_main_allowed_when_green(self):
        self.init_git()
        self.set_branch("main")
        self.configure_gates()
        self.stamp({"gates": [{"name": "tests", "ok": True}]})
        r = run_hook("guard_commit.py",
                     self.bash_payload("git merge task/x"), self.root)
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_merge_on_task_branch_allowed_when_no_stamp(self):
        self.init_git()
        self.configure_gates()
        self.set_branch("task/feat-x")
        r = run_hook("guard_commit.py",
                     self.bash_payload("git merge main"), self.root)
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_merge_on_main_bypass_no_gates_config(self):
        self.init_git()
        self.set_branch("main")
        r = run_hook("guard_commit.py",
                     self.bash_payload("git merge task/x"), self.root)
        self.assertEqual(r.returncode, 0, r.stderr)
        log = os.path.join(self.root, "company", "state", "adherence.log")
        contents = open(log).read()
        self.assertIn("BYPASS", contents)
        self.assertIn("no gates configured", contents)

    def test_merge_on_main_bypass_placeholder_only_gates(self):
        self.init_git()
        self.set_branch("main")
        self.write("company/gates.config", json.dumps({"gates": [
            {"name": "tests", "command": "echo 'CONFIGURE ME' && exit 1",
             "blocking": True},
        ]}))
        r = run_hook("guard_commit.py",
                     self.bash_payload("git merge task/x"), self.root)
        self.assertEqual(r.returncode, 0, r.stderr)
        log = os.path.join(self.root, "company", "state", "adherence.log")
        self.assertIn("CONFIGURE-ME placeholders", open(log).read())

    def test_merge_on_main_enforced_once_any_real_gate_exists(self):
        self.init_git()
        self.set_branch("main")
        self.write("company/gates.config", json.dumps({"gates": [
            {"name": "tests", "command": "true", "blocking": True},
            {"name": "lint", "command": "echo 'CONFIGURE ME' && exit 1",
             "blocking": True},
        ]}))
        r = run_hook("guard_commit.py",
                     self.bash_payload("git merge task/x"), self.root)
        self.assertEqual(r.returncode, 2, r.stderr)

    def test_merge_on_main_hotfix_bypass_logged(self):
        self.init_git()
        self.set_branch("main")
        self.configure_gates()
        self.set_task({"task": "hf", "type": "hotfix"})
        r = run_hook("guard_commit.py",
                     self.bash_payload("git merge task/x"), self.root)
        self.assertEqual(r.returncode, 0, r.stderr)
        log = os.path.join(self.root, "company", "state", "adherence.log")
        contents = open(log).read()
        self.assertIn("BYPASS", contents)
        self.assertIn("hotfix mode", contents)

    def test_commit_bypass_hotfix(self):
        self.init_git()
        self.configure_gates()
        self.set_task({"task": "hf", "type": "hotfix"})
        r = run_hook("guard_commit.py",
                     self.bash_payload("git commit -m x"), self.root)
        self.assertEqual(r.returncode, 0, r.stderr)

    # --- all-work-on-task-branches rule ----------------------------------
    def test_commit_on_main_with_task_blocked(self):
        self.init_git()
        self.set_branch("main")
        self.configure_gates()
        self.stamp({"gates": [{"name": "tests", "ok": True}]})
        self.set_task({"task": "feat-x", "type": "feature"})
        r = run_hook("guard_commit.py",
                     self.bash_payload("git commit -m wip"), self.root)
        self.assertEqual(r.returncode, 2, r.stderr)
        # message names the task slug and the task/ branch recipe
        self.assertIn("feat-x", r.stderr)
        self.assertIn("task/feat-x", r.stderr)
        self.assertIn("git worktree add", r.stderr)

    def test_commit_on_main_no_task_allowed_founding(self):
        # No active task: founding commit path, exempt from the branch rule.
        self.init_git()
        self.set_branch("main")
        r = run_hook("guard_commit.py",
                     self.bash_payload("git commit -m founding"), self.root)
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_commit_on_task_branch_with_task_allowed(self):
        # On a task branch the branch rule is silent; green stamp isolates it.
        self.init_git()
        self.configure_gates()
        self.set_branch("task/feat-x")
        self.set_task({"task": "feat-x", "type": "feature"})
        self.stamp({"gates": [{"name": "tests", "ok": True}]})
        r = run_hook("guard_commit.py",
                     self.bash_payload("git commit -m done"), self.root)
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_commit_on_main_hotfix_allowed_bypass_logged(self):
        self.init_git()
        self.set_branch("main")
        self.configure_gates()
        self.set_task({"task": "hf", "type": "hotfix"})
        r = run_hook("guard_commit.py",
                     self.bash_payload("git commit -m x"), self.root)
        self.assertEqual(r.returncode, 0, r.stderr)
        log = os.path.join(self.root, "company", "state", "adherence.log")
        contents = open(log).read()
        self.assertIn("BYPASS", contents)
        self.assertIn("hotfix commit on protected branch", contents)

    def test_merge_on_main_with_task_not_blocked_by_branch_rule(self):
        # merge is the owner's local integration; the branch rule ignores it.
        # Green stamp isolates the branch rule from the gate-stamp check.
        self.init_git()
        self.set_branch("main")
        self.configure_gates()
        self.set_task({"task": "feat-x", "type": "feature"})
        self.stamp({"gates": [{"name": "tests", "ok": True}]})
        r = run_hook("guard_commit.py",
                     self.bash_payload("git merge task/feat-x"), self.root)
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_commit_detached_head_fails_open(self):
        # Detached HEAD -> current_branch is unknown -> branch rule allows.
        # Green stamp isolates it from the gate-stamp check.
        self.init_git()
        self.configure_gates()
        self.set_task({"task": "feat-x", "type": "feature"})
        self.stamp({"gates": [{"name": "tests", "ok": True}]})
        head = git(self.root, "rev-parse", "HEAD").stdout.strip()
        git(self.root, "checkout", head)
        r = run_hook("guard_commit.py",
                     self.bash_payload("git commit -m wip"), self.root)
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_commit_no_git_fails_open(self):
        # No git repo at all -> branch unknown -> branch rule allows.
        self.set_task({"task": "feat-x", "type": "feature"})
        r = run_hook("guard_commit.py",
                     self.bash_payload("git commit -m wip"), self.root)
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_commit_worktree_branch_from_cwd(self):
        # #26: the branch check must reflect the tree the git command runs in.
        # Main checkout sits on `main`; a worktree checks out task/feat-x. A
        # commit whose payload cwd is the worktree is ALLOWED; the same commit
        # whose cwd is the main checkout is BLOCKED by the branch rule - even
        # though CLAUDE_PROJECT_DIR (root) is the main checkout in both cases.
        self.init_git()
        self.set_branch("main")
        self.configure_gates()
        self.set_task({"task": "feat-x", "type": "feature"})
        wt = self.root + "-wt"
        self.addCleanup(shutil.rmtree, wt, ignore_errors=True)
        self.addCleanup(lambda: git(self.root, "worktree", "prune"))
        r = git(self.root, "worktree", "add", wt, "-b", "task/feat-x")
        self.assertEqual(r.returncode, 0, r.stderr)
        # Stamp last so root's work hash matches at hook time.
        self.stamp({"gates": [{"name": "tests", "ok": True}]})

        allowed = {"hook_event_name": "PreToolUse", "tool_name": "Bash",
                   "tool_input": {"command": "git commit -m done"}, "cwd": wt}
        r = run_hook("guard_commit.py", allowed, self.root)
        self.assertEqual(r.returncode, 0, r.stderr)

        blocked = {"hook_event_name": "PreToolUse", "tool_name": "Bash",
                   "tool_input": {"command": "git commit -m done"},
                   "cwd": self.root}
        r = run_hook("guard_commit.py", blocked, self.root)
        self.assertEqual(r.returncode, 2, r.stderr)
        self.assertIn("task/feat-x", r.stderr)

    def test_push_to_main_blocked(self):
        self.init_git()
        r = run_hook("guard_commit.py",
                     self.bash_payload("git push origin main"), self.root)
        self.assertEqual(r.returncode, 2, r.stderr)
        self.assertIn("protected", r.stderr.lower())

    def test_push_to_feature_allowed(self):
        self.init_git()
        r = run_hook("guard_commit.py",
                     self.bash_payload("git push origin feature/x"), self.root)
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_checksum_tamper_detected(self):
        self.init_git()
        self.stamp({"gates": [{"name": "tests", "ok": True}]})
        path = os.path.join(self.root, "company", "state", "gates.status")
        data = json.load(open(path))
        data["status"] = "green"
        data["gates"] = [{"name": "tests", "ok": True, "detail": "forged"}]
        json.dump(data, open(path, "w"))
        r = run_cli("gate_stamp.py", ["--check"], self.root)
        self.assertEqual(r.returncode, 1)
        self.assertIn("checksum", r.stdout.lower())


class TestSessionStart(Base):
    def test_digest_emitted(self):
        self.write("company/state/RESUME.md", "resume line one\nline two")
        self.write("company/state/STATUS.md", "status here")
        self.set_task({"task": "x", "type": "feature",
                       "brief": "company/briefs/b.md"})
        payload = {"hook_event_name": "SessionStart", "cwd": self.root}
        r = run_hook("session_start.py", payload, self.root)
        self.assertEqual(r.returncode, 0)
        self.assertIn("state digest", r.stdout)
        self.assertIn("resume line one", r.stdout)
        self.assertIn("active-task", r.stdout)

    def test_silent_when_no_state(self):
        payload = {"hook_event_name": "SessionStart", "cwd": self.root}
        r = run_hook("session_start.py", payload, self.root)
        self.assertEqual(r.returncode, 0)
        self.assertEqual(r.stdout.strip(), "")


class TestGatesDetect(Base):
    """gates_detect.py CLI. Tool presence is environment-dependent, so
    assertions target what is deterministic: parsed output JSON, the
    placeholder-replacement rule, the preserve-real-config rule, and the
    no-stack case. python3 is assumed present (the hooks require it)."""

    def detect_json(self, args):
        r = run_cli("gates_detect.py", args, self.root)
        self.assertEqual(r.returncode, 0, r.stderr)
        line = None
        for ln in r.stdout.splitlines():
            if ln.startswith("GATES_JSON: "):
                line = ln[len("GATES_JSON: "):]
        self.assertIsNotNone(line, "no GATES_JSON line in:\n" + r.stdout)
        return json.loads(line), r

    def config_path(self):
        return os.path.join(self.root, "company", "gates.config")

    def test_node_project_detected(self):
        self.write("package.json", json.dumps(
            {"scripts": {"test": "jest", "lint": "eslint ."},
             "devDependencies": {"typescript": "^5"}}))
        obj, _ = self.detect_json([])
        self.assertIn("package.json", obj["stacks"])
        self.assertEqual(obj["package_manager"], "npm")
        # tests + lint + typecheck appear across proposed and/or skipped.
        names = {g["name"] for g in obj["proposed"]}
        names |= {g["name"] for g in obj["skipped"]}
        self.assertIn("tests", names)
        self.assertIn("lint", names)
        self.assertIn("typecheck", names)
        # skipped entries carry the missing-tool reason.
        for g in obj["skipped"]:
            self.assertEqual(g["reason"], "detected_but_missing_tool")

    def test_pnpm_lockfile_picks_pnpm(self):
        self.write("pnpm-lock.yaml", "")
        self.write("package.json", json.dumps({"scripts": {"test": "vitest"}}))
        obj, _ = self.detect_json([])
        self.assertEqual(obj["package_manager"], "pnpm")

    def test_python_pytest_proposed(self):
        self.write("pyproject.toml", "[tool.ruff]\n[tool.mypy]\n")
        obj, _ = self.detect_json([])
        self.assertIn("python", obj["stacks"])
        cmds = {g["command"] for g in obj["proposed"]}
        # python3 is invocable, so the pytest gate is always proposed.
        self.assertIn("python3 -m pytest", cmds)

    def test_write_replaces_placeholder_config(self):
        self.write("pyproject.toml", "[project]\nname = 'x'\n")
        self.write("company/gates.config", json.dumps({"gates": [
            {"name": "tests",
             "command": "echo 'CONFIGURE ME' && exit 1", "blocking": True}]}))
        obj, _ = self.detect_json(["--write"])
        self.assertEqual(obj["status"], "wrote")
        self.assertTrue(obj["wrote"])
        cfg = json.load(open(self.config_path()))
        commands = [g["command"] for g in cfg["gates"]]
        self.assertIn("python3 -m pytest", commands)
        for cmd in commands:
            self.assertNotIn("CONFIGURE ME", cmd)

    def test_write_preserves_real_config(self):
        self.write("pyproject.toml", "[project]\nname = 'x'\n")
        real = {"gates": [{"name": "tests",
                           "command": "pytest -q", "blocking": True}]}
        self.write("company/gates.config", json.dumps(real))
        obj, _ = self.detect_json(["--write"])
        self.assertEqual(obj["status"], "preserved_existing")
        self.assertFalse(obj["wrote"])
        cfg = json.load(open(self.config_path()))
        self.assertEqual(cfg["gates"][0]["command"], "pytest -q")

    def test_no_stack_leaves_config_untouched(self):
        obj, r = self.detect_json(["--write"])
        self.assertEqual(obj["status"], "no_stack")
        self.assertFalse(obj["wrote"])
        self.assertIn("no stack detected", r.stdout)
        self.assertFalse(os.path.exists(self.config_path()))

    def test_gates_ordered_cheap_to_expensive(self):
        # A Makefile with lint + test targets: both use `make`, always present
        # is not guaranteed, so assert ordering only when both are proposed.
        self.write("Makefile", "lint:\n\techo l\ntest:\n\techo t\n")
        obj, _ = self.detect_json([])
        names = [g["name"] for g in obj["proposed"]]
        if "lint" in names and "tests" in names:
            self.assertLess(names.index("lint"), names.index("tests"))

    def test_models_gate_proposed_for_node(self):
        # The stack-independent models gate rides in every proposal and is
        # ordered before the test gate.
        self.write("package.json", json.dumps({"scripts": {"test": "jest"}}))
        obj, _ = self.detect_json([])
        names = [g["name"] for g in obj["proposed"]]
        self.assertIn("models", names)
        cmds = {g["command"] for g in obj["proposed"]}
        self.assertIn("python3 .claude/hooks/guard_models.py --check", cmds)
        if "tests" in names:
            self.assertLess(names.index("models"), names.index("tests"))

    def test_models_gate_proposed_for_no_stack(self):
        # No language stack: config stays untouched, but the models gate is
        # still surfaced in the proposal.
        obj, r = self.detect_json(["--write"])
        self.assertEqual(obj["status"], "no_stack")
        self.assertFalse(obj["wrote"])
        names = [g["name"] for g in obj["proposed"]]
        self.assertIn("models", names)
        self.assertFalse(os.path.exists(self.config_path()))

    # --- wave 2 proposals: witnesses first, trace conditional, audit last ---
    def write_witnesses(self, n):
        ws = [{"id": "W-%03d" % (i + 1), "task": "t", "file": "x",
               "must_contain": "y", "regex": False, "why": "z",
               "added_at": "2026-01-01T00:00Z"} for i in range(n)]
        self.write("company/witnesses.json",
                   json.dumps({"version": 1, "witnesses": ws,
                               "checksum": "unchecked-here"}))

    def test_witnesses_gate_first_when_registry_seeded(self):
        self.write("package.json", json.dumps({"scripts": {"test": "jest"}}))
        self.write_witnesses(2)
        obj, _ = self.detect_json([])
        names = [g["name"] for g in obj["proposed"]]
        self.assertEqual(names[0], "witnesses")
        self.assertIn("models", names)
        self.assertLess(names.index("witnesses"), names.index("models"))
        cmds = {g["command"] for g in obj["proposed"]}
        self.assertIn("python3 .claude/hooks/witness_check.py", cmds)

    def test_witnesses_gate_absent_without_registry(self):
        self.write("package.json", json.dumps({"scripts": {"test": "jest"}}))
        obj, _ = self.detect_json([])
        self.assertNotIn("witnesses", [g["name"] for g in obj["proposed"]])

    def test_witnesses_gate_absent_when_registry_empty(self):
        self.write("package.json", json.dumps({"scripts": {"test": "jest"}}))
        self.write("company/witnesses.json",
                   json.dumps({"version": 1, "witnesses": [],
                               "checksum": "x"}))
        obj, _ = self.detect_json([])
        self.assertNotIn("witnesses", [g["name"] for g in obj["proposed"]])

    def test_trace_gate_conditional_on_fr_spec(self):
        self.write("package.json", json.dumps({"scripts": {"test": "jest"}}))
        obj, _ = self.detect_json([])
        self.assertNotIn("trace", [g["name"] for g in obj["proposed"]])
        # A spec carrying an FR id switches the trace gate on.
        self.write("company/specs/feature-x.md",
                   "# spec\n\nFR-AUTH-01 the user can do a thing.\n")
        obj2, _ = self.detect_json([])
        names = [g["name"] for g in obj2["proposed"]]
        self.assertIn("trace", names)
        cmds = {g["command"] for g in obj2["proposed"]}
        self.assertIn("python3 .claude/hooks/trace_check.py", cmds)
        if "tests" in names:
            self.assertLess(names.index("tests"), names.index("trace"))
        audit_idx = [i for i, n in enumerate(names) if n.startswith("audit")]
        if audit_idx:
            self.assertLess(names.index("trace"), audit_idx[0])

    def test_trace_gate_short_fr_form(self):
        self.write("package.json", json.dumps({"scripts": {"test": "jest"}}))
        self.write("company/specs/s.md", "FR-3 a short-form requirement.\n")
        obj, _ = self.detect_json([])
        self.assertIn("trace", [g["name"] for g in obj["proposed"]])

    def test_audit_gate_last_in_proposal(self):
        self.write("package.json", json.dumps({"scripts": {"test": "jest"}}))
        self.write_witnesses(1)
        self.write("company/specs/s.md", "FR-1 thing\n")
        obj, _ = self.detect_json([])
        names = [g["name"] for g in obj["proposed"]]
        union = names + [g["name"] for g in obj["skipped"]]
        self.assertTrue(
            any(n.startswith("audit") for n in union),
            "a node stack must carry an audit gate (proposed or skipped)")
        if any(n.startswith("audit") for n in names):
            self.assertTrue(
                names[-1].startswith("audit"),
                "audit must be last in proposal order: %r" % names)

    def test_audit_node_pnpm_command(self):
        self.write("pnpm-lock.yaml", "")
        self.write("package.json", json.dumps({"scripts": {"test": "vitest"}}))
        obj, _ = self.detect_json([])
        union = obj["proposed"] + obj["skipped"]
        audit = [g for g in union if g["name"].startswith("audit")]
        self.assertTrue(audit, "expected an audit gate")
        self.assertEqual(audit[0]["command"],
                         "pnpm audit --prod --audit-level=high")


if __name__ == "__main__":
    unittest.main(verbosity=2)
