#!/usr/bin/env bash
# Starts or restarts the dashboard and its web server (Caddy). The VS Code Tunnel is deliberately not touched.
set -uo pipefail

usage() { cat <<'TXT'
Usage: sudo ./restart.sh [--status] [--yes]
  (none)     start or restart the dashboard and its web server (the VS Code Tunnel is left alone)
  --status   only show what is running
  --yes      don't ask if files are being uploaded or copied
Open web shells in the dashboard are closed. To update, use sudo ./install.sh instead.
TXT
}

STATUS=0 YES=0
for a in "$@"; do
  case "$a" in
    --status) STATUS=1 ;;
    --yes|-y) YES=1 ;;
    -h|--help) usage; exit 0 ;;
    *) echo "Unknown option: $a" >&2; usage >&2; exit 1 ;;
  esac
done

[ "$(id -u)" -eq 0 ] || { echo "Please run with sudo: sudo ./restart.sh" >&2; exit 1; }
PROJECT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
. "$PROJECT/installer/common.sh"
if [ "$STATUS" = 1 ]; then status; exit 0; fi

restart_dashboard() {
  local pid waited=0 job told=''
  systemctl restart "$SVC" & pid=$!
  while kill -0 "$pid" 2>/dev/null; do
    if [ "$waited" -ge 3 ]; then job="$(busy_job)"; [ -z "$job" ] || [ "$job" = "$told" ] || { note "$job"; told="$job"; }; fi
    sleep 1; waited=$((waited + 1))
  done
  wait "$pid"
  sleep 1  # a service that fails right at the start counts as running for a moment
  systemctl is-active -q "$SVC" || { journalctl -u "$SVC" -n 25 --no-pager; return 1; }
}
restart_caddy() {
  command -v docker >/dev/null || { echo "Docker is missing. Run sudo ./install.sh."; return 1; }
  cd "$PROJECT" || return 1
  if docker inspect "$CADDY" >/dev/null 2>&1; then docker compose restart -t 5 caddy; else docker compose up -d caddy; fi
}

confirm_transfers
drives="$(external_drives)"
step "Restarting the dashboard" "Dashboard running" restart_dashboard
step "Restarting the web server" "Web server running" restart_caddy

echo
if [ "$FAILED" = 0 ]; then
  echo "Server Management is running: $(address)"
else
  echo "Not everything is running. If it doesn't work the next time either, run sudo ./install.sh."
fi
[ "$(external_drives)" -ge "$drives" ] || echo "External drives were unmounted. Mount them again in Files."
exit "$FAILED"
