"""Read local software health and install only packages in the fixed lab catalog."""
import json
import os
import re
import shutil
import subprocess
import threading
import time
from pathlib import Path

# Display name, Windows package ID, Windows registration name, Debian package.
CATALOG = {
    "chrome": ("Google Chrome", "Google.Chrome", r"Google Chrome", "google-chrome-stable"),
    "firefox": ("Mozilla Firefox", "Mozilla.Firefox", r"Mozilla Firefox", "firefox"),
    "code": ("Visual Studio Code", "Microsoft.VisualStudioCode", r"(Microsoft )?Visual Studio Code", "code"),
    "git": ("Git", "Git.Git", r"Git(?=$| \d)", "git"),
    "python": ("Python 3", "Python.Python.3.12", r"Python 3\.\d+(\.\d+)?( \((32|64)-bit\))?$", "python3"),
    "vlc": ("VLC media player", "VideoLAN.VLC", r"VLC media player", "vlc"),
    "7zip": ("7-Zip", "7zip.7zip", r"7-Zip", "7zip"),
    "notepad": ("Notepad++", "Notepad++.Notepad++", r"Notepad\+\+", None),
    "libreoffice": ("LibreOffice", "TheDocumentFoundation.LibreOffice", r"LibreOffice", "libreoffice"),
    "gimp": ("GIMP", "GIMP.GIMP", r"GIMP", "gimp"),
}


def run(args, timeout=45):
    return subprocess.run(args, capture_output=True, text=True, errors="replace",
                          timeout=timeout, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))


def powershell(script):
    executable = Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"
    result = run([str(executable), "-NoProfile", "-NonInteractive", "-Command", script])
    if result.returncode:
        raise OSError("Windows status query failed")
    return json.loads(result.stdout)


def windows_apps():
    import winreg
    found = {}
    path = r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall"
    for hive in (winreg.HKEY_LOCAL_MACHINE, winreg.HKEY_CURRENT_USER):
        for view in (winreg.KEY_WOW64_32KEY, winreg.KEY_WOW64_64KEY):
            try:
                root = winreg.OpenKey(hive, path, 0, winreg.KEY_READ | view)
            except FileNotFoundError:
                continue
            with root:
                for i in range(winreg.QueryInfoKey(root)[0]):
                    try:
                        with winreg.OpenKey(root, winreg.EnumKey(root, i)) as key:
                            name = str(winreg.QueryValueEx(key, "DisplayName")[0]).strip()
                            if name:
                                try:
                                    version = str(winreg.QueryValueEx(key, "DisplayVersion")[0])
                                except FileNotFoundError:
                                    version = ""
                                found[name] = version
                    except FileNotFoundError:
                        continue
    return found


def installed():
    if os.name == "nt":
        apps = windows_apps()
        present = [key for key, (_, _, pattern, _) in CATALOG.items()
                   if any(re.match(pattern + r"(?=\s|$)", name, re.I) for name in apps)]
    else:
        result = run(["dpkg-query", "-W", "-f=" + r"${db:Status-Abbrev}\t${Package}\t${Version}\n"])
        if result.returncode:
            raise OSError("dpkg unavailable")
        apps = {}
        for line in result.stdout.splitlines():
            status, name, version = line.split("\t")
            if status.startswith("ii"):
                apps[name] = version
        present = [key for key, (_, _, _, package) in CATALOG.items() if package in apps]
    if not apps:
        raise OSError("Empty inventory")
    return apps, present


def antivirus():
    if os.name != "nt":
        return "Defender status unavailable on this platform"
    try:
        result = powershell("Get-MpComputerStatus -ErrorAction Stop | Select-Object AntivirusEnabled,"
                            "RealTimeProtectionEnabled,AntivirusSignatureAge,QuickScanAge | ConvertTo-Json -Compress")
        active = result["AntivirusEnabled"] and result["RealTimeProtectionEnabled"]
        status = "Defender and real-time protection on" if active else "Check Defender or other antivirus"
        return f"{status} · definitions {result['AntivirusSignatureAge']}d old · quick scan {result['QuickScanAge']}d ago"
    except (OSError, ValueError, KeyError, TypeError, subprocess.TimeoutExpired):
        return "Defender status unavailable"


