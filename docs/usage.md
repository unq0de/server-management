# Using the dashboard

What each page does, and what to know about it. Installation: [README](../README.md). Settings: [setup.md](setup.md).

## Sign-in and general
- Sign in with username and password. After 5 failed attempts per minute (per IP) sign-in is blocked briefly; successful sign-ins don't count.
- **Session:** it stays active while you work (clicking, typing, moving the mouse) or while uploads/downloads run. Without activity it expires after 30 minutes; two minutes before, a warning with "Stay signed in" appears at the top. After 24 hours from sign-in you must sign in again. Adjust in `/var/lib/server-management/.env`: `SESSION_IDLE_MINUTES` and `SESSION_MAX_HOURS`. When the session expires, the password is changed or the admin role is removed, the dashboard also closes an open web shell and the live stream (within 30 seconds).
- Click your name at the bottom of the sidebar for theme (dark/light, remembered), language (EN/DE), **change password** and sign out. If the live connection drops, "Disconnected" appears next to the page title.
- **Slow or lost connection:** pages show placeholders in the size of your last visit until the data is there. If something fails to load, the page says so and offers "Try again". If the server cannot be reached when you open the dashboard, it keeps trying every 3 seconds.
- **Server name (admins):** the pencil next to the name at the top left changes it. It appears in the sidebar, the browser tab and, once you have signed in with that browser, on the sign-in page. Left empty, the hostname is shown.
- On a phone the menu icon at the top left opens the sidebar.
- You can have several windows open. Sign-in/out and theme are synced between them. Changing a password ends all other sessions of that user.
- Messages at the bottom right disappear after a few seconds or with X.

## Overview
- **Problems** come first: failed services, drives from 75 % full and a required restart. If there are none, nothing is shown.
- **Favourites:** your favourite services with their status and buttons to start, restart or stop them. Mark them with the star on the Services page. Hidden if you have none.
- **Live graphs:** CPU (with load and one bar per core), memory and network over the last two minutes.
- **Drives:** free space, usage bar and used/total for each drive. Boot partitions only appear once they are 75 % full.
- **Current values:** swap, disk activity, and one temperature per device (CPU, graphics, NVMe …) if the server reports sensors; the hottest sensor counts. From 75 % a value turns amber, from 90 % red.
- **History:** CPU, memory, temperature and network for the last hour, 24 hours or 7 days, as charts or as a table.
- **Processes:** click a column header to sort (click again to reverse). The search box filters by name, user or PID; the selects filter by user and count (top 10, top 25, all).

## Services
- Shows all systemd services, including installed ones that aren't running. Filters: **Favourites**, **Active**, **Failed**, **All**, plus search (X clears it).
- **Star:** marks a service as a favourite. Favourites are per user and appear on the Overview.
- **Start / Stop / Restart** (role `operator` and up): shows a spinner and then a message. On errors the original systemctl message is shown. Stop asks first.
- **Autostart switch** (role `operator` and up): whether the service starts at boot. Switching it off asks first.
- **Protected** (lock icon, cannot be controlled): the dashboard itself and critical system services (`systemd-*`, `dbus`, `getty`, `polkit`). `ssh` can only be restarted, never stopped or removed from autostart, so you can't lock yourself out. Careful: if you switch off autostart for `docker`, Caddy and therefore the dashboard won't start after a reboot.
- The rules are at the top of `backend/sm-systemctl`. Run `sudo ./install.sh` after changing them.

