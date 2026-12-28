#!/usr/bin/env python3
"""REGTeches Home - regnas home screen (Ronald Goodchild).

Small web server: serves the page plus live CPU, memory, disk and
temperature numbers, and whether each app in apps.json answers. Installing is done by a separate service on
the server (regnas-installer); this page only leaves it a request. Standard library only.
"""
import http.client
import ipaddress
import json
import mimetypes
import os
import secrets
import socket
import ssl
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlparse

BASE = Path(__file__).resolve().parent
STATIC = (BASE / "static").resolve()
STATE_DIR = Path(os.environ.get("STATE_DIR", "/state"))
QUEUE = Path(os.environ.get("QUEUE_DIR", "/queue"))
OWN = {"home", "files", "portainer", "ntfy", "wud"}
OWNER_IDS, ZONE = os.environ.get("OWNER_IDS", "1000:1000"), os.environ.get("TZ", "UTC")  # apps run as the admin account
SERVER_IP = os.environ.get("SERVER_IP", "127.0.0.1")
state = {"cpu": 0.0, "status": {}, "store": {}, "speed": {}}
test_now = threading.Event()  # set by a click on the speed test
viewed = 0.0  # when a visible home screen last asked for numbers


def load_config():
    return json.loads((BASE / "apps.json").read_text(encoding="utf-8"))


def load_store():
    """The tested apps in the same shape as the big community list."""
    out = []
    for a in json.loads((BASE / "store.json").read_text(encoding="utf-8")):
        env = {"TZ": ZONE, **({"PUID": "1000", "PGID": "1000"} if a.get("lsio") else {}), **a.get("env", {}),
               **{k: secrets.token_hex(32) for k in a.get("secret_env", [])}}  # new for every request, never stored
        ports = [[a["port"], a["inside"], "tcp"]] + [[int(x) for x in p.split(":")] + ["tcp"] for p in a.get("more_ports", [])]
        out.append({**{k: a[k] for k in ("id", "name", "title", "about", "category", "emoji", "icon")}, "note": a.get("note", ""), "tested": True, "kind": 1, "risky": False,
                    "images": [a["image"]], "ports": ports, "env": [{"name": k, "label": k, "default": v, "preset": True} for k, v in env.items()],
                    "volumes": [{"bind": v[0], "container": v[1], **({"readonly": True} if "ro" in v[2:] else {})} for v in a["volumes"]]})
    return out


def at_home(app):
    """The app's settings with this server's own time zone and account numbers."""
    uid, gid = OWNER_IDS.split(":")
    mine = {"TZ": ZONE, "PUID": uid, "UID": uid, "USER_UID": uid, "PGID": gid, "GID": gid, "USER_GID": gid}
    return {**app, "env": [{**e, "default": mine[e["name"]]} if e["name"] in mine and e.get("default") in ("1000", "UTC", ZONE) else e for e in app["env"]]}


def load_all(everything=False):
    """The whole store. limits.json (made by installer/test_checks.py) hides broken apps and marks the ones that need Portainer."""
    def read(name, empty):
        try:
            return json.loads((BASE / name).read_text(encoding="utf-8"))
        except FileNotFoundError:
            return empty
    apps, limits = [at_home(a) for a in load_store() + read("catalog.json", {"apps": []})["apps"]], read("limits.json", {})
    if everything:
        return apps
    broken, portainer = set(limits.get("broken", [])), set(limits.get("portainer", []))
    return [{**a, "portainer": True} if a["risky"] or a.get("privileged") or a["name"] in portainer else a for a in apps if a["name"] not in broken]


