import os
from datetime import datetime, timezone
from functools import wraps
from pathlib import Path
from flask import Flask, render_template, request, redirect, url_for, flash, jsonify, send_from_directory, abort
from flask_sqlalchemy import SQLAlchemy
from flask_login import LoginManager, UserMixin, login_user, login_required, logout_user, current_user
from werkzeug.security import generate_password_hash, check_password_hash
from werkzeug.utils import secure_filename
from dotenv import load_dotenv

import sys
import secrets
import threading
import time
from flask import session
sys.path.append(str(Path(__file__).resolve().parents[1] / "smartlab_proto" / "backend"))
import network
import agent_predictive
import agent_security
import agent_recovery
import decision_engine

load_dotenv(Path(__file__).with_name(".env"))
app = Flask(__name__, instance_path=str(Path(__file__).with_name("instance")))
app.config["SECRET_KEY"] = os.environ["SECRET_KEY"]
app.config["SQLALCHEMY_DATABASE_URI"] = os.getenv(
    "DATABASE_URL", "sqlite:///smartlab.db"
)
app.config["SQLALCHEMY_TRACK_MODIFICATIONS"] = False
app.config["UPLOAD_FOLDER"] = str(Path(app.root_path) / os.getenv("UPLOAD_FOLDER", "uploads"))
app.config["MAX_CONTENT_LENGTH"] = 50 * 1024 * 1024
Path(app.config["UPLOAD_FOLDER"]).mkdir(parents=True, exist_ok=True)

db = SQLAlchemy(app)
login_manager = LoginManager(app)
login_manager.login_view = "login"

def utcnow():
    return datetime.now(timezone.utc).replace(tzinfo=None)


class User(UserMixin, db.Model):
    id = db.Column(db.Integer, primary_key=True)
    username = db.Column(db.String(80), unique=True, nullable=False)
    password_hash = db.Column(db.String(255), nullable=False)
    role = db.Column(db.String(20), nullable=False)  # admin or local
    device_id = db.Column(db.String(100), nullable=True)

