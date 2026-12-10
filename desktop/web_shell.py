"""Loopback-only, CSRF-protected shell host and WebView2 desktop wrapper."""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import hmac
import io
import json
import os
import secrets
import sys
import threading
import urllib.request
import urllib.parse

from desktop.controller import Controller
from desktop.launcher import InstanceLock, resources
from desktop.platform_support import webview_options

SHELL_ASSET_TYPES = {
    "index.html": "text/html; charset=utf-8",
    "app.js": "text/javascript; charset=utf-8",
    "app.css": "text/css; charset=utf-8",
    "icons.svg": "image/svg+xml; charset=utf-8",
    "app.js.LEGAL.txt": "text/plain; charset=utf-8",
}


class ShellServer(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, controller, port=0):
        self.controller = controller
        self.token = secrets.token_urlsafe(32)
        self.assets = resources() / "desktop" / "web"
        super().__init__(("127.0.0.1", port), ShellHandler)
        self.origin = f"http://127.0.0.1:{self.server_port}"


class ShellHandler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def send(self, status, body, kind="application/json; charset=utf-8"):
        self.send_response(status)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Content-Security-Policy", "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'")
        self.end_headers()
        self.wfile.write(body)

    def json(self, status, value):
        self.send(status, json.dumps(value, ensure_ascii=False).encode("utf-8"))

    def valid(self, api=False):
        if self.headers.get("Host") != f"127.0.0.1:{self.server.server_port}":
            return False
        if self.headers.get("Origin", self.server.origin) != self.server.origin:
            return False
        return not api or hmac.compare_digest(self.headers.get("X-Desktop-Token", ""), self.server.token)

    def do_GET(self):
        if not self.valid(self.path.startswith("/api/")):
            self.json(403, {"error": "访问校验失败，请重新打开启动中心。"})
            return
        if self.path == "/api/state":
            self.json(200, self.server.controller.state())
            return
        if self.path == "/api/rsi":
            base = self.server.controller.url
            parsed = urllib.parse.urlsplit(base or "")
            if parsed.scheme != "http" or parsed.hostname not in {"127.0.0.1", "localhost", "::1"} or parsed.username or parsed.password:
                self.json(200, {"ok": False, "available": False, "message": "本地工作台尚未就绪。"})
                return
            try:
                request = urllib.request.Request(base.rstrip("/") + "/api/l5/rsi/state", headers={"Accept": "application/json"})
                with urllib.request.urlopen(request, timeout=2) as response:
                    payload = json.loads(response.read(2 * 1024 * 1024))
                self.json(200, {"available": True, **payload})
            except Exception:
                self.json(200, {"ok": False, "available": False, "message": "暂时无法读取本地 RSI 状态，请稍后重试。"})
            return
        filename = "index.html" if self.path == "/" else self.path.lstrip("/")
        content_type = SHELL_ASSET_TYPES.get(filename)
        if not content_type:
            self.json(404, {"error": "页面不存在。"})
            return
        path = self.server.assets / filename
        if not path.is_file():
            self.json(503, {"error": "界面资源尚未构建，请运行 npm run build:desktop。"})
            return
        body = path.read_bytes()
        if filename == "index.html":
            body = body.replace(b"__DESKTOP_TOKEN__", self.server.token.encode())
        self.send(200, body, content_type)

    def do_POST(self):
        if self.path != "/api/action" or not self.valid(True):
            self.json(403, {"error": "访问校验失败，请重新打开启动中心。"})
            return
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if not 0 < length <= 8192:
                raise ValueError("请求大小无效。")
            payload = json.loads(self.rfile.read(length))
            if not isinstance(payload, dict) or not isinstance(payload.get("data", {}), dict):
                raise ValueError("请求格式无效。")
            result = self.server.controller.action(payload.get("name"), payload.get("data", {}))
            self.json(200, result)
        except (ValueError, TypeError) as exc:
            self.json(400, {"error": str(exc)})
        except Exception:
            self.json(500, {"error": "操作未完成，请检查本机权限或稍后重试。"})