def scan():
    apps, present = installed()
    coverage = "System and current user"
    if os.name == "nt":
        try:
            packages = powershell("Get-AppxPackage -ErrorAction Stop | Where-Object { !$_.IsFramework } | "
                                  "Select-Object Name,Version | ConvertTo-Json -Compress")
            for item in packages if isinstance(packages, list) else [packages]:
                apps[item["Name"]] = item["Version"]
            coverage += " including Store packages"
        except (OSError, ValueError, KeyError, TypeError, subprocess.TimeoutExpired):
            coverage += " · Store inventory unavailable"
    manager = "winget" if os.name == "nt" else "apt-get"
    available = bool(shutil.which(manager))
    if os.name == "nt":
        available = (Path(os.environ["LOCALAPPDATA"]) / "Microsoft/WindowsApps/winget.exe").exists()
    else:
        available = available and os.geteuid() == 0
        coverage = "Debian packages"
    return dict(apps=apps, present=present, antivirus=antivirus(), coverage=coverage,
                manager=manager if available else None,
                supported=[key for key, item in CATALOG.items() if os.name == "nt" or item[3]])


def network_cost():
    if os.name != "nt":
        return "unrestricted"
    try:
        from winrt.windows.networking.connectivity import NetworkInformation
        profiles = [p for p in NetworkInformation.get_connection_profiles()
                    if p.get_network_connectivity_level()]
        if not profiles:
            return "unknown"
        for profile in profiles:
            cost = profile.get_connection_cost()
            if cost.network_cost_type.name != "UNRESTRICTED" or cost.roaming or cost.over_data_limit:
                return "metered"
        return "unrestricted"
    except (ImportError, OSError, RuntimeError, AttributeError):
        return "unknown"


def install_package(key):
    _, win_id, _, deb = CATALOG[key]
    if key in installed()[1]:
        return "already installed"
    if os.name == "nt":
        executable = Path(os.environ["LOCALAPPDATA"]) / "Microsoft/WindowsApps/winget.exe"
        args = [str(executable), "install", "--id", win_id, "--exact", "--source", "winget",
                "--silent", "--no-upgrade", "--disable-interactivity", "--accept-source-agreements"]
    elif deb and os.geteuid() == 0:
        args = ["/usr/bin/apt-get", "install", "--no-upgrade", "--no-remove", "-y", deb]
    else:
        return "installer unavailable"
    if network_cost() != "unrestricted":
        return "waiting for unrestricted network"
    result = run(args, timeout=900)
    if key in installed()[1]:
        return "verified"
    return "unverified" if not result.returncode else f"installer error {result.returncode}"


class SoftwareWorker:
    """Run inventory and one installer at a time outside the heartbeat thread."""
    def __init__(self):
        self.lock = threading.Lock()
        self.worker = None
        self.last_scan = 0
        self.snapshot = None
        self.ack_stamp = None
        self.receipt = None
        self.refresh = False

    def poll(self, cost=None):
        cost = cost or network_cost()
        limited = cost != "unrestricted"
        with self.lock:
            idle = not self.worker or not self.worker.is_alive()
            if idle and (self.refresh or time.monotonic() - self.last_scan > (1800 if limited else 300) or not self.last_scan):
                self.refresh = False
                self.start(None)
                idle = False
            inventory = self.snapshot
            if inventory and inventory["stamp"] == self.ack_stamp:
                inventory = None
            return dict(inventory=inventory, receipt=self.receipt, cost=cost, ready=idle and not limited)

    def accept(self, reply):
        with self.lock:
            self.ack_stamp = reply.get("stamp")
            if self.receipt and reply.get("ack") == self.receipt["id"]:
                self.receipt = None
            if reply.get("refresh") and not (self.worker and self.worker.is_alive()):
                self.refresh = True
            job = reply.get("install")
            if job and job.get("key") in CATALOG and not self.receipt:
                if not self.worker or not self.worker.is_alive():
                    self.start(job)

    def start(self, job):
        self.worker = threading.Thread(target=self.execute, args=(job,), daemon=True)
        self.worker.start()

    def execute(self, job):
        outcome = "inventory or installer unavailable"
        if job:
            try:
                outcome = install_package(job["key"])
            except subprocess.TimeoutExpired:
                outcome = "installer timed out"
            except (ValueError, OSError):
                pass
        try:
            snapshot = scan()
        except (OSError, ValueError, subprocess.TimeoutExpired):
            snapshot = dict(error="Inventory unavailable", antivirus=antivirus())
        with self.lock:
            self.last_scan = time.monotonic()
            self.snapshot = dict(snapshot, stamp=time.time_ns())
            if job:
                self.receipt = dict(id=job["id"], status=outcome)

