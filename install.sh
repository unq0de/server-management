#!/usr/bin/env bash
# Installs or updates Server Management. Safe to run again. Usage: sudo ./install.sh [--plain|--yes]
set -euo pipefail

usage() { cat <<'TXT'
Usage: sudo ./install.sh [--plain | --yes]
  (none)    ask everything in a terminal interface, then install or update
  --plain   simple text questions instead of the interface
  --yes     no questions: use the last settings, or the defaults on a first install
Settings can also be given as variables (sudo -E): SM_FEATURES, FILES_ROOTS, FILES_HOME_ACCESS, SM_IP, SM_USER
TXT
}
# tui: interface (default) | plain | probe: print the state as JSON | engine: install without questions, started by the interface
MODE=tui YES=0
for a in "$@"; do
  case "$a" in
    --plain) MODE=plain ;;
    --yes|-y) MODE=plain; YES=1 ;;
    --probe) MODE=probe ;;
    --engine) MODE=engine ;;
    -h|--help) usage; exit 0 ;;
    *) echo "Unknown option: $a" >&2; usage >&2; exit 1 ;;
  esac
done
if [ "$MODE" = tui ] && { [ ! -t 0 ] || [ ! -t 1 ] || [ "${TERM:-dumb}" = dumb ] || [ -n "${SM_FEATURES+x}" ]; }; then MODE=plain; fi

[ "$(id -u)" -eq 0 ] || { echo "Please run with sudo: sudo ./install.sh" >&2; exit 1; }

PROJECT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
OWNER="$(stat -c %U "$PROJECT")"
SVC_DEFAULT=dashboard   # the separate system user; see choose_user
DATA=/var/lib/server-management
UNIT=/etc/systemd/system/server-management.service
RUN_DIR=/run/server-management-install
LOG=/var/log/server-management-install.log
LOCK=/run/server-management-install.lock
UI_VENV=/var/cache/server-management/installer-venv

# Progress for the interface: one line per event in $RUN_DIR/events
event() { [ "$MODE" != engine ] || printf '%s\t%s\t%s\n' "$EPOCHSECONDS" "$1" "${2:-}" >> "$RUN_DIR/events"; }
# The steps as the interface shows them (ids: PHASES in installer/ui.py). "Stop" takes effect here, never in the middle of a step.
phase() {
  if [ "$MODE" = engine ] && [ -e "$RUN_DIR/stop" ]; then event stopped; trap - EXIT; exit 130; fi
  event start "$1"
}
warn() { echo "WARNING: $*"; event warn "$*"; }
step() { CURRENT_STEP="$*"; printf '\n\033[1;34m==> %s\033[0m\n' "$*"; }
CURRENT_STEP="Start"
trap 'echo "ERROR in step \"$CURRENT_STEP\" (line $LINENO). Installation aborted; fix the problem and simply run it again." >&2' ERR
trap 'rc=$?; [ "$rc" = 0 ] || event fail "$CURRENT_STEP"' EXIT

# Traverse permission (x) for the service on a parent folder. Existing service permissions (e.g. rwX) are left untouched.
grant_traverse() {
  local d="$1"
  case "$(stat -c %A "$d" | cut -c10)" in x|t) return 0 ;; esac
  getfacl -p "$d" 2>/dev/null | grep -q "^user:$SVC_USER:..x" && return 0
  setfacl -m "u:$SVC_USER:--x" "$d"
}

missing=()
for f in backend/requirements.txt backend/gen_sudoers.py backend/app/main.py backend/sm-systemctl backend/sm-power backend/sm-admin backend/sm-share backend/sm-drive backend/sm-fw \
         frontend/index.html server-management.service docker-compose.yml Caddyfile.in \
         installer/ui.py installer/checks.py installer/style.tcss installer/requirements.txt; do
  [ -e "$PROJECT/$f" ] || missing+=("$f")
done
if [ "${#missing[@]}" -gt 0 ]; then
  echo "Files are missing in the project folder $PROJECT:" >&2; printf '  %s\n' "${missing[@]}" >&2
  echo "Please extract the complete project ZIP over the folder (replace existing files, delete nothing)." >&2
  exit 1
fi

[ "$OWNER" != root ] || { echo "The project folder is owned by root. Please give it to your normal user (chown)." >&2; exit 1; }

os_ids="$( . /etc/os-release 2>/dev/null; echo "${ID:-} ${ID_LIKE:-}")"
case " $os_ids " in *" debian "*|*" ubuntu "*) ;; *)
  echo "Unsupported system ($os_ids). Server Management runs on Debian, Ubuntu and their derivatives." >&2; exit 1 ;; esac
command -v systemctl >/dev/null || { echo "systemd is missing; Server Management needs systemd." >&2; exit 1; }
if command -v python3 >/dev/null && ! python3 -c 'import sys; sys.exit(sys.version_info < (3, 10))'; then
  echo "Python 3.10 or newer is needed (Debian 12, Ubuntu 22.04 or later). Found: $(python3 -V 2>&1)" >&2; exit 1
fi

ask() {
  local def="$2" ans hint="[Y/n]"; [ "$def" = 1 ] || hint="[y/N]"
  if [ "$YES" = 1 ] || [ ! -t 0 ]; then [ "$def" = 1 ]; return; fi
  read -r -p "$1 $hint " ans || ans=""
  case "${ans,,}" in y|yes|j|ja) return 0 ;; n|no|nein) return 1 ;; *) [ "$def" = 1 ] ;; esac
}

