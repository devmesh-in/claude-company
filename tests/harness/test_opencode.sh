#!/usr/bin/env bash
# tests/harness/test_opencode.sh - assertions against the REAL opencode binary.
#
# WHY THIS EXISTS SEPARATELY FROM test_core.mjs: that suite proves the adapter
# decides correctly. It cannot prove opencode still CALLS the adapter, still
# reads .claude/skills, still names its directories the same way, or still
# accepts the frontmatter the renderer emits. All of that is opencode's
# behavior, not ours, and every one of those facts was true on 1.18.16 and can
# change in a version bump.
#
# It caught a real one already. The adapter first shipped exporting its helper
# functions for testability; opencode calls EVERY export as a plugin factory
# and failed the whole file with "Plugin export is not a function", logged only
# under --print-logs. Every logic test passed while enforcement did nothing.
#
# NO SKIP PATH. A missing opencode binary is a FAILURE, not a skip. Contributors
# install opencode the same way they install Claude Code. A suite that skips
# itself when the thing it tests is absent reports green for a machine where
# nothing was tested.
set -uo pipefail

TEST_DIR="$(cd "$(dirname "$0")" && pwd)"
REPO="${REPO_OVERRIDE:-$(cd "$TEST_DIR/../.." && pwd)}"

PASS=0
FAIL=0
pass() { PASS=$((PASS+1)); printf '  \033[32mPASS\033[0m %s\n' "$*"; }
fail() { FAIL=$((FAIL+1)); printf '  \033[31mFAIL\033[0m %s\n' "$*"; }
check() { local d="$1"; shift; if "$@" >/dev/null 2>&1; then pass "$d"; else fail "$d"; fi; }

printf '\nopencode binary\n'
if ! command -v opencode >/dev/null 2>&1; then
  fail "opencode is on PATH (install it: https://opencode.ai - this suite does not skip)"
  printf '\n================ SUMMARY ================\n'
  printf 'PASS: %d   FAIL: %d\n' "$PASS" "$FAIL"
  printf 'RED\n'
  exit 1
fi
pass "opencode is on PATH ($(opencode --version 2>/dev/null | head -1))"

WORK="$(mktemp -d -t ccharness.XXXXXX)"
cleanup() { rm -rf "$WORK"; }
trap cleanup EXIT

CFG="$WORK/config.json"
AGENTS="$WORK/agents.txt"
SKILLS="$WORK/skills.json"
LOGS="$WORK/logs.txt"
TRACE="$WORK/trace.jsonl"

cd "$REPO" || exit 1
opencode debug config           >"$CFG"    2>/dev/null
opencode agent list             >"$AGENTS" 2>/dev/null
opencode debug skill            >"$SKILLS" 2>/dev/null
COMPANY_HARNESS_DEBUG="$TRACE" opencode debug config >/dev/null 2>"$LOGS"
COMPANY_HARNESS_DEBUG="$TRACE" opencode debug config --print-logs >/dev/null 2>>"$LOGS"

# --- the plugin actually loads --------------------------------------------
printf '\nthe adapter loads (FR-HA-06)\n'

# The failure this pins: any non-function export, or any import error, makes
# opencode skip the file. Enforcement then does nothing and looks fine.
if grep -q "failed to load plugin" "$LOGS" 2>/dev/null; then
  fail "no plugin load errors"
  grep "failed to load plugin" "$LOGS" | head -3 | sed 's/^/       /'
else
  pass "no plugin load errors"
fi

check "the adapter reached its load path" test -s "$TRACE"

# Derived from .claude/settings.json, not hardcoded here - if a hook binding is
# added or removed, this reflects it with no edit to the adapter.
# OQ-ASR-09 / FR-ASR-21: empty Stop and PostToolUse groups are omitted.
for ev in PreToolUse UserPromptSubmit SessionStart; do
  check "wiring derived for $ev" grep -q "\"$ev\"" "$TRACE"
done
check "empty PostToolUse group omitted" \
  bash -c '! grep -q "\"PostToolUse\"" "'"$TRACE"'"'
