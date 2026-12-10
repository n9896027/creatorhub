import io
import sys
import types

import pytest

from desktop import installer_assets
from desktop import web_shell
from desktop.installer_assets import (
    MACOS_ICON_MARGIN,
    MELON_CENTER,
    MELON_FLESH_R,
    MELON_RIND_INNER_R,
    MELON_RIND_OUTER_R,
    MELON_SEEDS_POLAR,
    MELON_TILT_DEG,
    render_brand_icon,
)
from desktop.ui import brand_image


def test_watermelon_geometry_constants_and_no_legacy_w():
    assert MELON_CENTER == (11.8, 8.7)
    assert MELON_TILT_DEG == -16.0
    assert MELON_RIND_OUTER_R == 9.0
    assert MELON_RIND_INNER_R == 7.35
    assert MELON_FLESH_R == 6.55
    assert MELON_SEEDS_POLAR == ((3.5, 118.0), (4.15, 74.0), (3.5, 30.0))
    assert not hasattr(installer_assets, "BRAND_W_POINTS")


@pytest.mark.parametrize("size", [16, 32, 64, 256])
def test_render_brand_icon_dimensions_alpha_and_palette(size):
    img = render_brand_icon(size)
    assert img.size == (size, size)
    assert img.mode == "RGBA"
    alpha_extrema = img.getchannel("A").getextrema()
    assert alpha_extrema[1] == 255

    # Verify the watermelon rind (green), flesh (coral-red), and seeds (warm gold) are present.
    pixels = list(img.get_flattened_data()) if hasattr(img, "get_flattened_data") else list(img.getdata())
    has_emerald = any(g > r + 40 and g > b + 20 and a > 200 for r, g, b, a in pixels)
    has_coral = any(r > g + 70 and r > b + 40 and a > 200 for r, g, b, a in pixels)
    min_gold_g = 140 if size <= 16 else 170
    has_gold_seed = any(r > 200 and g > min_gold_g and b < 175 and a > 200 for r, g, b, a in pixels)
    assert has_emerald, f"emerald rind pixels missing at {size}px"
    assert has_coral, f"coral flesh pixels missing at {size}px"
    assert has_gold_seed, f"amber-gold seed pixels missing at {size}px"


def test_render_brand_icon_macos_margin_and_light_plate():
    dock_icon = render_brand_icon(128, margin=MACOS_ICON_MARGIN)
    assert dock_icon.size == (128, 128)
    # macOS Dock icon grid leaves transparent corners outside the 824/1024 plate.
    assert dock_icon.getpixel((0, 0))[3] == 0
    assert dock_icon.getpixel((127, 127))[3] == 0
    assert dock_icon.getpixel((64, 64))[3] == 255

    ivory_icon = render_brand_icon(64, dark=False)
    assert ivory_icon.size == (64, 64)
    assert ivory_icon.getchannel("A").getextrema()[1] == 255


def test_apply_macos_dock_icon_mocked_appkit(monkeypatch):
    captured = {}

    class FakeNSData:
        @staticmethod
        def dataWithBytes_length_(payload, length):
            captured["bytes"] = payload
            captured["length"] = length
            return ("data", payload)

    class FakeNSImage:
        @classmethod
        def alloc(cls):
            return cls()

        def initWithData_(self, data):
            captured["image_data"] = data
            return self

    class FakeNSApplication:
        @staticmethod
        def sharedApplication():
            return FakeNSApplication()

        def setApplicationIconImage_(self, img):
            captured["set_image"] = img

    fake_appkit = types.SimpleNamespace(
        NSData=FakeNSData,
        NSImage=FakeNSImage,
        NSApplication=FakeNSApplication,
    )
    monkeypatch.setattr(web_shell.sys, "platform", "darwin")
    monkeypatch.setitem(sys.modules, "AppKit", fake_appkit)

    assert web_shell.apply_macos_dock_icon(brand_image(64, margin=MACOS_ICON_MARGIN)) is True
    assert captured["bytes"].startswith(b"\x89PNG\r\n\x1a\n")
    assert captured["length"] == len(captured["bytes"])
    assert isinstance(captured["set_image"], FakeNSImage)


def test_apply_macos_dock_icon_non_darwin_and_error_fallback(monkeypatch):
    monkeypatch.setattr(web_shell.sys, "platform", "win32")
    assert web_shell.apply_macos_dock_icon() is False

    class BrokenAppKit:
        class NSData:
            @staticmethod
            def dataWithBytes_length_(payload, length):
                raise RuntimeError("boom")

    monkeypatch.setattr(web_shell.sys, "platform", "darwin")
    monkeypatch.setitem(sys.modules, "AppKit", BrokenAppKit)
    assert web_shell.apply_macos_dock_icon(brand_image(32)) is False


def test_real_appkit_imports_and_decodes_rendered_png():
    if sys.platform != "darwin":
        pytest.skip("AppKit native check only runs on macOS")
    import AppKit

    buf = io.BytesIO()
    brand_image(64, margin=MACOS_ICON_MARGIN).save(buf, format="PNG")
    raw = buf.getvalue()
    ns_data = AppKit.NSData.dataWithBytes_length_(raw, len(raw))
    assert ns_data is not None
    ns_image = AppKit.NSImage.alloc().initWithData_(ns_data)
    assert ns_image is not None
    size = ns_image.size()
    assert size.width > 0 and size.height > 0
