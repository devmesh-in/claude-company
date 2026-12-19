#!/usr/bin/env bash
# install.sh - drop-in installer for claude-company, a hierarchical SDLC
# system for Claude Code. Copies the company system into a target project,
# idempotently and non-destructively (user state and config always win).
#
# Usage: bash install.sh /path/to/target-project
#
# Works on macOS bash 3.2 (no associative arrays, no readarray).
set -euo pipefail

# --- colors ---------------------------------------------------------------
if [ -t 1 ]; then
  C_RED=$'\033[31m'; C_GREEN=$'\033[32m'; C_YELLOW=$'\033[33m'
  C_BLUE=$'\033[34m'; C_BOLD=$'\033[1m'; C_RESET=$'\033[0m'
else
  C_RED=''; C_GREEN=''; C_YELLOW=''; C_BLUE=''; C_BOLD=''; C_RESET=''
fi
info()  { printf '%s\n' "${C_BLUE}${C_BOLD}==>${C_RESET} $*"; }
ok()    { printf '%s\n' "  ${C_GREEN}ok${C_RESET} $*"; }
skip()  { printf '%s\n' "  ${C_YELLOW}keep${C_RESET} $*"; }
warn()  { printf '%s\n' "${C_YELLOW}warning:${C_RESET} $*" >&2; }
die()   { printf '%s\n' "${C_RED}error:${C_RESET} $*" >&2; exit 1; }

usage() {
  cat >&2 <<USAGE
Usage: bash install.sh [--harness=LIST] /path/to/target-project

Installs the claude-company SDLC system into an existing project directory.
The target directory must already exist.

  --harness=LIST   comma-separated harnesses to wire, default "claude".
                   Supported: claude, codex, opencode.
  --no-background-subagents-env
                   skip enabling background subagents on this machine (the
                   shell-profile export and, on macOS, launchctl setenv;
                   opencode harness only).

Every harness shares one payload: the guards in .claude/hooks/ and the skills
in .claude/skills/ are installed regardless of selection, because the opencode
adapter shells out to those same guards and opencode reads those same skills.
Selecting codex adds .codex/, .agents/skills/ and an AGENTS.md block.
Selecting opencode additionally installs .opencode/ (the adapter, plus the
generated agents and slash commands).
USAGE
  exit 2
}

# --- resolve source (this script's repo), independent of cwd --------------
SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
SRC="$SCRIPT_DIR"

# --- validate arguments ---------------------------------------------------
# Default "claude" and not "auto-detect": an existing scripted invocation must
# keep producing byte-for-byte the install it produced before opencode support
# existed. Selection is an explicit act, made in the TUI or by this flag.
HARNESSES="claude"
TARGET_ARG=""
BG_ENV=1
for arg in "$@"; do
  case "$arg" in
    --harness=*) HARNESSES="${arg#--harness=}" ;;
    --no-background-subagents-env) BG_ENV=0 ;;
    -h|--help)   usage ;;
    -*)          die "unknown option: $arg" ;;
    *)           [ -n "$TARGET_ARG" ] && usage; TARGET_ARG="$arg" ;;
  esac
done
[ -n "$TARGET_ARG" ] || usage

# Claude Code is not optional: .claude/ carries the guards every harness runs.
case ",$HARNESSES," in *,claude,*) ;; *) HARNESSES="claude,$HARNESSES" ;; esac
for h in $(printf '%s' "$HARNESSES" | tr ',' ' '); do
  case "$h" in
    claude|codex|opencode) ;;
    *) die "unknown harness: $h (supported: claude, codex, opencode)" ;;
  esac
done
harness_selected() { case ",$HARNESSES," in *,"$1",*) return 0 ;; *) return 1 ;; esac; }

[ -d "$TARGET_ARG" ] || die "target directory does not exist: $TARGET_ARG"
TARGET="$(cd "$TARGET_ARG" && pwd)"

# --- refuse to install into the claude-company repo itself ----------------
if [ "$TARGET" = "$SRC" ]; then
  die "refusing to install into the claude-company repo itself ($SRC)"
fi

info "claude-company installer"
echo "  source: $SRC"
echo "  target: $TARGET"
echo

# --- copy helpers ---------------------------------------------------------