CONF_DIR=/etc/server-management
FEATURES_CFG=$CONF_DIR/features.json
INSTALL_CFG=$CONF_DIR/install.json
FILES_CFG=$CONF_DIR/files.json
USB_BASE=/media/usb
OWNER_HOME="$(getent passwd "$OWNER" | cut -d: -f6)"
ARCH="$(dpkg --print-architecture)"

have() { command -v "$1" >/dev/null 2>&1; }

# Optional features. Default: the choice from the last run, otherwise "yes" if the feature is already present on the system.
# Without prompts: SM_FEATURES="shares,drives,firewall,vms,tunnel" sudo -E ./install.sh  (empty = none)
FEATURES=(shares drives firewall vms tunnel)
declare -A FEAT_LABEL=(
  [shares]="Network shares (Samba)"
  [drives]="External drives in the file browser (NTFS/exFAT)"
  [firewall]="Firewall management (ufw; installed only, not switched on)"
  [vms]="Virtual machines (libvirt/KVM)"
  [tunnel]="VS Code Tunnel (remote access with VS Code)")
find_code() {
  local c; for c in "$OWNER_HOME/.code/code" "$OWNER_HOME/.vscode-server/bin/code" /usr/bin/code; do
    [ -x "$c" ] && { echo "$c"; return 0; }; done; return 1
}
feat_present() {
  case "$1" in
    shares) command -v smbd >/dev/null ;;
    drives) command -v mount.ntfs-3g >/dev/null ;;
    firewall) command -v ufw >/dev/null ;;
    vms) command -v virsh >/dev/null ;;
    tunnel) find_code >/dev/null ;;
  esac
}
feat_default() {
  local prev
  if [ -f "$FEATURES_CFG" ]; then
    prev="$(python3 -c 'import json,sys; v=json.load(open(sys.argv[1])).get(sys.argv[2]); print("" if v is None else int(bool(v)))' "$FEATURES_CFG" "$1" 2>/dev/null || true)"
    [ -n "$prev" ] && { echo "$prev"; return; }
  fi
  if feat_present "$1"; then echo 1; else case "$1" in shares|drives|firewall) echo 1 ;; *) echo 0 ;; esac; fi
}
packages_for() {
  case "$1" in
    base)
      have setfacl || echo acl
      python3 -c 'import ensurepip, venv' 2>/dev/null || echo python3-venv
      have visudo || echo sudo
      { have ip && have ss; } || echo iproute2
      have openssl || echo openssl
      have docker || echo docker.io ;;
    shares) have smbd || echo samba ;;
    drives)
      have mount.ntfs-3g || echo ntfs-3g
      have mkfs.exfat || echo exfatprogs ;;
    firewall) have ufw || echo ufw ;;
    vms)
      if ! have virsh; then
        if [ "$ARCH" = amd64 ]; then echo qemu-system-x86; else echo qemu-system; fi
        printf '%s\n' libvirt-daemon-system libvirt-clients
      fi
      have qemu-img || echo qemu-utils
      have virt-install || echo virtinst
      have swtpm || printf '%s\n' swtpm swtpm-tools
      [ "$ARCH" != amd64 ] || ls /usr/share/OVMF/OVMF_CODE*.fd >/dev/null 2>&1 || echo ovmf ;;
    tunnel) find_code >/dev/null || have curl || printf '%s\n' curl ca-certificates ;;
  esac
}
compose_ok() { docker compose version >/dev/null 2>&1; }

detect_ip() {
  local ip
  ip="$(ip -4 route get 1.1.1.1 2>/dev/null | sed -n 's/.* src \([0-9.]*\).*/\1/p' | head -1 || true)"
  [ -n "$ip" ] || ip="$(hostname -I 2>/dev/null | tr ' ' '\n' | grep -m1 -E '^[0-9]+(\.[0-9]+){3}$' || true)"
  echo "$ip"
}
own_ips() { ip -4 -o addr show 2>/dev/null | awk '$2 !~ /^(lo|docker|br-|veth|virbr|vnet|lxdbr)/ {split($4,a,"/"); print a[1], $2}' || true; }

saved() { python3 -c 'import json,sys; v=json.load(open(sys.argv[1])).get(sys.argv[2]); print("" if v is None else int(v) if isinstance(v,bool) else v)' "$INSTALL_CFG" "$1" 2>/dev/null || true; }
# Address: given > chosen by hand last time (an address of this machine only as long as it still has it) > detected
choose_ip() {
  local ip; ip="${SM_IP:-}"
  if [ -z "$ip" ]; then
    ip="$(saved ip)"
    if [ -n "$ip" ] && [ "$(saved ip_local)" = 1 ] && ! own_ips | grep -q "^$ip "; then ip=""; fi
  fi
  echo "${ip:-$(detect_ip)}"
}
choose_home_access() { local v="${FILES_HOME_ACCESS:-$(saved home_access)}"; echo "${v:-1}"; }
# Storage locations: FILES_ROOTS="/path1:/path2", otherwise the previous setting, otherwise the folder above the project (without the USB folder)
choose_roots() {
  local r=""
  if [ -n "${FILES_ROOTS:-}" ]; then r="$FILES_ROOTS"
  elif [ -f "$FILES_CFG" ]; then r="$(python3 -c 'import json,sys; print(":".join(json.load(open(sys.argv[1]))["roots"]))' "$FILES_CFG")"
  else r="$(dirname "$PROJECT")"; fi
  printf '%s\n' "${r//:/$'\n'}" | grep -vxF "$USB_BASE" | paste -sd: || true
}
# Account that runs the dashboard: the separate user, or an existing normal account (SM_USER=name). Remembered for later runs.
choose_user() { local u="${SM_USER:-$(saved service_user)}"; echo "${u:-$SVC_DEFAULT}"; }
user_problem() {
  local uid shell
  [ "$1" != "$SVC_DEFAULT" ] || return 0
  [[ "$1" =~ ^[a-z_][a-z0-9_-]{0,31}$ ]] && uid="$(id -u "$1" 2>/dev/null)" && [ -n "$uid" ] || { echo "The account \"$1\" does not exist"; return; }
  shell="$(getent passwd "$1" | cut -d: -f7)"
  if [ "$uid" -lt 1000 ] || [ "$uid" -gt 59999 ]; then echo "\"$1\" is not a normal user account"; return; fi
  case "${shell##*/}" in nologin|false|sync|halt|shutdown|'') echo "\"$1\" cannot sign in"; return ;; esac
}
SVC_USER="$(choose_user)"
problem="$(user_problem "$SVC_USER")"
if [ -n "$problem" ] && [ -z "${SM_USER:-}" ]; then   # the saved account is gone
  echo "$problem. Using the separate user \"$SVC_DEFAULT\" instead." >&2; SVC_USER="$SVC_DEFAULT"; problem=""
