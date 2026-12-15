# Pi Cluster Dashboard

Ultra-lightweight (~22 MB RAM) Docker Swarm & Raspberry Pi cluster monitoring and management dashboard built with Python stdlib and zero build steps.

## Features
- **Live Node Telemetry**: CPU %, RAM, Disk, Temperature, CPU Frequency, Swap, Uptime, Load Average, and live Network RX/TX speed (`KB/s`).
- **Swarm Management**: Scale services (`-`/`+`), restart, view live logs, deploy containers (with quick ARM64 templates), deploy Compose stacks, pull/prune images, and toggle node `Active` / `Drain`.
- **Instant Demo Mode**: Open `index.html` directly in a browser or run `python3 server.py --demo` with zero Raspberry Pi hardware required.

## Quick Demo
```bash
python3 server.py --demo
# Open http://localhost:8080/
```

## Live Cluster Setup
1. Run `python3 agent.py` on your worker node (`:8081`).
2. Run `PI_WORKER_URL=http://<WORKER_IP>:8081/ python3 server.py` on your Swarm manager (`:8080`).
