# Pi Cluster Dashboard

Ultra-lightweight (~22 MB RAM, Python stdlib only) Docker Swarm & Raspberry Pi cluster monitoring and management dashboard with dedicated per-node telemetry sections and zero build steps.

## Features
- **Side-by-Side Per-Node Sections (`pi-manager` & `pi-worker`)**: Displays CPU %, cores, clock speed, temperature, RAM used/total/free, Swap, Disk used/total/available, live Network RX/TX speed & totals, Uptime, Load Average, and per-node CPU history SVG graphs directly inline.
- **Zero-Subprocess Docker Polling**: Reads `/var/run/docker.sock` directly over a Unix domain socket with an 8-second in-memory cache and instant invalidation on control actions, plus non-blocking CPU/network delta sampling.
- **Swarm Management**: Scale services (`-`/`+`), restart, inspect live logs, deploy containers (with ARM64 presets), deploy Compose stacks, pull/prune images, and toggle node `Active` / `Drain`.
- **Password-Free Demo Mode**: Open `index.html` directly in a browser or run `python3 server.py --demo` with simulated cluster telemetry.

## Quick Demo
```bash
python3 -OO server.py --demo
# Open http://localhost:8080/
```

## Live Cluster Setup
1. Run `python3 -OO agent.py` on your worker node (`:8081`).
2. Run `PI_WORKER_URL=http://<WORKER_IP>:8081/ python3 -OO server.py` on your Swarm manager (`:8080`).