# Overwrite a single file (ours - update in place).
copy_overwrite() {
  local src="$1" dst="$2"
  if [ ! -e "$src" ]; then warn "source missing, skipped: ${src#$SRC/}"; return 0; fi
  mkdir -p "$(dirname "$dst")"
  cp "$src" "$dst"
  ok "${dst#$TARGET/}"
}

# Copy a single file only if the destination is absent (user wins).
copy_if_absent() {
  local src="$1" dst="$2"
  if [ ! -e "$src" ]; then warn "source missing, skipped: ${src#$SRC/}"; return 0; fi
  if [ -e "$dst" ]; then skip "${dst#$TARGET/} (kept existing)"; return 0; fi
  mkdir -p "$(dirname "$dst")"
  cp "$src" "$dst"
  ok "${dst#$TARGET/}"
}

# Walk a directory and overwrite every file at the target (ours in place).
# Skips python bytecode caches so we never ship __pycache__/*.pyc artifacts.
copy_tree_overwrite() {
  local src="$1" dst="$2" f rel
  if [ ! -d "$src" ]; then warn "source dir missing, skipped: ${src#$SRC/}/"; return 0; fi
  find "$src" -type f -not -path '*/__pycache__/*' -not -name '*.pyc' -print | while IFS= read -r f; do
    rel="${f#$src/}"
    mkdir -p "$dst/$(dirname "$rel")"
    cp "$f" "$dst/$rel"
  done
  ok "${dst#$TARGET/}/ (updated)"
}

# Walk a directory and copy each file only if absent at target (user wins).
copy_tree_if_absent() {
  local src="$1" dst="$2" f rel
  if [ ! -d "$src" ]; then return 0; fi
  find "$src" -type f -not -path '*/__pycache__/*' -not -name '*.pyc' -print | while IFS= read -r f; do
    rel="${f#$src/}"
    if [ ! -e "$dst/$rel" ]; then
      mkdir -p "$(dirname "$dst/$rel")"
      cp "$f" "$dst/$rel"
    fi
  done
}

# Ensure background subagents work in every launch context. The one
# implementation lives in lib/payload_paths.sh next to cc_overwrite_relpaths -
# the shared file both engines source, so install and update can never drift.
# Sourced here rather than at the manifest step because the harness block runs
# long before it.
MANIFEST_ENUM="$SRC/lib/payload_paths.sh"
# shellcheck source=/dev/null
[ -f "$MANIFEST_ENUM" ] && . "$MANIFEST_ENUM"

# --- 1. agents, hooks, skills (ours - update in place) --------------------
info "Installing agents, hooks, and skills"
copy_tree_overwrite "$SRC/.claude/agents"  "$TARGET/.claude/agents"
copy_tree_overwrite "$SRC/.claude/hooks"   "$TARGET/.claude/hooks"
copy_tree_overwrite "$SRC/.claude/skills"  "$TARGET/.claude/skills"

if harness_selected codex; then
  info "Installing the Codex harness"
  for rel in .codex/config.toml .codex/hooks.json AGENTS.md; do
    tmp="$(mktemp)"
    python3 "$SRC/lib/merge-codex.py" "$SRC" "$TARGET" "$rel" > "$tmp" || {
      rm -f "$tmp"
      die "could not merge $rel"
    }
    copy_overwrite "$tmp" "$TARGET/$rel"
    rm -f "$tmp"
  done
  cc_codex_relpaths "$SRC" | while IFS= read -r path; do
    copy_overwrite "$path" "$TARGET/${path#$SRC/}"
  done
fi

