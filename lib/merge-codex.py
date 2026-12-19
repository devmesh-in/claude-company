"""Merge shared project files. Same operation for install and update --check."""
import json
from pathlib import Path
import re
import sys


def hooks(old, template):
    config = json.loads(old or "{}")
    events = config.setdefault("hooks", {})
    for event, groups in json.loads(template)["hooks"].items():
        user_groups = events.setdefault(event, [])
        # Replace only our command, even if the user grouped it with others.
        keep = []
        for group in user_groups:
            handlers = group["hooks"]
            others = [h for h in handlers if "/.codex/company.py" not in h.get("command", "")]
            if others or not handlers:
                keep.append(dict(group, hooks=others))
        events[event] = keep + groups
    if old and json.loads(old) == config:
        return old
    return json.dumps(config, indent=2) + "\n"


def instructions(old, template):
    start, end = template.splitlines()[0], template.splitlines()[-1]
    if start not in old and end not in old:
        return old.rstrip() + ("\n\n" if old.strip() else "") + template
    if old.count(start) != 1 or old.count(end) != 1 or old.index(end) < old.index(start):
        raise ValueError("invalid claude-company block in AGENTS.md")
    return old[:old.index(start)] + template.rstrip() + old[old.index(end) + len(end):]


def config(old, template):
    # Preserve custom values and comments. Validate the result where the
    # standard library provides a TOML parser.
    try:
        import tomllib
    except ImportError:  # Python 3.8-3.10
        tomllib = None
    parsed = tomllib.loads(old) if tomllib else {}
    for section in template.strip().split("\n\n"):
        header, body = section.split("\n", 1)
        table = header[1:-1]
        match = re.search(r"(?m)^\s*" + re.escape(header) + r"[ \t]*(?:#.*)?$", old)
        if table == "agents":
            if "max_depth" in parsed.get("agents", {}) or re.search(
                    r"(?m)^\s*(?:agents\.)?max_depth\s*=", old):
                continue
            if match:
                old = old[:match.end()] + "\n" + body + old[match.end():]
                continue
            if re.search(r"(?m)^\s*agents\.", old):
                old = "agents." + body + "\n" + old
                continue
        elif match or "playwright" in parsed.get("mcp_servers", {}):
            continue
        old = old.rstrip() + ("\n\n" if old.strip() else "") + section + "\n"
    if tomllib:
        tomllib.loads(old)
    return old


def main(source, target, rel):
    template = (Path(source) / rel).read_text(encoding="utf-8")
    path = Path(target) / rel
    old = path.read_text(encoding="utf-8") if path.exists() else ""
    merge = {"AGENTS.md": instructions, ".codex/config.toml": config, ".codex/hooks.json": hooks}[rel]
    sys.stdout.write(merge(old, template))


if __name__ == "__main__":
    main(*sys.argv[1:])
