#!/usr/bin/env bash
# Runs the whole test suite in its own venv (tests/.venv).
# No root, no real services: every system helper is faked.
#   tests/run.sh              all tests (incl. browser test, if Chrome is found)
#   tests/run.sh -k firewall  only matching tests
#   SM_SKIP_E2E=1 tests/run.sh   without the browser test
set -euo pipefail
cd "$(dirname "$0")/.."
VENV=tests/.venv
if [[ ! -x $VENV/bin/python ]]; then
  python3 -m venv "$VENV"
  "$VENV/bin/pip" install -q -r backend/requirements.txt pytest httpx
fi
"$VENV/bin/python" -c 'import textual' 2>/dev/null || "$VENV/bin/pip" install -q --require-hashes -r installer/requirements.txt
args=()
[[ ${SM_SKIP_E2E:-} == 1 ]] && args+=(--ignore=tests/e2e)
exec "$VENV/bin/python" -m pytest -c tests/pytest.ini tests "${args[@]}" "$@"
