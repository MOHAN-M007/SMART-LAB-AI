"""Run this script on each lab computer. It sends metrics to the SmartLab server."""
import os, time, socket, platform, uuid, re, getpass
import hashlib
import json
from pathlib import Path
import requests
import psutil
from software import SoftwareWorker

software_worker = SoftwareWorker()

_VIRTUAL_ADAPTERS = ("loopback", "virtual", "vbox", "vmware", "hyper-v", "vethernet",
                     "wsl", "bluetooth", "tap", "tun", "docker", "npcap", "teredo", "isatap")
_VIRTUAL_OUIS = ("0A-00-27-", "08-00-27-", "00-05-69-", "00-0C-29-", "00-50-56-", "00-15-5D-")


def get_os_username():
    try:
        user = (getpass.getuser() or "").strip()
        if user:
            return user[:100]
    except Exception:
        pass
    user = (os.environ.get("USERNAME") or os.environ.get("USER") or "").strip()
    return user[:100] if user else None


def normalize_hardware_id(value):
    if not isinstance(value, str):
        return None
    cleaned = value.strip().lower()
    if re.fullmatch(r"[0-9a-f]{64}", cleaned):
        return cleaned
    return None


def get_hardware_id():
    if os.name == "nt":
        try:
            import winreg
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Cryptography") as key:
                guid, _ = winreg.QueryValueEx(key, "MachineGuid")
                if isinstance(guid, str) and guid.strip():
                    return hashlib.sha256(("smartlab:" + guid.strip().lower()).encode("utf-8")).hexdigest()
        except OSError:
            pass
    return None


def normalize_mac(value):
    if not isinstance(value, str):
        return None
    mac = value.strip().replace(":", "-").upper()
    if not re.fullmatch(r"(?:[0-9A-F]{2}-){5}[0-9A-F]{2}", mac):
        return None
    if mac in ("00-00-00-00-00-00", "FF-FF-FF-FF-FF-FF") or int(mac[:2], 16) & 1:
        return None
    return mac


def get_mac_address():
    try:
        addrs = psutil.net_if_addrs()
        stats = psutil.net_if_stats()
        candidates = []
        for name, items in addrs.items():
            low = name.lower()
            if any(skip in low for skip in _VIRTUAL_ADAPTERS):
                continue
            mac = None
            has_ipv4 = False
            for item in items:
                family = getattr(item, "family", None)
                if family == getattr(psutil, "AF_LINK", -1):
                    mac = normalize_mac(item.address)
                elif family == socket.AF_INET and item.address and not item.address.startswith(("127.", "169.254.")):
                    has_ipv4 = True
            if not mac:
                continue
            is_virtual_oui = mac.startswith(_VIRTUAL_OUIS)
            is_random_mac = bool(int(mac[:2], 16) & 2)
            is_up = bool(stats.get(name) and stats[name].isup)
            # Prefer physical, globally-administered, active IPv4 interfaces deterministically.
            candidates.append((is_virtual_oui, is_random_mac, not (is_up and has_ipv4), not is_up, not has_ipv4, low, mac))
        if candidates:
            candidates.sort()
            return candidates[0][6]
    except (OSError, AttributeError):
        pass
    node = uuid.getnode()
    if not (node & 0x010000000000):
        return normalize_mac(f"{node:012X}")
    return None

SERVER_URL = os.getenv("SMARTLAB_SERVER", "http://127.0.0.1:5000")
AGENT_API_KEY = os.getenv("AGENT_API_KEY")
DEVICE_ID = os.getenv("DEVICE_ID", str(uuid.getnode()))
INTERVAL_SECONDS = int(os.getenv("INTERVAL_SECONDS", "5"))

# Only these built-in telemetry profiles can be installed.
PROFILES = {
    "baseline-lab-config-v2.4": {"network": True, "disk_io": True, "temperature": True},
    "low-overhead": {"network": True, "disk_io": False, "temperature": False},
}
BASELINE = "baseline-lab-config-v2.4"
CONFIG = Path(__file__).with_name("smartlab-profile.json")
_previous = None


