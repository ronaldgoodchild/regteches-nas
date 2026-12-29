#!/bin/bash
# REGTeches NAS - turns a fresh Ubuntu or Debian server into a NAS with a home screen (Ronald Goodchild)
#
#   sudo bash install.sh              asks for a starting password, then does everything
#   sudo REGNAS_PASSWORD='...' bash install.sh     without questions
#
# Running it again updates the programs and keeps your settings, apps, files and password.
set -uo pipefail
REPO=${REGNAS_REPO:-ronaldgoodchild/regteches-nas}
LOG=/var/log/regnas-install.log
B=$'\e[1;36m' Y=$'\e[1;33m' R=$'\e[1;31m' G=$'\e[1;32m' N=$'\e[0m'
say(){ printf '%s\n' "$*" >&3; printf '== %s\n' "$*"; }
stop(){ printf '\n%s\n' "${R}❌ $*${N}" >&3; echo "STOPPED: $*"; exit 1; }
step(){ I=$((I+1)); say "${B}[$I/9]${N} $*"; }
must(){ "$@" || stop "This went wrong: $* (details are in $LOG)"; }
try(){ local i; for i in 1 2 3; do "$@" && return 0; echo "try $i failed: $*"; sleep $((i*5)); done; return 1; }
I=0; [ -t 1 ] || { B= Y= R= G= N=; }
exec 3>&1
((EUID)) && { echo "Run it as root:  sudo bash install.sh"; exit 1; }
umask 022; touch "$LOG"; chmod 600 "$LOG"; exec >>"$LOG" 2>&1; echo "===== $(date)"

printf '%s\n' "" "${B}🛠️  REGTeches NAS${N}  by Ronald Goodchild" "Turns this server into a NAS: home screen, Control Panel, shared folders, RAID, file manager and App Store." "" >&3

# ---------- does it fit here ----------
. /etc/os-release
V=${VERSION_ID%%.*}
case $ID in ubuntu) ((V>=24)) || stop "Ubuntu 24.04 or newer is needed. This is $PRETTY_NAME.";;
  debian) [ -n "$V" ] && ((V>=12)) || stop "Debian 12 or newer is needed. This is $PRETTY_NAME.";;
  *) stop "This works on Ubuntu and Debian servers. This is $PRETTY_NAME.";; esac
[ -d /run/systemd/system ] && ! systemd-detect-virt -cq || stop "It needs a whole server or virtual machine, not a container or WSL."
[ "$(dpkg --print-architecture)" = amd64 ] || say "${Y}⚠️  This was only tested on Intel and AMD processors. Some apps in the store won't run on yours.${N}"
IP=$(ip -4 route get 1.1.1.1 2>/dev/null | sed -n 's/.* src \([0-9.]*\).*/\1/p')
[ -n "$IP" ] || stop "This server has no internet connection."
[[ $IP =~ ^(10\.|192\.168\.|172\.(1[6-9]|2[0-9]|3[01])\.|100\.) ]] || stop "This server has a public internet address ($IP). This is made for a home network behind a router, so it is not installed here."
NEW=1; [ -f /etc/regnas-control/password.json ] && NEW=
if [ -n "$NEW" ]; then
  (($(df -B1 --output=avail / | tail -1) > 10000000000)) || stop "The system drive needs at least 10 GB of free space."
  # an earlier try that stopped halfway holds some of these ports itself
  [ -f /etc/systemd/system/regnas-control.service ] || for p in 80 443 3000 8085 8090 8480 9443 9444 9445 9446 9447 9448; do [ -z "$(ss -Hltn "sport = :$p")" ] || stop "Something already uses port $p. This needs a fresh server."; done
fi