def apply_macos_dock_icon(image=None) -> bool:
    """Sync the live macOS Dock / App Switcher icon via AppKit to bypass icon cache."""
    if sys.platform != "darwin":
        return False
    try:
        import AppKit
        from desktop.installer_assets import MACOS_ICON_MARGIN
        from desktop.ui import brand_image

        icon_image = image if image is not None else brand_image(512, margin=MACOS_ICON_MARGIN)
        buffer = io.BytesIO()
        icon_image.save(buffer, format="PNG")
        png_bytes = buffer.getvalue()
        if not png_bytes:
            return False
        ns_data = AppKit.NSData.dataWithBytes_length_(png_bytes, len(png_bytes))
        if ns_data is None:
            return False
        ns_image = AppKit.NSImage.alloc().initWithData_(ns_data)
        if ns_image is None:
            return False
        app = AppKit.NSApplication.sharedApplication()
        if app is None:
            return False
        app.setApplicationIconImage_(ns_image)
        return True
    except Exception:
        return False


def run_desktop(home, *, autostart=False, install_browser=True):
    import webview
    import pystray
    from desktop.ui import brand_image
    lock = InstanceLock(home)
    controller = Controller(home, install_browser=install_browser)
    server = ShellServer(controller)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    apply_macos_dock_icon()
    window = webview.create_window("WangpoHub", server.origin, width=1440, height=900,
                                  min_size=(960, 640), background_color="#f4f5f8", text_select=True)
    tray = None
    allow_close = threading.Event()
    def finish():
        allow_close.set()
        if tray:
            tray.stop()
        window.destroy()
    def closing():
        if allow_close.is_set():
            return True
        if controller.installing_update:
            return False
        controller.close_requested = True
        window.show()
        window.load_url(server.origin)
        return False
    def restore():
        window.show()
        window.restore()
    def open_native(url):
        restore()
        window.load_url(url)
    def show_diagnostics():
        restore()
        window.load_url(server.origin)
    def open_workbench():
        try:
            controller.open_panel()
        except ValueError:
            show_diagnostics()
    def open_external():
        try:
            controller.open_external()
        except ValueError:
            show_diagnostics()
    def hide():
        nonlocal tray
        if not tray:
            tray = pystray.Icon("WangpoHub", brand_image(), "WangpoHub 王婆中枢", menu=pystray.Menu(
                pystray.MenuItem("打开工作台", open_workbench, default=True),
                pystray.MenuItem("切回启动诊断中心", show_diagnostics),
                pystray.MenuItem("在外部浏览器打开（备用）", open_external),
                pystray.MenuItem("停止并退出", closing)))
            tray.run_detached()
        window.hide()
    def export(summary):
        selected = window.create_file_dialog(webview.FileDialog.SAVE, save_filename="creatorhub-diagnostics.json", file_types=("JSON (*.json)",))
        if not selected:
            return False
        path = selected if isinstance(selected, str) else selected[0]
        Path(path).write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
        return True
    controller.hide_window, controller.exit_window, controller.export_file = hide, finish, export
    controller.native_open = open_native
    initial_loaded = threading.Event()
    def loaded():
        if initial_loaded.is_set():
            return
        initial_loaded.set()
        apply_macos_dock_icon()
        if autostart:
            controller.start()
        controller.updates.start_monitor()
    window.events.closing += closing
    window.events.loaded += loaded
    try:
        webview.start(**webview_options(), private_mode=False,
                      storage_path=str(home / "runtime" / "shell-browser"))
    finally:
        controller.updates.stop_monitor()
        controller.updates.cancel_download()
        if controller.updates.worker:
            controller.updates.worker.join(timeout=20)
        controller.stop()
        if controller.worker:
            controller.worker.join(timeout=50)
        server.shutdown()
        server.server_close()
        lock.close()
