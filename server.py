#!/usr/bin/env python3
"""Lightweight Raspberry Pi Docker Swarm Dashboard & Management Server."""
import argparse
import http.client
import http.server
import json
import os
import random
import re
import shutil
import socket
import subprocess
import tempfile
import threading
import time
import urllib.parse
import urllib.request

SAFE_NAME = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9._:/-]{0,127}$")
MAX_BODY = 32768
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DEMO_MODE = False
WORKER_URL = os.environ.get("PI_WORKER_URL", "http://192.168.1.14:8081/")

_STAT_LOCK = threading.Lock()
_PREV_SAMPLE = None
_DOCKER_LOCK = threading.Lock()
_DOCKER_CACHE = {"ts": 0.0, "data": None}
DOCKER_CACHE_TTL = 8.0


def _read_cpu_raw():
    with open("/proc/stat") as f:
        parts = list(map(int, f.readline().split()[1:8]))
    return sum(parts), parts[3]


def net_bytes():
    rx = tx = 0
    with open("/proc/net/dev") as f:
        for line in f.readlines()[2:]:
            iface, rest = line.split(":", 1)
            iface = iface.strip()
            if iface == "lo" or iface.startswith(("veth", "docker", "br-")):
                continue
            cols = rest.split()
            rx += int(cols[0])
            tx += int(cols[8])
    return rx, tx


