#!/usr/bin/env python3
"""Lightweight Worker Node Telemetry Agent."""
import http.server
import json
import os
import shutil
import threading
import time

_STAT_LOCK = threading.Lock()
_PREV_SAMPLE = None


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


def read_stats():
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


class Handler(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        body = json.dumps(read_stats()).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *a):
        pass


class AgentServer(http.server.ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True


if __name__ == "__main__":
    threading.stack_size(262144)
    AgentServer(("0.0.0.0", 8081), Handler).serve_forever()
