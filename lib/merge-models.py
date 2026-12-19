"""Add missing routing defaults on install and update. Preserve existing pins."""
import json
from pathlib import Path
import sys


def merge(source, target, harnesses):
    if not source.is_file() or not target.is_file():
        return
    defaults = json.loads(source.read_text(encoding="utf-8"))
    try:
        current = json.loads(target.read_text(encoding="utf-8"))
    except ValueError:
        return
    if not isinstance(current, dict):
        return
    before = json.dumps(current)
    if isinstance(defaults.get("builtins"), dict):
        current.setdefault("builtins", defaults["builtins"])
    if "codex" in harnesses.split(",") and isinstance(defaults.get("codex"), dict):
        routes = current.setdefault("codex", {})
        if isinstance(routes, dict):
            for role, pin in defaults["codex"].items():
                routes.setdefault(role, pin)
    if json.dumps(current) != before:
        target.write_text(json.dumps(current, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    merge(Path(sys.argv[1]), Path(sys.argv[2]), sys.argv[3])
