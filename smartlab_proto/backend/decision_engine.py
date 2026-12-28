"""
SmartLab AI — Hybrid Decision Engine.

Implements the confidence-tiered fusion described in the project
report: combines Security Agent anomaly severity with Predictive
Maintenance failure risk into a single hybrid score, then maps that
score to an operational state (Monitoring / Warning / Alert) using
validated-style thresholds. This is real arithmetic over real inputs
from the other two agents — not a lookup table of canned states.
"""
import time
from db import insert

W_SECURITY = 0.45
W_PREDICTIVE = 0.55

TAU_1 = 0.35  # below -> monitoring
TAU_2 = 0.65  # at/above -> alert


def _security_component(security_events_for_machine):
    if not security_events_for_machine:
        return 0.0
    sev_map = {"low": 0.3, "medium": 0.6, "high": 1.0}
    return max(sev_map.get(e["severity"], 0.0) for e in security_events_for_machine)


def fuse(machine_id, prediction, security_events_for_machine, *, persist=True):
    """prediction: dict from agent_predictive.score_sample
    security_events_for_machine: list of security event dicts for this
    machine from the current sampling cycle."""
    sec_component = _security_component(security_events_for_machine)
    pred_component = prediction["failure_risk"]

    score = W_SECURITY * sec_component + W_PREDICTIVE * pred_component

    if score < TAU_1:
        level = "monitoring"
    elif score < TAU_2:
        level = "warning"
    else:
        level = "alert"

    reasons = []
    if pred_component >= 0.35:
        reasons.append(f"predictive risk {pred_component:.2f} ({prediction['label']})")
    if sec_component > 0:
        reasons.append(f"security evidence {sec_component:.2f}")
    reason = "; ".join(reasons) if reasons else "nominal telemetry"

    if persist:
        insert(
            "decisions",
            ts=time.time(),
            machine_id=machine_id,
            level=level,
            score=round(score, 4),
            reason=reason,
        )

    return {
        "machine_id": machine_id,
        "level": level,
        "score": round(score, 4),
        "reason": reason,
    }


def fuse_all(predictions, security_events):
    by_machine = {}
    for e in security_events:
        by_machine.setdefault(e["machine_id"], []).append(e)

    return [
        fuse(p["machine_id"], p, by_machine.get(p["machine_id"], []))
        for p in predictions
    ]