# ---------- questions, all at the start ----------
PW=${REGNAS_PASSWORD:-} TZNOW=$(timedatectl show -p Timezone --value 2>/dev/null); TZNOW=${TZNOW:-UTC} MADE=
good(){ printf %s "$1" | python3 -c 'import sys; p=sys.stdin.read(); sys.exit(not (12<=len(p)<=64 and p.isprintable()))'; }
command -v python3 >/dev/null || { apt-get -q update; must apt-get -qy install python3-minimal; }
if [ -n "$NEW" ]; then
  if [ -n "$PW" ]; then good "$PW" || stop "REGNAS_PASSWORD needs 12 to 64 characters."
  elif { exec 4</dev/tty; } 2>/dev/null; then
    ask(){ printf '%s' "$1" >&3; IFS= read -r ${2:-} A <&4; [ -z "${2:-}" ] || echo >&3; }
    if id admin >/dev/null 2>&1; then ask "There already is an account named admin here. It becomes the owner of the NAS and gets the new password. OK? (y/n) "; [ "$A" = y ] || stop "Nothing was changed."; fi
    say "👤 The user name is ${B}admin${N}. Choose a starting password. You change it again when you first sign in."
    while true; do
      ask "🔑 Starting password, 12 or more characters (or press Enter to have one made): " -s
      [ -z "$A" ] && break; P=$A
      good "$P" || { say "   Use 12 to 64 characters."; continue; }
      ask "   Type it again: " -s; [ "$A" = "$P" ] && { PW=$P; break; }; say "   They are not the same, try again."
    done
    if [[ $TZNOW =~ (UTC|Universal)$ ]]; then while true; do
      ask "🕒 Your time zone, such as America/New_York (or press Enter for $TZNOW): "; [ -z "$A" ] && break
      [[ $A != *..* && $A != /* && -f /usr/share/zoneinfo/$A ]] && { TZNOW=$A; break; }; say "   That time zone does not exist."; done; fi
  fi
  [ -n "$PW" ] || { MADE=1; PW=$(python3 -c 'import secrets; a="abcdefghjkmnpqrstuvwxyz23456789"; print("-".join("".join(secrets.choice(a) for _ in range(4)) for _ in range(4)))'); }
fi
say ""

# ---------- the files of this program ----------
SRC=$(cd "$(dirname "${BASH_SOURCE[0]:-/x}")" 2>/dev/null && pwd)/nas
if [ ! -f "$SRC/home/app.py" ]; then
  T=$(mktemp -d); trap 'rm -rf "$T"' EXIT
  python3 - "https://github.com/$REPO/archive/refs/heads/main.tar.gz" "$T/a.tgz" <<'P' || stop "The program could not be downloaded from GitHub."
import sys, urllib.request
with urllib.request.urlopen(sys.argv[1], timeout=60) as r, open(sys.argv[2], "wb") as f: f.write(r.read())
P
  must tar -xzf "$T/a.tgz" -C "$T" --strip-components=1; SRC=$T/nas
  [ -f "$SRC/home/app.py" ] || stop "The download is not complete."
fi

export DEBIAN_FRONTEND=noninteractive NEEDRESTART_MODE=a LC_ALL=C.UTF-8
apt(){ apt-get -q -y -o DPkg::Lock::Timeout=600 -o Dpkg::Options::=--force-confdef -o Dpkg::Options::=--force-confold "$@"; }
step "📦 Installing the system parts"
systemctl mask --runtime --now smbd.service >/dev/null 2>&1   # not before its settings are there
try apt update || stop "The package lists could not be downloaded. See $LOG."
must try apt install --no-install-recommends ca-certificates curl openssl sudo samba mdadm smartmontools rsync zstd git ufw nftables qrencode python3-yaml python3 iproute2 iputils-ping fdisk parted e2fsprogs pciutils usbutils unattended-upgrades avahi-daemon kmod cockpit-ws cockpit-bridge cockpit-system cockpit-storaged cockpit-packagekit
systemctl unmask --runtime smbd.service
[ "$(timedatectl show -p CanNTP --value)" = yes ] || apt install --no-install-recommends systemd-timesyncd
timedatectl set-ntp true
[ -n "$NEW" ] && must timedatectl set-timezone "$TZNOW"
printf 'APT::Periodic::Update-Package-Lists "1";\nAPT::Periodic::Unattended-Upgrade "1";\n' > /etc/apt/apt.conf.d/20auto-upgrades
echo drivetemp > /etc/modules-load.d/regnas.conf; modprobe drivetemp
echo 'smartd_opts="-q never"' > /etc/default/smartmontools
systemctl enable --now fstrim.timer cockpit.socket avahi-daemon smartmontools ssh 2>/dev/null

step "🐳 Installing Docker"
if ! docker compose version; then
  must install -d -m 755 /etc/apt/keyrings
  must try curl -fsSL -o /etc/apt/keyrings/docker.asc "https://download.docker.com/linux/$ID/gpg"; chmod 644 /etc/apt/keyrings/docker.asc
  printf 'Types: deb\nURIs: https://download.docker.com/linux/%s\nSuites: %s\nComponents: stable\nArchitectures: %s\nSigned-By: /etc/apt/keyrings/docker.asc\n' "$ID" "$VERSION_CODENAME" "$(dpkg --print-architecture)" > /etc/apt/sources.list.d/docker.sources
  try apt update; must try apt install docker-ce docker-ce-cli containerd.io docker-compose-plugin
fi

step "👤 Making the admin account"
if ! id admin; then GR=; getent group admin && GR="-g admin"; must useradd -m -s /bin/bash -c "NAS owner" $GR admin; fi
must usermod -aG sudo admin
U=$(id -u admin) GID=$(id -g admin)

step "🗂️  Making the Storage folder"
[ -d /srv/Storage ] || install -d -m 755 /srv/Storage; install -d -m 755 /var/lib/regnas-home; install -d -m 770 -o admin -g "$GID" /var/lib/regnas-storage
install -d -m 755 /var/lib/regnas-control /var/lib/regnas-install; install -d -m 700 /etc/regnas-control
install -d -m 700 -o admin -g "$GID" /var/lib/regnas-install/queue; install -d -m 700 /var/lib/regnas-install/work
# Storage starts on the system drive, so everything works at once. The RAID page moves it to its own drive.
grep -qE '^[^#]\S*\s+/srv/Storage\s' /etc/fstab || { [ -z "$(tail -c1 /etc/fstab)" ] || echo >> /etc/fstab; echo "/var/lib/regnas-storage /srv/Storage none bind 0 0" >> /etc/fstab; systemctl daemon-reload; }
mountpoint -q /srv/Storage || must mount /srv/Storage
[ -n "$NEW" ] && for d in Documents Downloads Music Photos Videos; do install -d -m 770 -o admin -g "$GID" "/srv/Storage/$d"; done

step "🛠️  Installing the home screen and the Control Panel"
must install -m 755 "$SRC"/sbin/regnas-* /usr/local/sbin/
must install -m 644 "$SRC"/systemd/regnas-* /etc/systemd/system/
install -d /etc/systemd/system/docker.service.d
printf '# start the apps after the data drives are open and the rules that close their ports are there\n[Unit]\nWants=regnas-mounts.service\nAfter=regnas-mounts.service regnas-gate.service\nRequires=regnas-gate.service\n' > /etc/systemd/system/docker.service.d/regnas.conf
if [ ! -f /etc/docker/daemon.json ]; then
  POOL=10.200.0.0/16; [[ $IP = 10.* ]] && POOL=172.28.0.0/16
  printf '{\n  "log-driver": "json-file",\n  "log-opts": { "max-size": "10m", "max-file": "3" },\n  "default-address-pools": [ { "base": "%s", "size": 24 } ]\n}\n' $POOL > /etc/docker/daemon.json; RED=1
fi
systemctl daemon-reload; must systemctl enable --now regnas-gate; [ -n "${RED:-}" ] && must systemctl restart docker
docker network inspect regnas-store || must docker network create regnas-store   # Portainer gets the app list from the home screen here
[ -f /etc/regnas-control/topic ] || python3 -c 'import secrets; a="abcdefghjkmnpqrstuvwxyz23456789"; print("nas-"+"".join(secrets.choice(a) for _ in range(10)))' > /etc/regnas-control/topic
TOPIC=$(cat /etc/regnas-control/topic) S=/opt/stacks
[ -n "$NEW" ] || TZNOW=$(timedatectl show -p Timezone --value)
fill(){ sed -i "s|__UID__|$U|g; s|__GID__|$GID|g; s|__TZ__|$TZNOW|g; s|__TOPIC__|$TOPIC|g" "$@"; }
install -d -m 755 $S $S/home; [ -f $S/home/apps.json ] && cp -p $S/home/apps.json /run/regnas-apps.json
must cp -r "$SRC/home/." "$S/home/"; rm -rf $S/home/control; must cp -r "$SRC/control" "$S/home/control"; fill $S/home/compose.yaml $S/home/apps.json
[ -f /run/regnas-apps.json ] && mv /run/regnas-apps.json $S/home/apps.json && python3 - $S/home/apps.json <<'P'
import json, sys
f = sys.argv[1]; d = json.load(open(f))   # the alerts have a sign-in of their own now, so the icon opens the page that explains it
for a in d["apps"]:
    if a["url"].startswith("http://{host}:8090/"): a.update(url="https://{host}:9444/#alerts", always=True)
for k in ("secure_ports", "direct_ports"): d.pop(k, None)
open(f, "w").write(json.dumps(d, indent=2, ensure_ascii=False))
P
grep -q host.docker.internal/templates.json $S/portainer/compose.yaml 2>/dev/null && rm $S/portainer/compose.yaml   # from before the sign-in
for a in files gate ntfy portainer wud; do [ -f "$S/$a/compose.yaml" ] || { install -d -m 755 "$S/$a"; must cp -r "$SRC/stacks/$a/." "$S/$a/"; fill "$S/$a/compose.yaml"; }; done
[ -n "$NEW" ] && printf "WUD_AUTH_ADMIN_USER=admin\nWUD_AUTH_ADMIN_HASH='x'\n" > $S/wud/.env && chmod 600 $S/wud/.env
[ -f $S/ntfy/.env ] || touch $S/ntfy/.env
cp "$SRC/stacks/gate/Caddyfile" $S/gate/Caddyfile
chown -R "$U:$GID" $S/files/data; chmod -R a+rX $S/home

step "📁 Setting up the shared folders and the firewall"
if ! grep -q "REGTeches NAS" /etc/samba/smb.conf 2>/dev/null; then
  cp -p /etc/samba/smb.conf /etc/samba/smb.conf.before-regnas 2>/dev/null
  cat > /etc/samba/smb.conf <<C
# REGTeches NAS - shared folders. The Control Panel changes this file.
[global]
   server string = REGTeches NAS
   workgroup = WORKGROUP
   server min protocol = SMB2
   disable netbios = yes
   smb ports = 445
   map to guest = never
   load printers = no
   printing = bsd
   printcap name = /dev/null
   log file = /var/log/samba/log.%m
   max log size = 1000
   hosts allow = 127. 10. 172.16.0.0/12 192.168. fe80::/10 fc00::/7
   hosts deny = ALL

[Storage]
   comment = Main storage
   path = /srv/Storage
   valid users = admin
   read only = no
   force user = admin
   create mask = 0660
   directory mask = 0770
   veto files = /lost+found/
C
fi
must testparm -s; systemctl disable --now nmbd samba-ad-dc winbind 2>/dev/null; must systemctl enable smbd; must systemctl restart smbd
home_open(){ local r net; for r in "$@"; do for net in 10.0.0.0/8 172.16.0.0/12 192.168.0.0/16 fe80::/10 fc00::/7; do ufw allow from $net to any port "${r%% *}" proto tcp comment "${r#* }"; done; done; }
if [ -n "$NEW" ]; then
  ufw status | grep -qE '^22(/tcp)?[ ]' || must ufw allow 22/tcp comment SSH
  home_open "445 Shared folders" "9090 Settings" "9444 Control Panel"
  ufw allow in on tailscale0 comment "Tailscale"
fi
home_open "80 Home screen" "443 Home screen" "9445 Apps"
must ufw --force enable; systemctl enable --now ufw

step "⬇️  Downloading the apps"
P=(); for a in home gate files ntfy portainer wud; do (try docker compose --project-directory $S/$a --progress plain pull) & P+=($!); done
MISS=0; for p in "${P[@]}"; do wait "$p" || MISS=1; done
if ((MISS)); then  # an update can go on with the apps that are here already
  for a in home gate files ntfy portainer wud; do for i in $(docker compose --project-directory $S/$a config --images); do
    docker image inspect "$i" >/dev/null 2>&1 || stop "Not every app could be downloaded ($i). Check the internet connection and run this again. If it goes wrong again: Docker Hub only allows a number of downloads in a few hours for each home, so try it later today."
  done; done
  echo "   ⚠️  Newer versions of the apps could not be downloaded now, so the ones that are here stay in use." >&3
fi

step "🚀 Starting everything"
must systemctl enable --now regnas-containers regnas-installer regnas-control regnas-health regnas-backup.timer regnas-address.timer regnas-internet.timer
[ -n "$NEW" ] || systemctl restart regnas-containers regnas-installer regnas-control regnas-health
for i in $(seq 30); do [ -s /etc/regnas-control/gate/own.pem ] && break; sleep 1; done
regnas-address --start || stop "The password for the alerts could not be set. See $LOG."
for a in home gate files ntfy portainer; do must docker compose --project-directory $S/$a --progress plain up -d; done
docker restart home gate; regnas-gate; regnas-internet --refresh
if [ -n "$NEW" ]; then
  OUT=$(printf %s "$PW" | python3 -c 'import json,sys; print(json.dumps({"new": sys.stdin.read()}))' | regnas-password --start); echo "$OUT"
  grep -q '"ok": true' <<<"$OUT" || stop "The starting password could not be set. See $LOG."
  KEPT=$(python3 -c 'import json,sys; print(", ".join(json.loads(sys.argv[1])["kept"]))' "$OUT")
  # the number Portainer gave this server, for the links to it
  printf %s "$PW" | python3 -c '
import json, ssl, sys, urllib.request as u
c = ssl._create_unverified_context()
def get(p, d=None, h={}): return json.load(u.urlopen(u.Request("https://127.0.0.1:9443/api" + p, d and json.dumps(d).encode(), {"Content-Type": "application/json", **h}), context=c, timeout=15))
t = get("/auth", {"Username": "admin", "Password": sys.stdin.read()})["jwt"]
n = get("/endpoints", None, {"Authorization": "Bearer " + t})[0]["Id"]
f = "/opt/stacks/home/apps.json"; a = json.load(open(f)); a["portainer_env"] = n
open(f, "w").write(json.dumps(a, indent=2, ensure_ascii=False))' || echo "the Portainer number was not found"
else must docker compose --project-directory $S/wud --progress plain up -d; fi

step "🩺 Checking"
bad=
check(){ local n=$1 i; shift; for i in $(seq 30); do "$@" >/dev/null 2>&1 && { say "   ✅ $n"; return; }; sleep 2; done; say "   ${R}❌ $n${N}"; bad=1; }
web(){ curl -fsk -m 5 -o /dev/null "$1"; }
check "Home screen" web http://127.0.0.1:8480/api/stats
shut(){ [ "$(curl -sk -m 5 -o /dev/null -w "%{http_code}" https://127.0.0.1/api/stats)" = 401 ] && grep -q 8085 <<<"$(nft list set inet regnas apps)"; }
check "Sign-in for the home screen and the apps" shut
check "Control Panel" web https://127.0.0.1:9444/
check "Files" web http://127.0.0.1:8085/
check "Alerts" web http://127.0.0.1:8090/v1/health
check "Portainer" web https://127.0.0.1:9443/api/status
check "Docker Updates" web http://127.0.0.1:3000/health
check "Shared folders" systemctl is-active smbd
check "Live numbers" test -s /var/lib/regnas-home/health.json
[ -z "${KEPT:-}" ] || { say "   ${R}❌ The password was not set for: $KEPT${N}"; bad=1; }

install -d /etc/update-motd.d; printf '#!/bin/sh\necho; echo "  REGTeches NAS"; exec /usr/local/sbin/regnas-menu --short\n' > /etc/update-motd.d/99-regnas; chmod 755 /etc/update-motd.d/99-regnas
[ -n "$bad" ] && say "${Y}⚠️  Not everything works yet. Details are in $LOG. You can run this again.${N}"
{ echo; echo "${G}━━━ ✅ Your NAS is ready ━━━${N}"; regnas-menu --short
  if [ -n "$NEW" ]; then
    [ -n "$MADE" ] && echo "  🔑 Starting password  ${G}$PW${N}   (write it down, it is not shown again)"
    echo; echo "${Y}  ⚠️  Change the starting password now: choose 1 in the menu below, or open the Control Panel.${N}"
    echo "${Y}      The Control Panel does nothing else until you do.${N}"
    echo "  Your browser warns about the certificate the first time, because this server made it itself. Choose Advanced, Continue."; fi; } >&3
unset PW
if [ -n "$NEW" ] && { exec 5<>/dev/tty; } 2>/dev/null; then regnas-menu <&5 >&5 2>&5; fi
[ -z "$bad" ]
