#!/usr/bin/env python3
"""REGTeches - build catalog.json, the big community app list for the App Store (Ronald Goodchild).

Merges the public Portainer template list of Lissy93 (MIT) and LinuxServer's image list, then cleans them for this server:
removes duplicates, dead or abandoned downloads and apps built from source, moves clashing ports,
points folders at the data drives and labels apps that get full control of the server.
Needs Python 3.11+ and PyYAML. Re-run any time to refresh:  python build_catalog.py
"""
import html
import json
import re
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import zlib
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path

import yaml

BASE = Path(__file__).resolve().parent
ICONS = BASE / "static" / "icons" / "c"
CACHE = Path(sys.argv[sys.argv.index("--cache") + 1]) if "--cache" in sys.argv else None
LISTS = {
    "lissy": "https://raw.githubusercontent.com/Lissy93/portainer-templates/main/templates.json",
}
LSIO = "https://api.linuxserver.io/api/v1/images?include_config=true"
USED_PORTS = {22, 53, 80, 139, 443, 445, 2283, 3000, 8000, 8085, 8090, 9000, 9090, 9443}
MAX_AGE = timedelta(days=3 * 365)
# apps that rent out the connection, mine coins, or would replace what already runs here
SKIP = re.compile(r"honeygain|earnapp|pawns|peer2profit|traffmonetizer|packetstream|repocket|proxyrack|bitping|iproyal|xmrig|\bminer\b|mining|portainer|immich|what'?s up docker", re.I)
CATEGORIES = [
    ("AI", r"\bai\b|llm|machine learning"), ("Games", r"game|minecraft"),
    ("Media", r"music|video|media|book|photo|tv|movie|audio|stream|comic|podcast|gallery"),
    ("Downloads", r"download|torrent|usenet|indexer"), ("Databases", r"database|\bsql|cache|queue|messaging"),
    ("Monitoring", r"monitor|log|metric|analytic|status"), ("Files & Backup", r"file|backup|storage|sync|cloud"),
    ("Network & Security", r"network|vpn|proxy|dns|secur|auth|password|firewall|remote"),
    ("Chat & Social", r"chat|social|messeng|communicat|mail|forum|feed|rss|news"),
    ("Finance", r"financ|money|budget|crypto|invoice|accounting|erp|crm|ecommerce"),
    ("Home", r"home|automation|recipe|iot|health|food|inventory|family|travel"),
    ("Development", r"dev|code|git|ci\b|continuous|programming|build|scm|serverless|paas|api"),
    ("Web & Blogs", r"cms|blog|web|site|wiki"), ("Work", r"productiv|document|office|project|note|task|calendar|pdf|education|knowledge|form|bookmark"),
]
UA = {"User-Agent": "app-catalog-builder"}


def fetch(url, headers=None, method="GET", tries=4):
    for i in range(tries):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers={**UA, **(headers or {})}, method=method), timeout=20) as r:
                return r.status, r.read(3_000_000), r.headers
        except urllib.error.HTTPError as e:
            if e.code == 429 or e.code >= 500:
                try:
                    wait = min(65, int(e.headers.get("Retry-After") or 0)) or 5 * (i + 1)
                except ValueError:
                    wait = 15
                time.sleep(wait)
                continue
            return e.code, b"", e.headers
        except OSError:
            time.sleep(1 + i)
    return 0, b"", {}


def fetch_json(url):
    code, body, _ = fetch(url)
    if code != 200:
        raise SystemExit(f"Could not download {url} ({code}). The old list was left unchanged.")
    return json.loads(body)


def slug(s):
    return re.sub(r"[^a-z0-9]+", "-", s.lower()).strip("-")


def clean(s, n=230):
    s = re.sub(r"<[^>]+>", " ", s or "")
    s = re.sub(r"\[([^\]]+)\]\([^)]*\)", r"\1", s)
    s = " ".join(re.sub(r"\s*Source: https?://\S+", "", s).replace("`", "").split())
    return s if len(s) <= n else s[:n].rsplit(" ", 1)[0].rstrip(".,;") + "..."