fi
[ -z "$problem" ] || { echo "SM_USER: $problem. Choose a normal account, or \"$SVC_DEFAULT\" for a separate user." >&2; exit 1; }
FIRST_INSTALL=1; [ ! -s "$DATA/app.db" ] || FIRST_INSTALL=0

if [ "$MODE" = probe ] || [ "$MODE" = tui ]; then
  probe() {
    { for f in "${FEATURES[@]}"; do
        printf 'feature\t%s\t%s\t%s\t%s\n' "$f" "${FEAT_LABEL[$f]}" "$(feat_default "$f")" "$(packages_for "$f" | paste -sd' ')"
      done
      printf 'base\t%s\n' "$(packages_for base | paste -sd' ')"
      compose_ok || printf 'compose_missing\t1\n'
      find_code >/dev/null || printf 'code_missing\t1\n'
      [ -e /dev/kvm ] || printf 'kvm_missing\t1\n'
      own_ips | while read -r ip dev; do printf 'address\t%s\t%s\n' "$ip" "$dev"; done
      printf 'ip\t%s\n' "$(choose_ip)"; printf 'roots\t%s\n' "$(choose_roots)"; printf 'home_access\t%s\n' "$(choose_home_access)"
      printf 'home\t%s\n' "$OWNER_HOME"; printf 'service_user\t%s\n' "$SVC_USER"; printf 'service_default\t%s\n' "$SVC_DEFAULT"
      printf 'owner\t%s\n' "$([ -n "$(user_problem "$OWNER")" ] || echo "$OWNER")"; printf 'project\t%s\n' "$PROJECT"; printf 'first_install\t%s\n' "$FIRST_INSTALL"
    } | python3 -c '
import json, sys
d = {"features": [], "addresses": [], "base": [], "roots": [], "compose_missing": False, "code_missing": False, "kvm_missing": False}
for line in sys.stdin:
    k, *v = line.rstrip("\n").split("\t")
    if k == "feature": d["features"].append({"id": v[0], "label": v[1], "on": v[2] == "1", "packages": v[3].split()})
    elif k == "address": d["addresses"].append({"ip": v[0], "dev": v[1]})
    elif k == "base": d["base"] = v[0].split()
    elif k == "roots": d["roots"] = [r for r in v[0].split(":") if r]
    elif k in ("ip", "home", "project", "service_user", "service_default", "owner"): d[k] = v[0]
    else: d[k] = v[0] == "1"
print(json.dumps(d))'
  }
fi
if [ "$MODE" = probe ]; then probe; exit 0; fi

busy() { ! ( flock -n 9 ) 9>"$LOCK"; }
# The interface (Textual) lives in its own root-owned environment; on any problem the plain questions are used instead.
ui_ready() {
  local req="$PROJECT/installer/requirements.txt"
  python3 -c 'import sys; sys.exit(sys.version_info < (3, 9))' 2>/dev/null || { echo "The interface needs Python 3.9 or newer."; return 1; }
  if cmp -s "$req" "$UI_VENV/requirements.txt" && "$UI_VENV/bin/python" -I -c 'import textual' 2>/dev/null; then return 0; fi
  echo "Preparing the installer (only once) …"
  if ! python3 -c 'import ensurepip, venv' 2>/dev/null; then
    { apt-get update -qq && DEBIAN_FRONTEND=noninteractive apt-get install -y -qq python3-venv; } </dev/null >/dev/null 2>&1 || { echo "python3-venv could not be installed."; return 1; }
  fi
  rm -rf "$UI_VENV"
  install -d -o root -g root -m 755 "$(dirname "$UI_VENV")" || return 1
  { python3 -m venv "$UI_VENV" && "$UI_VENV/bin/python" -I -m pip install -q --disable-pip-version-check --no-cache-dir --timeout 15 --retries 1 \
      --only-binary :all: --require-hashes -r "$req"; } </dev/null >/dev/null 2>&1 || { rm -rf "$UI_VENV"; echo "The interface could not be downloaded."; return 1; }
  install -m 644 "$req" "$UI_VENV/requirements.txt"
}

if [ "$MODE" = tui ]; then
  attach=()
  if busy; then attach=(--attach); fi
  if ui_ready; then
    if [ "${#attach[@]}" = 0 ]; then rm -rf "$RUN_DIR"; install -d -o root -g root -m 700 "$RUN_DIR"; probe > "$RUN_DIR/probe.json"; fi
    rc=0
    "$UI_VENV/bin/python" -I "$PROJECT/installer/ui.py" --run-dir "$RUN_DIR" --log "$LOG" --lock "$LOCK" --engine "$PROJECT/install.sh" "${attach[@]}" || rc=$?
    [ "$rc" = 3 ] || exit "$rc"
  fi
  echo "Continuing with plain questions."
  MODE=plain
