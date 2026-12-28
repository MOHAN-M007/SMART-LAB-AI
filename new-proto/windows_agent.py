"""SmartLab Windows client. Run as the signed-in lab user."""
import json
import os
import platform
from pathlib import Path
from queue import SimpleQueue
import secrets
import shutil
import socket
import subprocess
import sys
import threading
import time
import tkinter as tk
from tkinter import messagebox
import winreg

import requests
import win32api
import win32con as wc
import win32crypt
import win32event
import win32gui as gui
from cryptography.fernet import InvalidToken

import agent
import pairing
import software

ROOT = Path(os.environ["LOCALAPPDATA"]) / "SmartLabAgent"
EXE = ROOT / "SmartLab-Agent.exe"
SETTINGS = ROOT / "connection.bin"
agent.CONFIG = ROOT / "smartlab-profile.json"
RUN = r"Software\Microsoft\Windows\CurrentVersion\Run"
NAME = "SmartLab Agent"
events = SimpleQueue()


def exchange(host, identifier, key, message):
    nonce = secrets.token_hex(16)
    with requests.Session() as client:
        client.trust_env = False
        response = client.post(f"{pairing.server_url(host)}/api/agent",
                               json=dict(id=identifier, data=pairing.pack(key, dict(message, nonce=nonce))),
                               allow_redirects=False, timeout=10)
        response.raise_for_status()
        result = pairing.unpack(key, response.json()["data"])
        if result["nonce"] != nonce:
            raise InvalidToken
        return result


def enroll(code):
    host, identifier, key = pairing.parse(code)
    profile = {
        "mac_address": agent.get_mac_address(),
        "hardware_id": agent.get_hardware_id(),
        "os_user": agent.get_os_username(),
        "computer_name": socket.gethostname(),
        "os_name": f"{platform.system()} {platform.release()}",
    }
    reply = exchange(host, identifier, key, profile)
    return dict(host=host, device=reply["device"], key=reply["key"])


def transmit(account, **message):
    return exchange(account["host"], account["device"], account["key"],
                    dict(message, counter=time.time_ns()))


def save(account):
    ROOT.mkdir(parents=True, exist_ok=True)
    buffer = win32crypt.CryptProtectData(json.dumps(account).encode(), NAME, None, None, None, 1)
    temp = SETTINGS.with_suffix(".tmp")
    temp.write_bytes(buffer)
    temp.replace(SETTINGS)


def read():
    if SETTINGS.exists():
        return json.loads(win32crypt.CryptUnprotectData(SETTINGS.read_bytes(), None, None, None, 1)[1])


def startup(enabled):
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, RUN) as key:
        if enabled:
            if Path(sys.executable).resolve() != EXE.resolve():
                ROOT.mkdir(parents=True, exist_ok=True)
                temp = EXE.with_suffix(".new")
                shutil.copyfile(sys.executable, temp)
                temp.replace(EXE)
            winreg.SetValueEx(key, NAME, 0, winreg.REG_SZ, f'"{EXE}" --tray')
        else:
            try:
                winreg.DeleteValue(key, NAME)
            except FileNotFoundError:
                pass


def remove_files():
    for path in (SETTINGS, agent.CONFIG, EXE.with_suffix(".new")):
        path.unlink(missing_ok=True)
    if EXE.exists():
        # The one-file launcher holds its installed image open until exit.
        shell = Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"
        cleanup = """
        $installed = Join-Path $env:LOCALAPPDATA 'SmartLabAgent\\SmartLab-Agent.exe'
        for ($attempt=0; $attempt -lt 30; $attempt++) {
            if (!(Test-Path -LiteralPath $installed)) { break }
            try { Remove-Item -LiteralPath $installed -ErrorAction Stop; break }
            catch { Start-Sleep -Seconds 1 }
        }
        """
        subprocess.Popen([str(shell), "-NoProfile", "-NonInteractive", "-Command", cleanup],
                         creationflags=subprocess.CREATE_NO_WINDOW)


