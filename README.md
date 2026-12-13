# Server Management

A web dashboard for a Debian or Ubuntu server at home. Restart a service, copy a film to a USB stick, share a folder with the TV, install updates or open a shell, all from the browser.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/images/overview-dark.png">
  <img alt="Overview page with CPU, memory, disk and network usage" src="docs/images/overview-light.png">
</picture>

> [!WARNING]
> This is made for your home network or a VPN. An admin of the dashboard can do anything on the server, so never forward its port to the internet.

## What you can do with it

- See CPU, memory, disks, network traffic and running processes live, with charts for the last seven days
- Start, stop and restart systemd services, and choose which ones start at boot
- Browse files, upload and download whole folders, watch videos, and mount external drives
- Share folders with Windows, macOS, phones and TVs (Samba), or send someone a download link with an expiry date
- Create and run virtual machines, with snapshots and their screen in the browser
- Set who can reach which port, using `ufw`
- Install updates and packages
- Open a terminal as any user of the server, restart the server, or start a VS Code Tunnel

You can leave out shares, external drives, the firewall, virtual machines and the VS Code Tunnel during installation. Their pages then don't show up.

There are three kinds of users. A `viewer` can only look, an `operator` can also control services, power and files, and an `admin` can do everything. What admins and operators change ends up in an audit log.

The interface works on phones and comes in English and German, light and dark.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/images/files-dark.png">
  <img alt="Files page with folders, files and an external drive" src="docs/images/files-light.png">
</picture>

It manages one server, the one it is installed on. It doesn't manage Docker containers.

## Installation

You need:

- Debian 12, Ubuntu 22.04 or something newer based on them
- a normal user with `sudo`
- ports 80 and 443 free
- internet access during the installation

```bash
git clone https://github.com/unq0de/server-management.git
cd server-management
sudo ./install.sh
```

**Think about where you clone it.** Unless you choose something else, the folder *above* the project becomes the storage folder in the file browser, and every operator can change and delete what's in there. If you clone into your home folder, that's your entire home folder. You can pick a different one on the installer's "Files" page.

The same page asks which account runs the dashboard. By default the installer creates a separate user called `dashboard`. If you don't want an extra user, it can run as your own account, but that is less safe. [What's the difference?](docs/setup.md#which-account-runs-the-dashboard)

The installer asks its questions first, shows a summary, and then works through it without interrupting you. If your SSH connection drops, it carries on. Run `sudo ./install.sh` again to get back to it.

At the end you get the address and the login for `admin`. Your browser will complain about the certificate, because the server issued it itself. You can click through that, or [install the certificate](docs/setup.md#getting-rid-of-the-certificate-warning) on your devices once and never see the warning again.

If the page doesn't load and `ufw` is on, let your home network in (with your own address range):

```bash
sudo ufw allow from 192.168.1.0/24 to any port 80,443 proto tcp
```

## Everyday use

```bash
sudo ./restart.sh            # start or restart the dashboard
sudo ./stop.sh               # stop it, including the VS Code Tunnel
sudo ./stop.sh --status      # show what is running
```

To update:

```bash
git pull
sudo ./install.sh
```

Press Enter on the summary to keep your settings, then reload the page with Ctrl+F5. Wait for running uploads and copies to finish first, because the update cuts them off.

For a backup, copy `/var/lib/server-management` and `/etc/server-management`. They contain password hashes and keys, so keep the copy private.

More to read:

- [What each page does](docs/usage.md)
- [Setup and configuration](docs/setup.md): certificate, settings, changing the IP address
- [Troubleshooting](docs/troubleshooting.md), including a forgotten admin password

## Security

Read this before you give anyone an account.

- **Admins are as good as root.** They can install packages and open a terminal. Only hand out that role to people you would give your root password.
- **Operators can read, change and delete everything in the storage folders.** Don't keep secrets there.
- **Shares without a password** can be read by everyone in your network.
- **A VS Code Tunnel makes the server reachable from outside**, through Microsoft's servers. Leave it out if you don't need it.
- **Whoever can write to the project folder can become root**, because the installer runs code from it.

The dashboard itself doesn't run as root. Unless you choose otherwise it has its own user with few rights. It listens only on localhost, and sits behind Caddy, which handles HTTPS. For anything that needs root it calls a handful of small helper scripts through `sudo`, and those check every argument again. Sign-in and role are checked on the server for each request, and passwords are stored as Argon2 hashes. The pages load nothing from other servers, fonts included.

## Development

The backend is Python with FastAPI. The frontend is plain HTML, CSS and JavaScript with Alpine.js and has no build step. The one exception is the bundled toast library, which is built from `toaster-build/`.

```bash
tests/run.sh                 # everything
tests/run.sh -k firewall     # only matching tests
SM_SKIP_E2E=1 tests/run.sh   # skip the browser test
```

The tests don't need root and leave your system alone: `sudo`, `systemctl` and the helpers are replaced by fakes. The browser test needs Chromium, or `SM_TEST_CHROME=/path/to/chrome`.

| Folder | Content |
|---|---|
| `backend/app/` | the API |
| `backend/sm-*` | the helpers that run as root |
| `frontend/` | the web pages, with all libraries in `vendor/` |
| `installer/` | the installer's interface |
| `tests/` | the tests |

Don't be surprised by German in the code. Many comments and the original interface texts are German, and `i18n.js` and `i18n.py` translate them. If you add a text without a translation, a test will tell you.

## License

[MIT](LICENSE). You can use, change and share it, as long as you keep the copyright notice.

Alpine.js, xterm.js, noVNC, Sonner, React, pako, qrcode-generator, the Lucide icons and the fonts Inter and JetBrains Mono are included in `frontend/vendor/`. Each keeps its own license; the texts are in [`frontend/vendor/licenses/`](frontend/vendor/licenses/) or next to the files.