# --- 1b. the opencode harness, when selected ------------------------------
# .opencode/ is a GENERATED view of .claude/ (see lib/render-opencode.js): the
# adapter runs those same guards, and opencode reads those same skills from
# .claude/skills directly, so nothing here is a second copy of the canon.
if harness_selected opencode; then
  info "Installing the opencode harness"
  copy_tree_overwrite "$SRC/.opencode/plugin"  "$TARGET/.opencode/plugin"
  copy_tree_overwrite "$SRC/.opencode/lib"     "$TARGET/.opencode/lib"
  copy_tree_overwrite "$SRC/.opencode/agent"   "$TARGET/.opencode/agent"
  copy_tree_overwrite "$SRC/.opencode/command" "$TARGET/.opencode/command"
  copy_overwrite "$SRC/.opencode/opencode.json" "$TARGET/.opencode/opencode.json"
  # Marks .opencode/*.js as ES modules for plain node. opencode and bun infer
  # it; node does not, and warns on every import.
  copy_overwrite "$SRC/.opencode/package.json"  "$TARGET/.opencode/package.json"
  # FR-HA-18. opencode's AGENTS.md SUPPRESSES CLAUDE.md - but only for the
  # automatic walk. The generated .opencode/opencode.json names CLAUDE.md in
  # its `instructions` array, and instruction files are combined with
  # AGENTS.md rather than replaced by it, so the canon reaches the session
  # either way. Verified 2026-08-23 with a codeword probe: present with the
  # instructions line and AGENTS.md both there, absent without it.
  #
  # This block previously WARNED that canon would not reach opencode. That was
  # false - the fix was already shipped one line above, in the generated
  # config. Nothing to do here; the note stays as the record of why.

# Ensure OPENCODE_EXPERIMENTAL_BACKGROUND_SUBAGENTS=true reaches every way a
# user may launch opencode - the flag is read from the process environment at
# startup and CANNOT be enabled later; see the helper in lib/payload_paths.sh.
wire_background_subagents_env "$BG_ENV"
fi

# --- 2. canon docs and company (ours - update in place) --------------
info "Installing canon docs"
copy_overwrite "$SRC/COMPANY.md"          "$TARGET/COMPANY.md"
# Drop payload this package no longer ships so a re-install does not leave
# two CEO runbooks or the old slash-command set.
if type cc_retired_relpaths >/dev/null 2>&1; then
  while IFS= read -r rel; do
    [ -n "$rel" ] || continue
    [ -f "$TARGET/$rel" ] || continue
    rm -f "$TARGET/$rel"
    parent="$(dirname "$TARGET/$rel")"
    while [ "$parent" != "$TARGET" ] && [ "$parent" != "/" ]; do
      rmdir "$parent" 2>/dev/null || break
      parent="$(dirname "$parent")"
    done
  done < <(cc_retired_relpaths)
fi
copy_overwrite "$SRC/company/METHOD.md"        "$TARGET/company/METHOD.md"
copy_overwrite "$SRC/company/GATES.md"         "$TARGET/company/GATES.md"
copy_overwrite "$SRC/company/EXTENDING.md"     "$TARGET/company/EXTENDING.md"
copy_overwrite "$SRC/company/IDEATION.md"     "$TARGET/company/IDEATION.md"
copy_overwrite "$SRC/company/GIT.md"           "$TARGET/company/GIT.md"
copy_overwrite "$SRC/company/LOOPS.md"         "$TARGET/company/LOOPS.md"
copy_overwrite "$SRC/company/run-gates.sh"     "$TARGET/company/run-gates.sh"
[ -f "$TARGET/company/run-gates.sh" ] && chmod +x "$TARGET/company/run-gates.sh"
copy_tree_overwrite "$SRC/company/templates"   "$TARGET/company/templates"

# --- 3. user config and state (user wins if present) ----------------------
info "Installing project config and state (existing files preserved)"
copy_if_absent "$SRC/company/gates.config"           "$TARGET/company/gates.config"
copy_if_absent "$SRC/company/frozen-surfaces.json"   "$TARGET/company/frozen-surfaces.json"
copy_if_absent "$SRC/company/models.json"            "$TARGET/company/models.json"
# FR-MRA-09: arm model routing on a PRE-EXISTING models.json that predates the
# builtins section by injecting the packaged template's builtins in place. On a
# fresh install the target was just copied from the template (already carries
# builtins), so the python no-ops and the file stays byte-identical to it.
# COUPLING: the heredoc between <<'PY' and PY below is BYTE-IDENTICAL to the
# models.json builtins-injection block in update.sh. Keep them identical; both
# must merge the same way.
MODELS_SRC="$SRC/company/models.json"
MODELS_DST="$TARGET/company/models.json"
if [ -f "$MODELS_SRC" ] && [ -f "$MODELS_DST" ]; then
  python3 - "$MODELS_SRC" "$MODELS_DST" <<'PY'
