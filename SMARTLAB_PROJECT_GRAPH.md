# SmartLab AI — Complete Architecture & Copy/Run Migration Graph

> **Note on Graphify:** Graphify indexes connected **GitHub / GitLab / Azure DevOps** repositories. Because `SmartLab_AI_Prototype` is currently a local folder (no `.git` directory), this full graph was built directly from verified local source/import inspection. To also index it in Graphify later, initialize Git, push to a private GitHub repo, and run `index_repository` on it (making sure `.env`, `instance/`, `.venv/`, `.agent-build/`, and `OUTPUT-EXE/` are in `.gitignore`).

---

## 1. High-Level System Architecture

```mermaid
flowchart LR
    subgraph Clients["Remote Lab PCs"]
        EXE["SmartLab-Agent.exe\n(Windows x64, DPAPI + WinRT)"]
        PYA["agent.py + software.py\n(Python CLI client)"]
        BRW["Admin / Engineer Browser\n(http://SERVER_IP:5000)"]
    end

    subgraph Server["Server PC (start_smartlab.bat -> new-proto/app.py)"]
        UV["Uvicorn Server\n0.0.0.0:5000 & 127.0.0.1:8000"]
        FA["FastAPI Layer (control.py)\n/docs, /api/nodes, /api/agents,\n/api/software, /api/pairing,\n/SmartLab-Agent.exe"]
        WS["Flask App via A2WSGI (app.py)\n/login, /admin, /local,\n/admin/users, /admin/upload,\n/api/agent, /api/heartbeat"]
        HOST["Background Thread:\nmonitor_host() every 5s"]
        NET["Background Thread:\nnetwork.watch() -> network.ps1"]
        DB[("SQLite DB\nnew-proto/instance/smartlab.db")]
        UP["Uploaded Files\nnew-proto/uploads/"]
        BIN["Agent Binary\nnew-proto/SmartLab-Agent.exe\nOUTPUT-EXE/SmartLab-Agent.exe"]
    end

    subgraph AI["AI & Decision Engine (smartlab_proto/backend)"]
        SEC["agent_security.py\nRolling z-score detector"]
        PRED["agent_predictive.py\nIsolationForest (synthetic train)"]
        DEC["decision_engine.py\n0.45*security + 0.55*predictive"]
        REC["agent_recovery.py\nSuggested remediation"]
    end

    EXE -- "POST /api/agent\n(Fernet encrypted JSON)" --> WS
    EXE -- "GET / HEAD\n/SmartLab-Agent.exe" --> FA
    PYA -- "POST /api/heartbeat\n(X-Agent-Key)" --> WS
    BRW -- "HTML + CSRF Cookie\n+ Fetch /api/*" --> UV
    UV --> FA
    FA --> WS
    HOST --> WS
    NET --> FA
    WS --> AI
    WS --> DB
    WS --> UP
    FA --> DB
    FA --> BIN
```

---

## 2. File & Module Dependency Graph

```mermaid
flowchart TD
    BAT1["start_smartlab.bat"] --> APP["new-proto/app.py"]
    BAT2["build_exe.bat"] --> WA["new-proto/windows_agent.py"]
    BAT2 --> OUT["OUTPUT-EXE/SmartLab-Agent.exe"]
    BAT2 --> EXESRV["new-proto/SmartLab-Agent.exe"]

    APP --> ENV["new-proto/.env"]
    APP --> DBF["new-proto/instance/smartlab.db"]
    APP --> UPL["new-proto/uploads/"]
    APP --> CTL["new-proto/control.py"]
    APP --> ENR["new-proto/enrollment.py"]
    APP --> AM["new-proto/app_management.py"]
    APP --> NET["new-proto/network.py"]
    APP --> AG["new-proto/agent.py"]

    APP --> SP_SEC["smartlab_proto/backend/agent_security.py"]
    APP --> SP_PRD["smartlab_proto/backend/agent_predictive.py"]
    APP --> SP_REC["smartlab_proto/backend/agent_recovery.py"]
    APP --> SP_DEC["smartlab_proto/backend/decision_engine.py"]

    CTL --> AG
    CTL --> EV["new-proto/evaluation.py"]
    CTL --> NET
    ENR --> AG
    ENR --> CTL
    ENR --> PAIR["new-proto/pairing.py"]
    ENR --> NET
    ENR --> AM
    ENR --> EXESRV
    AM --> CTL
    AM --> SW["new-proto/software.py"]
    AG --> SW
    NET --> NPS["new-proto/network.ps1"]

    WA --> AG
    WA --> PAIR
    WA --> SW

    APP --> T_BASE["templates/base.html"]
    APP --> T_LOGIN["templates/login.html"]
    APP --> T_CON["templates/console.html"]
    APP --> T_LIVE["templates/live.html"]
    T_CON --> T_OPS["templates/operations.html"]
    T_OPS --> T_SW["templates/software.html"]
    T_BASE --> S_CSS["static/dashboard.css & operations.css"]
    T_BASE --> S_ICON["static/lucide.min.js"]
    T_OPS --> S_OPS["static/operations.js"]
    T_OPS --> S_SW["static/software.js"]
```

