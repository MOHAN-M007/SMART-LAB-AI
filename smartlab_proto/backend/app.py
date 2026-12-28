"""
SmartLab AI — backend orchestrator.

Runs a background scheduler thread that, every SAMPLE_INTERVAL
seconds:
  1. Monitoring Agent collects real host telemetry + simulated fleet
  2. Security Agent runs real rolling z-score anomaly detection
  3. Predictive Maintenance Agent runs real IsolationForest inference
  4. Hybrid Decision Engine fuses (2) and (3) into Monitoring/Warning/Alert
  5. Recovery Agent reacts autonomously to Alert-level decisions
  6. Software Management Agent advances any queued deployments

Exposes a small REST API consumed by the dashboard frontend.
"""
import time
import threading
import random
from flask import Flask, jsonify, request, send_from_directory
from flask_cors import CORS

import db
import agent_monitoring as monitoring
import agent_security as security
import agent_predictive as predictive
import agent_software as software
import agent_recovery as recovery
import decision_engine

SAMPLE_INTERVAL = 3.0

app = Flask(__name__, static_folder="../frontend", static_url_path="")
CORS(app)

_state_lock = threading.Lock()
_latest = {
    "telemetry": [],
    "security_events": [],
    "predictions": [],
    "decisions": [],
    "recovery_actions": [],
    "cycle": 0,
    "last_update": None,
}

_spike_machine_override = {"machine_id": None, "until": 0}


def scheduler_loop():
    while True:
        try:
            run_cycle()
        except Exception as e:
            print("scheduler error:", e)
        time.sleep(SAMPLE_INTERVAL)


def run_cycle():
    spike = None
    if _spike_machine_override["machine_id"] and time.time() < _spike_machine_override["until"]:
        spike = _spike_machine_override["machine_id"]
    elif _spike_machine_override["machine_id"]:
        _spike_machine_override["machine_id"] = None

    samples = monitoring.collect_all(spike_machine=spike)
    sec_events = security.scan_all(samples)
    predictions = predictive.score_all(samples)
    decisions = decision_engine.fuse_all(predictions, sec_events)
    recovery_outcomes = recovery.process_decisions(decisions)
    software.tick()
    neighbors = monitoring.network_neighbors()

    with _state_lock:
        _latest["telemetry"] = samples
        _latest["neighbors"] = neighbors
        _latest["security_events"] = sec_events
        _latest["predictions"] = predictions
        _latest["decisions"] = decisions
        _latest["recovery_actions"] = recovery_outcomes
        _latest["cycle"] += 1
        _latest["last_update"] = time.time()


# ---------------- API ----------------

@app.route("/api/state")
def api_state():
    with _state_lock:
        snapshot = dict(_latest)
    return jsonify(snapshot)


@app.route("/api/history/telemetry")
def api_history_telemetry():
    machine_id = request.args.get("machine_id", monitoring.REAL_MACHINE_ID)
    limit = int(request.args.get("limit", 40))
    rows = db.query(
        "SELECT ts, cpu_pct, mem_pct, disk_pct FROM telemetry WHERE machine_id = ? ORDER BY ts DESC LIMIT ?",
        (machine_id, limit),
    )
    return jsonify(list(reversed(rows)))


@app.route("/api/machines")
def api_machines():
    rows = db.query("SELECT * FROM machines ORDER BY machine_id")
    return jsonify(rows)


@app.route("/api/security/events")
def api_security_events():
    limit = int(request.args.get("limit", 25))
    rows = db.query("SELECT * FROM security_events ORDER BY ts DESC LIMIT ?", (limit,))
    return jsonify(rows)


@app.route("/api/predictions/latest")
def api_predictions_latest():
    rows = db.query("""
        SELECT p.* FROM predictions p
        INNER JOIN (
            SELECT machine_id, MAX(ts) as max_ts FROM predictions GROUP BY machine_id
        ) latest ON p.machine_id = latest.machine_id AND p.ts = latest.max_ts
        ORDER BY p.failure_risk DESC
    """)
    return jsonify(rows)


@app.route("/api/decisions/latest")
def api_decisions_latest():
    rows = db.query("""
        SELECT d.* FROM decisions d
        INNER JOIN (
            SELECT machine_id, MAX(ts) as max_ts FROM decisions GROUP BY machine_id
        ) latest ON d.machine_id = latest.machine_id AND d.ts = latest.max_ts
        ORDER BY d.score DESC
    """)
    return jsonify(rows)


@app.route("/api/deployments", methods=["GET"])
def api_deployments_get():
    return jsonify({
        "recent": software.recent_deployments(30),
        "stats": software.deployment_stats(),
    })


@app.route("/api/deployments", methods=["POST"])
def api_deployments_post():
    body = request.get_json(force=True)
    package = body.get("package", "unspecified-package")
    machine_ids = body.get("machine_ids") or monitoring.all_machine_ids()
    ids = software.queue_bulk_deployment(machine_ids, package)
    return jsonify({"queued": ids, "count": len(ids)})


@app.route("/api/recovery/actions")
def api_recovery_actions():
    return jsonify({
        "recent": recovery.recent_actions(20),
        "stats": recovery.recovery_stats(),
    })


@app.route("/api/simulate/spike", methods=["POST"])
def api_simulate_spike():
    """Lets the dashboard trigger a real load spike on a simulated
    machine, so a reviewer can watch the whole pipeline — Monitoring
    -> Security -> Predictive -> Decision -> Recovery — react live."""
    body = request.get_json(force=True)
    machine_id = body.get("machine_id")
    duration = float(body.get("duration_seconds", 18))
    if machine_id not in monitoring.SIMULATED_MACHINES:
        return jsonify({"error": "unknown simulated machine_id"}), 400
    _spike_machine_override["machine_id"] = machine_id
    _spike_machine_override["until"] = time.time() + duration
    return jsonify({"ok": True, "machine_id": machine_id, "duration_seconds": duration})


@app.route("/api/stats/summary")
def api_stats_summary():
    dep_stats = software.deployment_stats()
    rec_stats = recovery.recovery_stats()

    total_predictions = db.query("SELECT COUNT(*) as n FROM predictions")[0]["n"]
    total_telemetry = db.query("SELECT COUNT(*) as n FROM telemetry")[0]["n"]

    return jsonify({
        "monitoring_samples": total_telemetry,
        "deployment_success_rate": dep_stats["success_rate"],
        "deployment_total": dep_stats["total"],
        "recovery_success_rate": rec_stats["success_rate"],
        "recovery_total": rec_stats["total"],
        "prediction_count": total_predictions,
        "machines_tracked": len(monitoring.all_machine_ids()),
    })


# ---------------- static frontend ----------------

@app.route("/")
def index():
    return send_from_directory(app.static_folder, "index.html")


def bootstrap():
    db.init_db(reset=True)
    predictive.train()
    # seed a handful of deployments so the panel isn't empty on first load
    software.queue_bulk_deployment(monitoring.SIMULATED_MACHINES[:3], "security-patch-2026.09")
    # run a couple of immediate cycles so charts have data on first paint
    for _ in range(6):
        run_cycle()
        software.tick()
        time.sleep(0.05)

    t = threading.Thread(target=scheduler_loop, daemon=True)
    t.start()


if __name__ == "__main__":
    bootstrap()
    app.run(host="0.0.0.0", port=5055, debug=False, use_reloader=False)