def templates():
    """The app list in the format Portainer reads."""
    out = []
    for a in load_all():
        t = {"id": a["id"], "type": a["kind"], "title": a["title"], "name": a["name"], "description": a["about"], "categories": [a["category"]],
             "platform": "linux", "note": a["note"], "administrator_only": False, "env": a["env"]}
        if a["kind"] == 3:
            t["repository"] = a["repository"]
        else:
            t.update(image=a["images"][0], restart_policy="always", ports=[f"{h}:{c}/{proto}" for h, c, proto in a["ports"]], volumes=a["volumes"],
                     **{k: a[k] for k in ("command", "network", "privileged", "hostname", "interactive", "labels") if k in a})
        out.append(t)
    return {"version": "3", "templates": out}


def store_page():
    keys = ("id", "name", "title", "about", "category", "note", "tested", "risky", "icon", "emoji", "kind", "portainer")
    return [{**{k: a[k] for k in keys if a.get(k)}, "port": a["ports"][0][0] if a["ports"] else None} for a in load_all()]


def app_form(app_id):
    """The settings one app asks for. Values the store fills in by itself are left out."""
    for a in load_all():
        if a["id"] == app_id:
            return {"id": a["id"], "title": a["title"], "fields": [e for e in a["env"] if not e.get("preset")]}
    return None


