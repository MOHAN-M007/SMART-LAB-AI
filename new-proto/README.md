# SmartLab AI live console

Keep this folder next to smartlab_proto. The server imports its monitoring, security, prediction, decision and recovery modules. The standalone HTML file is the original simulation. Flask serves the integrated interface from templates and static.

## Start or restart

From new-proto in PowerShell, run the following when the server is stopped.

```powershell
..\.venv\Scripts\python.exe app.py
```

Open http://localhost:5000. The server initializes the database once and samples its host every five seconds by default. Use the usernames and initial passwords in the local .env file. The engineer account is bound to LAB-HOST. Password changes in .env apply only when creating accounts.

This installation uses SQLite in instance/smartlab.db. For a fresh environment install requirements.txt and copy .env.example to .env, setting unique secrets and passwords. To use an existing MySQL database, set DATABASE_URL to its SQLAlchemy connection URI before starting. Keep the same database URL across restarts to retain users and history.

## Add computers

### Windows x64

On the server open Applications, select the Wi-Fi, hotspot or Ethernet address shared with the target computer and click Create pairing code. Open the displayed download link on that computer. Run SmartLab-Agent.exe, paste the one-use code within ten minutes and select Connect. Keep the server available at that address. If it changes, disconnect and pair with the new address.

The EXE includes its runtime. It stores the device credential under the signed-in Windows account using DPAPI. The checkbox controls launching at user sign-in. Click the tray icon to reopen the window. Disconnect clears the local credential and requests server revocation. Uninstall removes the installed copy and settings. The downloaded EXE can be deleted separately. Disconnecting offline leaves the server registration until it is managed separately.

When Windows reports metered or unknown cost, the packaged agent sends telemetry every 30 seconds and schedules inventory checks every 30 minutes. On unrestricted connections the defaults are five seconds and five minutes. Explicit inventory refreshes still run. Pending WinGet downloads wait for unrestricted service. Switching networks does not interrupt an installer already running.

### Python clients

The original source bundle is still available to administrators at /api/software/agent.zip. Extract agent.py and software.py together. On Windows use the EXE for automatic cost detection. When running the Python source, install winrt-Windows.Networking.Connectivity on Windows for cost detection. Set a unique device ID and server address.

```powershell
python -m pip install psutil requests
$env:SMARTLAB_SERVER="http://SERVER_COMPUTER_IP:5000"
$env:AGENT_API_KEY=Read-Host "Agent key"
$env:DEVICE_ID="LAB-PC-01"
python agent.py
```

The agent reports while running. After 90 seconds without reports the dashboard marks the device offline. Windows neighbor entries can include stale or virtual addresses. Only the agent supplies remote telemetry.

Create a device-specific engineer account on the server with the matching device ID.

```powershell
..\.venv\Scripts\python.exe -m flask --app app create-local-user
```

## Interpreting results

The rolling anomaly detector needs five prior samples per machine. The Isolation Forest trains on synthetic data. Risk scores indicate unusual telemetry. Alert responses are suggested actions for staff. Sharing a file makes it available for download. The one-minute RAM projection extrapolates the recent trend. A single Uvicorn process serves FastAPI and the Flask interface on port 5000, plus loopback port 8000. Use /docs on the same hostname as your signed-in dashboard. API clients can POST username and password as JSON to /api/auth/login and send the returned session cookie and X-CSRF-Token header for changes.

## Administrator workflows

- Live shows current reports and network neighbors. Pausing a live agent suspends processing for that stage across the lab. Resume it in AI agents. A paused collector stops accepting readings and dispatching jobs.
- Select online devices and apply a built-in SmartLab profile. Baseline enables network, disk I/O and temperature reporting. Low overhead drops the last two. Copies of agent.py from before this update require replacement for profiles. Each agent writes smartlab-profile.json beside the script and must have write access there.
- Devices receive profiles in sequence on heartbeat and confirm the hash in the next report. A local health check failure restores the saved file. Missing confirmation expires after 90 seconds once the job reaches the front of the queue. Use Restore previous on verified changes to reapply a prior known profile. Auto-repair is opt-in and reconciles drift against the last approved profile.
- Demo uses six simulated nodes. Select Lab-Node-04 and apply Baseline to clear drift. Check Fail health check to test rollback. Reset sample nodes restores the original dataset.
- Evaluation uses a fixed random seed and holds the trained model constant. It compares Isolation Forest anomaly labels against 850 synthetic normal and 150 synthetic pre-failure samples from a separate seed. The 100 deployment trials inject timeouts at a configured 5% probability. The resulting rates describe these fixtures only.


## Applications

Sign in as admin and open Applications. Check devices refreshes software and Defender status on the next connected heartbeat. Inventory also refreshes every five minutes. Windows checks registered system software, the agent account and available Store packages. Debian uses installed dpkg records. Portable executables and private installations under other user accounts can be absent.

Choose one or more catalog entries and target computers. The summary shows which selections are already present. Set a future local time or leave it blank for the next heartbeat. A disconnected device receives due work after reconnecting. Pending jobs can be cancelled. A paused deployment agent delays dispatch. Installations run one at a time per computer. The client checks again before launching the package manager and verifies the resulting inventory. An overdue receipt requires review before scheduling again.

Windows uses exact WinGet IDs from the built-in catalog with upgrades disabled. Installers that require consent, extra privileges or unavailable sources may fail. Debian installation requires an already privileged agent and the corresponding package in the configured apt repositories. Python 3 accepts any detected Python 3 version and uses Python 3.12 for a missing Windows installation.

The first scan establishes the list for comparison. Later additions appear under New since review. Name rules use case-insensitive whole words or phrases. Review matches before deciding whether an app violates lab policy. Marking new apps reviewed keeps rule matches visible. Defender reports status, signature age and last quick scan age. Inventory refresh reads status only.

## Network devices

The administrator view groups Windows IPv4 and IPv6 neighbors by local Wi-Fi, hotspot and Ethernet interface. Addresses sharing a MAC on a link are grouped. Gateways appear separately from client totals. Recently seen entries may be stale. The server can only display peers visible to Windows or reporting through SmartLab. A router client list is needed for complete coverage of isolated clients. Bluetooth, WSL and VirtualBox adapters are excluded.

## Rebuild the Windows client

From new-proto on Windows x64 with a separate Python 3.13 build environment, install pyinstaller, pywin32, cryptography, requests, psutil and winrt-Windows.Networking.Connectivity. Run the following command before launching the server.

```powershell
python -m PyInstaller --onefile --windowed --noupx --name SmartLab-Agent --distpath . --collect-submodules winrt.windows.networking.connectivity windows_agent.py
```