def digest(settings):
    raw = json.dumps(settings, sort_keys=True, separators=(",", ":")).encode()
    return "sha256:" + hashlib.sha256(raw).hexdigest()


def settings():
    if not CONFIG.exists():
        return PROFILES[BASELINE]
    try:
        config = json.loads(CONFIG.read_text())
        if isinstance(config, dict) and set(config) == set(PROFILES[BASELINE]):
            if all(isinstance(v, bool) for v in config.values()):
                return config
    except (ValueError, OSError):
        pass
    return {}


def install(job):
    # Keep retries idempotent. The server verifies the hash on the next heartbeat.
    profile = PROFILES[job["package"]]
    if settings() == profile:
        return
    previous = CONFIG.read_bytes() if CONFIG.exists() else None
    tmp = CONFIG.with_suffix(".tmp")
    tmp.write_text(json.dumps(profile))
    tmp.replace(CONFIG)
    try:
        if settings() != profile or not psutil.virtual_memory().total:
            raise RuntimeError("Profile health check failed")
        if profile["disk_io"] and psutil.disk_io_counters() is None:
            raise RuntimeError("Disk counters unavailable")
    except Exception:
        if previous is None:
            CONFIG.unlink(missing_ok=True)
        else:
            tmp.write_bytes(previous)
            tmp.replace(CONFIG)
        raise


def read_temperature():
    # Temperature sensors are not exposed on every Windows/Linux machine.
    try:
        values = psutil.sensors_temperatures(fahrenheit=False)
        for entries in values.values():
            for entry in entries:
                if entry.current is not None:
                    return round(float(entry.current), 1)
    except (AttributeError, OSError):
        pass
    return None

def collect_metrics():
    global _previous
    config = settings()
    io = psutil.disk_io_counters() if config.get("disk_io") else None
    network = psutil.net_io_counters() if config.get("network") else None
    counters = (time.monotonic(), io.read_bytes + io.write_bytes if io else None,
                network.bytes_sent + network.bytes_recv if network else None)
    rates = [None, None]
    if _previous:
        elapsed = max(0.001, counters[0] - _previous[0])
        for index in (1, 2):
            if counters[index] is not None and _previous[index] is not None:
                rates[index-1] = round(max(0, counters[index] - _previous[index]) / elapsed / 1024, 1)
    _previous = counters
    disk = psutil.disk_usage(os.path.abspath(os.sep))
    return {
        "device_id": DEVICE_ID,
        "mac_address": get_mac_address(),
        "hardware_id": get_hardware_id(),
        "os_user": get_os_username(),
        "computer_name": socket.gethostname(),
        "os_name": f"{platform.system()} {platform.release()}",
        "cpu_percent": psutil.cpu_percent(interval=1),
        "ram_percent": psutil.virtual_memory().percent,
        "disk_percent": disk.percent,
        "temperature_c": read_temperature() if config.get("temperature") else None,
        "uptime": int(time.time() - psutil.boot_time()),
        "disk_kbps": rates[0], "network_kbps": rates[1],
        "config": config, "configHash": digest(config),
        "update_status": "Not checked by starter agent"
    }

def main():
    if not AGENT_API_KEY:
        raise SystemExit("Set AGENT_API_KEY before starting the agent.")
    print(f"SmartLab AI agent running for {socket.gethostname()}")
    while True:
        started = time.monotonic()
        try:
            response = requests.post(
                f"{SERVER_URL.rstrip('/')}/api/heartbeat",
                json=dict(collect_metrics(), software=software_worker.poll()),
                headers={"X-Agent-Key": AGENT_API_KEY},
                timeout=10
            )
            response.raise_for_status()
            software_worker.accept(response.json().get("software", {}))
            job = response.json().get("job")
            if job:
                install(job)
            print("Metrics sent:", response.status_code)
        except (OSError, ValueError, RuntimeError, KeyError) as exc:
            print("SmartLab report or profile update failed:", exc)
        time.sleep(max(1, INTERVAL_SECONDS - (time.monotonic() - started)))

if __name__ == "__main__":
    main()
