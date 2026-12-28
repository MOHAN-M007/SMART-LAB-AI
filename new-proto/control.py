"""SmartLab orchestration. A single server serializes reports and admin changes."""
from contextlib import contextmanager
from datetime import datetime, timezone
import secrets
import time
from typing import Literal

from a2wsgi import WSGIMiddleware
from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.openapi.docs import get_swagger_ui_html
from fastapi.responses import HTMLResponse
from flask import abort, session
from flask_login import current_user, login_user
from pydantic import BaseModel, Field
from sqlalchemy.orm.attributes import flag_modified
from werkzeug.security import check_password_hash

import agent
import evaluation
import network

api = FastAPI(title="SmartLab AI", docs_url=None, redoc_url=None)

Mode = Literal["live", "demo"]
NAMES = ["Telemetry Collector", "Anomaly Detector", "Predictive Maintenance",
         "Config Drift Monitor", "Deployment Orchestrator"]
GOLDEN = agent.digest(agent.PROFILES[agent.BASELINE])
DEMO_HASH = "sha256:a1b2c3d4"


def configure(application, database, device_model, user_model, mutex):
    global web, db, Device, User, lock, State
    web, db, Device, User, lock = application, database, device_model, user_model, mutex

    class ControlState(db.Model):
        id = db.Column(db.Integer, primary_key=True)
        payload = db.Column(db.JSON, nullable=False)

    State = ControlState
    api.mount("/", WSGIMiddleware(web))


def demo_nodes():
    rows = [(34,48,52,.04,"HEALTHY"), (41,55,61,.08,"HEALTHY"),
            (79,82,74,.42,"WARNING"), (52,63,68,.31,"DRIFTED"),
            (94,91,88,.89,"CRITICAL"), (28,41,49,.02,"HEALTHY")]
    return [dict(id=f"Lab-Node-{i:02}", ip=f"10.0.1.{100+i}",
                 os="Ubuntu 24.04 LTS" if i in (3,5) else "Windows 11 Pro",
                 cpu=c, memory=m, disk=d, failure_risk=r, status=status,
                 configHash="sha256:9f8e7d6c" if i == 4 else DEMO_HASH,
                 drift=i == 4, online=True) for i,(c,m,d,r,status) in enumerate(rows,1)]


def initialize():
    if db.session.get(State, 1) is None:
        payload = dict(paused=[], last={}, logs=[], live={}, jobs=[], demo=demo_nodes(),
                       automatic=False, evaluation=None)
        db.session.add(State(id=1, payload=payload))
        db.session.commit()


def state():
    return db.session.get(State, 1).payload


def save(payload):
    row = db.session.get(State, 1)
    row.payload = payload
    flag_modified(row, "payload")


def now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def log(s, source, message, level="INFO"):
    s["logs"].insert(0, dict(ts=now(), source=source, message=message, level=level))
    del s["logs"][100:]


def enabled(number):
    return number not in state()["paused"]


def validate(data):
    for key in ("uptime", "network_kbps", "disk_kbps"):
        value = data.get(key)
        if value is not None and (type(value) not in (float,int) or not 0 <= value <= 10**15):
            abort(400)
    if "config" in data:
        config = data["config"]
        if not isinstance(config, dict) or (config and (
            config.keys() != agent.PROFILES[agent.BASELINE].keys()
            or any(type(v) is not bool for v in config.values())
        )) or agent.digest(config) != data.get("configHash"):
            abort(400)


def queue(s, mid, package, automatic=False):
    job = dict(node_id=mid, package=package, status="queued", created=time.time(),
               automatic=automatic, previous=s["live"][mid].get("profile"))
    if len(s["jobs"]) >= 200:
        s["jobs"] = [j for j in s["jobs"][:-100] if j["status"] in ("checking","queued")] + s["jobs"][-100:]
    s["jobs"].append(job)
    log(s, "AGT-05", f"{mid} queued for {package}")


def dispatch(s, mid, node):
    jobs = s["jobs"]
    active = [j for j in jobs if j["status"] in ("queued", "checking")]
    if not active:
        return
    job = active[0]
    if "started" not in job:
        job["started"] = time.time()
    if time.time() - job["started"] > 90:
        job["status"] = "expired"
        log(s, "AGT-05", f"{job['node_id']} verification timed out", "WARN")
        return
    if job["node_id"] != mid:
        return
    if job["status"] == "queued" and job["automatic"] and (4 in s["paused"] or node["profile"] == job["package"]):
        job["status"] = "cancelled"
        return
    if job["status"] == "queued":
        job["previous"] = node["profile"]
        job.update(status="checking", sent=time.time())
        log(s, "AGT-05", f"{mid} checking {job['package']}")
        return dict(package=job["package"])
    if node["profile"] == job["package"]:
        job["status"] = "verified"
        node["desired"] = job["package"]
    else:
        job["status"] = "rolled back" if node["profile"] and node["profile"] == job["previous"] else "failed"
    log(s, "AGT-05", f"{mid} {job['status']}", "INFO" if job["status"]=="verified" else "WARN")


