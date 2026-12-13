# Server Management

A web dashboard for your own Debian or Ubuntu server: live status, systemd services, files, network shares, virtual machines, firewall, updates and a web shell, with user accounts and roles.

> **Meant for your local network or VPN, not for the internet.** The web shell is a way into the server. Do not set up port forwarding for it in your router.

The dashboard is in English; the **EN/DE** button at the top right switches to German.

## Features

- **Overview:** CPU, RAM, disk, network and uptime live, plus system info, CPU cores, drives, service counters and a filterable process list
- **Services:** list all systemd services; start, stop and restart them, switch autostart on/off, favourites for quick access
- **Files:** file browser with upload (also drag & drop), download, video/audio streaming, preview, new folder, rename, cut/copy/paste and delete (operator and up)
- **Shares:** share folders on the network (SMB/Samba), open for streaming (read-only) or with a password (read/write); Windows, macOS, Linux, phones, VLC, Kodi and smart TVs connect directly (admins only)
- **Terminal:** a shell in the browser (admins only)
- **Power:** restart and shut down (now, delayed or at a set time), cancel scheduled actions, "restart required" notice (operators and admins)
- **Virtual machines:** create, start, shut down, restart and delete libvirt VMs, change settings, snapshots and clones, ISO upload/download, console in the browser (admins only)
- **Firewall:** switch ufw on/off and decide who can reach each service (admins only)
- **VS Code Tunnel:** start, stop and restart the tunnel (admins only)
- **Maintenance:** refresh package lists, check and install updates, search, inspect, install and remove packages (admins only; changes are confirmed first)
- **Users:** manage accounts and roles; everyone can change their own password
- **Audit log:** sign-ins, service actions, shell sessions and user changes (admins only)

Details for every page: [docs/usage.md](docs/usage.md).

## Requirements

- Debian 12, Ubuntu 22.04 or newer, or a derivative, with systemd and Python 3.10 or newer
- a normal user account with `sudo` (the project folder must not belong to root)
- free ports 80 and 443 for the web server, and 8000 on localhost for the backend
- internet access during installation (apt packages, Python packages, the Caddy container image)

Docker is only used for the Caddy web server; the installer offers to install it if it is missing.

## Installation

```bash
git clone https://github.com/<owner>/server-management.git
cd server-management
sudo ./install.sh
```

Choose the place for the folder with care: by default, the folder **above** the project becomes the storage folder of the file browser, and every user with the `operator` role can read and change what is in it. If you clone into your home folder, that is your whole home folder. Pick a dedicated folder on the installer's "Files" page to avoid this.

The installer opens a terminal interface, asks for everything first (features, storage folders, home folder access, address, first password), shows a summary and then runs without further questions. Without internet or a suitable terminal it asks plain text questions instead. If the connection drops, the installation keeps running; `sudo ./install.sh` shows it again. Log: `/var/log/server-management-install.log`.

It creates the system user `dashboard`, a Python environment, the systemd service, root-owned helpers in `/usr/local/sbin` with a sudoers file, file permissions (ACLs) for the storage folders, and the Caddy container. You can run it again at any time.

### First login

At the end the installer prints the address, e.g. **https://192.168.1.10**, and the login for the user `admin`. A password you choose yourself is not stored in plain text. A generated one is also written to the service log once: `sudo journalctl -u server-management | grep "FIRST START"`. Change it after signing in (key icon).

If the `ufw` firewall is active, open the web ports for your network (the installer prints the command with your values):

```bash
sudo ufw allow from 192.168.1.0/24 to any port 80,443 proto tcp
```

### Features

Choose them in the installer. Pages you don't choose are hidden.

| Feature | Key | Packages |
|---|---|---|
| Network shares | `shares` | samba |
| USB drives in the file browser | `drives` | ntfs-3g, exfatprogs, udisks2 |
| Firewall management | `firewall` | ufw (installed, not switched on) |
| Virtual machines | `vms` | qemu, libvirt, virtinst, swtpm, OVMF (needs CPU virtualization) |
| VS Code Tunnel | `tunnel` | VS Code CLI, downloaded from code.visualstudio.com |

### Importing the certificate (removing the browser warning)