def tidy_note(s):
    """Drop list credits and folder steps written for other servers; keep real hints."""
    s = clean(html.unescape(s or ""), 2000)
    if "Technorabilia" in s:
        return ""
    s = re.sub(r"Template created by Pi-Hosted Series|Check our Github page:\s*\S+|(Official )?(Webpage|Website|Docker Documentation|Documentation|Github page)s?:\s*https?://\S+", " ", s, flags=re.I)
    s = clean(s, 400)
    return s if re.search(r"[a-z]{3}", re.sub(r"https?://\S+", "", s)) else ""


def category(cats, title, about):
    for text in (" ".join(cats), f"{title} {about}"):
        for name, pattern in CATEGORIES:
            if re.search(pattern, text.lower()):
                return name
    return "Other"


def parse_image(ref):
    """-> registry, repository, tag"""
    ref = ref.strip().split("@")[0]
    first = ref.split("/")[0]
    reg, rest = (first, ref[len(first) + 1:]) if "/" in ref and ("." in first or ":" in first) else ("docker.io", ref)
    repo, _, tag = rest.partition(":")
    if reg in ("docker.io", "index.docker.io", "registry.hub.docker.com"):
        reg = "docker.io"
        repo = repo if "/" in repo else "library/" + repo
    if reg == "lscr.io":
        reg = "ghcr.io"
    return reg, repo.lower(), tag or "latest"


def repo_key(ref):
    reg, repo, _ = parse_image(ref)
    return repo if repo.startswith("linuxserver/") else f"{reg}/{repo}"


tokens, token_lock = {}, threading.Lock()


def image_state(ref):
    """'ok', 'old' (no update for 3 years), 'gone' or 'unknown'"""
    reg, repo, tag = parse_image(ref)
    if "$" in ref or not re.fullmatch(r"[a-z0-9._/-]+", repo):
        return "unknown"
    if reg == "docker.io":
        ns, name = repo.split("/", 1)
        code, body, _ = fetch(f"https://hub.docker.com/v2/namespaces/{ns}/repositories/{name}/tags/{urllib.parse.quote(tag)}")
        if code != 200:
            return "gone" if code in (401, 403, 404) else "unknown"
        d = json.loads(body)
        arch = {i.get("architecture") for i in d.get("images", [])}
        if arch - {"unknown", "", None} and "amd64" not in arch:
            return "gone"
        when = d.get("last_updated") or d.get("tag_last_pushed")
        return "old" if when and datetime.now(timezone.utc) - datetime.fromisoformat(when.replace("Z", "+00:00")) > MAX_AGE else "ok"
    accept = {"Accept": "application/vnd.oci.image.index.v1+json,application/vnd.docker.distribution.manifest.list.v2+json,application/vnd.oci.image.manifest.v1+json,application/vnd.docker.distribution.manifest.v2+json"}
    url = f"https://{reg}/v2/{repo}/manifests/{tag}"
    code, _, h = fetch(url, accept, "HEAD", 2)
    if code == 401 and "Bearer" in (h.get("WWW-Authenticate") or ""):
        a = dict(re.findall(r'(\w+)="([^"]*)"', h["WWW-Authenticate"]))
        if not a.get("realm", "").startswith("https://"):
            return "unknown"
        c, body, _ = fetch(a["realm"] + "?" + urllib.parse.urlencode({"service": a.get("service", ""), "scope": f"repository:{repo}:pull"}), tries=2)
        if c != 200:
            return "gone" if c in (401, 403, 404) else "unknown"
        j = json.loads(body)
        code, _, _ = fetch(url, {**accept, "Authorization": "Bearer " + (j.get("token") or j.get("access_token") or "")}, "HEAD", 2)
    return "ok" if code == 200 else "gone" if code in (401, 403, 404) else "unknown"


def fill(text, env):
    """Resolve ${VAR}, ${VAR:-default} and $VAR the way compose does."""
    def sub(m):
        name, default = m[1] or m[4], m[3]
        return str(env.get(name) or (default if default is not None else ""))
    return re.sub(r"\$\{(\w+)(:?[-?]([^}]*))?\}|\$(\w+)", sub, text)


def folder(bind, app, container):
    """Map the folders used by the public lists onto this server."""
    low = bind.lower()
    if bind.startswith(("/var/run/", "/etc/localtime", "/etc/timezone", "/proc", "/sys", "/dev", "/run/")):
        return bind
    for word, target in (("download", "Downloads"), ("movie", "Videos"), ("tv", "Videos"), ("video", "Videos"), ("music", "Music"), ("audiobook", "Audiobooks"),
                         ("podcast", "Podcasts"), ("book", "Books"), ("comic", "Books"), ("photo", "Photos"), ("picture", "Photos"), ("media", "Videos")):
        if re.search(rf"(^|/){word}s?(/|$)", low.replace("/portainer/files/appdata", "").replace("/opt/mediadepot/apps", "")):
            return f"/srv/Storage/{target}"
    return f"/opt/stacks/{app}/{slug(container) or 'data'}"