def report(data, ip, event, prediction):
    s = state()
    mid = data["device_id"]
    old = s["live"].get(mid, {})
    for i in range(1,6):
        if i not in s["paused"]:
            s["last"][str(i)] = now()
    config = data.get("config")
    profile = next((name for name, values in agent.PROFILES.items() if config == values), None)
    desired = old.get("desired", agent.BASELINE)
    node = dict(ip=ip, configHash=data.get("configHash") if config is not None else None,
                profile=profile, desired=desired, config=config,
                failure_risk=prediction["failure_risk"] if prediction else None,
                uptime=data.get("uptime"), network_kbps=data.get("network_kbps"),
                disk_kbps=data.get("disk_kbps"), drift=None, diff=[])
    if prediction:
        # Short-horizon memory pressure estimate from the last minute of reports.
        series = (old.get("ram_history", []) + [[time.time(), data["ram_percent"]]])[-13:]
        node["ram_history"] = series
        elapsed = series[-1][0] - series[0][0]
        if len(series) >= 6 and 15 <= elapsed <= 90:
            slope = (series[-1][1] - series[0][1]) / elapsed
            node["ram_next_minute"] = round(min(100, max(0, series[-1][1]+60*slope)),1)
            if node["ram_next_minute"] >= 90 and old.get("ram_next_minute",0) < 90:
                log(s, "AGT-03", f"{mid} memory trending toward 90% within a minute", "WARN")
    s["live"][mid] = node
    if not old:
        log(s, "AGT-01", f"{mid} registered")
    if event:
        log(s, "AGT-02", f"{mid} {event['detail']}", "WARN")
    if prediction and prediction["label"] == "failure_likely":
        log(s, "AGT-03", f"{mid} high model risk", "WARN")
    job = None
    if 5 not in s["paused"]:
        job = dispatch(s, mid, node)
    if config is not None and 4 not in s["paused"]:
        baseline = agent.PROFILES[node["desired"]]
        node["diff"] = [f"{k}: {config.get(k)} → {v}" for k,v in baseline.items() if config.get(k) != v]
        node["drift"] = bool(node["diff"])
        if node["drift"] and not old.get("drift"):
            log(s, "AGT-04", f"{mid} drift detected", "WARN")
        if node["drift"] and s["automatic"] and 5 not in s["paused"]:
            recent = any(j["node_id"] == mid and (j["status"] in ("queued","checking")
                         or (j["automatic"] and j["status"] in ("expired", "failed", "rolled back")
                             and time.time()-j["created"] < 120)) for j in s["jobs"])
            if not recent:
                queue(s, mid, node["desired"], True)
    save(s)
    return job


@contextmanager
def access(request, *, admin=True):
    with lock, web.test_request_context(headers={"Cookie":request.headers.get("cookie","")}):
        if not current_user.is_authenticated:
            raise HTTPException(401, "Sign in to SmartLab")
        if admin and current_user.role != "admin":
            raise HTTPException(403, "Administrator access required")
        if request.method == "POST":
            token = request.headers.get("X-CSRF-Token")
            if not token or token != session.get("csrf"):
                raise HTTPException(403, "Refresh the dashboard before retrying")
        payload = state()
        yield payload
        if request.method == "POST":
            save(payload)
            db.session.commit()


class Credentials(BaseModel):
    username: str
    password: str


@api.post("/api/auth/login")
def login(body: Credentials, response: Response, request: Request):
    if request.headers.get("content-type","").split(";")[0] != "application/json":
        raise HTTPException(415)
    with web.test_request_context():
        user = User.query.filter_by(username=body.username).first()
        if not user or not check_password_hash(user.password_hash, body.password):
            raise HTTPException(401, "Invalid credentials")
        login_user(user)
        session["csrf"] = secrets.token_urlsafe(32)
        cookie = web.session_interface.get_signing_serializer(web).dumps(dict(session))
        response.set_cookie("session", cookie, httponly=True, samesite="lax")
        return dict(authenticated=True, user=user.username, role=user.role, csrf=session["csrf"])


def nodes(s, mode):
    if mode == "demo":
        return s["demo"]
    result = []
    for d in Device.query.order_by(Device.device_id):
        if current_user.role != "admin" and current_user.device_id != d.device_id:
            continue
        item = s["live"].get(d.device_id, {})
        pressure = max(d.cpu_percent, d.ram_percent)
        risk = item.get("failure_risk") or 0
        if not d.online:
            status = "OFFLINE"
        elif pressure >= 90 or risk >= .65:
            status = "CRITICAL"
        elif item.get("drift"):
            status = "DRIFTED"
        elif pressure >= 75 or risk >= .35:
            status = "WARNING"
        else:
            status = "HEALTHY"
        result.append(dict(item, id=d.device_id, mac_address=d.mac_address,
                           computer_name=d.computer_name, os_user=d.os_user, display_name=d.display_name,
                           os=d.os_name, cpu=d.cpu_percent,
                           memory=d.ram_percent, disk=d.disk_percent, status=status, online=d.online))
    return result