## Files (operator and up)
- Shows the storage locations from `/etc/server-management/files.json`. The default is the folder the project is in (e.g. `~/` for `~/server-management`). To set other or additional locations, use "Change settings" in the installer or `FILES_ROOTS="/home/me/files:/mnt/media" sudo -E ./install.sh` (colon-separated; the setting is kept on later installs).
- **Whole system (admins only):** admins can navigate the whole file system via "Locations" (Files, `/`, `/mnt`, `/media`). Operators stay inside the storage locations. Everything happens with the rights of the account that runs the dashboard (normally the separate user `dashboard`): what it can't read or change is blocked ("Permission denied"). The project and data folders as well as `/proc`, `/sys` and `/dev` are always blocked. Single files and network shares can be shared from anywhere (see below). To turn it off, set `"admin_roots": []` in `/etc/server-management/files.json`. The owner's home folder (location "Home") is readable and writable for the service (ACL, applied recursively once); folders with credentials (`.ssh`, `.gnupg`, `.aws`, `.kube`, `.docker`, `.vscode*`, `.mozilla`, shell history and others) are excluded. To turn it off, choose "Change settings" in the installer or run `FILES_HOME_ACCESS=0 sudo -E ./install.sh`; this also takes back access granted earlier. To write in a system folder, grant rights explicitly, e.g. `sudo setfacl -R -m u:dashboard:rwX <folder>`.
- **Locations:** the list next to the files (on small screens behind the pin button). The star next to the path pins the current folder. The pencil switches to editing: click a name to rename it, drag to reorder, or use the "⋯" menu. Each user has their own list, and only folders within the allowed area are possible.
- **Actions:** each row has download, share link and "⋯" (all actions, same as a right-click). On a phone everything is under "⋯". "New folder" and "Upload" are at the top right.
- **Navigation:** click folders, the path bar, filter, sort by column header; "Hidden files" shows dot files. The address (`#/files/…`) remembers the folder; the browser's back button goes back one folder.
- **Upload:** the button, "Upload folder" or drag files/folders into the window. Up to 4 files are transferred at once; a folder appears as one group with overall progress. No size limit, but 256 MB of free space is always kept. If a file already exists, the transfer list offers "Overwrite" or "Skip" for all affected files. Empty folders are not transferred.
- **View/play:** clicking a video, audio, image or text file opens a preview (seeking works). Everything else is downloaded. HTML, SVG and PDF are never opened inside the page for security reasons. If the browser can't play a format (e.g. MKV with HEVC), use the network share.
- **Transfers (bottom right):** all uploads, downloads and copy jobs are summed up in a small bar with the overall progress; clicking it opens the list (speed, cancel one or all, retry on errors, error details). You can keep browsing folders and other pages while transfers run. Finished items disappear after a short while; errors and questions stay. The browser warns if you close the window during a transfer.
- **Downloads:** in Chrome, Edge and other Chromium browsers you choose where to save, and the file is written directly (with progress, several at once, large files without memory problems). Firefox and Safari hand the download to the browser (without progress in the panel).
- **Changing:** rename, delete (asks first, cannot be undone), cut/copy, then "Paste here" in the target folder. Existing files are never overwritten. Copying (and moving to another drive) runs in the background with progress and "Cancel"; a cancelled job cleans up the partial copy. Moving within one drive is instant.
- **Download as ZIP:** "Download folder as ZIP" in a folder's "⋯" menu, or "Download as ZIP" for several selected entries. The ZIP is built while downloading (no temporary file, no extra disk space); the browser shows no total size. Symlinks and protected folders are not included.
- The project and data folders are invisible and cannot be changed. Symlinks that lead outside the storage locations are not shown.
- All changes and downloads are written to the audit log (streaming is not).
- Long films in the browser keep playing as long as you are active in the dashboard (the session is extended). For very long films on the TV the network share is still the better choice.

## Network shares (admins only)
- On the **Shares** page click "New share" and type a folder (subfolders are suggested), or click the share icon on a folder in **Files**. Two access modes:
  - **Everyone on the home network, read-only:** no password, ideal for streaming to VLC, Kodi, smart TVs and phones. Writing without a password is not offered: Samba checks guest access against the guest user, so only world-writable folders would work. Newer Windows versions (especially Windows 11 24H2) often refuse guest access; use "Only certain accounts" there.
  - **Only certain accounts:** the accounts you tick, optionally allowed to change files ("Access to the destination folder was denied" when creating files almost always means an open, read-only share). Sign in with the account name and its share password.
- The **Shares** page lists all shares. "Copy address" copies the form for the device you are using; click a share to see both addresses (`\\IP\Name` for Windows, `smb://IP/Name` for everything else), edit it or stop sharing. The line at the top names the problem if shares can't be reached.
- **Accounts for shares** have their own passwords, independent of the dashboard login. Only normal accounts from UID 1000 can be chosen.
- **Connecting:**
  - Windows: type the `\\` address into the Explorer address bar.
  - macOS: Finder > Go > Connect to Server, `smb://` address.
  - Linux: "Connect to Server" in the file manager, `smb://` address.
  - VLC, Kodi, smart TV, phone: add a network/SMB source with the `smb://` address. Formats the browser can't play work there too.