def env_list(items):
    out = []
    for e in items or []:
        if not e.get("name"):
            continue
        n = {k: e[k] for k in ("name", "label", "description", "default", "preset", "select") if k in e}
        if "default" in n:
            n["default"] = str(n["default"]).lower() if isinstance(n["default"], bool) else str(n["default"])
        if "-Xm" in n.get("default", "") and not re.search(r"java|mem|opt", n["name"], re.I):
            n["default"] = ""  # a copy mistake in one of the public lists
        if re.search(r"mail|url|domain|user|pass|key|secret|token|host", n["name"], re.I):
            n.pop("preset", None)  # show it on the form instead of quietly using someone else's value
        if n["name"] in ("PUID", "PGID", "UID", "GID"):
            n["default"] = "1000"
        if n["name"] == "TZ":
            n["default"] = "UTC"
        out.append(n)
    return out


def single(t):
    app = slug(t["title"])
    vols, risky = [], bool(t.get("privileged"))
    for v in t.get("volumes") or []:
        c = v.get("container")
        if not c:
            continue
        b = v.get("bind")
        risky |= "docker.sock" in f"{b}{c}" or b in ("/", "/etc", "/root", "/var", "/home")
        # a plain name makes a named volume, which keeps the permissions the app expects
        vols.append({"container": c, "bind": folder(b, app, c) if b else f"{app}_{slug(c)}", **({"readonly": True} if v.get("readonly") else {})})
    ports = []
    for p in t.get("ports") or []:
        m = re.fullmatch(r"(?:(\d+):)?(\d+)(?:/(tcp|udp))?", str(p).strip())
        if m:
            ports.append([int(m[1] or m[2]), int(m[2]), m[3] or "tcp"])
    if not ports and t.get("network") != "host":
        return None  # nothing to open
    return {"kind": 1, "images": [t["image"]], "ports": ports, "volumes": vols, "env": env_list(t.get("env")), "risky": risky,
            **{k: t[k] for k in ("command", "network", "privileged", "hostname", "interactive", "labels") if t.get(k)}}


def stack(t, files):
    r = t.get("repository") or {}
    text = files.get((r.get("url"), r.get("stackfile")))
    if not text:
        return None
    env = env_list(t.get("env"))
    values = {e["name"]: e.get("default") or next((s["value"] for s in e.get("select", []) if s.get("default")), "") for e in env}
    try:
        doc = yaml.safe_load(text)
        services = {k: v for k, v in doc["services"].items() if isinstance(v, dict)}
    except (yaml.YAMLError, KeyError, TypeError, AttributeError):
        return None
    images, ports, risky = [], [], False
    for s in services.values():
        if s.get("build") or not s.get("image") or s.get("env_file") or s.get("extends"):
            return None  # would need files that are not on this server
        images.append(fill(str(s["image"]), values))
        risky |= bool(s.get("privileged"))
        for v in s.get("volumes") or []:
            src = str(v.get("source", "") if isinstance(v, dict) and v.get("type") == "bind" else "" if isinstance(v, dict) else v.split(":")[0] if ":" in str(v) else "")
            src = fill(src, values)
            if src.startswith((".", "~")):
                return None
            risky |= "docker.sock" in src or src in ("/", "/etc", "/root", "/var", "/home")
        for p in s.get("ports") or []:
            raw = f"{p.get('published', '')}:{p.get('target', '')}" if isinstance(p, dict) else str(p)
            var = re.match(r"^(?:[\d.]+:)?\$\{?(\w+)", raw)
            nums = fill(raw, values).split("/")[0].split(":")
            if len(nums) < 2 or not nums[-2].isdigit():
                if re.fullmatch(r"\d+-\d+", nums[0]) or len(nums) < 2:
                    continue
                return None
            ports.append([int(nums[-2]), int(nums[-1]) if nums[-1].isdigit() else 0, "udp" if raw.endswith("udp") else "tcp", var[1] if var else None])
    if not ports:
        return None
    return {"kind": 3, "images": images, "ports": ports, "env": env, "risky": risky, "repository": {"url": r["url"], "stackfile": r["stackfile"]}}