@api.get("/api/nodes")
def get_nodes(request: Request, mode: Mode="live"):
    with access(request, admin=mode=="demo") as s:
        return dict(nodes=nodes(s, mode), golden_hash=GOLDEN if mode=="live" else DEMO_HASH)


def agents(s):
    return [dict(id=f"AGT-{i:02}", name=name, last_run=s["last"].get(str(i)),
                 status="PAUSED" if i in s["paused"] else "RUNNING")
            for i,name in enumerate(NAMES,1)]


@api.get("/api/agents")
def get_agents(request: Request):
    with access(request) as s:
        return dict(agents=agents(s), automatic=s["automatic"], jobs=s["jobs"][-30:][::-1])


@api.post("/api/agents/{agent_id}/toggle")
def toggle(request: Request, agent_id: str):
    with access(request) as s:
        for i, item in enumerate(agents(s),1):
            if item["id"] == agent_id:
                if i in s["paused"]:
                    s["paused"].remove(i)
                else:
                    s["paused"].append(i)
                updated = agents(s)[i-1]
                log(s, agent_id, f"{current_user.username} set {item['name']} to {updated['status']}")
                return updated
        raise HTTPException(404, "Unknown agent")


@api.post("/api/config/automatic")
def automatic(request: Request, enabled: bool):
    with access(request) as s:
        s["automatic"] = enabled
        if not enabled:
            for job in s["jobs"]:
                if job["status"] == "queued" and job["automatic"]:
                    job["status"] = "cancelled"
        log(s, "AGT-04", f"Automatic repair set to {enabled}")
        return {"automatic":enabled}


class Push(BaseModel):
    node_ids: list[str] = Field(min_length=1, max_length=100)
    mode: Mode = "live"
    package_name: Literal["baseline-lab-config-v2.4","low-overhead"] = agent.BASELINE
    fail_check: bool = False
    target_hash: str | None = None


@api.post("/api/config/push")
def push(request: Request, body: Push):
    with access(request) as s:
        if 5 in s["paused"] or (body.mode == "live" and 1 in s["paused"]):
            raise HTTPException(409, "Resume telemetry and orchestration first")
        expected = agent.digest(agent.PROFILES[body.package_name])
        if body.mode == "demo" and body.package_name == agent.BASELINE:
            expected = DEMO_HASH
        if body.target_hash and body.target_hash != expected:
            raise HTTPException(400, "Hash does not match the selected profile")
        results = []
        targets = {n["id"]:n for n in nodes(s,body.mode)}
        for mid in dict.fromkeys(body.node_ids):
            node = targets.get(mid)
            if not node or not node["online"]:
                status = "Unknown or offline"
            elif body.mode == "demo":
                status = evaluation.deploy(node, body.package_name, body.fail_check)
                log(s, "AGT-05", f"Demo {mid} {status}")
            elif body.fail_check or node.get("config") is None:
                status = "Requires updated SmartLab agent"
            elif any(j["node_id"]==mid and j["status"] in ("queued","checking") for j in s["jobs"]):
                status = "Already pending"
            else:
                queue(s, mid, body.package_name)
                status = "queued"
            results.append(dict(node_id=mid,status=status))
        return dict(package=body.package_name, results=results)


@api.post("/api/demo/reset")
def reset_demo(request: Request):
    with access(request) as s:
        s["demo"] = demo_nodes()
        log(s, "Demo", "Restored six sample nodes")
        return {"nodes":s["demo"]}


@api.get("/api/logs")
def logs(request: Request):
    with access(request) as s:
        return {"logs":s["logs"][:50]}


@api.get("/api/evaluation")
def last_evaluation(request: Request):
    with access(request) as s:
        return s["evaluation"]


@api.post("/api/evaluation")
def evaluate(request: Request):
    with access(request) as s:
        s["evaluation"] = evaluation.run()
        log(s, "Evaluation", "Completed seeded synthetic trial")
        return s["evaluation"]


@api.get("/docs", include_in_schema=False)
def docs():
    page = get_swagger_ui_html(openapi_url="/openapi.json", title="SmartLab API",
                               swagger_js_url="/static/swagger/swagger-ui-bundle.js",
                               swagger_css_url="/static/swagger/swagger-ui.css",
                               swagger_favicon_url="data:,")


    interceptor = """
        requestInterceptor: async req => {
            if (req.method === 'POST' && new URL(req.url, location.href).origin === location.origin
                && !req.url.endsWith('/api/auth/login')) {
                const reply = await fetch('/api/session', {cache:'no-store'});
                if (reply.ok) req.headers['X-CSRF-Token'] = (await reply.json()).csrf;
            }
            return req;
        },
    """
    return HTMLResponse(page.body.decode().replace("presets: [", interceptor + "presets: ["))


@api.get("/api/session")
def identity(request: Request):
    with access(request, admin=False):
        return dict(username=current_user.username, role=current_user.role, csrf=session["csrf"])

@api.get("/api/network")
def connected_devices(request: Request):
    with access(request) as s:
        agents = {s["live"].get(d.device_id, {}).get("ip"): d.computer_name
                  for d in Device.query.all() if d.online}
        return network.inventory(agents)