- **Windows reports a network error or refuses access:** check the line at the top of the Shares page, use a share with an account instead of an open one, and remove old saved credentials in the command prompt with `net use * /delete`.
- **Any folder** on the server can be shared, wherever it is (admins only). Restrictions: the dashboard itself (project and data folders) and `/proc`, `/sys`, `/dev`, `/run` are excluded. System folders (`/etc`, `/usr`, `/boot` …) and folders that contain the home folder (including `/`) only work for certain accounts and read-only. In every share, credential folders (`.ssh`, `.gnupg`, `.aws`, `.kube`, `.docker`, `.vscode*` and others) and, if included, the dashboard code are hidden and blocked. Access runs as the owner: what the owner can't read or change can't be read or changed over the network either.
- SMB can only share **folders** (SMB has no single-file shares). For a single file, "New share" creates a download link instead (see below). The storage location itself (which contains the project) can't be shared; choose subfolders.
- Shared folders can't be renamed, moved or deleted in the file browser while the share exists.
- Access is limited to private networks (`hosts_allow` in `/etc/server-management/files.json`: 10/8, 172.16/12, 192.168/16, localhost). All Samba access runs as the project owner, so new files belong to them.
- The Windows "Network" window doesn't find the server by itself; type the address directly.

## Download links (admins only)
For single files or whole folders (as ZIP), also for people without a dashboard login: on the **Shares** page click "New share" and pick a file, or right-click a file in **Files** and choose "Share file" (also in the "⋯" menu; for folders the entry is called "Create download link"). Single files can be anywhere on the server, as long as the account that runs the dashboard may read them; folders (as ZIP) only inside the storage locations, elsewhere use a network share. The dashboard's own project and data folders and `/proc`, `/sys`, `/dev` are always blocked.
- Options: validity (1 hour to unlimited) and an optional password. The recipient sees a simple page with a download button; videos, music and images also get a player (streaming with seeking).
- After creating a link you see a **QR code** to scan with a phone; for existing links click "QR code" in the list on the Shares page. The code contains the address you opened the dashboard with, so open it through the server's address, not `localhost`. It is created in your browser and not sent anywhere.
- The address is `https://<server>/s/<random token>`. All links are listed under **Shares**, where you can copy them again and delete them at any time. Expiry and download count are shown; every access is in the audit log.
- Expiry and these location rules are checked on every access. If the file is deleted or moved, the link stops working. Wrong passwords are rate-limited.
- Only works for devices that can reach the server (home network/VPN). For TVs or guests without the certificate installed, the SMB share works better.
- Anyone who knows the link has access (for folders, to everything inside). Use a password and a short validity, and delete links after use.
- Link pages follow the visitor's browser language (German for German browsers, otherwise English).

## Terminal (admins only)
- Opens a shell in the browser. The first time you choose the Linux user; after that the browser remembers your choice. The menu at the top left of the terminal switches to another user and ends the open session (it asks first if you typed something).
- The list has all normal accounts of the server. They ask for their **Linux password** on every connection, like `su` does; the dashboard passes it on and never stores it. Accounts without a password (e.g. SSH key only) can't be used here. `root` is not in the list: sign in with your own account and use `sudo`.
- If the dashboard runs as the separate user `dashboard`, that user is the last entry and needs no password. It has few rights and no `sudo` for general use. If the dashboard runs as an existing account, there is no entry without a password.
- Closing the window or disconnecting ends the session. If the connection drops there is "Reconnect".
- The terminal is a window in the page. **A−/A+** change the font size (remembered); the icon at the top right switches to **full screen** (leave with the button or Esc outside the terminal; Esc inside the terminal stays reserved for programs like vim).
- The user that runs the dashboard can also read the secrets in `/var/lib/server-management/.env`. Only give admin rights to people you trust.

## Power (operators and admins)
- **Restart** and **Shut down**, now, in 1/5/15/30/60 minutes or at a set time. Actions require confirmation.
- After an immediate restart the dashboard shows "Server is restarting" and reloads the page by itself once the server answers again. After a shutdown that happens once someone switches it back on.
- Scheduled actions appear as a yellow bar at the top for all signed-in users and can be cancelled on the Power page. Signed-in shell users get the usual system message.
- The line below the title shows uptime, whether a restart is required (e.g. after kernel updates, with the packages involved) and how many updates were pending at the last apt run.
- Everything is written to the audit log.

