"""
SmartLab AI — Predictive Maintenance Agent.

Trains a real scikit-learn Isolation Forest on synthetic historical
telemetry (labelled healthy vs. pre-failure patterns), then scores
live telemetry samples at inference time. The model, training data,
and scoring are all real computation — only the historical dataset
used to train it is synthetic, since no physical lab machines are
attached to this prototype.
"""
import numpy as np
from sklearn.ensemble import IsolationForest
from sklearn.preprocessing import StandardScaler
import time
import json
from db import insert

FEATURES = ["cpu_pct", "mem_pct", "disk_pct", "cpu_delta", "mem_delta", "disk_trend"]

_model = None
_scaler = None

# rolling history per machine, for delta/trend features
_history = {}
HISTORY_LEN = 8


def _synthetic_training_set(n=1200, seed=7):
    """Generate plausible healthy-machine telemetry plus a smaller
    fraction of pre-failure patterns (disk trending up, CPU/mem
    erratic) so Isolation Forest learns a real decision boundary."""
    rng = np.random.default_rng(seed)
    rows = []

    n_healthy = int(n * 0.85)
    for _ in range(n_healthy):
        cpu = rng.normal(28, 10)
        mem = rng.normal(45, 12)
        disk = rng.uniform(20, 75)
        cpu_delta = rng.normal(0, 4)
        mem_delta = rng.normal(0, 3)
        disk_trend = rng.normal(0, 0.05)
        rows.append([cpu, mem, disk, cpu_delta, mem_delta, disk_trend])

    n_prefail = n - n_healthy
    for _ in range(n_prefail):
        # pre-failure signature: disk pressure climbing, erratic cpu/mem
        cpu = rng.normal(70, 18)
        mem = rng.normal(80, 12)
        disk = rng.uniform(80, 99)
        cpu_delta = rng.normal(15, 10)
        mem_delta = rng.normal(10, 6)
        disk_trend = rng.normal(0.6, 0.3)
        rows.append([cpu, mem, disk, cpu_delta, mem_delta, disk_trend])

    X = np.clip(np.array(rows), 0, None)
    X[:, :3] = np.clip(X[:, :3], 0, 100)
    return X


def train():
    """Fit the model once at startup. Real sklearn training, run on
    synthetic historical data (see module docstring)."""
    global _model, _scaler
    X = _synthetic_training_set()
    _scaler = StandardScaler().fit(X)
    Xs = _scaler.transform(X)
    _model = IsolationForest(
        n_estimators=200,
        contamination=0.15,
        random_state=42,
    ).fit(Xs)
    return _model


def _update_history(machine_id, cpu, mem, disk):
    h = _history.setdefault(machine_id, [])
    h.append((cpu, mem, disk))
    if len(h) > HISTORY_LEN:
        h.pop(0)

    if len(h) >= 2:
        prev = h[-2]
        cpu_delta = cpu - prev[0]
        mem_delta = mem - prev[1]
    else:
        cpu_delta = 0.0
        mem_delta = 0.0

    if len(h) >= 3:
        disk_trend = (h[-1][2] - h[0][2]) / len(h)
    else:
        disk_trend = 0.0

    return cpu_delta, mem_delta, disk_trend


def score_sample(sample, *, persist=True):
    """Run real inference on one telemetry sample. Returns a risk
    score in [0,1] and a discrete label."""
    if _model is None:
        train()

    cpu, mem, disk = sample["cpu_pct"], sample["mem_pct"], sample["disk_pct"]
    cpu_delta, mem_delta, disk_trend = _update_history(sample["machine_id"], cpu, mem, disk)

    x = np.array([[cpu, mem, disk, cpu_delta, mem_delta, disk_trend]])
    xs = _scaler.transform(x)

    # decision_function: higher = more normal. Convert to a 0..1 risk score.
    raw = _model.decision_function(xs)[0]
    # empirically raw ranges roughly [-0.25, 0.25] for this model/data; squash to risk
    risk = float(np.clip(0.5 - raw * 1.6, 0.0, 1.0))

    if risk < 0.35:
        label = "healthy"
    elif risk < 0.65:
        label = "at_risk"
    else:
        label = "failure_likely"

    # feature attribution: which fields deviate most from the healthy mean
    feature_vals = dict(zip(FEATURES, x[0].tolist()))
    healthy_ref = {"cpu_pct": 28, "mem_pct": 45, "disk_pct": 45, "cpu_delta": 0, "mem_delta": 0, "disk_trend": 0}
    contributions = sorted(
        FEATURES,
        key=lambda f: abs(feature_vals[f] - healthy_ref[f]),
        reverse=True,
    )[:3]

    if persist:
        insert(
            "predictions",
            ts=time.time(),
            machine_id=sample["machine_id"],
            failure_risk=round(risk, 4),
            label=label,
            top_features=json.dumps(contributions),
        )

    return {
        "machine_id": sample["machine_id"],
        "failure_risk": round(risk, 4),
        "label": label,
        "top_features": contributions,
    }


def score_all(samples):
    return [score_sample(s) for s in samples]