fi

exec 9>"$LOCK"
flock -n 9 || { echo "The installer is already running. Progress: $LOG" >&2; event fail "The installer is already running"; trap - EXIT; exit 1; }
APT_OPTS=()
ADMIN_PW=""
if [ "$MODE" = engine ]; then
  export DEBIAN_FRONTEND=noninteractive NEEDRESTART_SUSPEND=1
  APT_OPTS=(-o Dpkg::Options::=--force-confdef -o Dpkg::Options::=--force-confold -o DPkg::Lock::Timeout=300)
  if [ -f "$RUN_DIR/password" ]; then ADMIN_PW="$(cat "$RUN_DIR/password")"; rm -f "$RUN_DIR/password"; fi
fi

phase packages
step "Choose features"
declare -A ON=()
for f in "${FEATURES[@]}"; do
  if [ -n "${SM_FEATURES+x}" ]; then
    case ",${SM_FEATURES// /}," in *",$f,"*) ON[$f]=1 ;; *) ON[$f]=0 ;; esac
  elif ask "Set up ${FEAT_LABEL[$f]}?" "$(feat_default "$f")"; then ON[$f]=1; else ON[$f]=0; fi
done
[ "${SKIP_SAMBA:-0}" = 1 ] && ON[shares]=0   # old option name
for f in "${FEATURES[@]}"; do printf '  %-9s %s\n' "$f" "$([ "${ON[$f]}" = 1 ] && echo yes || echo no)"; done

step "Account that runs the dashboard"
if [ "$MODE" = plain ] && [ "$YES" = 0 ] && [ -t 0 ] && [ -z "${SM_USER:-}" ] && [ "$OWNER" != "$SVC_DEFAULT" ] && [ -z "$(user_problem "$OWNER")" ]; then
  echo "A separate user \"$SVC_DEFAULT\" is recommended: a bug in the website can't directly reach your own files."
  echo "With your account \"$OWNER\" there is no extra user, but the website can reach everything this account can,"
  echo "and every program you run can use the root helpers of the dashboard without a password."
  if ask "Use the separate user \"$SVC_DEFAULT\"?" "$([ "$SVC_USER" = "$SVC_DEFAULT" ] && echo 1 || echo 0)"; then SVC_USER="$SVC_DEFAULT"
  elif [ "$SVC_USER" = "$SVC_DEFAULT" ]; then SVC_USER="$OWNER"; fi
fi
echo "  $SVC_USER"
# The account the installed service runs as right now; only different while switching
OLD_USER="$([ ! -f "$UNIT" ] || sed -n 's/^User=//p' "$UNIT" | head -1)"
SWITCH=0; if [ -n "$OLD_USER" ] && [ "$OLD_USER" != "$SVC_USER" ] && [ -d "$DATA" ]; then SWITCH=1; fi

step "Check packages"
need=()
mapfile -t need < <(packages_for base; for f in "${FEATURES[@]}"; do if [ "${ON[$f]}" = 1 ]; then packages_for "$f"; fi; done)
if ! have docker; then
  ask "Docker is missing (needed for the Caddy web server). Install it now?" 1 || { echo "Cannot continue without Docker." >&2; exit 1; }
fi
mapfile -t need < <(printf '%s\n' "${need[@]}" | awk 'NF && !s[$0]++')
if [ "${#need[@]}" -gt 0 ]; then apt-get "${APT_OPTS[@]}" update -qq; apt-get "${APT_OPTS[@]}" install -y "${need[@]}"; fi
if ! compose_ok; then
  apt-get "${APT_OPTS[@]}" update -qq
  for pkg in docker-compose-v2 docker-compose-plugin docker-compose; do
    apt-cache show "$pkg" >/dev/null 2>&1 || continue
    apt-get "${APT_OPTS[@]}" install -y "$pkg" && compose_ok && break
  done
  compose_ok || { echo "\"docker compose\" (Compose v2) is missing and could not be installed." >&2; exit 1; }
fi
systemctl enable --now docker >/dev/null 2>&1 || true
if [ "${ON[vms]}" = 1 ]; then
  systemctl enable --now libvirtd >/dev/null 2>&1 || true
  [ -e /dev/kvm ] || warn "CPU virtualization (VT-x/AMD-V) is off or not available; VMs will run very slowly."
fi

phase system
step "Save settings"
install -d -o root -g root -m 755 "$CONF_DIR"
python3 - "$FEATURES_CFG" $(for f in "${FEATURES[@]}"; do echo "$f=${ON[$f]}"; done) <<'PY'
import json, os, sys
path = sys.argv[1]
on = {k: v == "1" for k, v in (a.split("=") for a in sys.argv[2:])}
with open(path + ".tmp", "w") as fh:
    json.dump(on, fh, indent=1); fh.write("\n")
os.chmod(path + ".tmp", 0o644); os.replace(path + ".tmp", path)
PY
IP="$(choose_ip)"
HOME_ACCESS="$(choose_home_access)"
python3 - "$INSTALL_CFG" "$HOME_ACCESS" "$SVC_USER" "$IP" "$(detect_ip)" "$(own_ips | cut -d' ' -f1 | paste -sd' ')" <<'PY'
import json, os, sys
path, home, user, ip, detected, own = sys.argv[1:]
cfg = {"home_access": home == "1", "service_user": user}
if ip and ip != detected:   # only an address chosen by hand is kept; otherwise a new address is picked up by itself
    cfg.update(ip=ip, ip_local=ip in own.split())
