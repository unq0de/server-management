# Troubleshooting

Start with the log, it usually names the problem: `sudo journalctl -u server-management -n 50`. Caddy has its own: `sudo docker compose logs --tail 50` in the project folder.

| Problem | Solution |
|---|---|
| Browser shows 404 | Caddy sees an old folder: in the project folder run `sudo docker compose up -d --force-recreate` (`install.sh` does this too) |
| Dashboard not reachable at the IP | The IP changed: run `sudo ./install.sh` again (it detects the new address) |
| A page (Shares, VMs, Firewall, Tunnel) is missing | The feature wasn't chosen during installation: run `sudo ./install.sh` again and select it |
| Ping works, page doesn't load | Firewall: open ports 80/443 for your LAN, check `sudo ufw status` |
| TLS error when opening the IP | Activate the new Caddy configuration with `sudo ./install.sh`, then trust the Caddy CA on the device or click through the warning |
| Certificate warning (e.g. in Firefox) | Expected until you import the CA: download `http://<IP address>/ca.crt` and import it, see [Getting rid of the certificate warning](setup.md#getting-rid-of-the-certificate-warning). Firefox needs the import in its own store |
| "Server not reachable" after signing in | The backend isn't running: check `sudo systemctl status server-management` and the log |
| "Too many sign-in attempts" | Wait a minute |
| "Not Found" or "The server is still running an older version" after updating the files | The backend keeps running and only knows new features after a restart. Run `sudo ./install.sh` in the project folder (also reinstalls the helpers and restarts the service), then reload the page with Ctrl+F5. |
| APT error `PermissionError` on `server-management-apt.lock` | Run `sudo ./install.sh` again in the project folder. It resets the lock file permissions for the dashboard service. |
| A service is missing from the list | Only system services (systemd) are shown, no user services (`systemctl --user`), Docker containers or screen sessions. Check with `systemctl list-unit-files \| grep -i name` |
| A service action fails | Read the error message, look at `journalctl -u <service>`, run `sudo ./install.sh` again (renews helpers and sudoers) |
| File browser: "service may not write/access" | Run `sudo ./install.sh` in the project folder (sets the ACLs). If the files are on a drive without ACL support (e.g. NTFS/exFAT), mount it with suitable `uid`/`gid`/`umask` |
| Share: connection fails ("network error") | The line at the top of the Shares page names the problem; use "Open port" if the firewall blocks. Use the server IP instead of a name. On Windows remove old credentials: `net use * /delete` |
| Share: Windows refuses guest access | Windows 11 often blocks access without a password. Set up a share with sign-in: add an account under "Accounts for shares", choose "Only certain accounts" for the share, connect from Windows with that account and its password |
| New icons or pages don't appear | Browser cache: clear it once (Ctrl+Shift+Del). After that the server always revalidates static files |
| Share: "access denied" with password | The share password is a separate one ("Accounts for shares" on the Shares page); the dashboard password doesn't work here |
| Terminal: "Authentication failure" | It asks for the Linux password of the chosen user, not the dashboard password. Accounts that only use an SSH key have none; set one with `sudo passwd <name>` |
| Forgot the admin password | See [below](#resetting-the-admin-password) |
| "Python 3.10 or newer is needed" | The distribution is too old. You need Debian 12, Ubuntu 22.04 or newer |

## Resetting the admin password

Run this in the project folder. It asks for the new password (at least 10 characters) without showing it. If the dashboard runs under an existing account, replace `dashboard` with its name.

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
