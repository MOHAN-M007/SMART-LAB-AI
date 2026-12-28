"""
SmartLab AI — Monitoring Agent.

Collects real system telemetry from the host this process runs on
(via psutil — genuine CPU/memory/disk/network readings), and simulates
a small fleet of additional lab machines by perturbing real baseline
samples with controlled random walks, so the dashboard can show a
multi-machine lab without needing physical hardware.
"""
import psutil
import os
import re
import subprocess
import time
import random
import threading
from db import insert, upsert_machine

REAL_MACHINE_ID = "LAB-PC-00 (host)"


def network_neighbors():
    """Read IPv4 peers recently observed by Windows on each interface."""
    if os.name != "nt":
        return None
    try:
        table = subprocess.check_output(
            ["arp", "-a"], timeout=2, creationflags=subprocess.CREATE_NO_WINDOW
        ).decode(errors="replace")
    except (OSError, subprocess.SubprocessError):
        return None
    devices = []
    interface = None
    for line in table.splitlines():
        header = re.search(r"(\d+\.\d+\.\d+\.\d+)\s+---", line)
        if header:
            interface = header.group(1)
        fields = line.split()
        if interface and len(fields) == 3 and fields[2].lower() == "dynamic":
            devices.append({"address": fields[0], "interface": interface})
    return devices

SIMULATED_MACHINES = [
    "LAB-PC-01", "LAB-PC-02", "LAB-PC-03", "LAB-PC-04",
    "LAB-PC-05", "LAB-PC-06",
]

# Per-machine random-walk state for simulated fleet
_sim_state = {
    m: {"cpu": random.uniform(10, 30), "mem": random.uniform(30, 55), "disk": random.uniform(40, 70)}
    for m in SIMULATED_MACHINES
}

_lock = threading.Lock()
_last_net = None


def _clamp(v, lo=0.0, hi=100.0):
    return max(lo, min(hi, v))


def read_real_host():
    """Genuine telemetry from the machine running this backend."""
    global _last_net
    cpu = psutil.cpu_percent(interval=0.2)
    mem = psutil.virtual_memory().percent
    disk = psutil.disk_usage("/").percent
    net = psutil.net_io_counters()
    if _last_net is None:
        sent_kb = recv_kb = 0.0
    else:
        sent_kb = max(0.0, (net.bytes_sent - _last_net.bytes_sent) / 1024.0)
        recv_kb = max(0.0, (net.bytes_recv - _last_net.bytes_recv) / 1024.0)
    _last_net = net
    return {
        "machine_id": REAL_MACHINE_ID,
        "cpu_pct": round(cpu, 1),
        "mem_pct": round(mem, 1),
        "disk_pct": round(disk, 1),
        "net_sent_kb": round(sent_kb, 1),
        "net_recv_kb": round(recv_kb, 1),
    }


def step_simulated_machine(machine_id, inject_spike=False):
    """Random-walk simulation for a virtual lab machine, seeded from
    real-world plausible ranges. Optionally injects a sustained spike
    to exercise the Security/Predictive agents."""
    st = _sim_state[machine_id]
    with _lock:
        drift = lambda v, spread: _clamp(v + random.uniform(-spread, spread))
        st["cpu"] = drift(st["cpu"], 6)
        st["mem"] = drift(st["mem"], 3)
        st["disk"] = _clamp(st["disk"] + random.uniform(0, 0.05))  # disk creeps up slowly

        cpu, mem, disk = st["cpu"], st["mem"], st["disk"]

        if inject_spike:
            cpu = _clamp(cpu + random.uniform(35, 55))
            mem = _clamp(mem + random.uniform(20, 35))

    return {
        "machine_id": machine_id,
        "cpu_pct": round(cpu, 1),
        "mem_pct": round(mem, 1),
        "disk_pct": round(disk, 1),
        "net_sent_kb": round(random.uniform(5, 400), 1),
        "net_recv_kb": round(random.uniform(5, 600), 1),
    }


def collect_all(spike_machine=None):
    """One sampling cycle across the whole simulated lab fleet plus the
    real host machine. Returns list of telemetry dicts and persists them."""
    samples = [read_real_host()]
    for m in SIMULATED_MACHINES:
        samples.append(step_simulated_machine(m, inject_spike=(m == spike_machine)))

    ts = time.time()
    for s in samples:
        insert("telemetry", ts=ts, **s)
        upsert_machine(s["machine_id"], s["machine_id"], status="online")

    return samples


def all_machine_ids():
    return [REAL_MACHINE_ID] + SIMULATED_MACHINES
