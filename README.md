# Server Management

A web page for looking after your home server, so you don't have to open SSH for every small thing. Restart Jellyfin from the sofa, copy a film to a USB stick, give the TV access to a folder, install this week's updates.

It runs on Debian and Ubuntu, right on the server it manages.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/images/overview-dark.png">
  <img alt="Overview page with favourite services, live graphs, drives and history" src="docs/images/overview-light.png">
</picture>

> [!WARNING]
> Keep this inside your home network or behind a VPN. An admin of the dashboard can do anything on the server, so never forward its port to the internet.

## What it does

**The overview** starts with whatever needs your attention: a service that failed, a drive that's filling up, a restart that's due. If nothing is wrong, that part isn't there. Below it are your favourite services, with their start and stop buttons, then live graphs and up to seven days of history.

**Files** work much like they do on your computer. Drag in a whole folder, play a video, edit a text file, plug in a USB drive and copy something onto it. Uploads and copies keep going while you visit other pages.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/images/files-dark.png">
  <img alt="Files page with folders, a pinned folder and an external drive" src="docs/images/files-light.png">
</picture>

**Shares** make a folder show up on Windows, macOS, phones and TVs. For someone without an account there are download links, with an expiry date and a password if you want one.

**Virtual machines** can be created, started, cloned and rolled back to a snapshot. You use their screen right in the browser.

<p align="center">
<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/images/shares-dark.png">
  <img alt="Shares page with three folders and two download links" src="docs/images/shares-light.png" width="49%">
</picture>
<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/images/vms-dark.png">
  <img alt="Virtual machine with its drives and a snapshot" src="docs/images/vms-light.png" width="49%">
</picture>
</p>

There's also a page for each of these:

- **Services:** start, stop and restart them, and choose what starts at boot
- **Terminal:** a shell as any normal user of the server
- **Maintenance:** install updates, search for packages
- **Firewall:** decide who can reach which port, using `ufw`
- **Power:** restart or shut down, now or later
- **VS Code Tunnel:** work on the server from VS Code
- **Users and audit log:** who may do what, and who did what

Shares, external drives, the firewall, virtual machines and the tunnel are optional. Leave them out during installation and you won't see them anywhere.

It all works on a phone too, in English or German, light or dark.

<p align="center">
<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/images/phone-overview-dark.png">
  <img alt="Overview on a phone" src="docs/images/phone-overview-light.png" width="31%">
</picture>
<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/images/phone-files-dark.png">
  <img alt="Files on a phone" src="docs/images/phone-files-light.png" width="31%">
</picture>
<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/images/phone-vms-dark.png">
  <img alt="Virtual machines on a phone" src="docs/images/phone-vms-light.png" width="31%">
</picture>
</p>

What it doesn't do: manage several servers, or your Docker containers.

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

The installer asks its questions first and shows you a summary. After that you can leave it alone. If your SSH connection drops, it carries on; run `sudo ./install.sh` again to get back to it.

Two of the questions, both on the "Files" page, deserve a moment:

- **Which folder can people browse?** The default is the folder *above* the project. If you cloned into your home folder, that's your entire home folder, and every operator can change and delete what's in there.
- **Which account runs the dashboard?** The default is a separate user called `dashboard`. It can also run as your own account, which saves you the extra user but is less safe. [What's the difference?](docs/setup.md#which-account-runs-the-dashboard)

At the end you get the address and the login for `admin`. The first time you open it, your browser will complain about the certificate. That's expected, because the server issued it itself. Click through it, or [install the certificate](docs/setup.md#getting-rid-of-the-certificate-warning) on your devices once to get rid of the warning.

If the page doesn't load and `ufw` is on, let your home network in. Replace the address range with your own:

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

Press Enter on the summary to keep your settings, then reload the page. Let running uploads and copies finish first, because the update cuts them off.

For a backup, copy `/var/lib/server-management` and `/etc/server-management`. They contain password hashes and keys, so keep the copy private.

When you want to know more:

- [What each page does](docs/usage.md)
- [Setup and configuration](docs/setup.md): certificate, settings, changing the IP address
- [Troubleshooting](docs/troubleshooting.md), including a forgotten admin password

## Before you give anyone an account

There are three roles:

- A **viewer** can only look, and doesn't get to see your files.
- An **operator** can control services, restart the server, and read, change and delete everything in the storage folders. Don't keep secrets there.
- An **admin** is as good as root. Only make someone an admin if you'd also give them your root password.

A few more things to know:

- **Shares without a password** can be read by everyone in your network.
- **A VS Code Tunnel makes the server reachable from outside**, through Microsoft's servers. Leave it out if you don't need it.
- **Whoever can write to the project folder can become root**, because the installer runs code from it.

### Under the hood

The dashboard itself doesn't run as root. Unless you choose otherwise, it has its own user with few rights. It only listens on localhost; Caddy sits in front of it and handles HTTPS. When something does need root, it calls one of a few small helper scripts through `sudo`, and those check every argument again.

Every request is checked for sign-in and role on the server. Passwords are stored as Argon2 hashes. The pages load nothing from other servers, not even fonts.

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

You'll run into German in the code. The interface texts were written in German first, and `i18n.js` and `i18n.py` translate them; many comments are German too. If you forget a translation, a test will tell you.

## License

[MIT](LICENSE). You can use, change and share it, as long as you keep the copyright notice.

Alpine.js, xterm.js, noVNC, Sonner, React, pako, qrcode-generator, the Lucide icons and the fonts Inter and JetBrains Mono are included in `frontend/vendor/`. Each keeps its own license; the texts are in [`frontend/vendor/licenses/`](frontend/vendor/licenses/) or next to the files.