class Device(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    device_id = db.Column(db.String(100), unique=True, nullable=False)
    mac_address = db.Column(db.String(32), nullable=True, index=True)
    hardware_id = db.Column(db.String(64), nullable=True, index=True)
    computer_name = db.Column(db.String(150), nullable=False)
    os_user = db.Column(db.String(100), nullable=True)
    os_name = db.Column(db.String(150))
    cpu_percent = db.Column(db.Float, default=0)
    ram_percent = db.Column(db.Float, default=0)
    disk_percent = db.Column(db.Float, default=0)
    temperature_c = db.Column(db.Float, nullable=True)
    last_seen = db.Column(db.DateTime, nullable=True)
    update_status = db.Column(db.String(100), default="Unknown")

    @property
    def display_name(self):
        if self.os_user and self.os_user.lower() != (self.computer_name or "").lower():
            return f"{self.computer_name} ({self.os_user})"
        return self.computer_name

    @property
    def online(self):
        return bool(self.last_seen and (utcnow() - self.last_seen).total_seconds() < 90)

class SharedFile(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    filename = db.Column(db.String(255), nullable=False)
    stored_name = db.Column(db.String(255), nullable=False)
    uploaded_at = db.Column(db.DateTime, default=utcnow)
    target_device = db.Column(db.String(100), nullable=True)  # null = all devices

class Reading(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    device_id = db.Column(db.String(100), index=True, nullable=False)
    recorded = db.Column(db.DateTime, default=utcnow)
    cpu = db.Column(db.Float)
    ram = db.Column(db.Float)
    risk = db.Column(db.Float)
    level = db.Column(db.String(20))
    detail = db.Column(db.String(500))
    recovery = db.Column(db.String(200))


@app.before_request
def csrf_check():
    if request.endpoint in ("heartbeat", "agent_exchange"):
        return
    if request.method == "POST" and (
        not session.get("csrf") or request.form.get("csrf") != session["csrf"]
    ):
        abort(400)
    session.setdefault("csrf", secrets.token_urlsafe(32))


@login_manager.user_loader
def load_user(user_id):
    return db.session.get(User, int(user_id))

def role_required(role):
    def decorator(fn):
        @wraps(fn)
        @login_required
        def wrapped(*args, **kwargs):
            if current_user.role != role:
                abort(403)
            return fn(*args, **kwargs)
        return wrapped
    return decorator

def get_suggestions(device):
    tips = []
    if device.cpu_percent >= 85:
        tips.append("CPU usage is high. Close applications you are not using and check Task Manager.")
    if device.ram_percent >= 85:
        tips.append("RAM usage is high. Close unnecessary browser tabs and background applications.")
    if device.disk_percent >= 90:
        tips.append("Storage is nearly full. Remove unwanted files or move them to approved storage.")
    if device.temperature_c is not None and device.temperature_c >= 85:
        tips.append("Temperature is high. Check ventilation and ask lab staff to inspect the cooling system.")
    if not tips:
        tips.append("No major issue detected from the latest reported metrics.")
    return tips

@app.route("/")
def home():
    if current_user.is_authenticated:
        return redirect(url_for("admin_dashboard" if current_user.role == "admin" else "local_dashboard"))
    return redirect(url_for("login"))

@app.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        user = User.query.filter_by(username=request.form.get("username", "").strip()).first()
        if user and check_password_hash(user.password_hash, request.form.get("password", "")):
            session.clear()
            login_user(user)
            return redirect(url_for("admin_dashboard" if user.role == "admin" else "local_dashboard"))
        flash("Invalid username or password.", "danger")
    return render_template("login.html")

@app.post("/logout")
@login_required
def logout():
    logout_user()
    return redirect(url_for("login"))

@app.route("/admin")
@role_required("admin")
def admin_dashboard():
    devices = Device.query.order_by(Device.computer_name).all()
    files = SharedFile.query.order_by(SharedFile.uploaded_at.desc()).all()
    users = User.query.order_by(User.role, User.username).all()
    return dashboard(devices, files, users)


@app.route("/admin/users", methods=["POST"])
@role_required("admin")
def create_user():
    username = request.form.get("username", "").strip()
    password = request.form.get("password", "")
    role = request.form.get("role", "local").strip()
    device_id = request.form.get("device_id", "").strip() or None
    if not username or len(username) > 80:
        flash("Enter a username between 1 and 80 characters.", "danger")
        return redirect(url_for("admin_dashboard") + "#users")
    if len(password) < 6:
        flash("Password must be at least 6 characters.", "danger")
        return redirect(url_for("admin_dashboard") + "#users")
    if role not in ("admin", "local"):
        flash("Invalid role selected.", "danger")
        return redirect(url_for("admin_dashboard") + "#users")
    if role == "local":
        if not device_id or len(device_id) > 100:
            flash("Enter a valid device ID for a lab engineer account.", "danger")
            return redirect(url_for("admin_dashboard") + "#users")
    else:
        device_id = None
    if User.query.filter_by(username=username).first():
        flash("Username already exists.", "danger")
        return redirect(url_for("admin_dashboard") + "#users")
    db.session.add(User(
        username=username,
        password_hash=generate_password_hash(password),
        role=role,
        device_id=device_id,
    ))
    db.session.commit()
    flash(f"User '{username}' created.", "success")
    return redirect(url_for("admin_dashboard") + "#users")


@app.route("/admin/users/<int:user_id>/update", methods=["POST"])
@role_required("admin")
def update_user(user_id):
    user = db.session.get(User, user_id) or abort(404)
    role = request.form.get("role", user.role).strip()
    device_id = request.form.get("device_id", "").strip() or None
    new_password = request.form.get("password", "")
    if role not in ("admin", "local"):
        flash("Invalid role selected.", "danger")
        return redirect(url_for("admin_dashboard") + "#users")
    if user.id == current_user.id and role != "admin":
        flash("You cannot remove admin access from the account you are signed in as.", "danger")
        return redirect(url_for("admin_dashboard") + "#users")
    if role == "local":
        if not device_id or len(device_id) > 100:
            flash("Enter a valid device ID for a lab engineer account.", "danger")
            return redirect(url_for("admin_dashboard") + "#users")
    else:
        device_id = None
    if new_password:
        if len(new_password) < 6:
            flash("New password must be at least 6 characters.", "danger")
            return redirect(url_for("admin_dashboard") + "#users")
        user.password_hash = generate_password_hash(new_password)
    user.role = role
    user.device_id = device_id
    db.session.commit()
    flash(f"User '{user.username}' updated.", "success")
    return redirect(url_for("admin_dashboard") + "#users")


@app.route("/admin/users/<int:user_id>/delete", methods=["POST"])
@role_required("admin")
def delete_user(user_id):
    user = db.session.get(User, user_id) or abort(404)
    if user.id == current_user.id:
        flash("You cannot delete the account you are signed in as.", "danger")
        return redirect(url_for("admin_dashboard") + "#users")
    username = user.username
    db.session.delete(user)
    db.session.commit()
    flash(f"User '{username}' deleted.", "success")
    return redirect(url_for("admin_dashboard") + "#users")

@app.route("/admin/upload", methods=["POST"])
@role_required("admin")
def upload_file():
    f = request.files.get("file")
    target = request.form.get("target_device") or None
    if not f or not f.filename:
        flash("Choose a file first.", "danger")
        return redirect(url_for("admin_dashboard"))
    if target and not Device.query.filter_by(device_id=target).first():
        abort(400)
    safe = secure_filename(f.filename) or "download"
    stored = f"{utcnow().strftime('%Y%m%d%H%M%S%f')}_{safe}"
    f.save(Path(app.config["UPLOAD_FOLDER"]) / stored)
    db.session.add(SharedFile(filename=safe, stored_name=stored, target_device=target))
    db.session.commit()
    flash("File shared successfully.", "success")
    return redirect(url_for("admin_dashboard"))

@app.route("/admin/file/<int:file_id>/delete", methods=["POST"])
@role_required("admin")
def delete_file(file_id):
    item = db.session.get(SharedFile, file_id) or abort(404)
    path = Path(app.config["UPLOAD_FOLDER"]) / item.stored_name
    if path.exists():
        path.unlink()
    db.session.delete(item)
    db.session.commit()
    flash("Shared file deleted.", "success")
    return redirect(url_for("admin_dashboard"))

@app.route("/local")
@role_required("local")
def local_dashboard():
    device = Device.query.filter_by(device_id=current_user.device_id).first()
    files = SharedFile.query.filter(
        (SharedFile.target_device.is_(None)) |
        (SharedFile.target_device == current_user.device_id)
    ).order_by(SharedFile.uploaded_at.desc()).all()
    return dashboard([device] if device else [], files)


def dashboard(devices, files, users=None):
    histories = {}
    for device in devices:
        histories[device.device_id] = Reading.query.filter_by(
            device_id=device.device_id
        ).order_by(Reading.id.desc()).limit(30).all()
    if request.args.get("live"):
        return render_template("live.html", devices=devices, histories=histories,
                               tips=get_suggestions)
    return render_template("console.html", devices=devices, files=files,
                           users=users or [], histories=histories, tips=get_suggestions)


@app.route("/download/<int:file_id>")
@login_required
def download_file(file_id):
    item = db.session.get(SharedFile, file_id) or abort(404)
    if current_user.role == "local" and item.target_device not in (None, current_user.device_id):
        abort(403)
    return send_from_directory(app.config["UPLOAD_FOLDER"], item.stored_name,
                               as_attachment=True, download_name=item.filename)

os.environ.setdefault("DEVICE_ID", "LAB-HOST")
import agent
import control
import app_management
import enrollment
report_lock = threading.RLock()


@app.post("/api/heartbeat")
def heartbeat():
    if not secrets.compare_digest(request.headers.get("X-Agent-Key", "").encode(),
                                  os.environ["AGENT_API_KEY"].encode()):
        abort(401)
    data = request.get_json(silent=True)
    if not isinstance(data, dict) or data.get("device_id") == os.getenv("DEVICE_ID", "LAB-HOST"):
        abort(400)
    if str(data.get("device_id", "")).startswith("PC-") and db.session.get(enrollment.Client, data["device_id"]):
        abort(401)
    mac = agent.normalize_mac(data.get("mac_address")) or agent.normalize_mac(network.mac_for_ip(request.remote_addr))
    hw_id = agent.normalize_hardware_id(data.get("hardware_id"))
    host_id = os.getenv("DEVICE_ID", "LAB-HOST")
    if not Device.query.filter_by(device_id=data.get("device_id")).first():
        existing = None
        if hw_id:
            existing = Device.query.filter(
                Device.hardware_id == hw_id, Device.device_id != host_id
            ).order_by(Device.last_seen.desc().nullslast(), Device.id.desc()).first()
        if not existing and mac:
            existing = Device.query.filter(
                Device.mac_address == mac, Device.device_id != host_id
            ).order_by(Device.last_seen.desc().nullslast(), Device.id.desc()).first()
        if existing:
            data = dict(data, device_id=existing.device_id, mac_address=mac or existing.mac_address)
    job = record(data, request.remote_addr)
    software = app_management.exchange(data["device_id"], data.get("software"))
    return jsonify(status="ok", device_id=data["device_id"], job=job, software=software, received_at=datetime.now(timezone.utc).isoformat())


def record(data, ip="127.0.0.1"):
    for name, limit in (("device_id", 100), ("computer_name", 150)):
        value = data.get(name)
        if not isinstance(value, str) or not value.strip() or len(value) > limit:
            abort(400)
    metrics = [data.get(k) for k in ("cpu_percent", "ram_percent", "disk_percent")]
    if any(type(v) not in (int, float) or not 0 <= v <= 100 for v in metrics):
        abort(400)
    temp = data.get("temperature_c")
    if temp is not None and (type(temp) not in (int, float) or not -273 <= temp <= 1000):
        abort(400)
    mid = data["device_id"]
    with report_lock:
        if not control.enabled(1):
            return
        control.validate(data)
        device = Device.query.filter_by(device_id=mid).first()
        reported_mac = agent.normalize_mac(data.get("mac_address"))
        mac = reported_mac or agent.normalize_mac(network.mac_for_ip(ip))
        hw_id = agent.normalize_hardware_id(data.get("hardware_id"))
        if device is None:
            device = Device(device_id=mid, mac_address=mac, hardware_id=hw_id)
            db.session.add(device)
        elif reported_mac:
            device.mac_address = reported_mac
        elif mac and not device.mac_address:
            device.mac_address = mac
        if hw_id:
            device.hardware_id = hw_id
        os_user = str(data.get("os_user") or "").strip()[:100]
        if os_user:
            device.os_user = os_user
        device.computer_name = data["computer_name"]
        device.os_name = str(data.get("os_name") or "Unknown")[:150]
        device.cpu_percent, device.ram_percent, device.disk_percent = metrics
        device.temperature_c = temp
        device.update_status = str(data.get("update_status") or "Unknown")[:100]
        device.last_seen = utcnow()
        sample = dict(machine_id=mid, cpu_pct=metrics[0], mem_pct=metrics[1], disk_pct=metrics[2])
        event = None
        if control.enabled(2):
            event = agent_security.analyze_sample(sample, persist=False)
            if max(metrics[:2]) > 85:
                event = dict(severity="high", detail="CPU or memory above 85%")
        prediction = None
        if control.enabled(3):
            prediction = agent_predictive.score_sample(sample, persist=False)
        decision = decision_engine.fuse(mid, prediction or dict(failure_risk=0),
                                        [event] if event else [], persist=False)
        recovery = None
        if decision["level"] == "alert":
            recovery = agent_recovery._choose_action(decision["reason"])
        reading = Reading(device_id=mid, cpu=metrics[0], ram=metrics[1],
                          risk=prediction["failure_risk"] if prediction else None, level=decision["level"],
                          detail=event["detail"] if event else decision["reason"],
                          recovery=recovery)
        db.session.add(reading)
        job = control.report(data, ip, event, prediction)
        db.session.commit()
        return job


def monitor_host():
    while True:
        started = time.monotonic()
        try:
            with app.app_context():
                response = app_management.exchange(agent.DEVICE_ID, agent.software_worker.poll())
                agent.software_worker.accept(response)
                if control.enabled(1):
                    db.session.remove()
                    job = record(agent.collect_metrics())
                    if job:
                        agent.install(job)
        except Exception:
            app.logger.exception("Host monitoring failed")
        time.sleep(max(0.1, 5 - (time.monotonic() - started)))


@app.route("/api/devices")
@role_required("admin")
def api_devices():
    devices = Device.query.all()
    return jsonify([{
        "device_id": d.device_id, "mac_address": d.mac_address,
        "computer_name": d.computer_name, "os_user": d.os_user, "display_name": d.display_name,
        "online": d.online, "cpu_percent": d.cpu_percent,
        "ram_percent": d.ram_percent, "disk_percent": d.disk_percent,
        "temperature_c": d.temperature_c, "last_seen": d.last_seen.isoformat() if d.last_seen else None
    } for d in devices])

@app.cli.command("init-db")
def init_db():
    initialize()


def initialize():
    db.create_all()
    columns = {col["name"] for col in db.inspect(db.engine).get_columns("device")}
    with db.engine.begin() as conn:
        if "mac_address" not in columns:
            conn.execute(db.text("ALTER TABLE device ADD COLUMN mac_address VARCHAR(32)"))
            conn.execute(db.text("CREATE INDEX IF NOT EXISTS ix_device_mac_address ON device (mac_address)"))
        if "hardware_id" not in columns:
            conn.execute(db.text("ALTER TABLE device ADD COLUMN hardware_id VARCHAR(64)"))
            conn.execute(db.text("CREATE INDEX IF NOT EXISTS ix_device_hardware_id ON device (hardware_id)"))
        if "os_user" not in columns:
            conn.execute(db.text("ALTER TABLE device ADD COLUMN os_user VARCHAR(100)"))
        client_cols = {col["name"] for col in db.inspect(conn).get_columns("client")}
        if "device_id" not in client_cols:
            conn.execute(db.text("ALTER TABLE client ADD COLUMN device_id VARCHAR(100)"))
    username = os.getenv("ADMIN_USERNAME", "admin")
    password = os.environ["ADMIN_PASSWORD"]
    if not User.query.filter_by(username=username).first():
        db.session.add(User(username=username, password_hash=generate_password_hash(password), role="admin"))
    db.session.commit()
    local = os.getenv("LOCAL_USERNAME", "engineer")
    if os.getenv("LOCAL_PASSWORD") and not User.query.filter_by(username=local).first():
        db.session.add(User(username=local, role="local", device_id=os.getenv("DEVICE_ID", "LAB-HOST"),
                            password_hash=generate_password_hash(os.environ["LOCAL_PASSWORD"])))
        db.session.commit()

@app.cli.command("create-local-user")
def create_local_user():
    username = input("Local username: ").strip()
    password = input("Password: ")
    device_id = input("Device ID (must match the agent): ").strip()
    if User.query.filter_by(username=username).first():
        print("Username already exists.")
        return
    db.session.add(User(username=username, password_hash=generate_password_hash(password),
                        role="local", device_id=device_id))
    db.session.commit()
    print("Local user created.")

enrollment.configure(app, db, record)
app_management.configure(db)
control.configure(app, db, Device, User, report_lock)

if __name__ == "__main__":
    import uvicorn
    import socket
    with app.app_context():
        initialize()
        control.initialize()
    agent_predictive.train()
    server = uvicorn.Server(uvicorn.Config(control.api, access_log=False))
    listeners = []
    for address in [("0.0.0.0", 5000), ("127.0.0.1", 8000)]:
        listener = socket.socket()
        listener.bind(address)
        listeners.append(listener)
    threading.Thread(target=network.watch, daemon=True).start()
    threading.Thread(target=monitor_host, daemon=True).start()
    server.run(sockets=listeners)
