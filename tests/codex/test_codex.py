"""Test the packaged harness in disposable repos. No Codex account or network."""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import subprocess
import tempfile
import threading
import unittest


REPO = Path(__file__).resolve().parents[2]
CLI = REPO / "bin/claude-company.js"


def run(root, *argv, **kwargs):
    return subprocess.run(argv, cwd=root, text=True, capture_output=True, **kwargs)


def install(root):
    result = run(root, "node", CLI, "install", "--harness=codex", "--plain",
                 "--no-detect-gates", ".")
    if result.returncode:
        raise AssertionError(result.stdout + result.stderr)


class Codex(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.work = Path(work.name).resolve()
        self.root = self.work / "test project"
        self.root.mkdir()
        run(self.root, "git", "init", "-q", "-b", "main", check=True)
        install(self.root)
        self.state = self.root / "company/state"
        self.adapter = self.root / ".codex/company.py"

    def task(self, kind="quick", **extra):
        task = dict(task="codex-proof", type=kind, **extra)
        (self.state / "active-task.json").write_text(json.dumps({"version": 2, "tasks": [task]}))

    def hook(self, tool=None, event="PreToolUse", cwd=None, block=None, **args):
        cwd = cwd or self.root
        data = dict(hook_event_name=event, tool_name=tool, tool_input=args,
                    cwd=str(cwd), model="session-model", session_id="test")
        result = run(cwd, "python3", self.adapter, input=json.dumps(data))
        self.assertEqual(result.returncode, 2 if block else 0, result.stderr)
        if block:
            self.assertIn(block, result.stderr)
        return result.stdout

    def patch(self, body, **kwargs):
        self.hook("apply_patch", command="*** Begin Patch\n" + body + "\n*** End Patch", **kwargs)

    def test_context(self):
        self.task()
        for event, snippet in [("SessionStart", "state digest"), ("UserPromptSubmit", "[company]")]:
            output = json.loads(self.hook(event=event))["hookSpecificOutput"]
            self.assertEqual(output["hookEventName"], event)
            self.assertIn(snippet, output["additionalContext"])
            self.assertIn("codex-proof", output["additionalContext"])

    def test_patch(self):
        self.patch("*** Add File: code.py\n+pass", block="no active brief")
        self.patch("*** Update File: notes.md\n@@\n-old\n+fine\n*** Delete File: company/witnesses.json",
                   block="frozen surface")
        self.patch("*** Update File: x.md\n*** Move to: ../company/state/gates.status\n@@\n-a\n+b",
                   cwd=self.root / "company", block="frozen surface")
        self.patch("*** Update File: company/witnesses.json\n*** Move to: ok.md", block="frozen surface")
        self.patch("*** Add File: company/adr/ADR-0042.md\n+Status: accepted", block="born proposed")
        self.patch("*** Add File: secrets/token\n+abc", block="Edit(./secrets/**)")
        self.patch("*** Update File: file.md\n@@\n-a\n+fine\n@@\n-b\n+bad\u2014", block="slop")
        self.patch("*** Update File: file.md\n@@\n-old\u2014\n+good")
        self.patch("*** Unknown File: code.py", block="unrecognized patch")
        self.task()
        self.patch("*** Add File: code.py\n+pass")
        self.patch("*** Delete File: tests/test_code.py", block="editing tests")
        self.task(test_scope=True)
        self.patch("*** Delete File: tests/test_code.py")
        (self.root / ".claude/hooks/guard_frozen.py").unlink()
        self.patch("*** Add File: notes.md\n+ok", block="guard_frozen.py")

    def test_models(self):
        self.hook("spawn_agent", agent_type="developer")
        self.hook("spawn_agent", agent_type="developer", model="gpt-6.2-sol", reasoning_effort="medium")
        self.hook("spawn_agent", agent_type="developer", model="other", block="developer")
        self.hook("spawn_agent", model="other", block="default")
        self.patch("*** Update File: .claude/agents/developer.md\n@@\n-model: opus\n+model: other",
                   block="contradicts")
        self.patch('*** Update File: .codex/agents/developer.toml\n@@\n+model = "wrong"',
                   block="company/models/codex.json")
        self.task("hotfix")
        self.hook("spawn_agent", agent_type="developer", model="other")
        self.assertIn("BYPASS", (self.state / "adherence.log").read_text())

    def test_role_pins(self):
        routes = {
            "architect": ("gpt-6.3-astra", "xhigh"),
            "tech-lead": ("gpt-6.2-sol", "high"),
            "developer": ("gpt-6.2-sol", "medium"),
            "qa-engineer": ("gpt-6.1-terra", "high"),
            "auditor": ("gpt-6.2-sol", "xhigh"),
            "docs-librarian": ("gpt-6-luna", "medium"),
            "ideation-strategist": ("gpt-6.3-astra", "high"),
        }
        self.assertNotIn("model =", (self.root / ".codex/config.toml").read_text())
        for role, (model, effort) in routes.items():
            self.hook("spawn_agent", agent_type=role)
            self.hook("spawn_agent", agent_type=role, model=model, reasoning_effort=effort)
        self.hook("spawn_agent", agent_type="auditor", model="session-model", block="gpt-6.2-sol")
        self.hook("spawn_agent", agent_type="auditor", reasoning_effort="high", block="xhigh")
        self.hook("spawn_agent", task_name="auditor", block="xhigh")
        self.hook("spawn_agent", task_name="auditor", model="gpt-6.2-sol", reasoning_effort="xhigh")
        self.patch('*** Update File: .codex/agents/auditor.toml\n@@\n-model_reasoning_effort = "xhigh"',
                   block="company/models/codex.json")
        self.patch('*** Delete File: .codex/agents/auditor.toml', block="company/models/codex.json")
        profile = self.root / ".codex/agents/auditor.toml"
        profile.write_text(profile.read_text().replace('"xhigh"', '"high"'))
        self.hook("spawn_agent", agent_type="auditor", block="xhigh")
        check = run(self.root, "python3", ".claude/hooks/guard_models.py", "--check")
        self.assertNotEqual(check.returncode, 0)
        self.assertIn("xhigh", check.stdout)

    def test_migrate_routing(self):
        configs = self.root / "company/models"
        legacy = self.root / "company/models.json"
        self.assertFalse(legacy.exists())
        self.assertFalse((configs / "opencode.json").exists())
        old = json.loads((configs / "claude.json").read_text())
        old["codex"] = json.loads((configs / "codex.json").read_text())["roles"]
        old["custom"] = {"team": 3}
        old["codex"]["architect"]["model_reasoning_effort"] = "high"
        old["roles"]["architect"] = "sonnet"
        old["builtins"]["Explore"] = "haiku"
        legacy.write_text(json.dumps(old))
        for path in configs.glob("*.json"):
            path.unlink()
        run(self.root, "bash", REPO / "update.sh", "--check", ".", check=True)
        self.assertFalse(list(configs.glob("*.json")))
        run(self.root, "bash", REPO / "update.sh", ".", check=True)
        self.assertEqual(legacy.read_text(), json.dumps(old))
        claude = json.loads((configs / "claude.json").read_text())
        self.assertNotIn("codex", claude)
        for key in ("custom", "builtins", "roles"):
            self.assertEqual(claude[key], old[key])
        self.assertEqual(json.loads((configs / "codex.json").read_text())["roles"], old["codex"])
        self.hook("spawn_agent", agent_type="architect", reasoning_effort="high")
        run(self.root, "node", CLI, "render", "--check", check=True)
        run(self.root, "python3", ".claude/hooks/guard_models.py", "--check", check=True)
        # Later edits to the old combined file must never override split pins.
        legacy.write_text("{}")
        again = run(self.root, "bash", REPO / "update.sh", ".", check=True)
        self.assertIn("already up to date", again.stdout)
        self.hook("spawn_agent", agent_type="architect", reasoning_effort="high")

    def test_independent_routing(self):
        run(self.root, "bash", REPO / "install.sh", "--harness=codex,opencode",
            "--no-background-subagents-env", ".", check=True)
        paths = {"claude": ".claude/agents/auditor.md", "codex": ".codex/agents/auditor.toml",
                 "opencode": ".opencode/agent/auditor.md"}
        routes = {"claude": "sonnet", "opencode": "openai/gpt-6.2-sol",
                  "codex": {"model": "gpt-6.3-astra", "model_reasoning_effort": "high"}}
        guard = ("python3", ".claude/hooks/guard_models.py", "--check")
        for name, pin in routes.items():
            prior = {k: (self.root / v).read_bytes() for k, v in paths.items()}
            path = self.root / "company/models" / (name + ".json")
            data = json.loads(path.read_text())
            data["roles"]["auditor"] = pin
            path.write_text(json.dumps(data))
            self.assertNotEqual(run(self.root, *guard).returncode, 0)
            self.assertNotEqual(run(self.root, "node", CLI, "render", "--check").returncode, 0)
            run(self.root, "node", CLI, "render", "--harness=" + name, check=True)
            for harness, profile in paths.items():
                self.assertEqual((self.root / profile).read_bytes() == prior[harness], harness != name)
            run(self.root, *guard, check=True)
        self.hook("spawn_agent", agent_type="auditor", model="gpt-6.3-astra", reasoning_effort="high")
        self.hook("spawn_agent", agent_type="auditor", model="sonnet", block="gpt-6.3-astra")
        run(self.root, "bash", REPO / "install.sh", "--harness=codex,opencode",
            "--no-background-subagents-env", ".", check=True)
        run(self.root, "node", CLI, "render", "--check", check=True)
        run(self.root, *guard, check=True)

    def test_shell(self):
        self.hook("Bash", command="git status")
        self.hook("Bash", command="cat ./.env.local", block="Read(")
        self.hook("view_image", path="secrets/private.png", block="Read(")
        self.hook("Bash", command="git push origin main", block="BLOCKED")
        self.hook("Bash", command="git rm tests/foo.py", block="removing test")
        (self.root / "example.txt").write_text("AKIA" + "X" * 16 + "\n")
        run(self.root, "git", "add", "example.txt", check=True)
        self.hook("Bash", command="git commit -m example", block="aws_access_key")
        self.task()
        self.hook("Bash", command="git commit -m example", block="never directly on main")

    def commit(self):
        run(self.root, "git", "add", ".", check=True)
        run(self.root, "git", "-c", "user.name=Test", "-c", "user.email=test@example.org",
            "commit", "-qm", "fixture", check=True)

    def test_worktree(self):
        self.commit()
        other = self.work / "linked"
        run(self.root, "git", "worktree", "add", "-q", "-b", "task/linked", other, check=True)
        self.adapter = other / ".codex/company.py"
        self.task()
        self.patch("*** Add File: code.py\n+pass", cwd=other)
        self.patch("*** Delete File: company/witnesses.json", cwd=other, block="frozen surface")
        self.hook("Bash", command="cat secrets/key", cwd=other, block="Read(")
        self.hook("Bash", command="git commit -m example", cwd=other)
        (other / "company/state/active-task.json").write_text('{"task":"other","type":"feature"}')
        self.patch("*** Add File: code.py\n+pass", cwd=other, block="no active brief")
        self.assertIn("guard_frozen", (self.state / "adherence.log").read_text())

    def test_wiring(self):
        guard = ["python3", ".claude/hooks/guard_models.py", "--check"]
        run(self.root, *guard, check=True)
        hooks = self.root / ".codex/hooks.json"
        hooks.write_text(hooks.read_text().replace("apply_patch", "bad_tool"))
        self.assertIn("missing Codex binding", run(self.root, *guard).stdout)
        install(self.root)
        role = self.root / ".codex/agents/architect.toml"
        role.write_text('model = "wrong"\n' + role.read_text())
        self.assertNotEqual(run(self.root, *guard).returncode, 0)

    def test_merge_gate(self):
        self.task()
        self.commit()
        gates = self.root / "company/gates.config"
        gates.write_text(json.dumps({"gates": [{"name": "test", "command": "true", "blocking": True}]}))
        self.hook("Bash", command="git merge task/branch", block="requires green")
        result = run(self.root, "bash", "company/run-gates.sh")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.hook("Bash", command="git merge task/branch")
        (self.root / "changed.py").write_text("pass")
        self.hook("Bash", command="git merge task/branch", block="requires green")

    def test_update_and_render(self):
        hooks = self.root / ".codex/hooks.json"
        agents = self.root / "AGENTS.md"
        config = self.root / ".codex/config.toml"
        agents.write_text("# Local instructions\n")
        config.write_text('[agents]\nmax_depth = 3\n[mcp_servers.playwright]\ncommand = "local"\n')
        hooks.write_text(json.dumps({"hooks": {"PreToolUse": [
            {"hooks": [{"type": "command", "command": "echo local"}]}]}}))
        install(self.root)
        before = [p.read_bytes() for p in (hooks, agents, config)]
        install(self.root)
        self.assertEqual(before, [p.read_bytes() for p in (hooks, agents, config)])
        self.assertEqual(hooks.read_text().count("echo local"), 1)
        self.assertEqual(hooks.read_text().count(".codex/company.py"), 3)
        self.assertTrue(agents.read_text().startswith("# Local instructions"))
        self.assertIn("max_depth = 3", config.read_text())
        self.assertIn('command = "local"', config.read_text())
        self.assertTrue((self.root / "company/IDEATION.md").exists())
        self.assertFalse((self.root / ".opencode").exists())
        self.assertEqual(len(list((self.root / ".codex/agents").glob("*.toml"))), 7)
        self.assertEqual(len(list((self.root / ".agents/skills").glob("*/SKILL.md"))), 4)
        self.adapter.unlink()
        hooks.write_text("{}")
        preview = run(self.root, "bash", REPO / "update.sh", "--check", ".", check=True)
        self.assertRegex(preview.stdout, r"RESTORED\s+\.codex/company\.py")
        self.assertFalse(self.adapter.exists())
        run(self.root, "bash", REPO / "update.sh", ".", check=True)
        self.assertTrue(self.adapter.exists())
        self.assertEqual(hooks.read_text().count(".codex/company.py"), 3)
        run(self.root, "bash", REPO / "update.sh", "--check", ".", check=True)
        run(self.root, "node", CLI, "render", "--check", check=True)
        role = self.root / ".claude/agents/developer.md"
        role.write_text(role.read_text() + "\nLocal role addition.\n")
        self.assertNotEqual(run(self.root, "node", CLI, "render", "--check").returncode, 0)
        run(self.root, "node", CLI, "render", check=True)
        self.assertIn("Local role addition", (self.root / ".codex/agents/developer.toml").read_text())
        self.assertFalse((self.root / ".opencode").exists())

    def test_real_codex(self):
        self.task()
        self.run_cli([
            {"type": "custom_tool_call", "name": "apply_patch",
             "input": "*** Begin Patch\n*** Add File: ok.py\n+pass\n*** End Patch"},
            {"type": "custom_tool_call", "name": "apply_patch",
             "input": "*** Begin Patch\n*** Add File: partial.md\n+x\n*** Add File: tests/test.py\n+x\n*** End Patch"},
            {"type": "function_call", "name": "exec_command",
             "arguments": json.dumps({"cmd": "rm tests/test.py"})},
            {"type": "function_call", "namespace": "multi_agent_v1", "name": "spawn_agent",
             "arguments": json.dumps({"agent_type": "developer", "model": "invalid", "message": "test"})},
        ])
        self.assertTrue((self.root / "ok.py").exists())
        self.assertFalse((self.root / "partial.md").exists())
        log = (self.state / "adherence.log").read_text()
        for entry in ("test edit out of scope", "rm of test file", "spawn override invalid"):
            self.assertIn(entry, log)

    def test_discovery(self):
        self.task()
        context = self.run_cli([], model="gpt-6-sol")
        for role in (self.root / ".codex/agents").glob("*.toml"):
            description = json.loads(role.read_text().splitlines()[2].split(" = ", 1)[1])
            self.assertIn(json.dumps(description)[1:-1], context, role.stem)

    def test_real_routing(self):
        self.task()
        routes = json.loads((self.root / "company/models/codex.json").read_text())["roles"]
        for role, pin in routes.items():
            with self.subTest(role=role):
                self.run_cli([{
                    "type": "function_call", "namespace": "multi_agent_v1", "name": "spawn_agent",
                    "arguments": json.dumps({"agent_type": role, "message": "fixture-" + role}),
                }], child=pin)

    def run_cli(self, calls, model="gpt-5.5", child=None):
        """Drive the real CLI with a local Responses fixture, including actual file effects."""
        requests = []
        child_sent = threading.Event()

        class Stub(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_POST(self):
                body = self.rfile.read(int(self.headers["Content-Length"]))
                data = json.loads(body)
                # The parent may request another turn before the child sends
                # its first request. Keep it open long enough to inspect both.
                if child and requests and data["model"] == model:
                    child_sent.wait(4)
                n = len(requests)
                requests.append(data)
                if child and data["model"] != model:
                    child_sent.set()
                if n < len(calls):
                    item = dict(calls[n], call_id="call" + str(n))
                else:
                    item = dict(type="message", role="assistant",
                                content=[dict(type="output_text", text="done")])
                item.update(id="item" + str(n), status="completed")
                rid = "response" + str(n)
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.end_headers()
                for event in [dict(type="response.created", response=dict(id=rid)),
                              dict(type="response.output_item.done", item=item),
                              dict(type="response.completed", response=dict(
                                  id=rid, status="completed", output=[item]))]:
                    self.wfile.write(("event: " + event["type"] + "\ndata: " +
                                      json.dumps(event) + "\n\n").encode())

        home = Path(tempfile.mkdtemp(dir=self.work))
        server = ThreadingHTTPServer(("127.0.0.1", 0), Stub)
        self.addCleanup(server.server_close)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.shutdown)
        (home / "config.toml").write_text(f'''model_provider = "fixture"
model = "{model}"
[model_providers.fixture]
name = "Fixture"
base_url = "http://127.0.0.1:{server.server_port}/v1"
wire_api = "responses"
[projects.{json.dumps(str(self.root))}]
trust_level = "trusted"
''')
        env = {"HOME": str(home), "CODEX_HOME": str(home), "PATH": os.environ["PATH"]}
        result = run(self.root, "codex", "exec", "--strict-config", "--subagents",
                     "--dangerously-bypass-hook-trust", "--sandbox", "workspace-write",
                     "-c", "mcp_servers.playwright.enabled=false", "test",
                     env=env, stdin=subprocess.DEVNULL, timeout=60)
        self.assertEqual(result.returncode, 0, result.stderr)
        if child:
            self.assertEqual(requests[0]["model"], model)
            spawned = [request for request in requests if request["model"] != model]
            self.assertTrue(spawned, result.stderr)
            self.assertEqual(spawned[0]["model"], child["model"])
            self.assertEqual(spawned[0]["reasoning"]["effort"], child["model_reasoning_effort"])
        else:
            self.assertEqual(len(requests), len(calls) + 1, result.stderr)
        context = json.dumps(requests[0])
        for item in ("Company workflow in Codex", "company/SKILL.md", "state digest",
                     "[company] codex-proof"):
            self.assertIn(item, context, item)
        return context


if __name__ == "__main__":
    unittest.main(verbosity=2)
