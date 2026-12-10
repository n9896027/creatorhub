import sys
import types

from desktop import controller as controller_module
from desktop import web_shell
from desktop.controller import Controller


TEST_URL = "http://127.0.0.1:49152"
SHELL_ORIGIN = "http://127.0.0.1:49153"


class EventHook:
    def __init__(self):
        self.handlers = []

    def __iadd__(self, handler):
        self.handlers.append(handler)
        return self

    def fire(self):
        return [handler() for handler in self.handlers]


class FakeWindow:
    def __init__(self, origin):
        self.origin = origin
        self.urls = []
        self.events = types.SimpleNamespace(closing=EventHook(), loaded=EventHook())
        self.hidden = False

    def load_url(self, url):
        self.urls.append(url)

    def show(self):
        self.hidden = False

    def restore(self):
        pass

    def hide(self):
        self.hidden = True

    def destroy(self):
        pass


class FakeWebview:
    class FileDialog:
        SAVE = "save"

    def __init__(self):
        self.window = None
        self.options = None
        self.on_start = None

    def create_window(self, title, origin, **options):
        self.options = options
        self.window = FakeWindow(origin)
        return self.window

    def start(self, **options):
        self.on_start()


class FakeMenuItem:
    def __init__(self, text, action, default=False):
        self.text = text
        self.action = action
        self.default = default


class FakeMenu:
    def __init__(self, *items):
        self.items = items


class FakeIcon:
    def __init__(self, name, image, title, menu):
        self.menu = menu

    def run_detached(self):
        pass

    def stop(self):
        pass


class HealthyResponse:
    status = 200

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


class HealthyOpener:
    def open(self, url, timeout):
        assert url == TEST_URL + "/health"
        return HealthyResponse()


def test_native_shell_autostart_tray_and_external_browser(monkeypatch, tmp_path):
    controller = Controller(
        tmp_path,
        health_url=TEST_URL + "/health",
        workbench_url=TEST_URL,
        health_opener=HealthyOpener(),
    )
    fake_webview = FakeWebview()
    icons = []

    def icon(*args, **kwargs):
        value = FakeIcon(*args, **kwargs)
        icons.append(value)
        return value

    class FakeShellServer:
        def __init__(self, instance):
            self.controller = instance
            self.origin = SHELL_ORIGIN

        def serve_forever(self):
            pass

        def shutdown(self):
            pass

        def server_close(self):
            pass

    class FakeLock:
        def __init__(self, home):
            pass

        def close(self):
            pass

    opened = []
    dock_sync_calls = []
    monkeypatch.setitem(sys.modules, "webview", fake_webview)
    monkeypatch.setitem(sys.modules, "pystray", types.SimpleNamespace(Icon=icon, Menu=FakeMenu, MenuItem=FakeMenuItem))
    monkeypatch.setattr("desktop.ui.brand_image", lambda: object())
    monkeypatch.setattr(web_shell, "apply_macos_dock_icon", lambda image=None: dock_sync_calls.append(image) or True)
    monkeypatch.setattr(web_shell, "Controller", lambda home, install_browser: controller)
    monkeypatch.setattr(web_shell, "ShellServer", FakeShellServer)
    monkeypatch.setattr(web_shell, "InstanceLock", FakeLock)
    monkeypatch.setattr(web_shell, "webview_options", lambda: {})
    monkeypatch.setattr(controller_module.webbrowser, "open", lambda url: opened.append(url) or True)
    monkeypatch.setattr(controller_module, "terminate_owned", lambda process: (_ for _ in ()).throw(AssertionError("attached service must not be terminated")))

    def exercise_shell():
        fake_webview.window.events.loaded.fire()
        assert controller.phase == "attached"
        assert fake_webview.window.urls == [TEST_URL]
        assert opened == []

        controller.hide_window()
        items = {item.text: item for item in icons[0].menu.items}
        assert set(items) == {"打开工作台", "切回启动诊断中心", "在外部浏览器打开（备用）", "停止并退出"}
        assert items["打开工作台"].default is True

        items["切回启动诊断中心"].action()
        assert fake_webview.window.urls[-1] == SHELL_ORIGIN
        items["在外部浏览器打开（备用）"].action()
        assert opened == [TEST_URL]
        items["打开工作台"].action()
        assert fake_webview.window.urls[-1] == TEST_URL
        assert fake_webview.window.events.closing.fire() == [False]
        assert fake_webview.window.urls[-1] == SHELL_ORIGIN

    fake_webview.on_start = exercise_shell
    web_shell.run_desktop(tmp_path, autostart=True)

    assert fake_webview.options["width"] == 1440
    assert fake_webview.options["height"] == 900
    assert fake_webview.options["min_size"] == (960, 640)
    assert fake_webview.window.urls == [TEST_URL, SHELL_ORIGIN, TEST_URL, SHELL_ORIGIN]
    assert len(dock_sync_calls) == 2
    assert opened == [TEST_URL]
    assert controller.phase == "stopped"
    assert controller.process is None
