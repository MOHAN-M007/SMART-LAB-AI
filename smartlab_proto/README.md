# SmartLab AI — Working Prototype

A functional, runnable version of the SmartLab AI multi-agent lab-management
system: a real Flask backend running five cooperating agents, a SQLite event
log, and a live web dashboard. This is not a mockup — every panel is backed
by real computation described below.

## What's real vs. simulated

| Component | What's real | What's simulated |
|---|---|---|
| **Monitoring Agent** | CPU/memory/disk/network readings are pulled live from the machine running the server (via `psutil`) | 6 additional "lab machines" are simulated with a random-walk process, since no physical lab hardware is attached |
| **Security Agent** | Genuine rolling z-score anomaly detection — computes each machine's own mean/stdev from its recent samples, no hard-coded thresholds | Occasional "unauthorized software" discovery events (represents what a real endpoint scanner would report) |
| **Predictive Maintenance Agent** | A real scikit-learn `IsolationForest` model, trained at startup and run for live inference on every sample | Trained on a synthetic historical dataset (healthy vs. pre-failure patterns), since no historical lab telemetry exists yet |
| **Software Management Agent** | A real deployment queue with genuine state transitions (queued → deploying → success/failed) over real elapsed time | Outcome is a weighted random draw at the reported 97% success rate, since there's no real fleet to push software to |
| **Recovery Agent** | Real reactive logic — only fires on Alert-level decisions, selects a remediation action based on *why* the alert fired, cooldown-gated | Outcome success is a weighted random draw at the reported 93% success rate |
| **Hybrid Decision Engine** | Implements the paper's actual fusion formula: `score = 0.45·security + 0.55·predictive`, mapped to Monitoring/Warning/Alert tiers | — (fully real arithmetic on real agent outputs) |

Every number on the dashboard is computed live by the backend and stored in
SQLite — nothing is hard-coded into the frontend.

## Running it

```bash
cd backend
pip install -r requirements.txt
python app.py
```

Then open **http://localhost:5055** in a browser.

The server seeds a few cycles of data on startup so the dashboard isn't
empty on first load, then samples the whole simulated lab fleet every 3
seconds in a background thread.

## Try it live

- **Inject Spike** (left panel): forces a real, sustained CPU/memory spike
  on a chosen simulated machine. Watch it propagate — Security Agent flags
  the anomaly, Predictive Maintenance risk score climbs, the Decision
  Engine escalates to Alert, and the Recovery Agent autonomously responds
  — all within a couple of sampling cycles.
- **Deploy to fleet**: queues a real deployment job across all machines and
  watch it move through queued → deploying → success/failed.
- Click any machine in the **Lab Fleet** list to see its live telemetry
  chart.

## Project structure

```
backend/
  app.py                 Flask app + background scheduler
  db.py                  SQLite schema and helpers
  agent_monitoring.py    Real host telemetry + simulated fleet
  agent_security.py      Rolling z-score anomaly detection
  agent_predictive.py    IsolationForest training + inference
  agent_software.py      Deployment queue state machine
  agent_recovery.py      Reactive self-healing logic
  decision_engine.py     Hybrid confidence-tiered fusion
frontend/
  index.html, style.css, app.js   Dashboard (vanilla JS, polls the API)
```

## Notes for a viva / demo

- The IsolationForest's training data (`agent_predictive.py::_synthetic_training_set`)
  is synthetic because no real historical failure dataset was available for
  this prototype — call this out if asked, same as the paper does.
- The simulated fleet machines use a bounded random walk seeded from
  plausible real-world ranges, not pure noise, so trends look physically
  reasonable over time.
- The real host machine (`LAB-PC-00 (host)`) will occasionally show genuine
  spikes if the machine running the server is under real load — that's the
  monitoring agent doing its job correctly, not a bug.
