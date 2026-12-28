"""Dashboard enrollment and encrypted telemetry endpoint."""
import os
import secrets
import time
from pathlib import Path
from cryptography.fernet import Fernet, InvalidToken
from fastapi import HTTPException, Request
from fastapi.responses import FileResponse
from flask import request, jsonify, abort

import agent
import control
import pairing
import network
import app_management


@control.api.api_route("/SmartLab-Agent.exe", methods=["GET", "HEAD"])
def download():
    return FileResponse(Path(__file__).with_name("SmartLab-Agent.exe"),
                        filename="SmartLab-Agent.exe", media_type="application/octet-stream")


@control.api.post("/api/pairing")
def issue(request: Request, address: str):
    with control.access(request) as state:
        try:
            target = pairing.normalize_origin(address)
        except ValueError as exc:
            raise HTTPException(400, str(exc))
        if not target.startswith(("http://", "https://")):
            hosts = [host for link in network.inventory({})["links"] for host in link["host"]]
            if target not in hosts and target != "127.0.0.1":
                raise HTTPException(400, "Select an active server address or enter an http(s):// URL.")
        code = pairing.new_code(target)
        _, identifier, key = pairing.parse(code)
        Pair.query.filter(Pair.expires < time.time()).delete()
        control.db.session.add(Pair(id=identifier, key=key, expires=time.time()+600))
        control.log(state, "Enrollment", "Issued a 10-minute pairing code")
        return {"code": code, "download_url": pairing.server_url(target) + "/SmartLab-Agent.exe"}