import json, sys

# OQ-MRA-01 assumption: additive builtins injection by canonical
# json.load/json.dump re-serialization on the one injecting run. Inject the
# packaged template's `builtins` only when the target manifest lacks it,
# preserving the VALUES of roles/pricing/version and any user keys. When
# `builtins` is already present, emit the target bytes verbatim (no write) so
# the file stays byte-unchanged.
src_path, dst_path = sys.argv[1], sys.argv[2]
with open(src_path) as f:
    src = json.load(f)
try:
    with open(dst_path) as f:
        tgt = json.load(f)
except (FileNotFoundError, ValueError):
    sys.exit(0)  # nothing to merge into - config-if-absent restores separately
if not isinstance(tgt, dict) or "builtins" in tgt:
    sys.exit(0)  # already armed (or unmergeable) - leave the target untouched
src_builtins = src.get("builtins")
if not isinstance(src_builtins, dict):
    sys.exit(0)  # template carries no builtins - nothing to inject
tgt["builtins"] = src_builtins
with open(dst_path, "w") as f:
    json.dump(tgt, f, indent=2, sort_keys=False)
    f.write("\n")
PY
fi
# issue-64: ship provenance.json copy_if_absent so a fresh install arms the
# delegation enforcer by default (present is never touched, not in the manifest).
copy_if_absent "$SRC/company/provenance.json"        "$TARGET/company/provenance.json"

# work directories - scaffold as EMPTY dirs only. issue-68: these trees are
# where a target project writes its OWN specs, briefs, and change requests; we
# never copy this package's records (spec-*.md, brief-*.md, CR-*.md, shipped/**)
# into a target. Copying them leaked our work records into every install.
mkdir -p \
  "$TARGET/company/specs" "$TARGET/company/specs/shipped" \
  "$TARGET/company/briefs" "$TARGET/company/briefs/shipped" \
  "$TARGET/company/change-requests"   # issue-68

# --- 4. scaffold state stubs (only if absent) -----------------------------
info "Scaffolding company/state"
mkdir -p "$TARGET/company/state"
scaffold_stub() {
  local dst="$1" header="$2"
  if [ -e "$dst" ]; then skip "${dst#$TARGET/} (kept existing)"; return 0; fi
  printf '%s\n' "$header" > "$dst"
  ok "${dst#$TARGET/}"
}
scaffold_stub "$TARGET/company/state/RESUME.md" \
  "# RESUME - maintained by the company. Where we are and what happens next."
scaffold_stub "$TARGET/company/state/WORRIES.md" \
  "# WORRIES - maintained by the company. Open risks and unknowns, worst first."
scaffold_stub "$TARGET/company/state/DECISIONS.md" \
  "# DECISIONS - maintained by the company. Durable choices and their rationale."
if [ ! -e "$TARGET/company/state/adherence.log" ]; then
  touch "$TARGET/company/state/adherence.log"
  ok "company/state/adherence.log"
else
  skip "company/state/adherence.log (kept existing)"
fi

# --- 5. settings.json (copy or deep-merge) --------------------------------
# Always route through the merger so the on-disk formatting is identical
# whether we started from nothing or an existing file (keeps re-runs a no-op).
info "Installing .claude/settings.json"
SETTINGS_SRC="$SRC/.claude/settings.json"
SETTINGS_DST="$TARGET/.claude/settings.json"
if [ ! -f "$SETTINGS_SRC" ]; then
  warn "source .claude/settings.json missing - skipped"
else
  [ -f "$SETTINGS_DST" ] && SETTINGS_VERB="merged" || SETTINGS_VERB="copied"
  mkdir -p "$TARGET/.claude"
  python3 - "$SETTINGS_SRC" "$SETTINGS_DST" <<'PY'
import json, sys

src_path, dst_path = sys.argv[1], sys.argv[2]
with open(src_path) as f:
    ours = json.load(f)
try:
    with open(dst_path) as f:
        theirs = json.load(f)
except (FileNotFoundError, ValueError):
    theirs = {}

