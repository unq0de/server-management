#!/usr/bin/env bash
# Stops Server Management, its web shells, the VS Code Tunnel and the Caddy container. Data is kept.
# Usage: sudo ./stop.sh [--disable] [--status]
set -uo pipefail

usage() { cat <<'TXT'
Usage: sudo ./stop.sh [--disable] [--status]
  (none)      stop the dashboard, web shells, a manually started uvicorn, the VS Code Tunnel and Caddy
  --disable   also turn off autostart of the dashboard service at boot
  --status    only show what is running, stop nothing
Start again:  sudo ./install.sh
TXT
}

DISABLE=0; STATUS=0
for a in "$@"; do
  case "$a" in
    --disable) DISABLE=1 ;;
    --status) STATUS=1 ;;
    -h|--help) usage; exit 0 ;;
    *) echo "Unknown option: $a" >&2; usage >&2; exit 1 ;;
  esac
done

[ "$(id -u)" -eq 0 ] || { echo "Please run with sudo: sudo ./stop.sh" >&2; exit 1; }
PROJECT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
step() { printf '\n\033[1;34m==> %s\033[0m\n' "$*"; }

listeners() {
  local p l
  for p in 8000 443 80; do
    while IFS= read -r l; do
      [ -n "$l" ] && printf 'Port %-5s in use: %s\n' "$p" "$(echo "$l" | tr -s ' ' | cut -c1-150)"
    done < <(ss -ltnpH "sport = :$p" 2>/dev/null)
  done
}

status() {
  printf 'Dashboard service (server-management): %s\n' "$(systemctl is-active server-management 2>/dev/null || true)"
  printf 'Autostart at boot:                      %s\n' "$(systemctl is-enabled server-management 2>/dev/null || true)"
  if command -v docker >/dev/null; then
    printf 'Caddy container:                        %s\n' "$(docker inspect -f '{{.State.Status}}' server-management-caddy 2>/dev/null || echo 'not present')"
  fi
  if [ -x /usr/local/sbin/sm-admin ] && [ -f /etc/server-management/config.json ]; then
    printf 'VS Code Tunnel status:                  %s\n' "$(/usr/local/sbin/sm-admin tunnel status 2>/dev/null || echo 'status not available')"
  else
    printf 'VS Code Tunnel service:                 %s\n' "$(systemctl is-active server-management-code-tunnel 2>/dev/null || true)"
  fi
  listeners
  return 0
}

if [ "$STATUS" = 1 ]; then status; exit 0; fi

FAILED=0

svc_state() { systemctl show -p ActiveState --value server-management 2>/dev/null; }
# Is apt/dpkg (maintenance) running inside the service right now? Then it must not be killed.
busy_job() {
  local cg pid c
  cg="$(systemctl show -p ControlGroup --value server-management 2>/dev/null)"
  [ -n "$cg" ] && [ -r "/sys/fs/cgroup$cg/cgroup.procs" ] || return 0
  while read -r pid; do
    c="$(cat "/proc/$pid/comm" 2>/dev/null)"
    case "$c" in apt|apt-get|dpkg|unattended-upgr*) echo "$c"; return 0 ;; esac
  done < "/sys/fs/cgroup$cg/cgroup.procs"
}

step "Stop the dashboard service (also closes all open web shell sessions)"
systemctl stop --no-block server-management
waited=0
while [ "$(svc_state)" = active ] || [ "$(svc_state)" = deactivating ]; do
  if [ "$waited" -ge 20 ]; then
    job="$(busy_job)"
    if [ -n "$job" ]; then
      [ $((waited % 30)) -eq 20 ] && echo "Waiting for running maintenance ($job), this can take a while …"
    else
      echo "The service does not respond to stopping, killing its processes"
      systemctl kill --signal=SIGKILL server-management || true
    fi
  fi
  sleep 1; waited=$((waited + 1))
  [ "$waited" -ge 2200 ] && break
done
systemctl reset-failed server-management 2>/dev/null || true
if [ "$(svc_state)" != active ] && [ "$(svc_state)" != deactivating ]; then
  echo "Dashboard service and its processes stopped (after ${waited} s)"
else
  echo "ERROR: dashboard service is still running or could not be stopped (see: journalctl -u server-management -n 30)" >&2
  FAILED=1