def monitor(account, stop):
    worker = software.SoftwareWorker()
    agent.DEVICE_ID = account["device"]
    while not stop.is_set():
        start = time.monotonic()
        cost = software.network_cost()
        limited = cost != "unrestricted"
        interval = 30 if limited else 5
        try:
            metrics = agent.collect_metrics()
            if stop.is_set():
                return
            result = transmit(account, metrics=dict(metrics, software=worker.poll(cost)))
            if stop.is_set():
                return
            worker.accept(result["software"])
            if result["job"]:
                agent.install(result["job"])
            label = "Downloads held" if limited else "Ready"
            events.put(("status", f"Connected  /  {cost.capitalize()}\n{label}  ·  Reporting every {interval}s"))
        except requests.HTTPError as exc:
            if exc.response is not None and exc.response.status_code == 401:
                events.put(("revoked", "Access revoked or replaced by a new pairing. Click Disconnect and pair again."))
                return
            events.put(("status", "Connection interrupted. Retrying automatically."))
        except (OSError, ValueError, KeyError, InvalidToken, RuntimeError):
            events.put(("status", "Connection interrupted. Retrying automatically."))
        stop.wait(max(1, interval - time.monotonic() + start))


class Window:
    def __init__(self):
        self.root = tk.Tk()
        self.root.title(NAME)
        self.root.configure(bg="#0b1325", padx=28, pady=25)
        self.root.resizable(False, False)
        self.root.protocol("WM_DELETE_WINDOW", self.hide)
        self.account = read()
        self.stop = threading.Event()
        self.login = tk.BooleanVar(value=self.account.get("login", True) if self.account else True)
        self.status = tk.StringVar()
        self.brand = self.label("SMARTLAB   /   DEVICE AGENT", 10, "#59dcee")
        self.title = self.label("", 19, "#ffffff")
        self.description = self.label("", 10)
        self.code = tk.Entry(self.root, width=36, font=("Consolas", 13), relief="flat")
        self.check = tk.Checkbutton(self.root, text="Start when I sign in to Windows", variable=self.login,
                                    bg="#0b1325", fg="white", selectcolor="#26344a", activebackground="#26344a",
                                    activeforeground="white", font=("Segoe UI", 10), command=self.change_login)
        self.action = self.button("Connect", self.connect)
        self.info = self.label("", 10, "#59dcee")
        self.info.config(textvariable=self.status)
        self.controls = tk.Frame(self.root, bg="#0b1325")
        for text, command in [("Hide to tray", self.hide), ("Exit", self.quit), ("Uninstall", self.uninstall)]:
            tk.Button(self.controls, text=text, command=command, relief="flat", bg="#23314b",
                      fg="white", padx=10, pady=6).pack(side="left", padx=3)
        self.create_tray()
        self.render()
        if self.account:
            self.begin()
            if "--tray" in sys.argv:
                self.hide()
        self.root.after(200, self.process)

    def label(self, text, size, color="#b7c6dc"):
        return tk.Label(self.root, text=text, font=("Segoe UI", size), bg="#0b1325", fg=color,
                        justify="left", wraplength=395, anchor="w")

    def button(self, text, command):
        return tk.Button(self.root, text=text, command=command, bg="#54d5eb", fg="#08172d",
                         font=("Segoe UI", 11, "bold"), relief="flat", pady=7)

    def render(self):
        for widget in self.root.winfo_children():
            widget.pack_forget()
        self.brand.pack(anchor="w")
        if self.account:
            self.title.config(text=self.account["device"])
            self.description.config(text="SmartLab server  /  " + self.account["host"])
            self.action.config(text="Disconnect", command=self.disconnect, state="normal")
        else:
            self.title.config(text="Connect this computer")
            self.description.config(text="Paste the code from Applications. Connecting shares device health and installed apps, and allows your lab administrator to schedule catalog installs and monitoring profiles.")
            self.action.config(text="Connect", command=self.connect, state="normal")
        self.title.pack(anchor="w", pady=(12,4))
        self.description.pack(anchor="w", pady=(0,12))
        if not self.account:
            self.code.pack(fill="x", ipady=7)
            self.code.focus_set()
        self.check.pack(anchor="w", pady=10)
        self.action.pack(fill="x")
        self.info.pack(anchor="w", pady=10)
        self.controls.pack(anchor="w")

    def change_login(self):
        if self.account:
            startup(self.login.get())
            self.account["login"] = self.login.get()
            save(self.account)

    def begin(self):
        self.stop = threading.Event()
        self.status.set("Connecting...")
        threading.Thread(target=monitor, args=(self.account, self.stop), daemon=True).start()

    def connect(self):
        code = self.code.get().strip()
        try:
            host, _, _ = pairing.parse(code)
        except (ValueError, TypeError):
            self.status.set("Paste the complete pairing code from Applications.")
            return
        self.action.config(state="disabled")
        self.status.set("Pairing with " + host)
        def pair():
            try:
                events.put(("paired", enroll(code)))
            except requests.HTTPError:
                events.put(("error", "Code expired or used. Create a fresh code."))
            except (OSError, InvalidToken, KeyError, ValueError):
                events.put(("error", "Check server access, network and computer clock."))
        threading.Thread(target=pair, daemon=True).start()

    def disconnect(self):
        self.stop.set()
        startup(False)
        if self.account:
            try:
                transmit(self.account, disconnect=True)
            except (OSError, InvalidToken, ValueError, KeyError):
                pass
        SETTINGS.unlink(missing_ok=True)
        self.account = None
        self.login.set(False)
        self.status.set("Disconnected.")
        self.render()

    def uninstall(self):
        if messagebox.askyesno(NAME, "Disconnect and remove the installed agent and its settings?"):
            self.disconnect()
            remove_files()
            self.quit()

    def hide(self):
        self.root.withdraw()

    def show(self, hwnd, msg, wparam, event):
        if event not in (wc.WM_LBUTTONUP, wc.WM_RBUTTONUP):
            return 0
        self.root.deiconify()
        self.root.lift()
        self.root.focus_force()
        return 0

    def create_tray(self):
        cls = gui.WNDCLASS()
        cls.hInstance = win32api.GetModuleHandle(None)
        cls.lpszClassName = "SmartLabAgentTray"
        cls.lpfnWndProc = {wc.WM_USER+1:self.show}
        gui.RegisterClass(cls)
        self.hwnd = gui.CreateWindow(cls.lpszClassName, NAME, 0, 0, 0, 0, 0, 0, 0, cls.hInstance, None)
        icon = gui.LoadIcon(0, wc.IDI_APPLICATION)
        flags = gui.NIF_ICON | gui.NIF_MESSAGE | gui.NIF_TIP
        gui.Shell_NotifyIcon(gui.NIM_ADD, (self.hwnd, 1, flags, wc.WM_USER+1, icon, NAME))

    def process(self):
        while not events.empty():
            kind, value = events.get()
            if kind == "paired":
                self.account = value
                self.code.delete(0, "end")
                self.change_login()
                self.render()
                self.begin()
            if kind == "error":
                self.status.set(value)
                self.action.config(state="normal")
            if kind == "status" and self.account:
                self.status.set(value)
            if kind == "revoked" and self.account:
                self.stop.set()
                self.status.set(value)
        self.root.after(200, self.process)

    def quit(self):
        self.stop.set()
        gui.Shell_NotifyIcon(gui.NIM_DELETE, (self.hwnd, 1))
        self.root.destroy()


if __name__ == "__main__":
    mutex = win32event.CreateMutex(None, False, "Local\\SmartLabAgent")
    if win32api.GetLastError() == 183:
        hwnd = gui.FindWindow("SmartLabAgentTray", NAME)
        if hwnd:
            gui.PostMessage(hwnd, wc.WM_USER+1, 0, wc.WM_LBUTTONUP)
    else:
        window = Window()
        window.root.mainloop()