Caddy issues the HTTPS certificate from its own root CA. Until a device trusts that CA, the browser shows a warning that you can click through. To get rid of it, download the certificate from **http://&lt;IP address&gt;/ca.crt** (unencrypted; it is public and not a secret). It is also in the project folder as `caddy-root.crt`. `install.sh` prints its SHA-256 fingerprint at the end so you can compare it in the certificate dialog. Import the CA on each device and explicitly trust it.

- **Firefox (all systems):** Firefox has its own certificate store and ignores the Windows one. Settings > Privacy & Security > at the bottom "View Certificates …" > tab "Authorities" > "Import …" > choose the file > tick "Trust this CA to identify websites" > OK. Then reload the page. Alternative: set `security.enterprise_roots.enabled` to `true` in `about:config` so Firefox also uses the Windows store.
- **Chrome/Edge (Windows):** double-click the file > "Install Certificate" > "Current User" > "Place all certificates in the following store" > "Trusted Root Certification Authorities" > Finish. Or in PowerShell: `certutil -user -addstore Root ca.crt`. Then restart the browser.
- **Linux:** `sudo cp ca.crt /usr/local/share/ca-certificates/server-management.crt && sudo update-ca-certificates` (Firefox/Chromium have their own stores, see above).
- **iOS/Android:** download the file and install it as a CA certificate; on iOS also enable it under Settings > General > About > Certificate Trust Settings.