---

## 3. Device Pairing, Identity & Anti-Duplicate Flow

```mermaid
sequenceDiagram
    actor Admin
    participant UI as "Admin Console (/admin#software)"
    participant Srv as "Server (enrollment.py + app.py)"
    participant DB as "SQLite (smartlab.db)"
    participant PC as "Windows Agent (SmartLab-Agent.exe)"

    Admin->>UI: "Choose LAN IP or paste http(s):// tunnel URL"
    UI->>Srv: "POST /api/pairing?address=..."
    Srv->>DB: "Store Pair(id, key, expires=+10 min)"
    Srv-->>UI: "Pairing code (IPv4 or SL2- URL) + download URL"
    Admin->>PC: "Download SmartLab-Agent.exe & paste code"
    PC->>Srv: "POST /api/agent (mac_address, hardware_id, os_user, computer_name)"
    Srv->>DB: "Match order: 1) hardware_id 2) mac_address 3) PC-MAC 4) unique legacy computer_name"
    alt Existing profile found
        Srv->>DB: "Reuse device_id, rotate Client key, reset counter=0"
    else Brand new device
        Srv->>DB: "Create Device(PC-MAC, os_user, hardware_id) + Client"
    end
    Srv-->>PC: "Encrypted (device_id, Client key)"
    PC->>PC: "Save DPAPI-encrypted connection.bin"
    loop Every 5s (unrestricted) or 30s (metered)
        PC->>Srv: "POST /api/agent (metrics, mac_address, hardware_id, os_user, software)"
        Srv->>DB: "Update Device, Reading, MachineApps, Job"
        Note over Srv,PC: "HTTP 401 stops retry loop & prompts re-pair"
    end
```

---

## 4. Database Schema (`new-proto/instance/smartlab.db`)

```mermaid
erDiagram
    USER {
        int id PK
        string username UK
        string password_hash
        string role "admin or local"
        string device_id "nullable, matches DEVICE.device_id"
    }
    DEVICE {
        int id PK
        string device_id UK "LAB-HOST or PC-MAC"
        string mac_address "indexed, physical non-random"
        string hardware_id "indexed, SHA-256 of MachineGuid"
        string computer_name
        string os_user "default OS login name"
        string os_name
        float cpu_percent
        float ram_percent
        float disk_percent
        float temperature_c
        datetime last_seen "naive UTC"
        string update_status
    }
    READING {
        int id PK
        string device_id FK
        datetime recorded
        float cpu
        float ram
        float risk
        string level
        string detail
        string recovery
    }
    SHARED_FILE {
        int id PK
        string filename
        string stored_name
        datetime uploaded_at
        string target_device "null = all devices"
    }
    PAIR {
        string id PK "SHA-256 of pairing key"
        string key "Fernet key"
        float expires "unix epoch"
    }
    CLIENT {
        string id PK "auth client id"
        string key "Fernet key"
        bigint counter "anti-replay monotonic"
        string device_id "canonical profile alias"
    }
    MACHINE_APPS {
        string device PK
        json snapshot
        float updated
        json additions
        bool refresh
    }
    JOB {
        string id PK "UUID"
        string device
        string package
        float due
        string status
        float started
    }
    CONTROL_STATE {
        int id PK "always 1"
        json payload "paused, live, cost, logs, jobs, demo, automatic, evaluation, app_rules"
    }

    DEVICE ||--o{ READING : "logs"
    DEVICE ||--o{ SHARED_FILE : "targeted by"
    DEVICE ||--o| MACHINE_APPS : "inventory"
    DEVICE ||--o{ JOB : "installs"
    DEVICE ||--o| CLIENT : "authenticated by"
    USER }o--o| DEVICE : "views (local role)"
```

---

## 5. Folder Portability Map — What to Copy to Another PC

