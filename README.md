# Pi Cluster Dashboard

Lightweight, production-conscious two-node Raspberry Pi Docker Swarm cluster and Rose Pink responsive CSS Grid management dashboard, engineered specifically for 1 GB ARM64 hardware (`Python stdlib` only, zero external runtime dependencies, zero build step).

## Cluster Architecture & Hardware

| Node | Role | LAN IP | Architecture / CPU | RAM / Swap | Storage (`/`)|
| :--- | :--- | :--- | :--- | :--- | :--- |
| `pi-manager` | Docker Swarm Leader & Web UI (`:8080`) | `192.168.1.15` | ARM64 4-core Pi 3 (`1200 MHz` max) | `954 MiB` + `954 MiB zram0` + `2 GiB` swap | `56 GB` (`11%` used) |
| `pi-worker` | Docker Swarm Worker & Gitea (`:3000`) | `192.168.1.14` | ARM64 4-core Pi 3 (`1300 MHz` OC) | `954 MiB` + `954 MiB zram0` + `2 GiB` swap | `56 GB` (`14%` used) |

### Running Services

| Service | Host / Runtime | Port | Notes |
| :--- | :--- | :--- | :--- |
| **Pi Cluster Dashboard** (`pi-stats.service`) | `pi-manager` (`python3 -OO`) | `8080` | Auth gate, CSRF protection, Docker Unix socket monitor & Swarm control UI |
| **Worker Stats Agent** (`pi-stats-agent.service`) | `pi-worker` (`python3 -OO`) | `8081` | Lightweight host telemetry endpoint restricted to `pi-manager` |
| **Web Demo** (`web`) | Swarm `replicated 2/2` (`nginx:alpine`) | `80` | High-efficiency static Nginx service across Swarm routing mesh |
| **Private Git Host** (`gitea`) | Swarm `replicated 1/1` (`gitea/gitea:latest`) | `3000` | SQLite3 persistence (`/opt/gitea`), registration/SSH/Actions/Packages disabled |

## Dashboard Features

- **Responsive CSS Grid Layout**: Viewport-adaptive grid rows (`.grid-nodes`, `.grid-4`, `.grid-3`, `.grid-bottom`, `.grid-storage`) with generous breathing room and tablet/mobile breakpoints.
- **Cluster Totals & Per-Node Telemetry**: Live/paused polling of nodes online, CPU cores & per-node averages, clock speeds, Memory semicircle gauges, Disk liquid cylinders, `0–85 °C` Temperature thermometers, `1m/5m/15m` Load average grouped bars, live Network RX/TX rates & totals, Uptime, Swap, and clickable Published service links.
- **Swarm Control Plane (`Containers`, `Stacks`, `Storage`)**: Deploy ARM64 containers (with presets for Gitea, Uptime Kuma, AdGuard Home, Vaultwarden, Mosquitto), scale replicas, restart/remove services, view recent service logs, deploy/remove Compose stacks, pull/remove images, prune unused containers, and update node availability (`Active` / `Pause` / `Drain`).
- **Low-Overhead Design**: Queries `/var/run/docker.sock` with an 8-second in-memory cache (`_DOCKER_CACHE`) invalidated on control actions, `256 KB` Python thread stacks (`threading.stack_size(262144)`), non-blocking CPU/net deltas, and `PYTHONMALLOC=malloc`.
- **Password-Free Demo Mode**: Open `index.html` directly in a browser or run `--demo` for simulated 2-node cluster metrics.

## Quick Demo (Local PC)

```bash
python3 -OO server.py --demo
# Open http://localhost:8080/
```

Or open `index.html` directly in any browser (`file://`) for standalone offline demo mode.

## Live Cluster Setup

1. Run the telemetry agent on your worker node (`:8081`):
   ```bash
   PYTHONMALLOC=malloc python3 -OO agent.py
   ```
2. Run the dashboard & Swarm controller on your manager node (`:8080`):
   ```bash
   PYTHONMALLOC=malloc PI_WORKER_URL=http://<WORKER_IP>:8081/ python3 -OO server.py
   ```

## Security & Firewall Configuration

- **LAN-Only UFW Rules**:
  - `22/tcp`: Rate-limited (`LIMIT`) from `192.168.1.0/24` (`PermitRootLogin no`, Ed25519 key + password fallback).
  - `80/tcp`, `8080/tcp` (`pi-manager`), `3000/tcp`: Allowed from `192.168.1.0/24` only.
  - `8081/tcp` (`pi-worker` stats) and Swarm ports `2377/tcp`, `7946/tcp+udp`, `4789/udp`: Allowed exclusively between `pi-manager` and `pi-worker`.
- **No Exposed Docker TCP Socket**: All Docker commands execute locally over `/var/run/docker.sock` with regex input validation (`SAFE_NAME`) and `--` argument separators.

## Performance Optimizations Applied

- **Boot & Firmware (`/boot/firmware/config.txt`)**: `gpu_mem=16`, `dtparam=audio=off`, `dtoverlay=disable-wifi`, `dtoverlay=disable-bt`, `camera_auto_detect=0`, `display_auto_detect=0`, `max_framebuffers=0` (plus `arm_freq=1300`, `core_freq=450`, `over_voltage=2` on `pi-worker`).
- **Memory & Swap**: `zram0` (`954 MiB`, priority `100`) ahead of disk `/swapfile` (`2 GiB`, priority `-2`), `vm.swappiness=100`, `vm.page-cluster=0`, `vm.vfs_cache_pressure=150`, `vm.dirty_ratio=5`, `vm.dirty_background_ratio=2`, `vm.min_free_kbytes=24576`. Kernel memory cgroups remain disabled on Pi OS to avoid ~12–15 MiB kernel slab overhead; Go runtime limits (`GOGC` + `GOMEMLIMIT`) constrain `dockerd`, `containerd`, and `gitea`.
- **Network & Storage**: `tcp_congestion_control=bbr` (`fq` qdisc), `tcp_fastopen=3`, `tcp_tw_reuse=1`, `noatime` root mount, `Storage=volatile` (`RuntimeMaxUse=8M`) journald, and Docker `json-file` log rotation (`10m` × `3`).

## Known Limitations

- **Independent Node Memory**: Two 1 GB Raspberry Pis do not combine into 2 GB of shared RAM; each container executes inside a single node's RAM budget.
- **No Manager Quorum HA**: A two-node Swarm has a single manager (`pi-manager`); if `pi-manager` is offline, container scheduling/control is paused until it recovers.
- **ARM64 Images Only**: Deployed images must provide `linux/arm64` manifests.
- **Power Supply Sensitivity (`pi-manager`)**: If `vcgencmd get_throttled` reports `0x50005` (`Undervoltage detected!`), firmware drops hardware ARM clocks from `1200 MHz` to `600 MHz` to protect stability. Use a dedicated 5V/2.5A+ Raspberry Pi PSU with a short, thick USB power cable on `pi-manager`.

## Maintenance & Recovery Commands

```bash
# Check Swarm cluster & running services (run on pi-manager)
docker node ls
docker service ls
docker service ps gitea web

# Restart dashboard or worker stats services
sudo systemctl restart pi-stats        # on pi-manager
sudo systemctl restart pi-stats-agent  # on pi-worker

# Inspect hardware clocks, temperature, throttling & RAM
vcgencmd measure_clock arm
vcgencmd measure_temp
vcgencmd get_throttled
free -m

# Safe cleanup without removing running app data
docker container prune -f
docker image prune -f
sudo apt-get clean
sudo journalctl --vacuum-size=8M
```
