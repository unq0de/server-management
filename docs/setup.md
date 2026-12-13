# Setup and configuration

Everything the [README](../README.md) leaves out: the certificate, installer options, settings and where things are stored.

## Getting rid of the certificate warning

Caddy issues the HTTPS certificate from its own root CA. Until a device trusts that CA, the browser shows a warning that you can click through. To get rid of it, download the certificate from **http://&lt;IP address&gt;/ca.crt** (unencrypted; it is public and not a secret). It is also in the project folder on the server as `caddy-root.crt`. The certificate is created on your server during installation and is not part of this repository. To compare its fingerprint in the certificate dialog, run `openssl x509 -in caddy-root.crt -noout -fingerprint -sha256` in the project folder on the server. Import the CA on each device and explicitly trust it.

- **Firefox (all systems):** Firefox has its own certificate store and ignores the Windows one. Settings > Privacy & Security > at the bottom "View Certificates …" > tab "Authorities" > "Import …" > choose the file > tick "Trust this CA to identify websites" > OK. Then reload the page. Alternative: set `security.enterprise_roots.enabled` to `true` in `about:config` so Firefox also uses the Windows store.
- **Chrome/Edge (Windows):** double-click the file > "Install Certificate" > "Current User" > "Place all certificates in the following store" > "Trusted Root Certification Authorities" > Finish. Or in PowerShell: `certutil -user -addstore Root ca.crt`. Then restart the browser.
- **Linux:** `sudo cp ca.crt /usr/local/share/ca-certificates/server-management.crt && sudo update-ca-certificates` (Firefox/Chromium have their own stores, see above).
- **iOS/Android:** download the file and install it as a CA certificate; on iOS also enable it under Settings > General > About > Certificate Trust Settings.

If the warning stays, click "Advanced": the error code (e.g. `SEC_ERROR_UNKNOWN_ISSUER` = CA not trusted, `SSL_ERROR_BAD_CERT_DOMAIN` = certificate name doesn't match the address) shows the cause.

## What the installer puts on your server

A system user called `dashboard` (unless you choose an existing account, see [below](#which-account-runs-the-dashboard)), a Python environment in the project folder, a systemd service, helper scripts in `/usr/local/sbin` with a sudoers file, access rights (ACLs) on the storage folders, and a Caddy container for HTTPS. Docker is installed if it's missing, because Caddy runs in it. Depending on what you choose, these packages are added:

| Feature | Key | Packages |
|---|---|---|
| Network shares | `shares` | samba |
| External drives in the file browser | `drives` | ntfs-3g, exfatprogs |
| Firewall management | `firewall` | ufw (installed, not switched on) |
| Virtual machines | `vms` | qemu, libvirt, virtinst, swtpm, OVMF (needs CPU virtualization) |
| VS Code Tunnel | `tunnel` | VS Code CLI, downloaded from code.visualstudio.com |

The log is in `/var/log/server-management-install.log`. If you let the installer generate the first password, it's also in the service log: `sudo journalctl -u server-management | grep "FIRST START"`. Change it after signing in.

## Which account runs the dashboard

The installer asks this on the "Files" page. The separate user `dashboard` is the default and the safer choice. If you don't want an extra user on your system, use your own account instead:

| | Separate user `dashboard` | Existing account |
|---|---|---|
| Extra Linux user | yes | no |
| A bug in the website can reach | the storage folders, and your home folder if you opened it to admins | everything the account can |
| SSH keys and other credentials in the home folder | blocked by file permissions | blocked only by the dashboard's own rules |
| Root helpers without a password | only for `dashboard` | for every program that runs under the account |
| Terminal without a password | yes, as `dashboard` | no, every account asks |
| Admins can open the home folder | your choice | always |

Think about the root helpers before you choose your own account. They can install packages, so any program running under it could become root without asking for your password.

You can switch later: run `sudo ./install.sh`, choose "Change settings" and pick the other account, or set `SM_USER`. Users, settings and the audit log are kept. The old `dashboard` user is not deleted, because files may still belong to it; the installer shows how to find them and how to remove the user.

## Changing settings

Nothing about your server is stored in the project folder that Git tracks. To change a setting, run `sudo ./install.sh` again and choose "Change settings", or use the variables below.

## Installer options

| Option | Effect |
|---|---|
| `--plain` | simple text questions instead of the interface |
| `--yes` | no questions: last settings, or the defaults on a first install |

Variables for installations without questions, e.g. `SM_FEATURES="shares,firewall" SM_IP=192.168.1.10 sudo -E ./install.sh`. They are remembered for later runs.

| Variable | Default | Meaning |
|---|---|---|
| `SM_FEATURES` | shares, drives, firewall, plus what is already installed | features to set up, comma-separated; empty = none. Setting it skips the interface |
| `SM_IP` | detected | address under which the dashboard is reachable |
| `SM_USER` | `dashboard` | account that runs the dashboard: `dashboard` for the separate user, or the name of an existing normal account. `root` and system accounts are refused |
| `FILES_ROOTS` | folder above the project | storage folders of the file browser, separated by `:`. System folders are refused |
| `FILES_HOME_ACCESS` | `1` | `0` = admins cannot open the home folder of the project owner in the file browser. Has no effect if the dashboard runs as that account |

## Service settings (`.env`)

The service reads `/var/lib/server-management/.env` (created by the installer, readable only by the service). [`.env.example`](../.env.example) lists the settings; none are required. After a change: `sudo systemctl restart server-management`.

| Variable | Default | Meaning |
|---|---|---|
| `SESSION_IDLE_MINUTES` | `30` | sign out after this many minutes without activity |
| `SESSION_MAX_HOURS` | `24` | sign in again after this many hours at the latest |
| `ADMIN_PASSWORD` | empty | password for `admin`, only used when the database is created; remove it afterwards |
| `JWT_SECRET` | generated | signs sessions and download links; changing it signs everyone out |

## Files on the server

| Path | Content |
|---|---|
| `/etc/server-management/` | `files.json` (storage folders, networks allowed to use shares), `features.json`, `shares.json`, `install.json` |
| `/var/lib/server-management/` | database (users, audit log, favourites) and `.env` |
| `/etc/samba/server-management.conf` | generated share configuration |
| `Caddyfile` in the project folder | generated from `Caddyfile.in`; put your own changes into `Caddyfile.in` |

`files.json` also has `admin_roots` (default `["/"]`): set it to `[]` to keep admins inside the storage folders too.

## Changing the address

If the server's address changes, run `sudo ./install.sh` again. Reserve the address in your router to avoid this. Devices outside your network need a VPN that allows access to this address.
