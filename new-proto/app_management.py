"""Administrative software inventory, review policy and durable installation jobs."""
import io
import re
import time
import uuid
from pathlib import Path
from zipfile import ZipFile, ZIP_DEFLATED

from fastapi import HTTPException, Request, Response
from pydantic import AwareDatetime, BaseModel, Field, ValidationError

import control
import software

api = control.api
DEFAULT_RULES = ["Steam", "Epic Games", "Roblox", "Minecraft", "Riot Client",
                 "Valorant", "Fortnite", "Battle.net", "Genshin Impact"]


class Inventory(BaseModel):
    stamp: int
    apps: dict[str, str] = Field(default_factory=dict, max_length=15000)
    present: list[str] = Field(default_factory=list)
    supported: list[str] = Field(default_factory=list)
    manager: str | None = None
    antivirus: str
    coverage: str = ""
    error: str | None = None


class Install(BaseModel):
    devices: list[str] = Field(min_length=1, max_length=200)
    packages: list[str] = Field(min_length=1, max_length=20)
    when: AwareDatetime | None = None


class Policy(BaseModel):
    terms: list[str] = Field(max_length=100)


def configure(db):
    global MachineApps, Job

    class MachineApps(db.Model):
        device = db.Column(db.String(100), primary_key=True)
        snapshot = db.Column(db.JSON, nullable=False)
        updated = db.Column(db.Float, nullable=False)
        additions = db.Column(db.JSON, nullable=False)
        refresh = db.Column(db.Boolean, default=False)

    class Job(db.Model):
        id = db.Column(db.String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
        device = db.Column(db.String(100), index=True)
        package = db.Column(db.String(40))
        due = db.Column(db.Float, index=True)
        status = db.Column(db.String(100), default="scheduled")
        started = db.Column(db.Float)


def flagged(apps, rules):
    patterns = [re.compile(r"(?<![a-z0-9])" + re.escape(term) + r"(?![a-z0-9])", re.I)
                for term in rules]
    return sorted(name for name in apps if any(pattern.search(name) for pattern in patterns))


def update_inventory(state, mid, snapshot):
    entry = control.db.session.get(MachineApps, mid)
    if not isinstance(snapshot, dict) or (entry and entry.snapshot["stamp"] == snapshot.get("stamp")):
        return entry
    item = Inventory.model_validate(snapshot).model_dump()
    if not item["error"] and not item["apps"]:
        item["error"] = "No inventory returned"
    if not entry:
        entry = MachineApps(device=mid, additions=[], snapshot={})
        control.db.session.add(entry)
    previous = entry.snapshot.get("apps", {})
    terms = state.get("app_rules", DEFAULT_RULES)
    if not item["error"]:
        current = item["apps"]
        additions = set(current) - set(previous) if previous else set()
        entry.additions = sorted((set(entry.additions) | additions) & set(current))
        for name in sorted(additions)[:20]:
            control.log(state, "Inventory", f"{mid} new application · {name}")
        for name in flagged(current, terms):
            if name not in previous:
                control.log(state, "App policy", f"{mid} flagged · {name}", "WARN")
    else:
        item["apps"] = previous
    entry.snapshot = item
    entry.updated = time.time()
    entry.refresh = False
    return entry


def exchange(mid, message):
    if not isinstance(message, dict):
        return {}
    with control.lock:
        db = control.db
        state = control.state()
        reply = {}
        cost = message.get("cost", "legacy")
        if cost in ("metered", "unrestricted", "unknown", "legacy"):
            state.setdefault("cost", {})[mid] = cost
        try:
            entry = update_inventory(state, mid, message.get("inventory"))
        except (ValidationError, AttributeError):
            db.session.rollback()
            return {}
        receipt = message.get("receipt")
        if isinstance(receipt, dict) and isinstance(receipt.get("id"), str):
            job = db.session.get(Job, receipt["id"])
            if job and job.device == mid:
                if job.status in ("installing", "confirmation overdue"):
                    result = str(receipt.get("status", ""))[:90]
                    if result in ("verified", "already installed") and (
                        not entry or job.package not in entry.snapshot["present"]
                    ):
                        result = "unverified"
                    job.status = result if result in (
                        "verified", "already installed", "unverified", "installer timed out",
                        "installer unavailable", "inventory or installer unavailable"
                    ) or result.startswith("installer error ") else "failed"
                    if result == "waiting for unrestricted network":
                        job.status = "scheduled"
                    control.log(state,"Applications",f"{mid} · {job.package} · {job.status}")
                reply["ack"] = job.id
        if entry:
            reply["refresh"] = entry.refresh
            reply["stamp"] = entry.snapshot["stamp"]
        if entry and cost in ("legacy", "unrestricted") and message.get("ready") and not receipt and 5 not in state["paused"]:
            pending = Job.query.filter_by(device=mid, status="installing").first()
            if pending and time.time()-pending.started > 1200:
                pending.status = "confirmation overdue"
                control.log(state, "Applications", f"{mid} installation confirmation overdue", "WARN")
            if not pending:
                job = Job.query.filter_by(device=mid,status="scheduled").filter(
                    Job.due <= time.time()).order_by(Job.due, Job.id).first()
                if job and not entry.snapshot["error"] and not entry.refresh:
                    job.status = "installing"
                    job.started = time.time()
                    reply["install"] = dict(id=job.id, key=job.package)
                    control.log(state,"Applications",f"{mid} checking {job.package} before install")
        control.save(state)
        db.session.commit()
        return reply


@api.get("/api/software")
def overview(request: Request):
    with control.access(request) as state:
        terms = state.get("app_rules", DEFAULT_RULES)
        devices = []
        for device in control.Device.query.order_by(control.Device.device_id):
            entry = control.db.session.get(MachineApps, device.device_id)
            data = dict(id=device.device_id, display_name=device.display_name, os_user=device.os_user, cost=state.get("cost", {}).get(device.device_id), online=device.online, apps={}, present=[], supported=[],
                        antivirus="Awaiting updated agent", flagged=[], additions=[])
            if entry:
                data.update(entry.snapshot, updated=entry.updated, additions=entry.additions,
                            refreshing=entry.refresh, flagged=flagged(entry.snapshot["apps"], terms))
            devices.append(data)
        jobs = Job.query.order_by(Job.due.desc()).all()
        return dict(catalog={k:v[0] for k,v in software.CATALOG.items()}, devices=devices,
                    terms=terms, paused=5 in state["paused"],
                    jobs=[dict(id=j.id, device=j.device, package=j.package, due=j.due,
                               status=j.status) for j in jobs])


@api.post("/api/software/schedule")
def schedule(request: Request, body: Install):
    with control.access(request) as state:
        if set(body.packages) - software.CATALOG.keys():
            raise HTTPException(400,"Choose applications from the catalog")
        due = body.when.timestamp() if body.when else time.time()
        summary = []
        for mid in dict.fromkeys(body.devices):
            entry = control.db.session.get(MachineApps, mid)
            for key in dict.fromkeys(body.packages):
                label = f"{mid} · {software.CATALOG[key][0]}"
                if not entry or entry.snapshot["error"]:
                    reason = "inventory unavailable"
                elif key in entry.snapshot["present"]:
                    reason = "already installed"
                elif key not in entry.snapshot["supported"] or not entry.snapshot["manager"]:
                    reason = "installer unavailable"
                elif Job.query.filter_by(device=mid, package=key).filter(
                    Job.status.in_(["scheduled","installing"])).first():
                    reason = "already pending"
                else:
                    control.db.session.add(Job(device=mid, package=key, due=due))
                    reason = "scheduled"
                    control.log(state, "Applications", f"{label} scheduled by {control.current_user.username}")
                summary.append(f"{label} · {reason}")
        return {"summary":summary}


@api.post("/api/software/cancel/{job_id}")
def cancel(request: Request, job_id: str):
    with control.access(request) as state:
        job = control.db.session.get(Job, job_id)
        if not job or job.status != "scheduled":
            raise HTTPException(409,"Only pending jobs can be cancelled")
        job.status = "cancelled"
        control.log(state,"Applications",f"{job.device} · {job.package} cancelled")
        return {"status":job.status}


@api.post("/api/software/refresh")
def refresh(request: Request):
    with control.access(request):
        MachineApps.query.update({"refresh":True})
        return {"status":"Inventory and antivirus refresh requested"}


@api.post("/api/software/policy")
def policy(request: Request, body: Policy):
    with control.access(request) as state:
        terms = list(dict.fromkeys(t.strip() for t in body.terms if t.strip()))
        if any(len(term)>100 for term in terms):
            raise HTTPException(400,"Use up to 100 characters per rule")
        state["app_rules"] = terms
        control.log(state, "App policy", f"{control.current_user.username} saved {len(terms)} rules")
        return {"status":"Review rules saved"}


@api.post("/api/software/review")
def review(request: Request, device: str):
    with control.access(request) as state:
        entry = control.db.session.get(MachineApps,device)
        if not entry:
            raise HTTPException(404)
        entry.additions = []
        control.log(state,"Inventory",f"{control.current_user.username} reviewed {device}")
        return {"status":"New applications marked reviewed"}


@api.get("/api/software/agent.zip")
def download(request: Request):
    with control.access(request):
        output = io.BytesIO()
        with ZipFile(output,"w",ZIP_DEFLATED) as archive:
            for name in ("agent.py","software.py"):
                archive.write(Path(__file__).with_name(name),name)
        return Response(output.getvalue(),media_type="application/zip",
                        headers={"Content-Disposition":"attachment; filename=SmartLab-agent.zip"})