# --- merge hooks: append our command entries unless already present -------
# issue-67: dedup key is (matcher, command), not command-per-event. A command
# may legitimately appear under several matcher groups of one event
# (guard_models under Edit|Write|MultiEdit AND Task|Agent); a
# per-event set dropped every repeat after the first, emptying and then losing
# whole groups. Keying by matcher keeps each group complete.
_NO_MATCHER = object()  # sentinel key for groups that carry no matcher

def commands_by_matcher(groups):
    seen = {}
    for g in groups or []:
        bucket = seen.setdefault(g.get("matcher", _NO_MATCHER), set())
        for h in (g.get("hooks") or []):
            c = h.get("command")
            if c is not None:
                bucket.add(c)
    return seen

our_hooks = ours.get("hooks") or {}
their_hooks = theirs.setdefault("hooks", {}) if isinstance(theirs.get("hooks", {}), dict) else {}
if not isinstance(theirs.get("hooks"), dict):
    theirs["hooks"] = {}
    their_hooks = theirs["hooks"]

for event, our_groups in our_hooks.items():
    existing_groups = their_hooks.get(event)
    if not isinstance(existing_groups, list):
        existing_groups = []
        their_hooks[event] = existing_groups
    have = commands_by_matcher(existing_groups)  # issue-67: dedup per matcher
    for g in (our_groups or []):
        bucket = have.setdefault(g.get("matcher", _NO_MATCHER), set())
        new_hooks = []
        for h in (g.get("hooks") or []):
            c = h.get("command")
            if c is not None and c in bucket:
                continue  # identical command already present under this matcher
            new_hooks.append(h)
            if c is not None:
                bucket.add(c)
        if new_hooks:
            ng = dict(g)
            ng["hooks"] = new_hooks
            existing_groups.append(ng)

# --- merge permissions.deny: union, preserving user's ---------------------
our_perms = ours.get("permissions") or {}
our_deny = our_perms.get("deny") or []
if our_deny:
    their_perms = theirs.get("permissions")
    if not isinstance(their_perms, dict):
        their_perms = {}
        theirs["permissions"] = their_perms
    their_deny = their_perms.get("deny")
    if not isinstance(their_deny, list):
        their_deny = []
        their_perms["deny"] = their_deny
    for entry in our_deny:
        if entry not in their_deny:
            their_deny.append(entry)

# --- merge env: add our keys the user lacks, never overwrite theirs --------
# spawn-depth fix: ship CLAUDE_CODE_MAX_SUBAGENT_SPAWN_DEPTH=2 so a tech-lead
# can still spawn its developers/QA (Claude Code 2.1.21 defaulted subagent
# spawn depth to 1, flattening the org). Additive-only, same spirit as
# permissions.deny above: a user-pinned value (e.g. depth "3") is NEVER
# overwritten. A theirs.env that is not a dict is replaced-safe (treated as
# empty, then ours is set) so the merger never bricks an install.
our_env = ours.get("env") or {}
if our_env:
    their_env = theirs.get("env")
    if not isinstance(their_env, dict):
        their_env = {}
        theirs["env"] = their_env
    for key, value in our_env.items():
        if key not in their_env:
            their_env[key] = value

with open(dst_path, "w") as f:
    json.dump(theirs, f, indent=2, sort_keys=False)
    f.write("\n")
PY
  ok ".claude/settings.json ($SETTINGS_VERB)"
fi

# --- 6. .mcp.json (copy or merge the playwright server) -------------------
info "Installing .mcp.json"
MCP_SRC="$SRC/.mcp.json"
MCP_DST="$TARGET/.mcp.json"
if [ ! -f "$MCP_SRC" ]; then
  warn "source .mcp.json missing - skipped"
else
  [ -f "$MCP_DST" ] && MCP_VERB="merged" || MCP_VERB="copied"
  python3 - "$MCP_SRC" "$MCP_DST" <<'PY'
import json, sys
src_path, dst_path = sys.argv[1], sys.argv[2]
with open(src_path) as f:
    ours = json.load(f)
try:
    with open(dst_path) as f:
        theirs = json.load(f)
except (FileNotFoundError, ValueError):
    theirs = {}
our_servers = ours.get("mcpServers") or {}
their_servers = theirs.get("mcpServers")
if not isinstance(their_servers, dict):
    their_servers = {}
    theirs["mcpServers"] = their_servers