If the warning stays, click "Advanced": the error code (e.g. `SEC_ERROR_UNKNOWN_ISSUER` = CA not trusted, `SSL_ERROR_BAD_CERT_DOMAIN` = certificate name doesn't match the address) shows the cause.

## Configuration

Nothing about your server is stored in the project folder that Git tracks. To change a setting, run `sudo ./install.sh` again and choose "Change settings", or use the variables below.

### Installer options

| Option | Effect |
|---|---|
| `--plain` | simple text questions instead of the interface |
| `--yes` | no questions: last settings, or the defaults on a first install |

Variables for installations without questions, e.g. `SM_FEATURES="shares,firewall" SM_IP=192.168.1.10 sudo -E ./install.sh`. They are remembered for later runs.

| Variable | Default | Meaning |
|---|---|---|
| `SM_FEATURES` | shares, drives, firewall, plus what is already installed | features to set up, comma-separated; empty = none. Setting it skips the interface |
| `SM_IP` | detected | address under which the dashboard is reachable |
| `FILES_ROOTS` | folder above the project | storage folders of the file browser, separated by `:`. System folders are refused |
| `FILES_HOME_ACCESS` | `1` | `0` = admins cannot open the home folder of the project owner in the file browser |

### Service settings (`.env`)

The service reads `/var/lib/server-management/.env` (created by the installer, readable only by the service). [`.env.example`](.env.example) lists the settings; none are required. After a change: `sudo systemctl restart server-management`.

| Variable | Default | Meaning |
|---|---|---|
| `SESSION_IDLE_MINUTES` | `30` | sign out after this many minutes without activity |
| `SESSION_MAX_HOURS` | `24` | sign in again after this many hours at the latest |
| `ADMIN_PASSWORD` | empty | password for `admin`, only used when the database is created; remove it afterwards |
| `JWT_SECRET` | generated | signs sessions and download links; changing it signs everyone out |

### Files on the server

| Path | Content |
|---|---|
| `/etc/server-management/` | `files.json` (storage folders, networks allowed to use shares), `features.json`, `shares.json`, `install.json` |
| `/var/lib/server-management/` | database (users, audit log, favourites) and `.env` |
| `/etc/samba/server-management.conf` | generated share configuration |
| `Caddyfile` in the project folder | generated from `Caddyfile.in`; put your own changes into `Caddyfile.in` |

`files.json` also has `admin_roots` (default `["/"]`): set it to `[]` to keep admins inside the storage folders too.

### Changing the address

If the server's address changes, run `sudo ./install.sh` again. Reserve the address in your router to avoid this. Devices outside your network need a VPN that allows access to this address.

## Updating

```bash
cd server-management
git pull
sudo ./install.sh
```

Press Enter on the summary to keep your settings, then reload the page with Ctrl+F5. Users, audit log and settings are kept. To back them up, copy `/var/lib/server-management` and `/etc/server-management` to a private place; both contain sensitive data.

## Stopping and starting

```bash
sudo ./stop.sh              # stop dashboard, web shells, manual uvicorn, VS Code Tunnel and Caddy
sudo ./stop.sh --disable    # also turn off autostart at boot
sudo ./stop.sh --status     # only show what is running
sudo ./restart.sh           # restart dashboard and Caddy (the VS Code Tunnel is left alone)
sudo ./install.sh           # start everything again
```

`stop.sh` only stops a manually started uvicorn on port 8000 if the process can be identified as this dashboard by the project path. Other processes are never stopped. The systemd stop timeout lets running APT maintenance finish cleanly within its time limit. If ports 8000, 80 or 443 are still in use afterwards, the script reports the blocker and exits with an error; check the PID shown with `sudo ./stop.sh --status` before stopping the other process yourself.

More commands: logs `sudo journalctl -u server-management -f`, restart the service `sudo systemctl restart server-management`, Caddy logs `sudo docker compose logs --tail 50` (in the project folder).

## Troubleshooting

| Problem | Solution |
|---|---|
| Browser shows 404 | Caddy sees an old folder: in the project folder run `sudo docker compose up -d --force-recreate` (`install.sh` does this too) |
| Dashboard not reachable at the IP | The IP changed: run `sudo ./install.sh` again (it detects the new address) |
| A page (Shares, VMs, Firewall, Tunnel) is missing | The feature wasn't chosen during installation: run `sudo ./install.sh` again and select it |
| Ping works, page doesn't load | Firewall: open ports 80/443 for your LAN, check `sudo ufw status` |
| TLS error when opening the IP | Activate the new Caddy configuration with `sudo ./install.sh`, then trust the Caddy CA on the device or click through the warning |
| Certificate warning (e.g. in Firefox) | Expected until you import the CA: download `http://<IP address>/ca.crt` and import it, see "Importing the certificate". Firefox needs the import in its own store |
| "Server not reachable" after signing in | The backend isn't running: check `sudo systemctl status server-management` and the log |
| "Too many sign-in attempts" | Wait a minute |
| "Not Found" or "The server is still running an older version" after updating the files | The backend keeps running and only knows new features after a restart. Run `sudo ./install.sh` in the project folder (also reinstalls the helpers and restarts the service), then reload the page with Ctrl+F5. |
| APT error `PermissionError` on `server-management-apt.lock` | Run `sudo ./install.sh` again in the project folder. It resets the lock file permissions for the dashboard service. |
| A service is missing from the list | Only system services (systemd) are shown, no user services (`systemctl --user`), Docker containers or screen sessions. Check with `systemctl list-unit-files \| grep -i name` |
| A service action fails | Read the error message, look at `journalctl -u <service>`, run `sudo ./install.sh` again (renews helpers and sudoers) |
| File browser: "service may not write/access" | Run `sudo ./install.sh` in the project folder (sets the ACLs). If the files are on a drive without ACL support (e.g. NTFS/exFAT), mount it with suitable `uid`/`gid`/`umask` |
| Share: connection fails ("network error") | The Shares page shows Samba, port 445 and the firewall; use "Open port" there if needed. Use the server IP instead of a name. On Windows remove old credentials: `net use * /delete` |
| Share: Windows refuses guest access | Windows 11 often blocks access without a password. Set up a share with sign-in: create a share user under "Shares", choose "Sign-in required" for the share, connect from Windows with that user and password |
| New icons or pages don't appear | Browser cache: clear it once (Ctrl+Shift+Del). After that the server always revalidates static files |
| Share: "access denied" with password | The share password is a separate one (Shares, share users); the dashboard password doesn't work here |
| Forgot the admin password | See below |
| "Python 3.10 or newer is needed" | The distribution is too old, see "Requirements" |

**Reset the admin password** (run in the project folder; asks for the new password without showing it, at least 10 characters):

```bash
cd backend
sudo -u dashboard env PYTHONDONTWRITEBYTECODE=1 venv/bin/python -c "
from getpass import getpass
from app.core import db, ph
pw = getpass('New password: ')
assert len(pw) >= 10, 'at least 10 characters'
with db() as c: c.execute(\"UPDATE users SET pw_hash=? WHERE username='admin'\", (ph.hash(pw),))
print('ok')"
```

## Security

Please read this before installing: the dashboard can control the whole server.

- **Keep it in your LAN or VPN.** It is not designed to face the internet.
- **Admins are effectively root.** They have a shell, manage packages, VMs and the firewall. Give the role only to people you trust.
- **Operators can read, change and delete everything in the storage folders**, so don't keep secrets there.
- A VS Code Tunnel makes the server reachable from outside through Microsoft's service. Leave the feature off if you don't need it.
- Anyone who can write to the project folder can change code that runs as root during installation. Keep it under an account you trust.
- The backend runs as its own user `dashboard`, never as root, and listens only on `127.0.0.1:8000`. Only Caddy with HTTPS is reachable from outside.
- Every endpoint checks sign-in and role on the server, not just in the frontend.
- Passwords are hashed with Argon2; cookies are `HttpOnly`, `Secure` and `SameSite=Strict`.
- All privileged service, power, VM, firewall, share, drive, VS Code Tunnel and APT actions go through the root-owned helpers in `/usr/local/sbin` (`sm-systemctl`, `sm-power`, `sm-admin`, `sm-share`, `sm-drive`, `sm-fw`), which check their arguments themselves. The dashboard user may only run these helpers via sudo.
- **File browser:** the `dashboard` service gets read/write access to the storage locations via ACL (and the owner as default ACL for new files). Any operator can therefore read, change and delete everything there. Choose the storage locations accordingly and don't put secrets there. The project and data folders are excluded; otherwise an operator could overwrite the dashboard code and become admin. Files shown in the browser are limited to media and text and are served with `Content-Security-Policy: sandbox`.
- **Samba:** runs separately from the dashboard and listens on all network interfaces (only clients from private networks are allowed). Open shares are accessible to everyone on your LAN/VPN. The root-owned `sm-share` checks names, paths and options itself.
- All libraries and fonts are local; nothing is loaded from external servers.

## Development

```bash
tests/run.sh                 # all tests (creates tests/.venv on the first run)
tests/run.sh -k firewall     # only matching tests
SM_SKIP_E2E=1 tests/run.sh   # without the browser test
```

The tests need no root and don't touch the real system: `sudo`, all root helpers and
`systemctl` are replaced by fakes, and files live in a temporary folder. They cover every
API endpoint (including permissions, 401 without sign-in, WebSockets), the root helpers
(`sm-admin`, `sm-fw`, `sm-share`, `sm-drive`, `sm-power`, `sm-systemctl`) as unit tests,
syntax and translation checks, and a browser test of every page in English and German
(needs Chromium or `SM_TEST_CHROME=/path/to/chrome`).

`frontend/vendor/sonner.js` is built from `toaster-build/` (`npm ci && npm run build`); everything else in the frontend has no build step. Code comments and the source texts of messages are partly in German; `frontend/js/i18n.js` and `backend/app/i18n.py` translate them, and a test checks that no translation is missing.

```
├── backend/             FastAPI app (app/), root helpers (sm-*), gen_sudoers.py
├── frontend/            static files; vendor/ has all libraries local
├── installer/           terminal interface of install.sh
├── toaster-build/       source of frontend/vendor/sonner.js
├── tests/               automated tests (tests/run.sh)
├── docs/usage.md        what each page does
├── .env.example         service settings
├── Caddyfile.in         template for HTTPS and proxying
├── docker-compose.yml   Caddy container
├── *.service            systemd unit templates
└── install.sh, restart.sh, stop.sh
```

## Third-party software

Bundled in `frontend/vendor/`, each under its own license (texts in [`frontend/vendor/licenses/`](frontend/vendor/licenses/) or next to the files): Alpine.js, xterm.js, Sonner, React (MIT), Lucide icons (ISC), noVNC (MPL-2.0), pako (MIT), Inter and JetBrains Mono (SIL OFL 1.1).
