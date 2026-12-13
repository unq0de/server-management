#!/usr/bin/env bash
# Stops the dashboard, its web shells, the web server (Caddy) and the VS Code Tunnel. Data is kept.
set -uo pipefail

usage() { cat <<'TXT'
Usage: sudo ./stop.sh [--disable] [--status] [--yes]
  (none)      stop the dashboard, its web shells, the web server and the VS Code Tunnel
  --disable   also don't start the dashboard at boot any more
  --status    only show what is running, stop nothing
  --yes       don't ask if files are being uploaded or copied
Start again:  sudo ./restart.sh
TXT
}

DISABLE=0 STATUS=0 YES=0
for a in "$@"; do
  case "$a" in
    --disable) DISABLE=1 ;;
    --status) STATUS=1 ;;
    --yes|-y) YES=1 ;;
    -h|--help) usage; exit 0 ;;
    *) echo "Unknown option: $a" >&2; usage >&2; exit 1 ;;
  esac
done

[ "$(id -u)" -eq 0 ] || { echo "Please run with sudo: sudo ./stop.sh" >&2; exit 1; }
PROJECT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
. "$PROJECT/installer/common.sh"
if [ "$STATUS" = 1 ]; then status; exit 0; fi

stopping() { case "$(svc_state)" in active|deactivating) return 0 ;; *) return 1 ;; esac; }
stop_dashboard() {
  local waited=0 job told=''
  systemctl stop --no-block "$SVC"
  while stopping && [ "$waited" -lt 2200 ]; do
    if [ "$waited" -ge 3 ]; then
      job="$(busy_job)"
      if [ -n "$job" ]; then
        [ "$job" = "$told" ] || { note "$job"; told="$job"; }
      elif [ "$waited" -ge 20 ]; then
        echo "The service did not react and was killed"
        systemctl kill --signal=SIGKILL "$SVC" || true
      fi
    fi
    sleep 1; waited=$((waited + 1))
  done
  if stopping; then journalctl -u "$SVC" -n 25 --no-pager; return 1; fi
  systemctl reset-failed "$SVC" 2>/dev/null || true
  stop_manual
}
# A dashboard started by hand on port 8000; only if the process clearly belongs to this project
stop_manual() {
  local pid cmdline cwd
  for pid in $(ss -ltnpH 'sport = :8000' 2>/dev/null | sed -n 's/.*pid=\([0-9][0-9]*\).*/\1/p' | sort -u); do
    cmdline="$(tr '\0' ' ' < "/proc/$pid/cmdline" 2>/dev/null)" || continue
    cwd="$(readlink -f "/proc/$pid/cwd" 2>/dev/null || true)"
    [[ "$cmdline" == *uvicorn* && "$cmdline" == *app.main:app* && ( "$cwd" == "$PROJECT/backend" || "$cmdline" == *"$PROJECT/backend"* ) ]] || continue
    kill -TERM "$pid" 2>/dev/null || true
    for _ in 1 2 3 4 5; do kill -0 "$pid" 2>/dev/null || break; sleep 1; done
    if kill -0 "$pid" 2>/dev/null; then kill -KILL "$pid" 2>/dev/null || true; fi
  done
}
stop_caddy() {
  command -v docker >/dev/null || { echo "Docker is missing"; return 1; }
  docker inspect "$CADDY" >/dev/null 2>&1 || return 0
  ( cd "$PROJECT" && docker compose stop -t 5 caddy ) || docker stop -t 5 "$CADDY"
}
stop_tunnel() {
  if [ -x /usr/local/sbin/sm-admin ] && [ -f /etc/server-management/config.json ]; then
    /usr/local/sbin/sm-admin tunnel stop
  else
    systemctl stop "$TUNNEL"
  fi
}

confirm_transfers
step "Stopping the dashboard" "Dashboard stopped" stop_dashboard
step "Stopping the web server" "Web server stopped" stop_caddy
if systemctl is-active -q "$TUNNEL" 2>/dev/null || { [ -x /usr/local/sbin/sm-admin ] && [ -f /etc/server-management/config.json ]; }; then
  step "Stopping the VS Code Tunnel" "VS Code Tunnel stopped" stop_tunnel
fi
if [ "$DISABLE" = 1 ]; then
  step "Turning off the start at boot" "No longer starts at boot" systemctl disable "$SVC"
fi

# The kernel releases ports with a short delay: wait up to 5 s before reporting one
for _ in 1 2 3 4 5 6 7 8 9 10; do
  ss -ltnH 'sport = :8000 or sport = :80 or sport = :443' 2>/dev/null | grep -q . || break
  sleep 0.5
done
echo
for p in 8000 443 80; do
  user="$(port_user "$p")"
  [ -z "$user" ] || { echo "Port $p is still used by another program: $user. It was not stopped."; FAILED=1; }
done
if [ "$FAILED" = 0 ]; then echo "Server Management is stopped."; else echo "Not everything could be stopped."; fi
echo "Start again: sudo ./restart.sh"
[ "$DISABLE" = 0 ] || echo "To start it at boot again: sudo ./install.sh"
exit "$FAILED"