check "empty Stop group omitted" \
  bash -c '! grep -q "\"Stop\"" "'"$TRACE"'"'

# --- everything the renderer generated is registered -----------------------
printf '\ngenerated agents register (FR-HA-02, FR-HA-19)\n'
for f in "$REPO"/.claude/agents/*.md; do
  name="$(basename "$f" .md)"
  check "agent '$name' is registered" grep -qE "^${name} \(subagent\)" "$AGENTS"
done

printf '\ngenerated commands register (FR-HA-03, FR-HA-19)\n'
for d in "$REPO"/.claude/skills/*/; do
  name="$(basename "$d")"
  [ -f "$d/SKILL.md" ] || continue
  check "command /$name is registered" \
    python3 -c "import json,sys; sys.exit(0 if '$name' in (json.load(open('$CFG')).get('command') or {}) else 1)"
done

# Opencode discovers .agents before .claude in a mixed install. In both
# cases there must be exactly one skill per command, from this checkout.
printf '\nproject skills are discovered in place (OQ-HA-02)\n'
for d in "$REPO"/.claude/skills/*/; do
  name="$(basename "$d")"
  [ -f "$d/SKILL.md" ] || continue
  check "skill '$name' resolves once from the project" \
    python3 - "$REPO" "$SKILLS" "$name" <<'PY'
import json, pathlib, sys
root, skills, name = sys.argv[1:]
expected = [pathlib.Path(root, folder, 'skills', name, 'SKILL.md')
            for folder in ('.claude', '.agents')]
found = [pathlib.Path(s['location']) for s in json.load(open(skills)) if s.get('name') == name]
sys.exit(0 if len(found) == 1 and found[0] in expected else 1)
PY
done

# A second copy under .opencode would register every skill twice, and the
# duplicate would drift the moment one copy is edited.
check "skills are NOT duplicated under .opencode" \
  test ! -d "$REPO/.opencode/skill" -a ! -d "$REPO/.opencode/skills"

# --- model routing ---------------------------------------------------------
printf '\nOpenCode model routing\n'
check "resolved agent models match the OpenCode manifest" \
  python3 - "$REPO/company/models/opencode.json" "$CFG" <<'PY'
import json, sys
roles = json.load(open(sys.argv[1]))["roles"]
agents = json.load(open(sys.argv[2]))["agent"]
sys.exit(0 if roles and all(name in agents and (agents[name].get("model") or "inherit") == pin
                             for name, pin in roles.items()) else 1)
PY

check "tech-lead may spawn only developer and qa-engineer" python3 -c "
import json,sys
p=(json.load(open('$CFG')).get('agent') or {}).get('tech-lead',{}).get('permission') or {}
sys.exit(0 if p.get('task')=={'*':'deny','developer':'allow','qa-engineer':'allow'} else 1)"

# opencode defaults subagent_depth to 1, which strips the task tool from every
# lead session - the crew could never be dispatched. The generated config must
# raise it to exactly the one nested level the hierarchy needs.
check "nested spawn depth is 2 (leads can dispatch their crew)" python3 -c "
import json,sys
sys.exit(0 if json.load(open('$CFG')).get('subagent_depth')==2 else 1)"

check "the auditor cannot write" python3 -c "
import json,sys
p=(json.load(open('$CFG')).get('agent') or {}).get('auditor',{}).get('permission') or {}
sys.exit(0 if p.get('edit')=='deny' and p.get('write')=='deny' else 1)"

# --- canon reaches opencode ------------------------------------------------
printf '\nproject canon (FR-HA-18)\n'
check "CLAUDE.md is wired as an instruction file" python3 -c "
import json,sys
sys.exit(0 if 'CLAUDE.md' in (json.load(open('$CFG')).get('instructions') or []) else 1)"

printf '\n================ SUMMARY ================\n'
printf 'PASS: %d   FAIL: %d\n' "$PASS" "$FAIL"
if [ "$FAIL" -eq 0 ]; then printf 'ALL GREEN\n'; exit 0; else printf 'RED\n'; exit 1; fi