def read_local_stats():
    global _PREV_SAMPLE
    with _STAT_LOCK:
        if _PREV_SAMPLE is None:
            t1, i1 = _read_cpu_raw()
            r1, x1 = net_bytes()
            ts1 = time.monotonic()
            time.sleep(0.08)
            _PREV_SAMPLE = (t1, i1, r1, x1, ts1)
        t1, i1, r1, x1, ts1 = _PREV_SAMPLE
        t2, i2 = _read_cpu_raw()
        r2, x2 = net_bytes()
        ts2 = time.monotonic()
        dt = max(0.05, ts2 - ts1)
        _PREV_SAMPLE = (t2, i2, r2, x2, ts2)
    cpu_pct = round(100.0 * (1.0 - (i2 - i1) / max(1, t2 - t1)), 1)
    rx_kbps = round(max(0, r2 - r1) / dt / 1024, 1)
    tx_kbps = round(max(0, x2 - x1) / dt / 1024, 1)
    try:
        freq_mhz = round(int(open("/sys/devices/system/cpu/cpu0/cpufreq/scaling_cur_freq").read().strip()) / 1000)
    except Exception:
        freq_mhz = 1200
    try:
        temp_c = round(int(open("/sys/class/thermal/thermal_zone0/temp").read().strip()) / 1000.0, 1)
    except Exception:
        temp_c = 0.0
    mem = {}
    with open("/proc/meminfo") as f:
        for line in f:
            k, v = line.split(":", 1)
            mem[k] = int(v.strip().split()[0])
    total_gb = round(mem["MemTotal"] / 1048576, 2)
    avail_gb = round(mem["MemAvailable"] / 1048576, 2)
    free_gb = round(mem["MemFree"] / 1048576, 3)
    used_gb = round(total_gb - avail_gb, 2)
    swap_total = round(mem.get("SwapTotal", 0) / 1048576, 2)
    swap_free = round(mem.get("SwapFree", 0) / 1048576, 2)
    swap_used = round(max(0.0, swap_total - swap_free), 2)
    du = shutil.disk_usage("/")
    up_sec = int(float(open("/proc/uptime").read().split()[0]))
    h, m = divmod(up_sec // 60, 60)
    d, h = divmod(h, 24)
    uptime = f"{d}d {h}h {m}m" if d else f"{h}h {m}m"
    load_avg = " ".join(open("/proc/loadavg").read().split()[:3])
    return {
        "host": os.uname().nodename,
        "cpu_pct": cpu_pct, "cpu_freq": f"{freq_mhz} MHz", "cpu_count": os.cpu_count() or 4, "temp_c": temp_c,
        "mem_pct": round(100.0 * used_gb / max(0.01, total_gb), 1), "mem_used": used_gb, "mem_total": total_gb, "mem_free": free_gb,
        "swap_used": swap_used, "swap_total": swap_total,
        "disk_pct": round(100.0 * du.used / max(1, du.total), 1), "disk_used": round(du.used / (1024**3), 1),
        "disk_avail": round(du.free / (1024**3), 1), "disk_total": round(du.total / (1024**3), 1),
        "net_rx_kbps": rx_kbps, "net_tx_kbps": tx_kbps,
        "net_rx_mb": round(r2 / 1048576, 1), "net_tx_mb": round(x2 / 1048576, 1),
        "uptime": uptime, "load_avg": load_avg,
    }


class _UnixConn(http.client.HTTPConnection):
    def __init__(self):
        super().__init__("localhost", timeout=2)

    def connect(self):
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.sock.settimeout(2)
        self.sock.connect("/var/run/docker.sock")


def _docker_get(path):
    c = _UnixConn()
    try:
        c.request("GET", path)
        return json.loads(c.getresponse().read().decode())
    finally:
        c.close()


def _fmt_size(n):
    mb = n / 1048576.0
    return f"{mb / 1024:.2f}GB" if mb >= 1000 else f"{mb:.1f}MB"


def read_docker_inventory(force=False):
    now = time.monotonic()
    with _DOCKER_LOCK:
        if not force and _DOCKER_CACHE["data"] is not None and (now - _DOCKER_CACHE["ts"]) < DOCKER_CACHE_TTL:
            return _DOCKER_CACHE["data"]
    try:
        raw_nodes = _docker_get("/nodes") or []
        raw_svcs = _docker_get("/services?status=true") or []
        raw_imgs = _docker_get("/images/json") or []
        raw_vols = (_docker_get("/volumes") or {}).get("Volumes") or []

        nodes = []
        for n in raw_nodes:
            host = n.get("Description", {}).get("Hostname", "")
            status = (n.get("Status", {}).get("State") or "").capitalize()
            avail = (n.get("Spec", {}).get("Availability") or "").capitalize()
            mgr = n.get("ManagerStatus") or {}
            role = "Leader" if mgr.get("Leader") else ("Reachable" if mgr else "")
            nodes.append([host, status, avail, role])
        nodes.sort(key=lambda x: (0 if x[3] == "Leader" else 1, x[0]))

        svcs, stack_counts = [], {}
        for s in raw_svcs:
            spec = s.get("Spec", {})
            name = spec.get("Name", "")
            stk = (spec.get("Labels") or {}).get("com.docker.stack.namespace")
            if stk:
                stack_counts[stk] = stack_counts.get(stk, 0) + 1
            mode = "global" if "Global" in (spec.get("Mode") or {}) else "replicated"
            st = s.get("ServiceStatus") or {}
            rep = f"{st.get('RunningTasks', 0)}/{st.get('DesiredTasks', 0)}"
            img = (spec.get("TaskTemplate", {}).get("ContainerSpec", {}).get("Image") or "").split("@", 1)[0]
            ports = ",".join(
                f"*:{p['PublishedPort']}->{p['TargetPort']}/{p.get('Protocol', 'tcp')}"
                for p in (s.get("Endpoint", {}).get("Ports") or [])
                if p.get("PublishedPort")
            )
            svcs.append([name, mode, rep, img, ports])
        svcs.sort(key=lambda x: x[0])

        imgs = []
        for im in raw_imgs:
            tags = im.get("RepoTags") or ["<none>:<none>"]
            sid = (im.get("Id") or "").split(":", 1)[-1][:12]
            sz = _fmt_size(int(im.get("Size", 0)))
            for t in tags:
                imgs.append([t, sid, sz])
        vols = [[v.get("Name", ""), v.get("Driver", "local")] for v in raw_vols]
        stacks = [[k, str(v)] for k, v in sorted(stack_counts.items())]
        data = {"swarm_nodes": nodes, "swarm_services": svcs, "images": imgs, "volumes": vols, "stacks": stacks}
        with _DOCKER_LOCK:
            _DOCKER_CACHE["data"] = data
            _DOCKER_CACHE["ts"] = time.monotonic()
        return data
    except Exception:
        with _DOCKER_LOCK:
            if _DOCKER_CACHE["data"] is not None:
                return _DOCKER_CACHE["data"]
        return {"swarm_nodes": [], "swarm_services": [], "images": [], "volumes": [], "stacks": []}


def demo_node(node):
    base = 1.2 if node == "pi-manager" else 0.8
    cpu = round(max(0.2, base + random.uniform(-0.6, 1.8)), 1)
    mem_used = 0.28 if node == "pi-manager" else 0.33
    return {
        "host": node, "cpu_pct": cpu, "cpu_freq": "1200 MHz" if node == "pi-manager" else "1300 MHz",
        "cpu_count": 4, "temp_c": round((38.1 if node == "pi-manager" else 37.6) + random.uniform(-0.6, 1.0), 1),
        "mem_pct": round(100 * mem_used / 0.93, 1), "mem_used": mem_used, "mem_total": 0.93, "mem_free": round(0.93 - mem_used, 3),
        "swap_used": 0.0, "swap_total": 2.93, "disk_pct": 9.8 if node == "pi-manager" else 13.4,
        "disk_used": 5.5 if node == "pi-manager" else 7.5, "disk_avail": 48.1 if node == "pi-manager" else 46.1, "disk_total": 55.9,
        "net_rx_kbps": round(random.uniform(0.2, 2.7), 1), "net_tx_kbps": round(random.uniform(0.1, 1.2), 1),
        "net_rx_mb": 8.0 if node == "pi-manager" else 68.2, "net_tx_mb": 24.1 if node == "pi-manager" else 4.9,
        "uptime": "1h 16m" if node == "pi-manager" else "0h 55m", "load_avg": "0.18 0.24 0.22" if node == "pi-manager" else "0.12 0.16 0.18",
    }


def demo_inventory():
    return {
        "swarm_nodes": [["pi-manager", "Ready", "Active", "Leader"], ["pi-worker", "Ready", "Active", ""]],
        "swarm_services": [["gitea", "replicated", "1/1", "gitea/gitea:latest", "*:3000->3000/tcp"], ["web", "replicated", "2/2", "nginx:alpine", "*:80->80/tcp"]],
        "images": [["gitea/gitea:latest", "img1", "112.0MB"], ["nginx:alpine", "img2", "24.0MB"]],
        "volumes": [["gitea_data", "local"]], "stacks": [["core", "2"]],
    }


class Handler(http.server.BaseHTTPRequestHandler):
    def send_json(self, code, obj):
        body = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        parsed = urllib.parse.urlparse(self.path)
        if parsed.path in ("/", "/index.html"):
            with open(os.path.join(BASE_DIR, "index.html"), "rb") as f:
                body = f.read()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.end_headers()
            return self.wfile.write(body)
        if parsed.path == "/api/stats":
            qs = urllib.parse.parse_qs(parsed.query)
            node = qs.get("node", ["all"])[0]
            if DEMO_MODE:
                inv = demo_inventory()
                if node in ("pi-manager", "pi-worker"):
                    out = demo_node(node)
                else:
                    out = {"manager": demo_node("pi-manager"), "worker": demo_node("pi-worker")}
                out.update(inv)
                return self.send_json(200, out)
            inv = read_docker_inventory()
            if node == "pi-worker":
                try:
                    data = json.loads(urllib.request.urlopen(WORKER_URL, timeout=2).read().decode())
                except Exception:
                    return self.send_json(503, {"error": "Worker agent unavailable"})
                data.update(inv)
                return self.send_json(200, data)
            if node == "pi-manager":
                data = read_local_stats()
                data.update(inv)
                return self.send_json(200, data)
            mgr = read_local_stats()
            try:
                wrk = json.loads(urllib.request.urlopen(WORKER_URL, timeout=2).read().decode())
            except Exception:
                wrk = None
            out = {"manager": mgr, "worker": wrk}
            out.update(inv)
            return self.send_json(200, out)
        if parsed.path == "/api/logs":
            qs = urllib.parse.parse_qs(parsed.query)
            svc = qs.get("service", [""])[0]
            if not SAFE_NAME.match(svc):
                return self.send_json(400, {"error": "Invalid service name"})
            if DEMO_MODE:
                return self.send_json(200, {"service": svc, "logs": f"[demo] {svc} healthy"})
            res = subprocess.run(["docker", "service", "logs", "--tail", "80", "--timestamps", "--", svc], capture_output=True, text=True, timeout=5)
            return self.send_json(200, {"service": svc, "logs": (res.stdout + res.stderr).strip() or "(no logs)"})
        self.send_json(404, {"error": "Not found"})

    def do_POST(self):
        parsed = urllib.parse.urlparse(self.path)
        length = int(self.headers.get("Content-Length", "0"))
        if length <= 0 or length > MAX_BODY:
            return self.send_json(413, {"error": "Invalid body size"})
        payload = json.loads(self.rfile.read(length).decode() or "{}")
        if DEMO_MODE:
            return self.send_json(200, {"ok": True, "demo": True})
        try:
            if parsed.path == "/api/service/scale":
                name, replicas = str(payload.get("name", "")), int(payload.get("replicas", 1))
                if not SAFE_NAME.match(name) or not (0 <= replicas <= 10):
                    return self.send_json(400, {"error": "Invalid name or replicas"})
                res = subprocess.run(["docker", "service", "scale", "--", f"{name}={replicas}"], capture_output=True, text=True, timeout=15)
            elif parsed.path == "/api/service/restart":
                name = str(payload.get("name", ""))
                if not SAFE_NAME.match(name):
                    return self.send_json(400, {"error": "Invalid service name"})
                res = subprocess.run(["docker", "service", "update", "--force", "--detach", "--", name], capture_output=True, text=True, timeout=10)
            elif parsed.path == "/api/service/remove":
                name = str(payload.get("name", ""))
                if not SAFE_NAME.match(name):
                    return self.send_json(400, {"error": "Invalid service name"})
                res = subprocess.run(["docker", "service", "rm", "--", name], capture_output=True, text=True, timeout=10)
            elif parsed.path == "/api/service/deploy":
                name, image = str(payload.get("name", "")), str(payload.get("image", ""))
                port = str(payload.get("port", "")).strip()
                replicas, memory = int(payload.get("replicas", 1)), int(payload.get("memory", 64))
                if not SAFE_NAME.match(name) or not SAFE_NAME.match(image):
                    return self.send_json(400, {"error": "Invalid name or image"})
                cmd = ["docker", "service", "create", "--detach", "--name", name, "--replicas", str(replicas), "--limit-memory", f"{memory}M", "--restart-condition", "any"]
                if port:
                    hp, cp = (port.split(":", 1) + [port])[:2] if ":" in port else (port, port)
                    cmd.extend(["-p", f"{int(hp)}:{int(cp)}"])
                cmd.extend(["--", image])
                res = subprocess.run(cmd, capture_output=True, text=True, timeout=15)
            elif parsed.path == "/api/node/availability":
                node, avail = str(payload.get("node", "")), str(payload.get("availability", ""))
                if not SAFE_NAME.match(node) or avail not in ("active", "pause", "drain"):
                    return self.send_json(400, {"error": "Invalid node or availability"})
                res = subprocess.run(["docker", "node", "update", "--availability", avail, "--", node], capture_output=True, text=True, timeout=10)
            elif parsed.path == "/api/stack/deploy":
                name, yaml_body = str(payload.get("name", "")), str(payload.get("yaml", ""))
                if not SAFE_NAME.match(name) or not yaml_body.strip():
                    return self.send_json(400, {"error": "Invalid stack name or YAML"})
                with tempfile.NamedTemporaryFile("w", suffix=".yml", delete=False) as tf:
                    tf.write(yaml_body)
                    tmp_path = tf.name
                try:
                    res = subprocess.run(["docker", "stack", "deploy", "-c", tmp_path, "--", name], capture_output=True, text=True, timeout=30)
                finally:
                    os.unlink(tmp_path)
            elif parsed.path == "/api/stack/remove":
                name = str(payload.get("name", ""))
                if not SAFE_NAME.match(name):
                    return self.send_json(400, {"error": "Invalid stack name"})
                res = subprocess.run(["docker", "stack", "rm", "--", name], capture_output=True, text=True, timeout=15)
            elif parsed.path == "/api/image/pull":
                image = str(payload.get("image", ""))
                if not SAFE_NAME.match(image):
                    return self.send_json(400, {"error": "Invalid image name"})
                res = subprocess.run(["docker", "pull", "--", image], capture_output=True, text=True, timeout=120)
            elif parsed.path == "/api/image/remove":
                img_id = str(payload.get("id", ""))
                if not SAFE_NAME.match(img_id):
                    return self.send_json(400, {"error": "Invalid image ID"})
                res = subprocess.run(["docker", "image", "rm", "--", img_id], capture_output=True, text=True, timeout=15)
            elif parsed.path == "/api/system/prune":
                res = subprocess.run(["docker", "system", "prune", "-f"], capture_output=True, text=True, timeout=30)
            else:
                return self.send_json(404, {"error": "Unknown endpoint"})
            with _DOCKER_LOCK:
                _DOCKER_CACHE["ts"] = 0.0
            if res.returncode != 0:
                return self.send_json(400, {"error": res.stderr.strip() or res.stdout.strip()})
            return self.send_json(200, {"ok": True})
        except Exception as exc:
            return self.send_json(500, {"error": str(exc)})

    def log_message(self, *a):
        pass


class Server(http.server.ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True


if __name__ == "__main__":
    threading.stack_size(262144)
    p = argparse.ArgumentParser()
    p.add_argument("--demo", action="store_true", help="Run with simulated 2-node cluster data")
    p.add_argument("--port", type=int, default=8080)
    args = p.parse_args()
    DEMO_MODE = args.demo
    Server(("0.0.0.0", args.port), Handler).serve_forever()
