# Pi Cluster Dashboard

Ultra-lightweight (~23 MB dashboard / ~24 MB worker agent, Python stdlib only) Docker Swarm & Raspberry Pi cluster monitoring and management dashboard with Rose Pink UI, visual hardware telemetry gauges, and zero build steps.

## Features
- **Cluster Totals & Per-Node Cards (`pi-manager` & `pi-worker`)**: Displays nodes online, CPU cores & 4-core meters, clock speed, Memory semicircle gauges, Disk liquid cylinders, Temperature thermometers (`0-85 C`), Load average grouped bar charts (`1m`, `5m`, `15m`), live Network RX/TX speed & totals, Uptime, Swap, and clickable Published service links.
- **Ultra-Low-RAM & Low-CPU Engineering**: Reads `/var/run/docker.sock` directly over a Unix domain socket with an 8-second in-memory cache, instant invalidation on control actions, `PYTHONMALLOC=malloc`, 256 KB Python thread stacks (`threading.stack_size(262144)`), non-blocking CPU/network delta sampling, and pause-on-hidden polling (`0.5%` / `0.0%` idle CPU on Pi 3B nodes).
- **Swarm Management (`Containers`, `Stacks`, `Storage`)**: Deploy containers (with ARM64 presets), scale replicas (`-`/`+`), restart, inspect live service logs, deploy/remove Compose stacks, pull/remove images, prune unused storage, and toggle node availability (`Active` / `Pause` / `Drain`).
- **Password-Free Demo Mode**: Open `index.html` directly in a browser or run `python3 -OO server.py --demo` with simulated cluster telemetry matching real optimized Pi 3B metrics.

## Quick Demo
```bash
python3 -OO server.py --demo
# Open http://localhost:8080/
```

## Live Cluster Setup
1. Run `PYTHONMALLOC=malloc python3 -OO agent.py` on your worker node (`:8081`).
2. Run `PYTHONMALLOC=malloc PI_WORKER_URL=http://<WORKER_IP>:8081/ python3 -OO server.py` on your Swarm manager (`:8080`).
