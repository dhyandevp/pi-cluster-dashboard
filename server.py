#!/usr/bin/env python3
"""Lightweight Raspberry Pi Docker Swarm Dashboard & Management Server."""
import argparse
import http.server
import json
import os
import random
import re
import shutil
import subprocess
import tempfile
import time
import urllib.parse
import urllib.request

SAFE_NAME = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9._:/-]{0,127}$")
SAFE_ENV = re.compile(r"^[a-zA-Z_][a-zA-Z0-9_]{0,63}=[^\r\n\0]{0,512}$")
SAFE_VOL = re.compile(r"^/[a-zA-Z0-9._/-]{1,128}:/[a-zA-Z0-9._/-]{1,128}$")
MAX_BODY = 32768
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DEMO_MODE = False
WORKER_URL = os.environ.get("PI_WORKER_URL", "http://192.168.1.14:8081/")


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
    def cpu_times():
        with open("/proc/stat") as f:
            parts = list(map(int, f.readline().split()[1:8]))
        return sum(parts), parts[3]

    t1, i1 = cpu_times()
    r1, x1 = net_bytes()
    dt = 0.25
    time.sleep(dt)
    t2, i2 = cpu_times()
    r2, x2 = net_bytes()
    cpu_pct = round(100.0 * (1.0 - (i2 - i1) / max(1, t2 - t1)), 1)
    rx_kbps = round((r2 - r1) / dt / 1024, 1)
    tx_kbps = round((x2 - x1) / dt / 1024, 1)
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
        "uptime": uptime, "load_avg": load_avg,
    }


def read_swarm():
    try:
        nodes = subprocess.check_output(
            ["docker", "node", "ls", "--format", "{{.Hostname}}|{{.Status}}|{{.Availability}}|{{.ManagerStatus}}"], timeout=2
        ).decode().strip().splitlines()
        svcs = subprocess.check_output(
            ["docker", "service", "ls", "--format", "{{.Name}}|{{.Mode}}|{{.Replicas}}|{{.Image}}|{{.Ports}}"], timeout=2
        ).decode().strip().splitlines()
        return [n.split("|") for n in nodes], [s.split("|") for s in svcs]
    except Exception:
        return [], []


def read_resources():
    try:
        imgs = subprocess.check_output(["docker", "image", "ls", "--format", "{{.Repository}}:{{.Tag}}|{{.ID}}|{{.Size}}"], timeout=2).decode().strip().splitlines()
        vols = subprocess.check_output(["docker", "volume", "ls", "--format", "{{.Name}}|{{.Driver}}"], timeout=2).decode().strip().splitlines()
        stacks = subprocess.check_output(["docker", "stack", "ls", "--format", "{{.Name}}|{{.Services}}"], timeout=2).decode().strip().splitlines()
        return [i.split("|") for i in imgs if i], [v.split("|") for v in vols if v], [s.split("|") for s in stacks if s]
    except Exception:
        return [], [], []


def demo_payload(node):
    base = 24.0 if node == "pi-manager" else 16.0
    cpu = round(max(2.0, base + random.uniform(-4, 6)), 1)
    mem_used = 0.34 if node == "pi-manager" else 0.31
    return {
        "host": node, "cpu_pct": cpu, "cpu_freq": "1200 MHz" if node == "pi-manager" else "1300 MHz",
        "cpu_count": 4, "temp_c": round(40.0 + random.uniform(-1, 2), 1),
        "mem_pct": round(100 * mem_used / 0.88, 1), "mem_used": mem_used, "mem_total": 0.88, "mem_free": round(0.88 - mem_used, 2),
        "swap_used": 0.0, "swap_total": 2.88, "disk_pct": 10.5, "disk_used": 5.9, "disk_avail": 48.0, "disk_total": 55.9,
        "net_rx_kbps": round(random.uniform(1.2, 8.5), 1), "net_tx_kbps": round(random.uniform(0.8, 5.2), 1),
        "uptime": "1h 12m", "load_avg": "0.42 0.38 0.35",
        "swarm_nodes": [["pi-manager", "Ready", "Active", "Leader"], ["pi-worker", "Ready", "Active", ""]],
        "swarm_services": [["gitea", "replicated", "1/1", "gitea/gitea:latest", "*:3000->3000/tcp"], ["web", "replicated", "2/2", "nginx:alpine", "*:80->80/tcp"]],
        "images": [["gitea/gitea:latest", "img1", "112MB"], ["nginx:alpine", "img2", "24MB"]],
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
            node = qs.get("node", ["pi-manager"])[0]
            if DEMO_MODE:
                return self.send_json(200, demo_payload(node))
            if node == "pi-worker":
                try:
                    data = json.loads(urllib.request.urlopen(WORKER_URL, timeout=2).read().decode())
                except Exception:
                    data = read_local_stats()
            else:
                data = read_local_stats()
            nodes, svcs = read_swarm()
            imgs, vols, stacks = read_resources()
            data.update({"swarm_nodes": nodes, "swarm_services": svcs, "images": imgs, "volumes": vols, "stacks": stacks})
            return self.send_json(200, data)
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
                if not SAFE_NAME.match(node) or avail not in ("active", "drain"):
                    return self.send_json(400, {"error": "Invalid node or availability"})
                res = subprocess.run(["docker", "node", "update", "--availability", avail, "--", node], capture_output=True, text=True, timeout=10)
            elif parsed.path == "/api/stack/deploy":
                name, yaml_body = str(payload.get("name", "")), str(payload.get("yaml", ""))
                with tempfile.NamedTemporaryFile("w", suffix=".yml", delete=False) as tf:
                    tf.write(yaml_body)
                    tmp_path = tf.name
                try:
                    res = subprocess.run(["docker", "stack", "deploy", "-c", tmp_path, "--", name], capture_output=True, text=True, timeout=30)
                finally:
                    os.unlink(tmp_path)
            elif parsed.path == "/api/stack/remove":
                res = subprocess.run(["docker", "stack", "rm", "--", str(payload.get("name", ""))], capture_output=True, text=True, timeout=15)
            elif parsed.path == "/api/image/pull":
                res = subprocess.run(["docker", "pull", "--", str(payload.get("image", ""))], capture_output=True, text=True, timeout=120)
            elif parsed.path == "/api/image/remove":
                res = subprocess.run(["docker", "image", "rm", "--", str(payload.get("id", ""))], capture_output=True, text=True, timeout=15)
            elif parsed.path == "/api/system/prune":
                res = subprocess.run(["docker", "system", "prune", "-f"], capture_output=True, text=True, timeout=30)
            else:
                return self.send_json(404, {"error": "Unknown endpoint"})
            if res.returncode != 0:
                return self.send_json(400, {"error": res.stderr.strip() or res.stdout.strip()})
            return self.send_json(200, {"ok": True})
        except Exception as exc:
            return self.send_json(500, {"error": str(exc)})

    def log_message(self, *a):
        pass


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--demo", action="store_true", help="Run with simulated 2-node cluster data")
    p.add_argument("--port", type=int, default=8080)
    args = p.parse_args()
    DEMO_MODE = args.demo
    http.server.ThreadingHTTPServer(("0.0.0.0", args.port), Handler).serve_forever()
