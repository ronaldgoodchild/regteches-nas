# 🛠️ REGTeches NAS

Turns a fresh Ubuntu or Debian server into a NAS you run from your browser. By **Ronald Goodchild**, REGTeches.

![Home screen](docs/home.jpg)

## What you get

- 🔐 **One sign-in** in front of the home screen, the App Store, the Control Panel and every app
- 🏠 **Home screen** with your apps, storage, live usage and an internet speed test
- 🎛️ **Control Panel**: shared folders, users, network, security, alerts, updates, backups, power and a terminal
- 🗄️ **RAID page** with a picture of your drives: mirror, parity, joined, or one drive by itself
- 🚚 **File Manager** with two sides, to copy and move between drives. It checks every copy before it deletes the original, and has a trash
- 📁 **Files**, to open, upload and share files in your browser, and shared folders for Windows, Mac and Linux
- 🛍️ **App Store** with more than 600 apps. Nothing extra is installed until you pick it
- 🔔 **Alerts on your phone**, 🐳 **Portainer**, and a check for app updates

![Control Panel](docs/control-panel.jpg)

![File Manager](docs/file-manager.jpg)

## What you need

- A **fresh** server (or virtual machine) with **Ubuntu 24.04 or newer**, or **Debian 12 or newer**, with an Intel or AMD processor
- 2 GB of memory (4 GB is better) and 10 GB of free space on the system drive
- A home network behind a router. **Don't put this on a server with a public internet address**, the installer refuses to run there. To reach it from outside, use Tailscale, or the internet door described below

## Install

On the server, type:

```bash
wget https://raw.githubusercontent.com/ronaldgoodchild/regteches-nas/main/install.sh
sudo bash install.sh
```

No `wget`? Use `curl -fsSLO` with the same address.

It asks for a starting password and your time zone, then works by itself for a few minutes. If you press Enter at the password question, it makes one and shows it at the end.

## First steps

1. Open `your-server-address` in your browser. It warns about the certificate because the server made it itself: choose Advanced, Continue. Some browsers ask that once for every app.
2. Sign in. The user name is always **admin**.
3. **Choose your own password.** Nothing else works until you do. It becomes the password for everything: the panel, shared folders, Files, Portainer, Docker Updates, Settings and SSH.
4. Open **RAID & Drives** and set up your drives. Keep the name **Storage** to make it your main storage: files you already have in Storage move along.
5. On a Windows PC, type `\\your-server-address\Storage` in File Explorer.

![RAID page](docs/raid.jpg)

## In the terminal

| Command | What it does |
|---|---|
| `sudo regnas-menu` | A menu: change the password, check everything, back up, put a backup back, restart |
| `sudo regnas-password` | Sets a new password everywhere, also when you forgot the old one (Portainer needs the old one) |
| `sudo regnas-backup` | Saves the settings now. It also runs every night at 3 and keeps 14 days |
| `sudo regnas-restore` | Puts a settings backup back |

Run `install.sh` again to update. Your files, apps, drives and password stay.

## 🌐 Reach it from outside

It is off until you choose one, in the Control Panel under External Access.

- **Tailscale (safest).** Your own devices connect privately. Nothing is opened in your router, and nobody else can see the server.
- **Open to the internet (beta).** For when you can't use Tailscale. You open the NAS in any browser with an address of your own, such as `myhome.duckdns.org`.
  - Signing in always needs your password **and** a 6-digit code from an app on your phone. Every sign-in from the internet sends an alert.
  - In your router you pass on one port: outside 443 (TCP) to port 9447 of the server. Never pass on another port, and don't use DMZ.
  - You need an address that leads to your router, and you agree to the terms of Let's Encrypt, which makes the certificate.
  - The Terminal, drives, users, shared folders, security and installing apps only work at home, unless you allow them. Apps stay closed until you pick them, and Portainer can't be picked.
  - It turns itself off when something is no longer safe, for example when the firewall is off or another port is open to everybody.
  - Turn it off with one button, or with `sudo regnas-menu` on the server. That menu also helps when you lost your phone.
  - Phone apps that talk to one app (Immich, for example) usually can't get past the sign-in page. Use Tailscale for those.
  - It was attacked in tests, but has not been checked by an independent expert yet. No open port is ever completely safe.

## Good to know

- **Every app is behind the sign-in**, also at home. A phone or TV program that talks to an app (Jellyfin on a TV, for example) can't get past it. Open that one app in the Control Panel under Security, Open doors: devices on your home network and your Tailscale then reach it with only the app's own password. Portainer, Files and Docker Updates ask for the password once more.
- **Updating from a version without the sign-in**: apps you installed earlier are behind it afterwards. Alerts on your phone need the user name and password from Control Panel, Notification.
- RAID is not a backup. Keep a second copy of files you can't lose on another drive or computer.
- The settings backup is saved on Storage. It does not contain your own files.
- The File Manager is in the Control Panel. Its trash keeps using space until you empty it.
- Until you set up a drive, Storage is a folder on the system drive.
- The speed test uses up to 190 MB each time. It runs every hour while the home screen is open and every 12 hours otherwise. Change `speed_minutes` in `/opt/stacks/home/apps.json`.
- Alerts are sent through ntfy on your own server. For fast delivery on iPhone, ntfy.sh gets a message number and a scrambled topic name, never the text.
- Community apps in the store come from public lists. Apps marked **Tested** were installed and checked; the others were not.

## Licence

MIT, see `LICENSE`. It installs other people's software, each with its own licence: Docker, Samba, Cockpit, [FileBrowser Quantum](https://github.com/gtsteffaniak/filebrowser), [ntfy](https://ntfy.sh), [Portainer CE](https://www.portainer.io), [What's Up Docker](https://github.com/getwud/wud). Included here: [xterm.js](https://xtermjs.org) (MIT). The app list is built from [Lissy93/portainer-templates](https://github.com/Lissy93/portainer-templates) (MIT) and [LinuxServer.io](https://www.linuxserver.io). App names and icons belong to their owners.

It comes without any warranty. It erases drives when you tell it to, so read what the page asks before you type a drive's name.
