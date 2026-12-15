#!/usr/bin/env bash
# preflight.sh - run EXACTLY what CI runs, locally, before any push.
#
# Why: pushing then watching CI fail wastes Claude usage, GitHub Actions minutes,
# release time, and floods the inbox with "Run failed" mail (Rakesh, 15 Dec).
# The 9.02 build broke only on CI because `pytest` SKIPPED a timing test that
# `unittest` runs. CI uses `python -m unittest discover` - so this does too, the
# one command that matches. Nothing is pushed until this prints ALL GREEN.
#
# Usage:  bash tools/preflight.sh      (run from the repo root)
# Exit 0 = safe to commit/push.  Non-zero = DO NOT push; fix first.

set -u
cd "$(dirname "$0")/.." || exit 2
ROOT="$(pwd)"
FAIL=0
step() { printf '\n=== %s ===\n' "$1"; }
bad()  { printf 'FAIL: %s\n' "$1"; FAIL=1; }

# 1) Agent source must be regenerated into desktop/nd_agent.py (CI's drift test enforces this)
if [ -f tools/gen_agent.py ] && [ -f endpoint/networkdoctor-agent.ps1 ]; then
  step "Agent regenerated from source (no drift)"
  python3 tools/gen_agent.py >/dev/null 2>&1 || bad "gen_agent.py failed"
  if ! git diff --quiet -- desktop/nd_agent.py 2>/dev/null; then
    bad "desktop/nd_agent.py changed after gen_agent.py - stage it (you edited endpoint/ without regenerating)"
  fi
fi

# 2) PowerShell agent must parse (pwsh available in this env)
if command -v pwsh >/dev/null 2>&1 && [ -f endpoint/networkdoctor-agent.ps1 ]; then
  step "PowerShell agent parses"
  pwsh -NoProfile -Command '$e=$null;$null=[System.Management.Automation.Language.Parser]::ParseFile((Resolve-Path endpoint/networkdoctor-agent.ps1),[ref]$null,[ref]$e);if($e){$e|%{$_.Message};exit 1}' \
    || bad "PowerShell agent has parse errors"
fi

# 3) VERSION in NetworkDoctor.py must match the top RELEASE_NOTES heading
if [ -f desktop/NetworkDoctor.py ] && [ -f desktop/RELEASE_NOTES.md ]; then
  step "VERSION matches RELEASE_NOTES first heading"
  V=$(grep -m1 '^VERSION *=' desktop/NetworkDoctor.py | sed -E 's/.*"([0-9.]+)".*/\1/')
  RN=$(grep -m1 '^## Network Doctor ' desktop/RELEASE_NOTES.md | sed -E 's/^## Network Doctor ([0-9.]+).*/\1/')
  if [ "$V" != "$RN" ]; then
    bad "VERSION ($V) != RELEASE_NOTES top heading ($RN) - update RELEASE_NOTES.md"
  else
    printf 'version %s OK\n' "$V"
  fi
fi

# 4) Byte-compile every Python file (catches syntax errors fast)
if [ -d desktop ]; then
  step "Python files compile"
  python3 -m compileall -q desktop 2>&1 | grep -v '__pycache__' && bad "a Python file failed to compile" || true
fi

# 5) THE GATE: run the tests exactly as CI does (unittest, NOT pytest - pytest skips differ)
if [ -d desktop/tests ]; then
  step "Tests (python -m unittest discover - exactly what CI runs)"
  ( cd desktop && TZ=UTC python3 -m unittest discover -s tests 2>&1 | tail -4 )
  rc=${PIPESTATUS:-0}
  ( cd desktop && TZ=UTC python3 -m unittest discover -s tests >/dev/null 2>&1 ) || bad "unittest discover reported failures/errors"
fi

printf '\n============================\n'
if [ "$FAIL" -eq 0 ]; then
  printf 'ALL GREEN - safe to commit and push.\n'
  exit 0
else
  printf 'PREFLIGHT FAILED - do NOT push. Fix the items above first.\n'
  exit 1
fi
