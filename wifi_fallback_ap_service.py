#!/usr/bin/env python3
"""
Raspberry Pi WiFi fallback AP configuration service.
When WiFi is unavailable, starts an AP and web portal for WiFi setup.
Requires NetworkManager: sudo apt install network-manager
"""
import html
import http.server
import json
import os
import socket
import subprocess
import threading
import time
import urllib.parse
from dataclasses import dataclass
from typing import List, Tuple

PORTAL_HOST = "0.0.0.0"
PORTAL_PORT = 8080
AP_SSID = os.environ.get("FALLBACK_AP_SSID", "Pi-Setup")
AP_PASSWORD = os.environ.get("FALLBACK_AP_PASSWORD", "12345678")
AP_CONNECTION_NAME = "fallback-setup-ap"
CHECK_INTERVAL_SECONDS = 15
CONNECT_TIMEOUT_SECONDS = 35

portal_server = None
portal_thread = None
portal_lock = threading.Lock()


def run_cmd(args: List[str], timeout: int = 20) -> Tuple[int, str, str]:
    try:
        proc = subprocess.run(args, text=True, capture_output=True, timeout=timeout, check=False)
        return proc.returncode, proc.stdout.strip(), proc.stderr.strip()
    except subprocess.TimeoutExpired as exc:
        return 124, exc.stdout or "", f"Timeout: {' '.join(args)}"


def nmcli(*args: str, timeout: int = 20) -> Tuple[int, str, str]:
    return run_cmd(["nmcli", *args], timeout=timeout)


def log(message: str) -> None:
    print(f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] {message}", flush=True)


def has_internet() -> bool:
    code, out, _ = nmcli("-t", "-f", "DEVICE,STATE,CONNECTION", "device", "status")
    if code == 0:
        for line in out.splitlines():
            parts = line.split(":")
            if len(parts) >= 3 and parts[0].startswith("wlan") and parts[1] == "connected":
                if parts[2] != AP_CONNECTION_NAME:
                    return True
    try:
        with socket.create_connection(("1.1.1.1", 53), timeout=3):
            return True
    except OSError:
        return False


def get_wifi_device() -> str:
    code, out, err = nmcli("-t", "-f", "DEVICE,TYPE", "device")
    if code != 0:
        raise RuntimeError(f"nmcli device failed: {err}")
    for line in out.splitlines():
        device, _, dev_type = line.partition(":")
        if dev_type == "wifi":
            return device
    raise RuntimeError("No WiFi device found")


def is_ap_running() -> bool:
    code, out, _ = nmcli("-t", "-f", "NAME,TYPE,DEVICE", "connection", "show", "--active")
    if code != 0:
        return False
    return any(line.startswith(f"{AP_CONNECTION_NAME}:802-11-wireless:") for line in out.splitlines())


def start_ap() -> None:
    if is_ap_running():
        return
    wifi_device = get_wifi_device()
    log(f"Starting fallback AP '{AP_SSID}' on {wifi_device}")
    nmcli("connection", "delete", AP_CONNECTION_NAME, timeout=10)
    code, _, err = nmcli(
        "device", "wifi", "hotspot", "ifname", wifi_device,
        "con-name", AP_CONNECTION_NAME, "ssid", AP_SSID,
        "password", AP_PASSWORD, timeout=30,
    )
    if code != 0:
        raise RuntimeError(f"Cannot start hotspot: {err}")
    start_portal()
    log(f"AP ready: SSID={AP_SSID}, password={AP_PASSWORD}, portal=http://10.42.0.1:{PORTAL_PORT}")


def stop_ap() -> None:
    stop_portal()
    if is_ap_running():
        log("Stopping fallback AP")
        nmcli("connection", "down", AP_CONNECTION_NAME, timeout=15)


def scan_wifi() -> List[str]:
    wifi_device = get_wifi_device()
    nmcli("device", "wifi", "rescan", "ifname", wifi_device, timeout=15)
    code, out, _ = nmcli("-t", "-f", "SSID", "device", "wifi", "list", "ifname", wifi_device, timeout=20)
    if code != 0:
        return []
    seen = []
    for raw in out.splitlines():
        ssid = raw.replace("\\:", ":").strip()
        if ssid and ssid not in seen:
            seen.append(ssid)
    return seen[:30]


def configure_wifi(ssid: str, password: str) -> Tuple[bool, str]:
    if not ssid:
        return False, "SSID không được để trống"
    log(f"Trying to connect to WiFi SSID='{ssid}'")
    wifi_device = get_wifi_device()
    code, _, err = nmcli("device", "wifi", "connect", ssid, "password", password, "ifname", wifi_device, timeout=CONNECT_TIMEOUT_SECONDS)
    if code == 0:
        log("WiFi connected successfully")
        return True, "Kết nối WiFi thành công. AP sẽ tự tắt sau vài giây."
    log(f"WiFi connect failed: {err}")
    return False, f"Không kết nối được WiFi: {err or 'sai SSID/mật khẩu hoặc sóng yếu'}"


@dataclass
class PageState:
    message: str = ""
    success: bool = False