for name, cfg in our_servers.items():
    if name not in their_servers:  # never overwrite a user's existing server
        their_servers[name] = cfg
with open(dst_path, "w") as f:
    json.dump(theirs, f, indent=2, sort_keys=False)
    f.write("\n")
PY
  ok ".mcp.json ($MCP_VERB)"
fi

# --- 7. CLAUDE.md marked block (append or replace) ------------------------
info "Updating CLAUDE.md"
read -r -d '' CC_BLOCK <<'BLOCK' || true
<!-- claude-company:begin -->
## claude-company

This project runs **claude-company**, a hierarchical SDLC system for Claude Code.

- Main sessions act as CEO: drive the project through `/company` and `COMPANY.md`.
- Subagents obey their brief plus `company/METHOD.md` - the brief is the contract.
- Gates are the definition of done and are hook-enforced. Red stays red until proven green.
- Run gates with `company/run-gates.sh`; configure them in `company/gates.config`.
- Frozen surfaces (`company/frozen-surfaces.json`) change only via a change request in `company/change-requests/`.
- Project state lives in `company/state/` (STATUS, RESUME, WORRIES, DECISIONS).

New to this project, or adopting an existing codebase? Run `/company-init`. Then `/company`.
<!-- claude-company:end -->
BLOCK

CC_BLOCK="$CC_BLOCK" python3 - "$TARGET/CLAUDE.md" <<'PY'
import os, re, sys
path = sys.argv[1]
block = os.environ["CC_BLOCK"].rstrip("\n")
begin = "<!-- claude-company:begin -->"
end = "<!-- claude-company:end -->"
try:
    with open(path) as f:
        content = f.read()
except FileNotFoundError:
    content = ""
if begin in content and end in content:
    pattern = re.compile(re.escape(begin) + ".*?" + re.escape(end), re.DOTALL)
    content = pattern.sub(lambda m: block, content)
else:
    if content and not content.endswith("\n"):
        content += "\n"
    if content:
        content += "\n"
    content += block + "\n"
with open(path, "w") as f:
    f.write(content)
PY
ok "CLAUDE.md (claude-company block up to date)"

# --- 8. provenance manifest (fail open) -----------------------------------
# Record a sha256 of every overwrite-set file so the future `update` command
# can prove a target file pristine before touching it. This step must NEVER
# fail the install: a missing manifest just puts `update` into safe mode.
info "Writing provenance manifest"
MANIFEST_HELPER="$SRC/lib/manifest.py"
MANIFEST_ENUM="$SRC/lib/payload_paths.sh"
if [ ! -f "$MANIFEST_HELPER" ] || [ ! -f "$MANIFEST_ENUM" ]; then
  warn "manifest helpers missing - skipping provenance manifest"
else
  PKG_VERSION="$(python3 "$MANIFEST_HELPER" pkgversion "$SRC/package.json" 2>/dev/null || true)"
  [ -n "$PKG_VERSION" ] || PKG_VERSION="unknown"
  # shellcheck source=/dev/null
  . "$MANIFEST_ENUM"
  MANIFEST_DST="$TARGET/company/state/install-manifest.json"
  if cc_overwrite_relpaths "$SRC" "$HARNESSES" \
      | python3 "$MANIFEST_HELPER" build --version "$PKG_VERSION" --root "$SRC" \
      > "$MANIFEST_DST" 2>/dev/null; then
    ok "company/state/install-manifest.json"
  else
    warn "failed to write provenance manifest - continuing"
  fi
fi

# --- epilogue -------------------------------------------------------------
echo
info "claude-company installed"
if harness_selected codex; then
  echo "In $TARGET, start codex --subagents and review the project hooks with /hooks."
  echo 'Then run $company-init, $company, $lean-company or $brainstorm.'
  echo 'Verify your gates with bash company/run-gates.sh'
  exit 0
fi
cat <<EPILOGUE

Next steps:
  1. cd "$TARGET"
  2. claude
  3. In Claude Code, run:
       /company-init   (found a new project or adopt an existing one)
  4. Then start driving the work:
       /company   (the full company)
       /lean-company   (one small piece of work - less ceremony, same gates)

Configure your gates in company/gates.config, then verify with:
       bash company/run-gates.sh
EPILOGUE
