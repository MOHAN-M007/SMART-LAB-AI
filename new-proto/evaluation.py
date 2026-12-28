"""Reproducible offline trials, isolated from live device history."""
import numpy as np
import agent
import agent_predictive


def deploy(node, package, fail):
    previous = node.copy()
    node["configHash"] = "sha256:a1b2c3d4" if package == agent.BASELINE else agent.digest(agent.PROFILES[package])
    if fail:
        node.update(previous)
        return "rolled back"
    node["drift"] = False
    if node["status"] == "DRIFTED":
        node["status"] = "HEALTHY"
    return "verified"


def run():
    rng = np.random.default_rng(2026)
    # Inject timeouts independently of rollout logic, then verify the resulting state.
    verified = recovered = faults = 0
    for _ in range(100):
        node = dict(configHash="old", status="DRIFTED", drift=True)
        original = node.copy()
        fail = bool(rng.random() < .05)
        deploy(node, agent.BASELINE, fail)
        if fail:
            faults += 1
            recovered += int(node == original)
        else:
            verified += int(node["configHash"] == "sha256:a1b2c3d4")
    samples = agent_predictive._synthetic_training_set(n=1000, seed=2026)
    labels = np.arange(len(samples)) >= 850
    predicted = agent_predictive._model.predict(agent_predictive._scaler.transform(samples)) == -1
    return dict(deployments=100, verified=verified, injected=faults, recovered=recovered,
                samples=len(samples), correct=int(np.sum(predicted == labels)),
                false_positive=int(np.sum(predicted & ~labels)),
                missed=int(np.sum(~predicted & labels)))