fi

step "Stop the Caddy container"
if command -v docker >/dev/null; then
  if ( cd "$PROJECT" && docker compose stop -t 5 caddy ); then
    echo "Caddy container stopped"
  elif docker inspect server-management-caddy >/dev/null 2>&1 && docker stop -t 5 server-management-caddy >/dev/null; then
    echo "Caddy container stopped via Docker"
  else
    echo "ERROR: Caddy could not be stopped" >&2
    FAILED=1
  fi
else
  if systemctl is-active -q server-management-caddy 2>/dev/null; then
    echo "ERROR: Docker is missing, the Caddy container could not be stopped" >&2
    FAILED=1
  else
    echo "Docker not found; no running Caddy system service detected"
  fi
fi

step "Stop the VS Code Tunnel"
if [ -x /usr/local/sbin/sm-admin ] && [ -f /etc/server-management/config.json ]; then
  tunnel_result="$(/usr/local/sbin/sm-admin tunnel stop 2>&1)" || {
    echo "ERROR: the VS Code Tunnel could not be stopped: $tunnel_result" >&2
    FAILED=1
  }
  [ -n "${tunnel_result:-}" ] && echo "$tunnel_result"
elif systemctl is-active -q server-management-code-tunnel 2>/dev/null; then
  if systemctl stop server-management-code-tunnel; then echo "VS Code Tunnel service stopped"; else
    echo "ERROR: the VS Code Tunnel service could not be stopped" >&2
    FAILED=1
  fi
else
  echo "No installed VS Code Tunnel detected"
fi

step "Check for a manually started dashboard on port 8000"
if command -v ss >/dev/null; then
  mapfile -t pids < <(ss -ltnpH 'sport = :8000' 2>/dev/null | sed -n 's/.*pid=\([0-9][0-9]*\).*/\1/p' | sort -u)
  for pid in "${pids[@]}"; do
    [ -r "/proc/$pid/cmdline" ] || continue
    cmdline="$(tr '\0' ' ' < "/proc/$pid/cmdline")"
    cwd="$(readlink -f "/proc/$pid/cwd" 2>/dev/null || true)"
    if [[ "$cmdline" == *uvicorn* && "$cmdline" == *app.main:app* && ( "$cwd" == "$PROJECT/backend" || "$cmdline" == *"$PROJECT/backend"* ) ]]; then
      echo "Stopping manually started Server Management (PID $pid)"
      kill -TERM "$pid" 2>/dev/null || true
      for _ in 1 2 3 4 5; do
        kill -0 "$pid" 2>/dev/null || break
        sleep 1
      done
      if kill -0 "$pid" 2>/dev/null; then
        echo "Process PID $pid does not respond to SIGTERM; killing it" >&2
        kill -KILL "$pid" 2>/dev/null || true
      fi
    fi
  done
else
  echo "ERROR: 'ss' is missing; port 8000 cannot be checked" >&2
  FAILED=1
fi

if [ "$DISABLE" = 1 ]; then
  step "Turn off autostart"
  if systemctl disable server-management; then
    echo "Autostart turned off"
  else
    echo "ERROR: autostart could not be turned off" >&2
    FAILED=1
  fi
fi

step "Result"
# The kernel releases ports with a short delay: wait up to 5 s before reporting an error
for _ in 1 2 3 4 5 6 7 8 9 10; do
  ss -ltnH 'sport = :8000 or sport = :80 or sport = :443' 2>/dev/null | grep -q . || break
  sleep 0.5
done
status
if ss -ltnH 'sport = :8000' 2>/dev/null | grep -q .; then
  echo "ERROR: port 8000 is still in use. A process that does not clearly belong to Server Management was not stopped." >&2
  FAILED=1
fi
if ss -ltnH 'sport = :80' 2>/dev/null | grep -q . || ss -ltnH 'sport = :443' 2>/dev/null | grep -q .; then
  echo "ERROR: port 80 or 443 is still in use. The listener does not belong to the stopped Caddy container and was not stopped; it can block the next start." >&2
  FAILED=1
fi
echo
echo "Start again: sudo ./install.sh   (starts everything)"
exit "$FAILED"
