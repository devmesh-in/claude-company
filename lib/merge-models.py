"""Prepare routing and the corresponding agent files before install/update.

The update engine must compare and record the bytes for this project's pins.
Keep local routing files out of the overwrite list. Never rewrite the legacy
combined manifest, which may contain unrelated project settings.
"""
import json
from pathlib import Path
import re
import shutil
import sys


def read(path):
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError("Expected a JSON object in " + str(path))
    return data


def routing(source, target, harness):
    rel = Path("company/models") / (harness + ".json")
    template = source / rel
    defaults = read(template)
    existing = target / rel
    legacy = target / "company/models.json"
    if existing.exists():
        current = read(existing)
    elif legacy.exists() and harness != "opencode":
        old = read(legacy)
        current = defaults.copy()
        if harness == "claude":
            current.update({k: v for k, v in old.items() if k not in ("codex", "$comment")})
        elif "codex" in old:
            current["roles"] = old["codex"]
    else:
        current = defaults.copy()
    roles = current.setdefault("roles", {})
    if not isinstance(roles, dict):
        raise ValueError("Invalid roles in " + str(rel))
    for name, pin in defaults["roles"].items():
        roles.setdefault(name, pin)
    if harness == "claude":
        current.setdefault("builtins", defaults["builtins"])
    # Preserve the user's formatting when nothing needs to be added.
    if existing.exists() and current == read(existing):
        return rel, existing.read_bytes(), roles
    return rel, (json.dumps(current, indent=2) + "\n").encode(), roles


def apply_pin(harness, text, pin):
    if harness == "codex":
        for key in ("model", "model_reasoning_effort"):
            if not isinstance(pin, dict) or not isinstance(pin.get(key), str) or not pin[key].strip():
                raise ValueError("Codex requires " + key)
            text, n = re.subn("^" + key + r" = .*", lambda _: key + " = " + json.dumps(pin[key]),
                              text, count=1, flags=re.M)
            if not n:
                raise ValueError("Missing " + key + " in generated Codex profile")
        return text
    if not isinstance(pin, str) or not pin or any(c.isspace() for c in pin):
        raise ValueError("Invalid model for " + harness + ": " + repr(pin))
    header, sep, body = text.partition("\n---\n")
    if not sep or not header.startswith("---\n"):
        raise ValueError("Missing agent frontmatter")
    if harness == "opencode":
        if pin != "inherit" and not re.fullmatch(r"[^/]+/.+", pin):
            raise ValueError("OpenCode expects inherit or provider/model")
        header = re.sub(r"\nmodel:.*", "", header)
        if pin != "inherit":
            header = header.replace("\nmode: subagent", "\nmode: subagent\nmodel: " + json.dumps(pin), 1)
    else:
        header, count = re.subn(r"^model:.*$", lambda _: "model: " + pin, header, flags=re.M)
        if not count:
            header += "\nmodel: " + pin
    return header + sep + body


PROFILES = {"claude": ".claude/agents", "codex": ".codex/agents", "opencode": ".opencode/agent"}


def sync(root, harness, roles, check=False):
    drift = False
    for file in (root / PROFILES[harness]).glob("*.toml" if harness == "codex" else "*.md"):
        if file.stem not in roles:
            raise ValueError("Missing {} route for {}".format(harness, file.stem))
        original = file.read_text(encoding="utf-8")
        updated = apply_pin(harness, original, roles[file.stem])
        if updated != original:
            if check:
                print("Model drift: " + str(file), file=sys.stderr)
                drift = True
            else:
                file.write_text(updated, encoding="utf-8")
    return drift


def stage(source, target, output, harnesses):
    for line in sys.stdin:
        rel = line.rstrip("\n")
        dst = output / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source / rel, dst)
    for harness in sorted(set(harnesses.split(","))):
        rel, data, roles = routing(source, target, harness)
        (output / rel).parent.mkdir(parents=True, exist_ok=True)
        (output / rel).write_bytes(data)
        sync(output, harness, roles)


if __name__ == "__main__":
    try:
        if sys.argv[1] == "--claude":
            root = Path(sys.argv[2])
            roles = read(root / "company/models/claude.json")["roles"]
            sys.exit(int(sync(root, "claude", roles, "--check" in sys.argv)))
        stage(Path(sys.argv[1]), Path(sys.argv[2]), Path(sys.argv[3]), sys.argv[4])
    except (ValueError, OSError, KeyError) as exc:
        sys.exit("Cannot prepare model routing: " + str(exc))