class PortalHandler(http.server.BaseHTTPRequestHandler):
    server_version = "PiWifiSetup/1.0"

    def do_GET(self) -> None:
        if self.path.startswith("/api/scan"):
            self.send_json({"ssids": scan_wifi()})
            return
        self.send_html(render_page(PageState()))

    def do_POST(self) -> None:
        length = int(self.headers.get("Content-Length", "0"))
        body = self.rfile.read(length).decode("utf-8", errors="replace")
        params = urllib.parse.parse_qs(body)
        ok, message = configure_wifi(params.get("ssid", [""])[0].strip(), params.get("password", [""])[0])
        self.send_html(render_page(PageState(message=message, success=ok)))
        if ok:
            threading.Thread(target=delayed_stop_ap, daemon=True).start()

    def send_json(self, payload: dict) -> None:
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(200); self.send_header("Content-Type", "application/json; charset=utf-8"); self.send_header("Content-Length", str(len(data))); self.end_headers(); self.wfile.write(data)

    def send_html(self, markup: str) -> None:
        data = markup.encode("utf-8")
        self.send_response(200); self.send_header("Content-Type", "text/html; charset=utf-8"); self.send_header("Content-Length", str(len(data))); self.end_headers(); self.wfile.write(data)

    def log_message(self, fmt: str, *args) -> None:
        log(f"Portal: {fmt % args}")


def render_page(state: PageState) -> str:
    ssid_options = "".join(f'<option value="{html.escape(ssid)}">{html.escape(ssid)}</option>' for ssid in scan_wifi())
    alert = f'<div class="alert {"ok" if state.success else "err"}">{html.escape(state.message)}</div>' if state.message else ""
    return f'''<!doctype html><html lang="vi"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1"><title>Cấu hình WiFi Raspberry Pi</title><meta name="description" content="Cổng cấu hình WiFi dự phòng cho Raspberry Pi khi mất kết nối mạng."><style>:root{{color-scheme:dark;font-family:Inter,system-ui,-apple-system,Segoe UI,sans-serif}}body{{margin:0;min-height:100vh;display:grid;place-items:center;background:radial-gradient(circle at 20% 20%,#1e88e5 0,transparent 34%),radial-gradient(circle at 80% 10%,#9c27b0 0,transparent 28%),linear-gradient(135deg,#09111f,#111827 60%,#050816);color:#eef6ff}}.card{{width:min(92vw,520px);padding:32px;border:1px solid rgba(255,255,255,.18);border-radius:28px;background:rgba(8,14,28,.72);box-shadow:0 24px 80px rgba(0,0,0,.45);backdrop-filter:blur(18px)}}h1{{margin:0 0 10px;font-size:clamp(28px,6vw,42px);letter-spacing:-.04em}}p{{color:#b9c7dc;line-height:1.6}}label{{display:block;margin:18px 0 8px;color:#dbeafe;font-weight:700}}input{{width:100%;box-sizing:border-box;padding:15px 16px;border-radius:16px;border:1px solid rgba(255,255,255,.2);background:rgba(255,255,255,.08);color:#fff;outline:none;font-size:16px}}option{{color:#111827}}button{{width:100%;margin-top:22px;border:0;border-radius:18px;padding:16px;font-weight:900;font-size:16px;color:#07111f;background:linear-gradient(135deg,#67e8f9,#a7f3d0,#fde68a);cursor:pointer;box-shadow:0 12px 36px rgba(103,232,249,.25);transition:.2s ease}}button:hover{{transform:translateY(-2px);filter:saturate(1.15)}}.alert{{margin:18px 0;padding:14px 16px;border-radius:16px;font-weight:700}}.ok{{background:rgba(34,197,94,.18);border:1px solid rgba(34,197,94,.4)}}.err{{background:rgba(244,63,94,.18);border:1px solid rgba(244,63,94,.4)}}.hint{{margin-top:18px;font-size:14px;color:#94a3b8}}</style></head><body><main class="card"><h1>Cấu hình WiFi</h1><p>Raspberry Pi đang ở chế độ AP dự phòng. Chọn WiFi nhà/xưởng, nhập mật khẩu rồi bấm kết nối.</p>{alert}<form method="post" action="/"><label for="ssid">Tên WiFi / SSID</label><input id="ssid" name="ssid" list="ssid-list" autocomplete="off" required placeholder="Nhập hoặc chọn SSID"><datalist id="ssid-list">{ssid_options}</datalist><label for="password">Mật khẩu WiFi</label><input id="password" name="password" type="password" autocomplete="current-password" placeholder="Mật khẩu"><button id="connect-button" type="submit">Kết nối WiFi</button></form><div class="hint">AP mặc định: <b>{html.escape(AP_SSID)}</b> / <b>{html.escape(AP_PASSWORD)}</b>. Trang cấu hình: <b>http://10.42.0.1:{PORTAL_PORT}</b></div></main></body></html>'''


def start_portal() -> None:
    global portal_server, portal_thread
    with portal_lock:
        if portal_server:
            return
        portal_server = http.server.ThreadingHTTPServer((PORTAL_HOST, PORTAL_PORT), PortalHandler)
        portal_thread = threading.Thread(target=portal_server.serve_forever, daemon=True)
        portal_thread.start()
        log(f"Portal started on {PORTAL_HOST}:{PORTAL_PORT}")


def stop_portal() -> None:
    global portal_server, portal_thread
    with portal_lock:
        if not portal_server:
            return
        portal_server.shutdown(); portal_server.server_close(); portal_server = None; portal_thread = None
        log("Portal stopped")


def delayed_stop_ap() -> None:
    time.sleep(8)
    if has_internet():
        stop_ap()


def main() -> None:
    log("WiFi fallback service started")
    while True:
        try:
            if has_internet():
                stop_ap()
            else:
                start_ap()
        except Exception as exc:
            log(f"Error: {exc}")
        time.sleep(CHECK_INTERVAL_SECONDS)


if __name__ == "__main__":
    main()
