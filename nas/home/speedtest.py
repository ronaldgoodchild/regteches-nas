#!/usr/bin/env python3
"""REGTeches home screen - internet speed test. Author: Ronald Goodchild

Prints one JSON line: ping in ms, download and upload in Mb/s, MB used, server. Uses LibreSpeed's public
servers (no account); when one does not answer or refuses, the next one is tried. Size-capped: at most 130 MB down and 60 MB up on a fast line, less on a slow one.
app.py runs it as its own process, so the home screen stays quick meanwhile. Standard library only.
"""
import fcntl
import http.client
import json
import socket
import struct
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor

SERVERS = [  # the nearest one that answers is used; full list: https://librespeed.org/backend-servers/servers.php
    ("Atlanta", "atl.speedtest.clouvider.net"), ("New York", "nyc.speedtest.clouvider.net"), ("Los Angeles", "la.speedtest.clouvider.net"),
    ("Chicago", "chispeed.sharktech.net"), ("Denver", "denspeed.sharktech.net"), ("Las Vegas", "lasspeed.sharktech.net"),
    ("London", "lon.speedtest.clouvider.net"), ("Amsterdam", "ams.speedtest.clouvider.net"), ("Frankfurt", "fra.speedtest.clouvider.net"),
    ("Helsinki", "www.librespeed.fi"), ("Prague", "speedtest.cesnet.cz"),
]
AGENT = {"User-Agent": "regnas-home"}
STREAMS = 8
SIOCOUTQ = 0x5411  # bytes handed to the system but not yet confirmed by the other side


def ping(host):
    best = None
    for _ in range(6):
        t = time.perf_counter()
        socket.create_connection((host, 443), timeout=4).close()
        ms = (time.perf_counter() - t) * 1000
        best = ms if best is None else min(best, ms)
    return best


def measure(host, worker, limit_bytes, limit_seconds):
    """Run the workers at the same time. Returns [(seconds, bytes so far)]."""
    conns, errors, stop = [], [], threading.Event()
    for _ in range(STREAMS):
        c = http.client.HTTPSConnection(host, timeout=8)
        c.connect()
        conns.append(c)
    done = [0] * STREAMS

    def run(i):
        try:
            worker(conns[i], i, done, stop)
        except (OSError, http.client.HTTPException, ValueError) as e:
            if not stop.is_set():
                errors.append(e)

    threads = [threading.Thread(target=run, args=(i,), daemon=True) for i in range(STREAMS)]
    start = time.perf_counter()
    samples = [(0.0, 0)]
    for t in threads:
        t.start()
    while samples[-1][0] < limit_seconds and samples[-1][1] < limit_bytes and not errors:
        time.sleep(0.02)
        samples.append((time.perf_counter() - start, sum(done)))
    stop.set()
    for c in conns:
        try:
            c.sock.shutdown(socket.SHUT_RDWR)
        except (OSError, AttributeError):
            pass
    for t in threads:
        t.join(2)
    if errors:
        raise errors[0]
    return samples


def download(conn, i, done, stop):
    while not stop.is_set():
        conn.request("GET", "/backend/garbage.php?ckSize=25", headers=AGENT)
        r = conn.getresponse()
        if r.status != 200:
            raise ValueError(f"the test server answered {r.status}")
        while not stop.is_set() and (b := r.read1(131072)):
            done[i] += len(b)


def upload(conn, i, done, stop):
    size, block, total = 4_063_232, bytes(65536), 0  # some servers refuse larger pieces
    while not stop.is_set():
        conn.putrequest("POST", "/backend/empty.php")
        for k, v in {**AGENT, "Content-Type": "application/octet-stream", "Content-Length": str(size)}.items():
            conn.putheader(k, v)
        conn.endheaders()
        for _ in range(size // len(block)):
            if stop.is_set():
                return
            conn.send(block)
            total += len(block)
            waiting = struct.unpack("i", fcntl.ioctl(conn.sock.fileno(), SIOCOUTQ, b"\0" * 4))[0]
            done[i] = max(done[i], total - waiting)
        r = conn.getresponse()
        r.read()
        if r.status != 200:
            raise ValueError(f"the test server answered {r.status}")


def steady(samples, skip):
    """Mb/s after the first part of the data, so the slow start does not count."""
    end = samples[-1]
    start = next(s for s in samples if s[1] >= skip * end[1])
    return (end[1] - start[1]) * 8e-6 / max(end[0] - start[0], 1e-3)


def test(name, host):
    result = {"ping": round(ping(host), 1)}
    s = measure(host, download, 130_000_000, 6)
    result["down"], used = round(steady(s, 0.25), 1), s[-1][1]
    s = measure(host, upload, 60_000_000, 6)
    result["up"] = round(steady(s, 0.25), 1)
    return {**result, "mb": round((used + s[-1][1]) / 1e6), "server": name}


def nearest():
    """The servers in order of how quickly they answer."""
    def look(s):
        try:
            return ping(s[1]), s
        except OSError:
            return None
    with ThreadPoolExecutor(len(SERVERS)) as pool:
        return [s for _, s in sorted(filter(None, pool.map(look, SERVERS)))]


def main():
    for name, host in nearest()[:4]:
        try:
            return print(json.dumps(test(name, host)))
        except (OSError, http.client.HTTPException, ValueError) as e:
            print(f"{name}: {e or type(e).__name__}", file=sys.stderr)
    sys.exit(1)


if __name__ == "__main__":
    main()