with open(path + ".tmp", "w") as fh:
    json.dump(cfg, fh, indent=1); fh.write("\n")
os.chmod(path + ".tmp", 0o644); os.replace(path + ".tmp", path)
PY
echo "Saved to $CONF_DIR"

step "Service account $SVC_USER"
if [ "$SVC_USER" != "$SVC_DEFAULT" ]; then
  echo "Existing account; it is not changed."
elif id "$SVC_USER" >/dev/null 2>&1; then
  usermod -s /bin/bash "$SVC_USER" 2>/dev/null || true
else
  useradd --system --create-home --home-dir "/home/$SVC_USER" --shell /bin/bash "$SVC_USER"
fi
SVC_GROUP="$(id -gn "$SVC_USER")"

step "APT lock file"
APT_LOCK=/run/lock/server-management-apt.lock
if [ -e "$APT_LOCK" ] || [ -L "$APT_LOCK" ]; then
  [ -f "$APT_LOCK" ] && [ ! -L "$APT_LOCK" ] && [ "$(stat -c %h "$APT_LOCK")" -eq 1 ] || {
    echo "Unexpected APT lock file: $APT_LOCK" >&2; exit 1;
  }
  chown "root:$SVC_GROUP" "$APT_LOCK"
  chmod 0660 "$APT_LOCK"
else
  install -o root -g "$SVC_GROUP" -m 0660 /dev/null "$APT_LOCK"
fi

step "Data directory $DATA"
if [ "$SWITCH" = 1 ]; then
  echo "Handed over from $OLD_USER to $SVC_USER later, when the service is stopped."
else
  install -d -o "$SVC_USER" -g "$SVC_GROUP" -m 700 "$DATA"
  [ -f "$DATA/.env" ] || install -m 600 -o "$SVC_USER" -g "$SVC_GROUP" /dev/null "$DATA/.env"
  chown "$SVC_USER:$SVC_GROUP" "$DATA/.env"; chmod 600 "$DATA/.env"
fi

if [ "${ON[vms]}" = 1 ]; then
  step "VM folders"
  [ -d /var/lib/libvirt/images ] || install -d -o root -g root -m 711 /var/lib/libvirt/images
  install -d -o root -g root -m 755 /var/lib/libvirt/iso
  setfacl -m "u:$SVC_USER:rwx" /var/lib/libvirt/iso
  echo "ISO folder: /var/lib/libvirt/iso"
fi

phase python
step "Python environment (as $OWNER)"
sudo -u "$OWNER" bash -c 'cd "$1/backend" || exit 1
  if [ -d venv ] && ! venv/bin/python -c "import sys" >/dev/null 2>&1; then echo "venv unusable, recreating it"; rm -rf venv; fi
  [ -d venv ] || python3 -m venv venv
  venv/bin/pip install -q --disable-pip-version-check -r "$1/backend/requirements.txt"' _ "$PROJECT"

phase files
step "Files: storage locations and permissions"
# Folders and files with credentials. The separate user is kept out by file permissions; an account that runs the
# dashboard itself owns them, so there the dashboard has to refuse them (exclude in files.json).
SECRETS=(.ssh .gnupg .aws .kube .docker .password-store .netrc .vscode .vscode-server .vscode-cli .code .mozilla .config/gh .config/rclone
  .config/google-chrome .config/chromium .bash_history .python_history .lesshst .viminfo .local/share/keyrings)
LOCKED=()
if [ "$SVC_USER" != "$SVC_DEFAULT" ]; then
  svc_home="$(getent passwd "$SVC_USER" | cut -d: -f6)"
  for sec in "${SECRETS[@]}"; do LOCKED+=("$svc_home/$sec"); done
fi
ROOTS_IN="$(choose_roots)"
if [ "${ON[drives]}" = 1 ]; then
  install -d -o root -g root -m 755 "$USB_BASE"
  ROOTS_IN="${ROOTS_IN:+$ROOTS_IN:}$USB_BASE"
fi
python3 - "$ROOTS_IN" "$OWNER" "$PROJECT" "$DATA" "$FILES_CFG" "${LOCKED[@]}" <<'PY'
import json, os, sys
roots_in, owner, project, data, path, *locked = sys.argv[1:]
sys.dont_write_bytecode = True
sys.path.insert(0, project + "/installer")
from checks import folder_problem
roots = []
for r in roots_in.split(":"):
    if not r.strip():
        continue
    problem = folder_problem(r)
    r = os.path.realpath(r.strip())
    if problem:
        print(f"Storage location skipped: {r} ({problem})", file=sys.stderr)
    elif r not in roots:
        roots.append(r)
if not roots:
    sys.exit("No valid storage location for the file browser")
cfg = {"roots": roots, "exclude": [os.path.realpath(project), os.path.realpath(data), "/etc/server-management", *locked], "owner": owner,
       "hosts_allow": ["127.0.0.0/8", "10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16"],
       "admin_roots": ["/"]}  # admins may browse the whole system in the file browser (operators only "roots")
try:  # keep your own changes
    old = json.load(open(path))
    cfg["hosts_allow"] = old["hosts_allow"]
    cfg["admin_roots"] = old.get("admin_roots", cfg["admin_roots"])
except (OSError, ValueError, KeyError):
    pass
with open(path, "w") as f:
    json.dump(cfg, f, indent=1); f.write("\n")
