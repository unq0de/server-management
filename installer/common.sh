# Shared by restart.sh and stop.sh (sourced, not run directly). Expects PROJECT.
SVC=server-management
CADDY=server-management-caddy
TUNNEL=server-management-code-tunnel
DATA=/var/lib/server-management

if [ -t 1 ] && [ -z "${NO_COLOR:-}" ]; then GREEN=$'\033[32m' RED=$'\033[31m' YELLOW=$'\033[33m' OFF=$'\033[0m'; else GREEN='' RED='' YELLOW='' OFF=''; fi
[ -t 1 ] && CLEAR=$'\r\033[K' || CLEAR=''
FAILED=0
CURRENT=''

# step <while running> <when done> <command …>: one line per step; the command's output is only shown if it fails
step() {
  local done="$2" out rc=0
  CURRENT="$1"; shift 2
  out="$(mktemp)"
  [ -z "$CLEAR" ] || printf '  %s …' "$CURRENT"
  "$@" 3>&1 >"$out" 2>&1 || rc=$?
  if [ "$rc" = 0 ]; then
    printf '%s%s✓%s %s\n' "$CLEAR" "$GREEN" "$OFF" "$done"
  else
    printf '%s%s✗%s %s failed\n' "$CLEAR" "$RED" "$OFF" "$CURRENT"
    sed 's/^/    /' "$out"
    FAILED=1
  fi
  rm -f "$out"
  return "$rc"
}
# note <text>: a message while a step is running
note() {
  printf '%s%s!%s %s\n' "$CLEAR" "$YELLOW" "$OFF" "$1" >&3
  [ -z "$CLEAR" ] || printf '  %s …' "$CURRENT" >&3
}

svc_state() { systemctl show -p ActiveState --value "$SVC" 2>/dev/null; }
svc_pids() {
  local cg
  cg="$(systemctl show -p ControlGroup --value "$SVC" 2>/dev/null)"
  [ -z "$cg" ] || cat "/sys/fs/cgroup$cg/cgroup.procs" 2>/dev/null || true
}

# What the service is still doing that must never be killed: package changes, or writing to an external drive.
# (ntfs-3g belongs to the service and writes the rest of a copy after the dashboard itself has ended.)
busy_job() {
  local pid
  for pid in $(svc_pids); do
    case "$(cat "/proc/$pid/comm" 2>/dev/null)" in
      apt|apt-get|dpkg|unattended-upgr*) echo "An update or package installation is still running. Waiting until it has finished."; return ;;
      *ntfs*) echo "Files are still being written to an external drive. Please don't unplug it."; return ;;
    esac
  done
}

# Files the dashboard has open for writing (uploads, copies), without its own data
writing() {
  local pid fd file flags
  for pid in $(svc_pids); do
    case "$(cat "/proc/$pid/comm" 2>/dev/null)" in uvicorn|python*) ;; *) continue ;; esac
    for fd in "/proc/$pid/fd/"*; do
      file="$(readlink "$fd" 2>/dev/null)" || continue
      case "$file" in "$DATA"/*|/dev/*|/proc/*|/sys/*|/var/log/*|*' (deleted)') continue ;; /*) ;; *) continue ;; esac
      [ -f "$file" ] || continue
      flags="$(awk '/^flags:/ {print $2}' "/proc/$pid/fdinfo/${fd##*/}" 2>/dev/null)"
      [ $(( 0${flags:-0} & 3 )) = 0 ] || { echo "$file"; return; }
    done
  done
}

# Ask before a running upload or copy is cut off. Without a terminal there is nobody to ask: continue.
confirm_transfers() {
  local ans i
  [ "$YES" = 0 ] && [ -t 0 ] || return 0
  for i in 1 2 3 4 5; do  # a few looks, because many small files are only open for a moment
    [ -z "$(writing)" ] || break
    [ "$i" != 5 ] || return 0
    sleep 0.1
  done
  echo "Files are being uploaded or copied right now. They would be left incomplete."
  read -r -p "Continue anyway? [y/N] " ans || ans=''
  case "$ans" in y|Y|yes|Yes) ;; *) echo "Nothing was changed."; exit 1 ;; esac
}

external_drives() { awk '$2 ~ "^/media/usb/"' /proc/mounts | wc -l; }
address() { sed -n 's/^\([0-9.]*\) {.*/https:\/\/\1/p' "$PROJECT/Caddyfile" 2>/dev/null | head -1; }

row() { printf '%-17s %s\n' "$1" "$2"; }
status() {
  local svc caddy='not installed' tunnel='not set up' p l
  svc="$(svc_state)"
  case "$svc" in active) svc=running ;; inactive|'') svc=stopped ;; deactivating) svc=stopping ;; esac
  if command -v docker >/dev/null; then
    caddy="$(docker inspect -f '{{.State.Status}}' "$CADDY" 2>/dev/null)" || caddy='not installed'
    [ "$caddy" != exited ] || caddy=stopped
  fi
  if systemctl cat "$TUNNEL" >/dev/null 2>&1; then
    if systemctl is-active -q "$TUNNEL"; then tunnel=running; else tunnel=stopped; fi
  fi
  row "Dashboard" "$svc"
  row "Web server" "$caddy"
  row "VS Code Tunnel" "$tunnel"
  if systemctl is-enabled -q "$SVC" 2>/dev/null; then row "Starts at boot" yes; else row "Starts at boot" no; fi
  if [ "$svc" = running ] && [ "$caddy" = running ]; then row "Address" "$(address)"; fi
  # Something else on our ports is only worth mentioning when our own part is not running
  for p in 8000 443 80; do
    if [ "$p" = 8000 ]; then [ "$svc" != running ] || continue; else [ "$caddy" != running ] || continue; fi
    l="$(port_user "$p")"; [ -z "$l" ] || echo "Port $p is used by another program: $l"
  done
}
port_user() {
  local l
  l="$(ss -ltnpH "sport = :$1" 2>/dev/null | head -1)"
  [ -n "$l" ] || return 0
  sed -n 's/.*users:(("\([^"]*\)",pid=\([0-9]*\).*/\1 (PID \2)/p; t; s/.*/unknown/p' <<<"$l"
}
