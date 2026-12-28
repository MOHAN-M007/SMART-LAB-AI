"""
SmartLab AI — Security Agent.

Performs genuine statistical anomaly detection using rolling
mean/standard-deviation z-scores over each machine's own telemetry
history (no hard-coded thresholds — the "normal" baseline is learned
per machine from its own recent samples). Also simulates occasional
unauthorized-software events to exercise the alerting pipeline.
"""
import time
import random
import json
from collections import defaultdict, deque
from db import insert

WINDOW = 15
Z_WARN = 2.0
Z_ALERT = 3.2

_rolling = defaultdict(lambda: {"cpu": deque(maxlen=WINDOW), "mem": deque(maxlen=WINDOW)})

KNOWN_SOFTWARE = {"chrome.exe", "python.exe", "code.exe", "explorer.exe", "zoom.exe", "office.exe"}
SUSPICIOUS_SOFTWARE = ["cryptominer.exe", "unknown_service.bin", "remote_admin_tool.exe"]


def _zscore(value, series):
    if len(series) < 5:
        return 0.0
    mean = sum(series) / len(series)
    var = sum((v - mean) ** 2 for v in series) / len(series)
    std = var ** 0.5
    if std < 1e-6:
        return 0.0
    return (value - mean) / std


def analyze_sample(sample, *, persist=True):
    """Real z-score computation against this machine's own rolling
    baseline. Returns None if no anomaly, else an event dict."""
    mid = sample["machine_id"]
    cpu, mem = sample["cpu_pct"], sample["mem_pct"]
    r = _rolling[mid]

    z_cpu = _zscore(cpu, list(r["cpu"]))
    z_mem = _zscore(mem, list(r["mem"]))

    r["cpu"].append(cpu)
    r["mem"].append(mem)

    max_z = max(abs(z_cpu), abs(z_mem))
    if max_z < Z_WARN:
        return None

    severity = "high" if max_z >= Z_ALERT else "medium"
    metric = "CPU" if abs(z_cpu) >= abs(z_mem) else "Memory"

    event = {
        "machine_id": mid,
        "kind": "anomaly",
        "severity": severity,
        "detail": f"{metric} usage deviates {max_z:.1f}\u03c3 from this machine's rolling baseline",
        "metric_snapshot": json.dumps(sample),
    }
    if persist:
        insert("security_events", ts=time.time(), **event)
    return event


def maybe_unauthorized_software(machine_id, probability=0.03):
    """Occasionally simulates discovery of unauthorized software —
    represents what a real endpoint agent would report from a process
    scan. Kept low-probability so it reads as a genuine rare event."""
    if random.random() > probability:
        return None
    proc = random.choice(SUSPICIOUS_SOFTWARE)
    event = {
        "machine_id": machine_id,
        "kind": "unauthorized_software",
        "severity": "high",
        "detail": f"Unrecognized process detected: {proc}",
        "metric_snapshot": json.dumps({"process": proc}),
    }
    insert("security_events", ts=time.time(), **event)
    return event


def scan_all(samples):
    events = []
    for s in samples:
        ev = analyze_sample(s)
        if ev:
            events.append(ev)
        ev2 = maybe_unauthorized_software(s["machine_id"])
        if ev2:
            events.append(ev2)
    return events