os.chown(path, 0, 0); os.chmod(path, 0o644)
PY
mapfile -t FILE_ROOTS < <(python3 -c 'import json,sys; print("\n".join(json.load(open(sys.argv[1]))["roots"]))' "$FILES_CFG")
home_covered=0
for root in "${FILE_ROOTS[@]}"; do case "$OWNER_HOME/" in "$root"/*) home_covered=1 ;; esac; done
# Home folder switched off: take back what an earlier run granted, except in storage locations and the project (symlinks are not followed)
revoke_home() {
  local skip=() p
  for p in "${FILE_ROOTS[@]}" "$PROJECT"; do skip+=(-path "$p" -prune -o); done
  find "$OWNER_HOME" "${skip[@]}" -type d -print0 | xargs -0r setfacl -x "u:$SVC_USER,d:u:$SVC_USER"
  find "$OWNER_HOME" "${skip[@]}" ! -type d ! -type l -print0 | xargs -0r setfacl -x "u:$SVC_USER"
}
if [ "$HOME_ACCESS" != 1 ] && [ "$home_covered" = 0 ] && getfacl -p "$OWNER_HOME" 2>/dev/null | grep -q "^default:user:$SVC_USER:"; then
  echo "Removing access to the home folder $OWNER_HOME …"
  revoke_home || warn "Access to the home folder could not be removed everywhere."
fi
for root in "${FILE_ROOTS[@]}"; do
  echo "Storage location: $root"
  d="$(dirname "$root")"
  while [ "$d" != "/" ]; do grant_traverse "$d"; d="$(dirname "$d")"; done
  # Read the marker BEFORE setting: if the default ACL already exists, permissions were already granted recursively.
  getfacl -p "$root" 2>/dev/null | grep -q "^default:user:$SVC_USER:rwx" && first=0 || first=1
  # USB folder: only the folder itself; mounted drives get their permissions from the mount options
  if [ "$root" = "$USB_BASE" ]; then setfacl -m "u:$SVC_USER:rx" "$root"; continue; fi
  setfacl -m "u:$SVC_USER:rwX,u:$OWNER:rwX" "$root"
  setfacl -d -m "u:$SVC_USER:rwX,u:$OWNER:rwX" "$root"
  # The service (file browser) and the owner (Samba shares run as the owner) get read/write access, also to future files.
  # Recursive only the first time (can take a while for large media collections).
  if [ "$first" = 1 ]; then
    echo "Setting file permissions (one time only; can take a while with many files) …"
    setfacl -R -m "u:$SVC_USER:rwX,u:$OWNER:rwX" "$root"
    setfacl -R -d -m "u:$SVC_USER:rwX,u:$OWNER:rwX" "$root"
  fi
done

phase home
step "Owner's home folder in the file browser (admins)"
# The service may read and write in the home folder (so admins can work there). Folders with credentials are excluded.
# Turn off (also takes the access back): FILES_HOME_ACCESS=0 sudo -E ./install.sh
OWNER_HOME_DIR="$OWNER_HOME"
if [ "$SVC_USER" = "$OWNER" ]; then
  echo "The dashboard runs as $OWNER and needs no extra permissions here."
elif { [ "$HOME_ACCESS" = 1 ] || [ "$home_covered" = 1 ]; } && [ -d "$OWNER_HOME_DIR" ] && [ "$OWNER_HOME_DIR" != / ]; then
  d="$(dirname "$OWNER_HOME_DIR")"
  while [ "$d" != "/" ]; do grant_traverse "$d"; d="$(dirname "$d")"; done
  getfacl -p "$OWNER_HOME_DIR" 2>/dev/null | grep -q "^default:user:$SVC_USER:rwx" && first=0 || first=1
  setfacl -m "u:$SVC_USER:rwX" "$OWNER_HOME_DIR"
  setfacl -d -m "u:$SVC_USER:rwX" "$OWNER_HOME_DIR"
  if [ "$first" = 1 ]; then
    echo "Setting permissions in the home folder $OWNER_HOME_DIR (one time only; can take a while) …"
    setfacl -R -m "u:$SVC_USER:rwX" "$OWNER_HOME_DIR"
    setfacl -R -d -m "u:$SVC_USER:rwX" "$OWNER_HOME_DIR"
  fi
  # Always (also on later runs): folders and files with credentials stay locked for the service
  for sec in "${SECRETS[@]}"; do
    if [ -e "$OWNER_HOME_DIR/$sec" ]; then
      setfacl -R -x "u:$SVC_USER" "$OWNER_HOME_DIR/$sec" 2>/dev/null || true
      [ -d "$OWNER_HOME_DIR/$sec" ] && { setfacl -R -d -x "u:$SVC_USER" "$OWNER_HOME_DIR/$sec" 2>/dev/null || true; }
    fi
  done
fi

step "Read access via ACL (no chmod on the home folder)"
d="$(dirname "$PROJECT")"
while [ "$d" != "/" ]; do grant_traverse "$d"; d="$(dirname "$d")"; done
setfacl -R -m "u:$SVC_USER:rX" "$PROJECT"
setfacl -R -d -m "u:$SVC_USER:rX" "$PROJECT"

phase helpers
step "Root helpers (sm-*) + sudoers (checked with visudo)"
install -m 0755 -o root -g root "$PROJECT/backend/sm-systemctl" /usr/local/sbin/sm-systemctl
install -m 0755 -o root -g root "$PROJECT/backend/sm-power" /usr/local/sbin/sm-power
install -m 0755 -o root -g root "$PROJECT/backend/sm-admin" /usr/local/sbin/sm-admin
install -m 0755 -o root -g root "$PROJECT/backend/sm-share" /usr/local/sbin/sm-share
install -m 0755 -o root -g root "$PROJECT/backend/sm-drive" /usr/local/sbin/sm-drive
install -m 0755 -o root -g root "$PROJECT/backend/sm-fw" /usr/local/sbin/sm-fw
( cd "$PROJECT/backend" && PYTHONDONTWRITEBYTECODE=1 venv/bin/python gen_sudoers.py --user "$SVC_USER" )

# Runs a root helper and prints its messages in English. The helpers answer in JSON with German
# source texts (the dashboard translates them per user); the backend's translation table is reused here.
say() {
  local out rc
  out="$("$@" 2>&1)" && rc=0 || rc=$?
  printf '%s\n' "$out" | ( cd "$PROJECT/backend" && PYTHONDONTWRITEBYTECODE=1 venv/bin/python -c '
import json, sys
from app import i18n
for line in sys.stdin:
    line = line.rstrip("\n")
    try:
        d = json.loads(line)
    except ValueError:
        d = None
    if isinstance(d, dict):
        line = d.get("error") or d.get("message") or ""
    if line:
        print(i18n.t(line))' 2>/dev/null || printf '%s\n' "$out" )
  return "$rc"
}

if [ "${ON[shares]}" = 1 ]; then phase shares; fi
step "Network shares (Samba)"
if [ "${ON[shares]}" != 1 ]; then echo "Not selected, skipped."
elif command -v smbd >/dev/null; then
  say /usr/local/sbin/sm-share setup || warn "Network shares could not be set up. The dashboard still works."
  say /usr/local/sbin/sm-share firewall || warn "The firewall rule for network shares (port 445) could not be added."
else echo "Samba is not installed. Network shares stay unavailable."; fi

if [ "${ON[tunnel]}" = 1 ]; then phase tunnel; fi
step "VS Code Tunnel systemd service (optional)"
CODE_BIN=""
if [ "${ON[tunnel]}" = 1 ]; then
  CODE_BIN="$(find_code || true)"
  if [ -z "$CODE_BIN" ]; then
    case "$ARCH" in amd64) cli=cli-alpine-x64 ;; arm64) cli=cli-alpine-arm64 ;; armhf) cli=cli-linux-armhf ;; *) cli="" ;; esac
    if [ -z "$cli" ]; then echo "No VS Code CLI available for the architecture $ARCH."
    elif ask "Download the VS Code CLI from code.visualstudio.com to $OWNER_HOME/.code?" 1; then
      sudo -u "$OWNER" bash -c 'set -e; mkdir -p "$1/.code"
        curl -fsSL "https://code.visualstudio.com/sha/download?build=stable&os=$2" | tar -xz -C "$1/.code" code' _ "$OWNER_HOME" "$cli" \
        && CODE_BIN="$OWNER_HOME/.code/code" || warn "The VS Code CLI could not be downloaded; the tunnel stays unavailable."
    fi
  fi
else
  echo "Not selected."
fi
if [ -n "$CODE_BIN" ]; then
  echo "VS Code CLI: $CODE_BIN"
  CODE_GROUP="$(id -gn "$OWNER")"
  tmp="$(mktemp)"
  sed -e "s|@OWNER@|$OWNER|g" -e "s|@GROUP@|$CODE_GROUP|g" \
      -e "s|@HOME@|$OWNER_HOME|g" -e "s|@CODE@|$CODE_BIN|g" \
      "$PROJECT/server-management-code-tunnel.service" > "$tmp"
  install -d -o root -g root -m 755 /etc/server-management
  install -m 644 -o root -g root "$tmp" /etc/systemd/system/server-management-code-tunnel.service
  rm -f "$tmp"
  python3 - "$OWNER" "$OWNER_HOME" "$CODE_BIN" <<'PY'
import json, os, sys
path = "/etc/server-management/config.json"
with open(path, "w") as f:
    json.dump({"owner": sys.argv[1], "home": sys.argv[2], "code": sys.argv[3]}, f)
    f.write("\n")
os.chown(path, 0, 0)
os.chmod(path, 0o644)
PY
  systemctl daemon-reload
  echo "Tunnel service set up (start/stop on the VS Code Tunnel page)"
else
  echo "VS Code CLI not found; tunnel control stays unavailable."
fi

phase service
step "systemd service"
if [ "$SWITCH" = 1 ]; then
  echo "Handing over the data from $OLD_USER to $SVC_USER …"
  systemctl stop server-management
  chown -R -h "$SVC_USER:$SVC_GROUP" "$DATA"; chmod 700 "$DATA"
fi
tmp="$(mktemp)"; sed -e "s|@PROJECT@|$PROJECT|g" -e "s|@USER@|$SVC_USER|g" -e "s|@GROUP@|$SVC_GROUP|g" "$PROJECT/server-management.service" > "$tmp"
if ! cmp -s "$tmp" "$UNIT"; then install -m 644 "$tmp" "$UNIT"; systemctl daemon-reload; fi
rm -f "$tmp"
if ! systemctl is-active -q server-management && ss -ltn 'sport = :8000' | grep -q LISTEN; then
  echo "Port 8000 is in use (is uvicorn still running by hand?). Please stop it and run again." >&2; exit 1
fi
if [ -n "$ADMIN_PW" ]; then   # chosen in the interface: create the admin now, so that the password is never written to a file
  ( cd "$PROJECT/backend" && printf '%s' "$ADMIN_PW" | sudo -u "$SVC_USER" env SM_DATA_DIR="$DATA" PYTHONDONTWRITEBYTECODE=1 venv/bin/python -c '
import os, sys
os.environ["ADMIN_PASSWORD"] = sys.stdin.read()
from app import core
core.load_env(); core.init_db()' )
fi
systemctl enable server-management >/dev/null 2>&1
systemctl restart server-management
sleep 3
systemctl is-active -q server-management || { journalctl -u server-management -n 25 --no-pager; exit 1; }
# After switching: take back the file permissions of the previous account (the project owner keeps theirs, network shares need them)
revoke_old() {
  local p
  for p in "${FILE_ROOTS[@]}" "$OWNER_HOME" "$PROJECT"; do
    if [ "$p" != "$USB_BASE" ]; then setfacl -R -P -x "u:$OLD_USER" "$p"; setfacl -R -P -d -x "u:$OLD_USER" "$p"; fi
    while [ "$p" != / ]; do setfacl -x "u:$OLD_USER" "$p"; p="$(dirname "$p")"; done
  done
  if [ -d /var/lib/libvirt/iso ]; then setfacl -x "u:$OLD_USER" /var/lib/libvirt/iso; fi
}
if [ "$SWITCH" = 1 ] && [ "$OLD_USER" != "$OWNER" ] && id "$OLD_USER" >/dev/null 2>&1; then
  echo "Taking back the file permissions of $OLD_USER (can take a while with many files) …"
  revoke_old 2>/dev/null || warn "Some file permissions of $OLD_USER could not be taken back."
fi

phase web
step "Address and Caddy"
cd "$PROJECT"
# The dashboard is reachable at this machine's IP address. Different address: SM_IP=192.168.1.10 sudo -E ./install.sh
python3 -c 'import ipaddress,sys; ipaddress.IPv4Address(sys.argv[1])' "$IP" 2>/dev/null || {
  echo "No IPv4 address found. Please set one: SM_IP=<address> sudo -E ./install.sh" >&2; exit 1; }
LAN="$(ip -4 -o addr show 2>/dev/null | awk -v ip="$IP" '{split($4,a,"/"); if (a[1]==ip) print $4}' | head -1)"
LAN="$(python3 -c 'import ipaddress,sys; print(ipaddress.ip_interface(sys.argv[1]).network)' "${LAN:-$IP/24}")"
echo "IP address: $IP  (network: $LAN)"
tmp="$(mktemp)"; sed "s|@IP@|$IP|g" "$PROJECT/Caddyfile.in" > "$tmp"
if ! cmp -s "$tmp" "$PROJECT/Caddyfile"; then install -m 644 -o "$OWNER" "$tmp" "$PROJECT/Caddyfile"; echo "Caddyfile generated for $IP"; fi
rm -f "$tmp"
docker compose up -d --force-recreate   # fresh container so ./frontend is mounted again after updates
docker compose exec -T caddy caddy reload --config /etc/caddy/Caddyfile >/dev/null 2>&1 || true
for _ in 1 2 3 4 5; do
  docker compose cp caddy:/data/caddy/pki/authorities/local/root.crt "$PROJECT/caddy-root.crt" >/dev/null 2>&1 && break
  sleep 2
done
chown "$OWNER" "$PROJECT/caddy-root.crt" 2>/dev/null || true

step "Done"
web_port_open() {  # does a ufw rule let the home network reach port 443?
  ufw status verbose | LC_ALL=C awk -v lan="$LAN" '
    /^Default: allow \(incoming\)/ { ok=1 }
    $2 ~ /^(ALLOW|LIMIT)$/ {
      from = ($3 == "IN") ? $4 : $3
      if ($1 == "Anywhere") { if (from == "Anywhere" || from == lan) ok=1; next }
      if ($1 ~ /\/udp$/) next
      sub(/\/tcp$/, "", $1); n = split($1, ports, ",")
      for (k = 1; k <= n; k++) { split(ports[k], r, ":"); if (ports[k] == 443 || (r[2] != "" && r[1]+0 <= 443 && r[2]+0 >= 443)) ok=1 }
    }
    END { exit !ok }'
}
summary() {
  if [ "$FIRST_INSTALL" = 0 ]; then
    echo "Server Management is up to date: https://$IP"
  else
    echo "Server Management is installed: https://$IP"
  fi
  pw=""
  [ "$FIRST_INSTALL" = 0 ] || [ -n "$ADMIN_PW" ] || pw="$(journalctl -u server-management --no-pager 2>/dev/null | grep -E 'FIRST START|ERSTER START' | tail -1 | sed -E 's/.*(admin login|Admin-Login): //' || true)"
  if [ -n "$pw" ]; then echo "First login: $pw"; elif [ -n "$ADMIN_PW" ]; then echo "First login: admin, with the password you chose"; fi
  if [ "$FIRST_INSTALL" = 1 ]; then
    echo "Your browser will show a certificate warning. That is expected; the README explains how to remove it."
    echo "Reserve $IP for this machine in your router. If the address changes, run sudo ./install.sh again."
  fi
  if [ "$SWITCH" = 1 ]; then
    echo "The dashboard now runs as $SVC_USER."
    if [ "$OLD_USER" = "$SVC_DEFAULT" ]; then
      echo "The user $OLD_USER is no longer needed. It was kept because files may still belong to it. To list them:"
      echo "  sudo find / -xdev -user $OLD_USER"
      echo "To remove the user and its home folder: sudo userdel -r $OLD_USER"
    fi
  fi
  if command -v ufw >/dev/null && ufw status | grep -q 'Status: active' && ! web_port_open; then
    echo "The firewall seems to block the dashboard for other devices. To open it for your home network:"
    echo "  sudo ufw allow from $LAN to any port 80,443 proto tcp"
  fi
}
if [ "$MODE" = engine ]; then  # shown by the interface; may contain the generated password, so not in the log
  ( umask 077; summary > "$RUN_DIR/result" ) || true
  event end
else
  summary
fi