def configure(web, db, record):
    global Pair, Client

    class Pair(db.Model):
        id = db.Column(db.String(64), primary_key=True)
        key = db.Column(db.String(50))
        expires = db.Column(db.Float)

    class Client(db.Model):
        id = db.Column(db.String(64), primary_key=True)
        key = db.Column(db.String(50))
        counter = db.Column(db.BigInteger, default=0)
        device_id = db.Column(db.String(100), nullable=True)

    def _merge_profile(temp_id, target_id):
        if temp_id == target_id:
            return
        db.session.execute(db.text("UPDATE reading SET device_id=:t WHERE device_id=:s"), {"t": target_id, "s": temp_id})
        db.session.execute(db.text("UPDATE job SET device=:t WHERE device=:s"), {"t": target_id, "s": temp_id})
        db.session.execute(db.text("UPDATE shared_file SET target_device=:t WHERE target_device=:s"), {"t": target_id, "s": temp_id})
        db.session.execute(db.text("UPDATE user SET device_id=:t WHERE device_id=:s"), {"t": target_id, "s": temp_id})
        db.session.execute(db.text("DELETE FROM machine_apps WHERE device=:s"), {"s": temp_id})
        temp_dev = control.Device.query.filter_by(device_id=temp_id).first()
        if temp_dev:
            db.session.delete(temp_dev)
        state = control.state()
        for bucket in ("live", "cost"):
            if temp_id in state.get(bucket, {}):
                state[bucket].setdefault(target_id, state[bucket][temp_id])
                del state[bucket][temp_id]
        for j in state.get("jobs", []):
            if j.get("node_id") == temp_id:
                j["node_id"] = target_id
        control.save(state)

    def _active_ids():
        ids = set()
        for row in Client.query.all():
            ids.add(row.device_id or row.id)
        return ids

    def _unique_legacy_match(comp_name, host_id, exclude_id=None, active_ids=None):
        if not comp_name:
            return None
        query = control.Device.query.filter(
            control.Device.computer_name.ilike(comp_name),
            control.Device.mac_address.is_(None),
            control.Device.device_id != host_id,
        )
        if exclude_id:
            query = query.filter(control.Device.device_id != exclude_id)
        candidates = query.all()
        if active_ids is not None:
            candidates = [c for c in candidates if c.device_id not in active_ids]
        # Only match by hostname when unambiguous (avoids colliding two PCs with the same OEM name).
        return candidates[0] if len(candidates) == 1 else None

    def _hardware_match(hw_id, host_id, exclude_id=None):
        if not hw_id:
            return None
        query = control.Device.query.filter(
            control.Device.hardware_id == hw_id,
            control.Device.device_id != host_id,
        )
        if exclude_id:
            query = query.filter(control.Device.device_id != exclude_id)
        return query.order_by(control.Device.last_seen.desc().nullslast(), control.Device.id.desc()).first()

    @web.post("/api/agent")
    def agent_exchange():
        body = request.get_json(silent=True)
        if not isinstance(body, dict) or not isinstance(body.get("id"), str):
            abort(400)
        with control.lock:
            identifier = body["id"]
            pairing_request = len(identifier) == 64
            entry = db.session.get(Pair if pairing_request else Client, identifier)
            if not entry or (pairing_request and entry.expires <= time.time()):
                abort(401)
            key = entry.key
            try:
                message = pairing.unpack(key, body["data"])
                nonce = message["nonce"]
            except (InvalidToken, ValueError, KeyError, TypeError, AttributeError):
                abort(401)
            if pairing_request:
                mac = agent.normalize_mac(message.get("mac_address")) or agent.normalize_mac(network.mac_for_ip(request.remote_addr))
                hw_id = agent.normalize_hardware_id(message.get("hardware_id"))
                comp_name = str(message.get("computer_name") or "").strip()[:150]
                os_name = str(message.get("os_name") or "").strip()[:150]
                os_user = str(message.get("os_user") or "").strip()[:100] or None
                host_id = os.getenv("DEVICE_ID", "LAB-HOST")
                existing = _hardware_match(hw_id, host_id)
                if not existing and mac:
                    existing = control.Device.query.filter(
                        control.Device.mac_address == mac,
                        control.Device.device_id != host_id,
                    ).order_by(control.Device.last_seen.desc().nullslast(), control.Device.id.desc()).first()
                if not existing and mac:
                    existing = control.Device.query.filter_by(device_id="PC-" + mac.replace("-", "")).first()
                if not existing:
                    existing = _unique_legacy_match(comp_name, host_id)
                secret = Fernet.generate_key().decode()
                state = control.state()
                if existing:
                    device = existing.device_id
                    if mac:
                        existing.mac_address = mac
                    if hw_id:
                        existing.hardware_id = hw_id
                    if comp_name:
                        existing.computer_name = comp_name
                    if os_name:
                        existing.os_name = os_name
                    if os_user:
                        existing.os_user = os_user
                    client = db.session.get(Client, device)
                    if client:
                        client.key = secret
                        client.counter = 0
                        client.device_id = device
                    else:
                        db.session.add(Client(id=device, key=secret, counter=0, device_id=device))
                    control.log(state, "Enrollment", f"Reconnected device profile {device}" + (f" (MAC {mac})" if mac else ""))
                else:
                    device = ("PC-" + mac.replace("-", "")) if mac else ("PC-" + secrets.token_hex(6).upper())
                    db.session.add(Client(id=device, key=secret, counter=0, device_id=device))
                    db.session.add(control.Device(
                        device_id=device,
                        computer_name=comp_name or device,
                        os_user=os_user,
                        os_name=os_name or "Unknown",
                        mac_address=mac,
                        hardware_id=hw_id,
                    ))
                    control.log(state, "Enrollment", f"Created device profile {device}" + (f" (MAC {mac})" if mac else ""))
                control.save(state)
                db.session.delete(entry)
                result = dict(device=device, key=secret)
            else:
                counter = message.get("counter")
                if type(counter) is not int or counter <= entry.counter:
                    abort(409)
                entry.counter = counter
                profile_id = entry.device_id or identifier
                if message.get("disconnect"):
                    db.session.delete(entry)
                    device = control.Device.query.filter_by(device_id=profile_id).first()
                    if device:
                        device.last_seen = None
                    result = {"disconnected":True}
                else:
                    data = message["metrics"]
                    if not entry.device_id:
                        mac = agent.normalize_mac(data.get("mac_address")) or agent.normalize_mac(network.mac_for_ip(request.remote_addr))
                        hw_id = agent.normalize_hardware_id(data.get("hardware_id"))
                        comp_name = str(data.get("computer_name") or "").strip()[:150]
                        host_id = os.getenv("DEVICE_ID", "LAB-HOST")
                        active = _active_ids() - {identifier}
                        match = _hardware_match(hw_id, host_id, identifier)
                        if not match and mac:
                            match = control.Device.query.filter(
                                control.Device.mac_address == mac,
                                control.Device.device_id != host_id,
                                control.Device.device_id != identifier,
                            ).order_by(control.Device.last_seen.desc().nullslast(), control.Device.id.desc()).first()
                        if not match:
                            match = _unique_legacy_match(comp_name, host_id, identifier, active)
                        if match and match.device_id not in active:
                            _merge_profile(identifier, match.device_id)
                            entry.device_id = match.device_id
                            profile_id = match.device_id
                    data["device_id"] = profile_id
                    result = dict(job=record(data, request.remote_addr),
                                  software=app_management.exchange(profile_id, data.get("software")))
            db.session.commit()
            return jsonify(data=pairing.pack(key, dict(result, nonce=nonce)))