def lsio_templates(data):
    for i in data["data"]["repositories"]["linuxserver"]:
        c = i.get("config") or {}
        if i.get("deprecated") or not i.get("stable", True) or not c.get("ports"):
            continue
        env = [{"name": n, "label": n, "default": "1000"} for n in ("PUID", "PGID")] + [{"name": "TZ", "label": "TZ"}]
        env += [{"name": e["name"], "label": e["name"], "description": clean(e.get("desc")), "default": e.get("value") or ""} for e in c.get("env_vars") or [] if not e.get("optional") and e.get("name") not in ("PUID", "PGID", "TZ")]
        yield {"type": 1, "title": i["name"].replace("-", " ").title(), "description": i.get("description"), "categories": [i.get("category") or ""], "image": f"lscr.io/linuxserver/{i['name']}:latest",
               "logo": f"https://raw.githubusercontent.com/homarr-labs/dashboard-icons/main/png/{i['name']}.png", "env": env, "privileged": bool(c.get("privileged")),
               "ports": [f"{p['external']}:{p['internal']}" for p in c["ports"] if not p.get("optional")] or [f"{c['ports'][0]['external']}:{c['ports'][0]['internal']}"],
               "volumes": [{"container": v["path"], "bind": v.get("host_path") if v["path"] != "/config" else "/config"} for v in c.get("volumes") or [] if not v.get("optional") or v["path"] == "/config"],
               "url": i.get("project_url")}


def get_icon(app):
    """Save the logo locally so the page does not load pictures from other sites."""
    url = app.pop("logo", None)
    if not url or not url.startswith("https://"):
        return
    code, body, _ = fetch(url, tries=2)
    head = body[:600].lstrip()
    ext = "png" if body.startswith(b"\x89PNG") else "jpg" if body.startswith(b"\xff\xd8") else "gif" if body.startswith(b"GIF8") else "webp" if body[8:12] == b"WEBP" else "ico" if body.startswith(b"\0\0\1\0") else "svg" if head.startswith(b"<") and b"<svg" in body[:3000] else None
    if code == 200 and ext and len(body) < 400_000:
        (ICONS / f"{app['name']}.{ext}").write_bytes(body)
        app["icon"] = f"c/{app['name']}.{ext}"


