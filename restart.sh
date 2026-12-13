#!/usr/bin/env bash
# Restarts Server Management (dashboard service) and the Caddy container.
# The VS Code Tunnel is deliberately NOT touched, so a running tunnel session is kept.
# Usage: sudo ./restart.sh [--status]
set -uo pipefail

usage() { cat <<'TXT'
Usage: sudo ./restart.sh [--status]
  (none)     restart the dashboard service and Caddy (the VS Code Tunnel is left alone)
  --status   only show what is running
Note: open web shell sessions in the dashboard are closed.
After changes to unit files, sudoers or dependencies use this instead: sudo ./install.sh
TXT
}

STATUS=0
for a in "$@"; do
  case "$a" in
    --status) STATUS=1 ;;
    -h|--help) usage; exit 0 ;;
    *) echo "Unknown option: $a" >&2; usage >&2; exit 1 ;;
  esac
done

[ "$(id -u)" -eq 0 ] || { echo "Please run with sudo: sudo ./restart.sh" >&2; exit 1; }
PROJECT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
step() { printf '\n\033[1;34m==> %s\033[0m\n' "$*"; }

status() {
  printf 'Dashboard service (server-management): %s\n' "$(systemctl is-active server-management 2>/dev/null || true)"
  if command -v docker >/dev/null; then
    printf 'Caddy container:                        %s\n' "$(docker inspect -f '{{.State.Status}}' server-management-caddy 2>/dev/null || echo 'not present')"
  fi
  printf 'VS Code Tunnel (unchanged):             %s\n' "$(systemctl is-active server-management-code-tunnel 2>/dev/null || true)"
}

if [ "$STATUS" = 1 ]; then status; exit 0; fi

FAILED=0

# Is apt/dpkg (maintenance) running inside the service right now? Then systemd waits until it has finished (TimeoutStopSec=35min).
busy_job() {
  local cg pid c
  cg="$(systemctl show -p ControlGroup --value server-management 2>/dev/null)"
  [ -n "$cg" ] && [ -r "/sys/fs/cgroup$cg/cgroup.procs" ] || return 0
  while read -r pid; do
    c="$(cat "/proc/$pid/comm" 2>/dev/null)"
    case "$c" in apt|apt-get|dpkg|unattended-upgr*) echo "$c"; return 0 ;; esac
  done < "/sys/fs/cgroup$cg/cgroup.procs"
}

step "Restart the dashboard service (closes open web shell sessions)"
job="$(busy_job)"
[ -n "$job" ] && echo "Note: maintenance is running ($job). The restart waits until it has finished …"
if systemctl restart server-management; then
  for _ in 1 2 3 4 5 6 7 8 9 10; do
    systemctl is-active -q server-management && break
    sleep 0.5
  done
fi
if systemctl is-active -q server-management; then
  echo "Dashboard service is running again"
else
  echo "ERROR: dashboard service is not active:" >&2
  journalctl -u server-management -n 25 --no-pager >&2
  FAILED=1
fi

step "Restart the Caddy container"
if command -v docker >/dev/null; then
  if docker inspect server-management-caddy >/dev/null 2>&1; then
    ( cd "$PROJECT" && docker compose restart -t 5 caddy ) || FAILED=1
  else
    echo "Container missing, creating it"
    ( cd "$PROJECT" && docker compose up -d caddy ) || FAILED=1
  fi
  [ "$FAILED" = 0 ] && echo "Caddy is running again"
else
  echo "ERROR: Docker is missing, Caddy could not be restarted" >&2
  FAILED=1
fi

step "Result"
status
[ "$FAILED" = 0 ] && echo "Done. The VS Code Tunnel was not touched."
exit "$FAILED"