| Path | Copy to new PC? | Purpose |
|---|---|---|
| `new-proto\` *(code, `templates\`, `static\`, `requirements.txt`, `network.ps1`, `SmartLab-Agent.exe`)* | **YES (required)** | Main Flask + FastAPI server, UI, and downloadable Windows agent |
| `new-proto\.env` | **YES (keep private)** | Secrets, initial `admin`/`engineer` passwords, `AGENT_API_KEY`, `DATABASE_URL` |
| `new-proto\instance\smartlab.db` | **YES (if keeping data)** | Users, devices, MAC/hardware IDs, history, jobs, app review rules |
| `new-proto\uploads\` | **YES (if keeping files)** | Shared files uploaded via the admin console |
| `smartlab_proto\backend\` | **YES (required)** | Imported by `new-proto\app.py` (`agent_security`, `agent_predictive`, `agent_recovery`, `decision_engine`) |
| `OUTPUT-EXE\SmartLab-Agent.exe` | **Optional (recommended)** | Latest release EXE copy for USB/sharing |
| `start_smartlab.bat` | **YES (required)** | One-click launcher (always runs inside `new-proto\`) |
| `build_exe.bat` | **YES (if rebuilding EXE)** | Rebuilds `new-proto\SmartLab-Agent.exe` and copies to `OUTPUT-EXE\` |
| `.venv\` | **NO (recreate on new PC)** | Tied to the old PC's Python path (Windows Store/local Python path) |
| `.agent-build\` | **NO (recreate only if rebuilding EXE)** | PyInstaller Python 3.13 build venv and cache |
| `instance\smartlab.db.merged-bak` | **NO** | Old backup from before DB pinning |
| `smartlab_proto\backend\smartlab.db` | **NO** | Legacy standalone prototype DB (not used by `new-proto`) |

> **Keep `new-proto\` and `smartlab_proto\` side-by-side** in the same parent folder — `new-proto\app.py` imports `smartlab_proto\backend` via `Path(__file__).resolve().parents[1]`.

---

## 6. Copy & Run on Another Windows PC (Exact Steps)

### Prerequisites on the new PC
- **Python 3.11+** (or 3.12 / 3.13) installed and on `PATH`.
- **Windows Firewall:** Allow inbound TCP port `5000` on Private network if remote lab PCs will connect.

### Step 1 — Copy files
Copy the folder (excluding `.venv\` and `.agent-build\`) to e.g. `C:\SmartLab_AI_Prototype\`.

### Step 2 — Create `.venv` and install packages (PowerShell in project root)
```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install --upgrade pip
.\.venv\Scripts\python.exe -m pip install -r new-proto\requirements.txt
```

### Step 3 — Check `.env`
Verify `new-proto\.env` exists and has `SECRET_KEY`, `ADMIN_USERNAME`, `ADMIN_PASSWORD`, `LOCAL_USERNAME`, `LOCAL_PASSWORD`, `AGENT_API_KEY`, `DATABASE_URL=sqlite:///smartlab.db`, and `DEVICE_ID=LAB-HOST`.
*(If starting fresh without copying `.env`, copy `new-proto\.env.example` to `new-proto\.env` and fill in unique secrets and passwords.)*

### Step 4 — Start the entire project
Double-click **`start_smartlab.bat`** in the project root!
- Automatically `cd`s into `new-proto\`.
- Prints `http://localhost:5000`, API Docs (`/docs`), EXE link (`/SmartLab-Agent.exe`), and the **new PC's LAN IPv4 addresses**.
- Opens `http://localhost:5000` in your browser.

### Step 5 — Reconnect lab PCs (if the server's IP changed)
- On the new server's dashboard: open **Applications**, select the **new PC's IPv4 address** (or paste your public `https://` tunnel URL), and click **Create pairing code**.
- On each client PC running the latest `SmartLab-Agent.exe`: click **Disconnect**, paste the new code, and click **Connect**.
- Because `smartlab.db` keeps each PC's `hardware_id` and `mac_address`, it **reattaches to the exact same device profile** with zero duplicates!

### Optional — Recreate `.agent-build` only if you need to rebuild `SmartLab-Agent.exe`
```powershell
py -3.13 -m venv .agent-build
.\.agent-build\Scripts\python.exe -m pip install pyinstaller pywin32 cryptography requests psutil winrt-Windows.Networking.Connectivity
```
Then double-click **`build_exe.bat`** — it outputs to both `new-proto\SmartLab-Agent.exe` and `OUTPUT-EXE\SmartLab-Agent.exe`.

---

## 7. Quick Reference — Ports, Endpoints & Troubleshooting

| Item | Value / Fix |
|---|---|
| Web Console & Agent API | `http://0.0.0.0:5000` |
| Loopback API Docs (Swagger) | `http://127.0.0.1:8000/docs` or `http://localhost:5000/docs` |
| Agent EXE Download (`GET` & `HEAD`) | `http://<SERVER_IP>:5000/SmartLab-Agent.exe` |
| Pairing & Telemetry (Windows EXE) | `POST /api/agent` (Fernet-encrypted JSON, supports IPv4 & `SL2-` URLs) |
| Legacy Python Client Heartbeat | `POST /api/heartbeat` (`X-Agent-Key` header) |
| Windows Agent local storage | `%LOCALAPPDATA%\SmartLabAgent\connection.bin` (DPAPI-encrypted) |
| `Unable to create process` on `.venv` | You copied the old PC's `.venv\` — delete it and run Step 2 above |
| `WinError 10048` (port 5000/8000 busy) | Check owner: `Get-NetTCPConnection -LocalPort 5000,8000 -State Listen` and stop that PID |
| Other PCs cannot open `:5000` | Allow inbound TCP `5000` in Windows Defender Firewall (Private profile) |
| Agent says *"Access revoked"* (`401`) | Click **Disconnect**, generate a fresh pairing code in **Applications**, and reconnect |
| Old DB split issue | Fixed — `app.py` pins `instance_path` to `new-proto\instance` regardless of cwd |