def main():
    why = Counter()
    if CACHE:
        lists = {k: json.loads((CACHE / f"{k}.json").read_text(encoding="utf-8")) for k in LISTS}
        lsio = json.loads((CACHE / "lsioapi.json").read_text(encoding="utf-8"))
    else:
        lists, lsio = {k: fetch_json(u) for k, u in LISTS.items()}, fetch_json(LSIO)
    found = [t for k in LISTS for t in lists[k]["templates"]] + list(lsio_templates(lsio))
    print("found in all lists:", len(found))

    want = {(t["repository"].get("url"), t["repository"].get("stackfile")) for t in found if t.get("type") == 3 and t.get("repository")}

    def stack_file(key):
        m = re.match(r"https?://github\.com/([^/]+)/([^/#]+?)(?:\.git)?/?$", (key[0] or "").strip())
        if not m or not key[1]:
            return key, None
        code, body, _ = fetch(f"https://raw.githubusercontent.com/{m[1]}/{m[2]}/HEAD/{key[1].lstrip('/')}", tries=2)
        return key, body.decode("utf-8", "replace") if code == 200 else None

    with ThreadPoolExecutor(24) as pool:
        files = dict(pool.map(stack_file, want))

    tested = json.loads((BASE / "store.json").read_text(encoding="utf-8"))
    seen_images = {repo_key(a["image"]) for a in tested}
    seen_names = {slug(a["title"]).replace("-", "") for a in tested}
    apps = []
    for t in found:
        title = clean(t.get("title"), 60)
        about = clean(t.get("description"))
        if not title or t.get("type") not in (1, 3) or t.get("platform") == "windows":
            why["swarm, Windows or unnamed"] += 1
            continue
        if SKIP.search(title) or SKIP.search(str(t.get("image", ""))):
            why["skipped on purpose"] += 1
            continue
        a = single(t) if t["type"] == 1 and t.get("image") else stack(t, files) if t["type"] == 3 else None
        if not a:
            why["no web page, or needs extra files"] += 1
            continue
        key, name = repo_key(a["images"][0]), slug(title).replace("-", "")
        if name in seen_names or (a["kind"] == 1 and key in seen_images):
            why["duplicate"] += 1
            continue
        seen_names.add(name)
        if a["kind"] == 1:
            seen_images.add(key)
        a.update(name=slug(title), title=title, about=about or "No description.", category=category(t.get("categories") or [], title, about), note=tidy_note(t.get("note")), logo=t.get("logo"))
        apps.append(a)
    current = {i["name"] for i in lsio["data"]["repositories"]["linuxserver"] if not i.get("deprecated")}
    retired = [a for a in apps if any((k := repo_key(i)).startswith("linuxserver/") and k.split("/")[1] not in current for i in a["images"])]
    apps = [a for a in apps if a not in retired]
    print("retired by LinuxServer:", len(retired), ", ".join(a["title"] for a in retired)[:300])
    print("after merging:", len(apps), dict(why))

    images = sorted({i for a in apps for i in a["images"]})
    with ThreadPoolExecutor(8) as pool:
        state = dict(zip(images, pool.map(image_state, images)))
    print("downloads checked:", len(images), dict(Counter(state.values())))
    if sum(s == "unknown" for s in state.values()) > len(images) * .15:
        raise SystemExit("Too many downloads could not be checked, try again later. The old list was left unchanged.")
    gone = [a for a in apps if any(state[i] == "gone" for i in a["images"])]
    old = [a for a in apps if a not in gone and state[a["images"][0]] == "old"]
    apps = [a for a in apps if a not in gone and a not in old]
    print(f"removed: {len(gone)} with a missing download, {len(old)} not updated in 3 years")

    # every port on this server can be used once, so move the clashing ones where the app allows it
    taken = USED_PORTS | {a["port"] for a in tested} | {int(p.split(":")[0]) for a in tested for p in a.get("more_ports", [])}
    spare, keep, moved = iter(range(10001, 19999)), [], 0
    for a in sorted(apps, key=lambda a: a["kind"] != 3):
        if a["kind"] == 3 and any(p[0] in USED_PORTS and not p[3] for p in a["ports"]):
            why["fixed port already used here"] += 1
            continue
        for p in a["ports"]:
            if p[0] in taken and (a["kind"] == 1 or p[3]):
                p[0], moved = next(spare), moved + 1
                if a["kind"] == 3:
                    e = next((e for e in a["env"] if e["name"] == p[3]), None)
                    if not e:
                        e = {"name": p[3], "label": p[3]}
                        a["env"].append(e)
                    e.pop("select", None)
                    e["default"] = str(p[0])
            taken.add(p[0])
        keep.append(a)
    print("ports moved:", moved, "| dropped, fixed port already used here:", why["fixed port already used here"])

    names = {a["name"] for a in tested}
    for a in keep:
        base, n = a["name"], 2
        while a["name"] in names:
            a["name"], n = f"{base}-{n}", n + 1
        names.add(a["name"])
    ids = set()
    for a in keep:
        a["id"] = 1000 + zlib.crc32(a["name"].encode()) % 99_000_000  # the same app keeps its number after a refresh
        while a["id"] in ids:
            a["id"] += 1
        ids.add(a["id"])
        a["ports"] = [p[:3] for p in a["ports"]]
    ICONS.mkdir(parents=True, exist_ok=True)
    for f in ICONS.iterdir():
        f.unlink()
    with ThreadPoolExecutor(24) as pool:
        list(pool.map(get_icon, keep))
    keep.sort(key=lambda a: a["title"].lower())
    tmp = BASE / "catalog.tmp"
    tmp.write_text(json.dumps({"built": datetime.now().strftime("%Y-%m-%d"), "apps": keep}, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    tmp.replace(BASE / "catalog.json")
    print("FINAL:", len(keep), "apps |", sum(a["kind"] == 1 for a in keep), "single,", sum(a["kind"] == 3 for a in keep), "multi-part |", sum(a["risky"] for a in keep), "with full control |", sum("icon" in a for a in keep), "icons")
    print(dict(Counter(a["category"] for a in keep).most_common()))


if __name__ == "__main__":
    main()