## Virtual machines (admins only)
- The list shows libvirt VMs, their state and autostart. Start, orderly shutdown and restart use `virsh`.
- **Force off** stops a VM immediately and can lose unsaved data; it needs a separate confirmation.
- **New VM:** a wizard with name, operating system (Windows gets UEFI and TPM automatically), CPU, RAM, disk, ISO and network (NAT through the server or directly in the LAN).
- **Details:** change CPU/RAM (VM switched off), grow the disk, insert/eject ISOs, snapshots (create, revert, delete), clone and delete.
- **ISOs** live in `/var/lib/libvirt/iso`: upload them, download them from a URL, or copy them there yourself.

## VS Code Tunnel (admins only)
- The status is based on measurements, not on what the service reports: **Connected** is only shown if a tunnel process is running, the tunnel reports "Connected" and there is an established connection (port 443). Other states: Connecting …, Disconnected (running but without a connection), Stopped and Sign-in required (with link and code from the tunnel log). After start, stop or restart the page keeps checking until the target state is reached; it also refreshes every 5 seconds. For "Disconnected", "Reconnect" restarts the tunnel cleanly (also with hanging processes). "Latest tunnel messages" shows the last log lines.
- Controls only the **VS Code Tunnel** of the project owner. The first sign-in to VS Code must be completed outside the dashboard.
- The installer sets up its own systemd service but doesn't enable it. Start and stop happen on this page or with `stop.sh`.
- A VS Code Tunnel can allow access from outside; only give admin access to people you trust.

## Maintenance (admins only)
The page has two tabs and a progress panel at the top.
- **Updates:** at the top it shows whether the system is up to date, how many updates are pending (and how many are security updates) and when the package list was last refreshed. Two buttons: **Refresh package list** (`apt-get update`; only fetches the list, installs nothing) and **Install** (installs all listed packages in one go, including phased updates or ones held back by `apt upgrade`; if an update would remove packages, nothing is changed and the message names the packages; after a confirmation dialog). The list below shows each package with installed and new version, source and security marker. With more than ten updates there is also a filter and a display limit (10/20/50/all).
- **Package manager:** search all packages or only installed ones (empty search = all installed), optionally by name only. Options: number of results (20/50/100/all) and sorting (relevance or name). Each result shows whether the package is installed or has an update. Clicking opens the details in the app (description, versions, sizes, website, clickable dependencies). Install, upgrade and remove first show a preview (what will be installed, upgraded or removed); to run it you must type the package name.
- **Progress:** each action runs as a background job on the server. The panel shows the phase (download, unpack, configure), "x of y packages", the current package, percent, runtime and, if you want, the live log. The job keeps running if you leave or reload the page. Only one action runs at a time; there is deliberately no cancel (an interrupted dpkg can damage the system).
- Installs, removals and upgrades can restart system services or have other effects on the server. After updates the page tells you if a restart is required.

## Users (admins only)
- Create users (name 3–32 characters from letters, digits, `_ . -`; password at least 10 characters), change roles, reset passwords, delete.
- The last admin can't be deleted or demoted, and you can't delete your own account.
- Resetting a password immediately ends all sessions of that user.
- The list shows when each user last signed in (relative, with exact time and IP; "never" if they haven't yet). Only successful sign-ins count.

## Audit log (admins only)
The latest entries with time, user, action, result and details, including server, VM, VS Code Tunnel and APT actions, with paging and a refresh button.

## Roles

| Role | Can |
|---|---|
| `viewer` | view the overview and service status, set favourites, change own password (no access to files) |
| `operator` | additionally control services, restart or shut down the server and use the file browser (view, upload/download, change, delete) |
| `admin` | additionally network shares and download links, terminal, VM, firewall and tunnel management, APT maintenance, user management and audit log |

The admin pages run system actions only through the root-owned, argument-checking helper `sm-admin` (and `sm-share`, `sm-drive`, `sm-fw`). Package installs and removals first show an APT simulation and then require explicit confirmation; progress is read live from APT's output. APT operations are serialised and have a time limit. The VS Code Tunnel runs as the owner of the project folder; the first sign-in to VS Code must be set up outside the web app. The tunnel can allow access to the server from outside.