def request_install(data):
    """Leave a request for the installer, which checks everything again itself."""
    app = next((a for a in load_all() if a["id"] == data.get("id")), None)
    env, action = data.get("env"), data.get("action", "install")
    if not app or action not in ("install", "remove") or not isinstance(env, dict) or not all(isinstance(v, str) for v in env.values()):
        return 400, "That app is not in the store."
    if action == "remove" and app["name"] not in read_state("saved.json", []):
        return 403, "This app wasn't installed from the App Store, so it can't be removed here."
    if action == "install" and app.get("portainer"):
        return 403, "This app has to be installed through Portainer."
    if action == "install" and app["name"] in state["store"]:
        return 409, "This app is already installed."
    if len(list(QUEUE.glob("*.json"))) >= 20:
        return 429, "Too many installs are waiting. Try again in a few minutes."
    tmp = QUEUE / f"{app['id']}.{secrets.token_hex(4)}.tmp"
    with open(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w", encoding="utf-8") as f:
        json.dump({"id": app["id"], "env": env, "action": action}, f)
    tmp.replace(QUEUE / f"{app['id']}.json")
    return 202, "Waiting to start"


def read_state(name, empty):
    try:
        return json.loads((STATE_DIR / name).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return empty


def installs():
    out = read_state("installs.json", {})
    names = {str(a["id"]): a["name"] for a in load_all()} if (waiting := [p.stem for p in QUEUE.glob("*.json")]) else {}
    return {**out, **{names[i]: {"state": "working", "text": "Waiting to start"} for i in waiting if i in names}}


def repo(image):
    """Image name without registry alias and version, so different spellings match."""
    image = image.split("@")[0]
    head, _, tail = image.rpartition("/")
    image = (head + "/" if head else "") + tail.split(":")[0]
    for prefix in ("docker.io/", "index.docker.io/", "library/", "lscr.io/", "ghcr.io/linuxserver/"):
        if image.startswith(prefix):
            image = image[len(prefix):] if prefix != "ghcr.io/linuxserver/" else "linuxserver/" + image[len(prefix):]
    return image.lower()


def web_scheme(port, first):
    """http or https when a web page answers on this port, else None. An open port alone proves nothing with Docker."""
    ctx = ssl.create_default_context()
    ctx.check_hostname, ctx.verify_mode = False, ssl.CERT_NONE  # apps on this server use their own certificates
    for scheme in (first, "https" if first == "http" else "http"):
        conn = None
        try:
            conn = (http.client.HTTPSConnection(SERVER_IP, port, timeout=4, context=ctx) if scheme == "https" else http.client.HTTPConnection(SERVER_IP, port, timeout=4))
            conn.request("GET", "/", headers={"User-Agent": "regnas-home"})
            r = conn.getresponse()
            head = r.read(300).lower()
            if r.status == 400 and scheme == "http" and b"https" in head:
                continue
            if r.status in (502, 503, 504):
                return None  # still starting
            if b"mongodb" in head and b"native driver" in head:
                return None  # a database, not a page
            return scheme
        except (OSError, http.client.HTTPException, ValueError):
            continue
        finally:
            if conn:
                conn.close()
    return None


def match_apps(live, apps):
    """Pair running containers with store apps. Each container belongs to one app only."""
    groups = {}
    for c in live:
        if c["name"] not in OWN:
            groups.setdefault(c.get("project") or "/" + c["name"], []).append(c)
    out = {}
    for group, cs in groups.items():
        have = {repo(c["image"]) for c in cs}
        best = None
        for a in apps:
            need = {repo(i) for i in a["images"]}
            if not need or not need <= have or (a["kind"] == 1 and len(cs) > 1 and group != a["name"]):
                continue
            multi = not group.startswith("/")
            score = (len(need), (a["kind"] == 3) == multi, any(a["name"] == n for n in (group.strip("/"), cs[0]["name"])), bool(a.get("tested")))
            if best is None or score > best[0]:
                best = (score, a)
        if best and best[1]["name"] not in out:
            out[best[1]["name"]] = (best[1], cs)
    return out


def check_store(pool):
    """Installed store apps, and whether each one shows a web page."""
    try:
        live = json.loads((STATE_DIR / "containers.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return state["store"]

    def look(item):
        name, (a, cs) = item
        inside = [p[1] for p in a["ports"]]
        ports = sorted((p for c in cs for p in c["ports"]), key=lambda p: inside.index(p[1]) if p[1] in inside else 99)
        if not ports:  # shares another container's network; the page check below decides
            ports = a["ports"]
        info = {k: a[k] for k in ("title", "icon", "emoji") if a.get(k)}
        for host, internal, *_ in ports[:4]:
            scheme = web_scheme(host, "https" if internal in (443, 8443, 9443) else "http")
            if scheme:
                steady("store:" + name, True)
                return name, {**info, "port": host, "https": scheme == "https", "web": True}
        old = state["store"].get(name)
        if steady("store:" + name, False) and old:
            return name, old
        return name, {**info, "port": None, "https": False, "web": False}

    return dict(pool.map(look, match_apps(live, load_all()).items()))


misses = {}


def steady(key, ok):
    """Only call an app down after three misses in a row, so a busy moment does not make icons blink."""
    misses[key] = 0 if ok else misses.get(key, 99) + 1
    return misses[key] < 3


def cpu_times():
    v = [int(x) for x in Path("/proc/stat").read_text().split("\n", 1)[0].split()[1:9]]
    return sum(v), v[3] + v[4]


def cpu_loop():
    total, idle = cpu_times()
    while True:
        time.sleep(2)
        try:
            t, i = cpu_times()
            if t > total:
                state["cpu"] = round(100 * (1 - (i - idle) / (t - total)), 1)
            total, idle = t, i
        except (OSError, ValueError, IndexError) as e:
            print("cpu read failed:", e, flush=True)


def answers(app):
    if app.get("always"):
        return True  # behind the firewall, so it can't be checked from in here
    u = urlparse(app["url"].replace("{host}", SERVER_IP))
    if not u.hostname:
        return True  # a page of this home screen
    try:
        with socket.create_connection((u.hostname, u.port or (443 if u.scheme == "https" else 80)), timeout=3):
            return True
    except (OSError, ValueError):
        return False


def status_loop():
    with ThreadPoolExecutor(12) as pool:
        while True:
            try:
                apps = load_config()["apps"]
                state["status"] = {a["name"]: steady("app:" + a["name"], ok) for a, ok in zip(apps, pool.map(answers, apps))}
                state["store"] = check_store(pool)
            except (OSError, ValueError, KeyError) as e:
                print("status check failed:", e, flush=True)
            time.sleep(10)


def speed_due(now, last, seen):
    """A test uses up to 190 MB on a fast line, so it runs once an hour while somebody has the home screen open and
    every 12 hours otherwise. A click always tests. Change speed_minutes in apps.json for other times."""
    m = load_config().get("speed_minutes", {})
    return now - last >= 60 * (m.get("open", 60) if now - seen < 30 else m.get("closed", 720))


def speed_loop():
    last = 0.0
    while True:
        if test_now.is_set() or speed_due(time.time(), last, viewed):
            last = time.time()
            state["speed"] = {**state["speed"], "running": True}
            new = {"running": False, "failed": False}
            try:
                r = subprocess.run([sys.executable, "-B", str(BASE / "speedtest.py")], capture_output=True, text=True, timeout=120)
                if r.stderr:
                    print("speed test:", r.stderr.strip()[-300:], flush=True)
                new.update(json.loads(r.stdout), at=round(time.time()))
            except (OSError, ValueError, subprocess.SubprocessError) as e:
                print("speed test failed:", e, flush=True)
                new["failed"] = True
            state["speed"] = {**state["speed"], **new}  # an older result stays on screen with its time
            test_now.clear()  # clicks during a test are answered by that test
        test_now.wait(5)


def temperature():
    for h in Path("/sys/class/hwmon").glob("hwmon*"):
        try:
            if (h / "name").read_text().strip() in ("coretemp", "k10temp", "zenpower", "cpu_thermal", "soc_thermal"):
                return max(int(p.read_text()) for p in h.glob("temp*_input")) // 1000
        except (OSError, ValueError):
            continue
    return None


def usage(path):
    s = os.statvfs(path)
    return {"total": s.f_blocks * s.f_frsize, "used": (s.f_blocks - s.f_bfree) * s.f_frsize, "free": s.f_bavail * s.f_frsize}


def health():
    """What the health collector on the server found, with its age so the page can tell when it stopped."""
    d = read_state("health.json", {})
    d["age"] = round(time.time() - d.get("at", 0))
    return d


def hostname():
    return (health().get("machine") or {}).get("host", "")


def health_count():
    d = health()
    levels = [p["level"] for p in d.get("problems", [])]
    return {"bad": levels.count("bad") + (d["age"] > 90), "warn": levels.count("warn")}


def stats():
    mem = {}
    for line in Path("/proc/meminfo").read_text().splitlines():
        k, v = line.split(":")
        mem[k] = int(v.split()[0]) * 1024
    h = health()
    keys = ("name", "online", "temp", "total", "used", "free", "starter")
    drives = [{k: d.get(k) for k in keys} for d in h.get("drives", [])] or [{"name": "System drive", "online": True, "temp": None, **usage(BASE)}]
    return {
        "cpu": state["cpu"], "cpu_temp": temperature(), "first": any(p["key"] == "password" for p in h.get("problems", [])), "cores": os.cpu_count(),
        "mem_total": mem["MemTotal"], "mem_used": mem["MemTotal"] - mem["MemAvailable"],
        "uptime": float(Path("/proc/uptime").read_text().split()[0]),
        "drives": drives, "status": state["status"], "store": state["store"], "installs": installs(), "saved": read_state("saved.json", []), "speed": state["speed"], "health": health_count(), "secure_ports": read_state("trusted-host.json", {}).get("ports", {}),
    }


class Handler(BaseHTTPRequestHandler):
    timeout = 30
    server_version = "REGTechesHome"

    def send(self, code, body, ctype, cache="no-store"):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", cache)
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        if ctype == "image/svg+xml":  # logos come from other projects: pictures only, never scripts
            self.send_header("Content-Security-Policy", "default-src 'none'; style-src 'unsafe-inline'; img-src data:; sandbox")
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def do_GET(self):
        global viewed
        path = unquote(urlparse(self.path).path)
        try:
            if self.path == "/api/stats?visible":
                viewed = time.time()
            if path in ("/api/stats", "/api/config"):
                data = stats() if path == "/api/stats" else {**load_config(), "host": hostname(), "wallpaper": (STATIC / "wallpaper.jpg").is_file(), "trusted": read_state("trusted-host.json", {}).get("name", ""), "secure_ports": read_state("trusted-host.json", {}).get("ports", {})}
                return self.send(200, json.dumps(data).encode(), "application/json")
            if path == "/api/health":
                return self.send(200, json.dumps(health()).encode(), "application/json")
            if path in ("/api/store", "/templates.json"):
                return self.send(200, json.dumps(store_page() if path == "/api/store" else templates()).encode(), "application/json")
            if path == "/api/app":
                q = parse_qs(urlparse(self.path).query).get("id", [""])[0]
                form = app_form(int(q)) if q.isdecimal() and len(q) < 20 else None
                return self.send(200 if form else 404, json.dumps(form).encode(), "application/json")
            f = (STATIC / (path.lstrip("/") or "index.html")).resolve()
            if not f.is_relative_to(STATIC) or not f.is_file():
                return self.send(404, b"Not found", "text/plain")
            ctype = mimetypes.guess_type(f.name)[0] or "application/octet-stream"
            self.send(200, f.read_bytes(), ctype, "no-cache" if f.suffix == ".html" else "max-age=3600")
        except (BrokenPipeError, ConnectionResetError):
            pass
        except Exception as e:  # keep serving, but leave a trace in the log
            print("request failed:", path, repr(e), flush=True)
            self.send(500, b"Server error, see the container log", "text/plain")

    do_HEAD = do_GET

    def own_page(self):
        """True only for requests made by this page itself, so other web sites can't start an install."""
        host = self.headers.get("Host", "")
        name = (urlparse("//" + host).hostname or "").lower()
        trusted = read_state("trusted-host.json", {}).get("name", "")  # the https address that Tailscale passes on to here
        origins = {"http://" + host}
        if trusted and name == trusted:
            origins.add("https://" + host)
        else:
            try:
                ipaddress.ip_address(name)
            except ValueError:
                if name not in {hostname() + x for x in ("", ".lan", ".local", ".home")} or not hostname():
                    return False
        return self.headers.get("Origin", "") in origins and self.headers.get("X-RegNAS") == "install" \
            and self.headers.get("Content-Type", "").split(";")[0] == "application/json"

    def do_POST(self):
        self.close_connection = True
        try:
            size = self.headers.get("Content-Length", "")
            if self.path not in ("/api/install", "/api/speedtest") or not self.own_page():
                return self.send(403, b'{"text": "Not allowed"}', "application/json")
            if self.path == "/api/speedtest":
                test_now.set()
                return self.send(202, b'{"text": "Testing"}', "application/json")
            if not size.isdecimal() or int(size) > 60000:
                return self.send(413, b'{"text": "Too much text"}', "application/json")
            data = json.loads(self.rfile.read(int(size)))
            code, text = request_install(data) if isinstance(data, dict) else (400, "Bad request")
            self.send(code, json.dumps({"text": text}).encode(), "application/json")
        except (BrokenPipeError, ConnectionResetError):
            pass
        except ValueError:
            self.send(400, b'{"text": "Bad request"}', "application/json")
        except OSError as e:
            print("install request failed:", repr(e), flush=True)
            self.send(500, b'{"text": "The server could not take the request."}', "application/json")

    def log_message(self, *args):
        pass


if __name__ == "__main__":
    load_config(), templates()  # stop at once if apps.json or store.json is broken
    threading.Thread(target=cpu_loop, daemon=True).start()
    threading.Thread(target=status_loop, daemon=True).start()
    threading.Thread(target=speed_loop, daemon=True).start()
    print("REGTeches Home running on port 8080", flush=True)
    ThreadingHTTPServer(("", 8080), Handler).serve_forever()
