"""Passive inventory on the server's active Wi-Fi and Ethernet links."""
from datetime import datetime, timezone
from ipaddress import ip_address, ip_interface
import json
import os
from pathlib import Path
import re
import subprocess
import time

snapshot = {"links": [], "updated": None, "error": "Reading network interfaces..."}


def summarize(links):
    result = []
    for link in links:
        addresses = [ip_interface(value) for value in link["addresses"]]
        local = {a.ip for a in addresses}
        gateways = {ip_address(value) for value in link["gateways"]}
        peers = {}
        for row in link["peers"]:
            mac = (row["mac"] or "").replace(":", "-").upper()
            if not re.fullmatch(r"(?:[0-9A-F]{2}-){5}[0-9A-F]{2}", mac):
                continue
            if mac == "00-00-00-00-00-00" or int(mac[:2], 16) & 1:
                continue
            ip = ip_address(row["ip"])
            if ip in local or ip.is_multicast or ip.is_unspecified or ip.is_loopback:
                continue
            peer = peers.setdefault(mac, dict(mac=mac, addresses=[], gateway=False, reachable=False))
            peer["addresses"].append(str(ip))
            peer["gateway"] |= ip in gateways
            peer["reachable"] |= row["state"] == "Reachable"
        result.append(dict(name=link["name"], kind=link["kind"],
                           addresses=[str(a) for a in addresses], peers=list(peers.values())))
    return result


def watch():
    global snapshot
    if os.name != "nt":
        snapshot = dict(snapshot, error="Windows network inventory unavailable on this host.")
        return
    script = Path(__file__).with_suffix(".ps1")
    shell = Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"
    while True:
        started = time.monotonic()
        try:
            output = subprocess.check_output(
                [str(shell), "-NoProfile", "-NonInteractive", "-File", str(script)],
                creationflags=subprocess.CREATE_NO_WINDOW, timeout=35, encoding="utf8")
            links = summarize(json.loads(output))
            snapshot = dict(links=links, updated=datetime.now(timezone.utc).isoformat(), error=None)
        except (ValueError, KeyError, TypeError, OSError, subprocess.SubprocessError):
            snapshot = dict(snapshot, error="Windows network refresh failed. Check the last update time.")
        time.sleep(max(5, 15 - (time.monotonic() - started)))


def mac_for_ip(address):
    if not address:
        return None
    for link in snapshot.get("links", []):
        for peer in link.get("peers", []):
            if address in peer.get("addresses", []) and peer.get("mac"):
                return peer["mac"]
    return None


def inventory(agents):
    view = snapshot
    links = []
    for link in view["links"]:
        interfaces = [ip_interface(value) for value in link["addresses"]]
        peers = [dict(peer) for peer in link["peers"]]
        for address, name in agents.items():
            if not address:
                continue
            ip = ip_address(address)
            if ip.is_loopback or ip in [a.ip for a in interfaces]:
                continue
            match = next((peer for peer in peers if address in peer["addresses"]), None)
            if match:
                match["agent"] = name
            elif any(ip in a.network for a in interfaces):
                peers.append(dict(addresses=[address], mac=None, agent=name, gateway=False))
        for peer in peers:
            peer["addresses"] = sorted(peer["addresses"], key=lambda addr: (":" in addr, addr))
        links.append(dict(link, peers=peers, host=[str(a.ip) for a in interfaces if a.version == 4]))
    return dict(view, links=links)

