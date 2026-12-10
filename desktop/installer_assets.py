"""Deterministic WangpoHub brand graphics for desktop executables and installers.

Renders the "Obsidian Crown-W" mark (obsidian squircle, warm-gold W track, jade
hub node) with fast Pillow primitives only (no SVG or Cairo runtime), including
multi-DPI wizard bitmaps for 100%-200% displays.
"""
from __future__ import annotations

import argparse
import math
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

SMALL_SIZES = ((100, 58), (150, 97), (200, 124))
BANNER_SIZES = ((100, 164, 314), (150, 246, 471), (200, 328, 628))
ICO_SIZES = [(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)]

# Brand geometry on the 24-unit grid of frontend/brand.svg; tests keep the two in sync.
BRAND_W_POINTS = ((3.6, 7.4), (7.7, 18.8), (12.0, 11.2), (16.3, 18.8), (20.4, 7.4))
BRAND_STROKE = 2.6
BRAND_NODE_CENTER = (12.0, 5.5)
BRAND_NODE_RADIUS = 1.6
BRAND_OPTICAL_CENTER_Y = 12.0  # vertical midpoint of the node + track bounds
SQUIRCLE_EXPONENT = 5.0
MACOS_ICON_MARGIN = 100 / 1024  # Apple's 824px plate on a 1024px canvas

OBSIDIAN_TOP = (24, 30, 44)       # #181E2C
OBSIDIAN_BOTTOM = (11, 14, 21)    # #0B0E15
IVORY_TOP = (252, 250, 245)
IVORY_BOTTOM = (236, 231, 221)
GOLD = (251, 191, 36)             # #FBBF24
EMBER = (234, 88, 12)             # #EA580C
GOLD_ON_IVORY = (226, 144, 16)
EMBER_ON_IVORY = (188, 62, 10)
JADE = (45, 212, 191)             # #2DD4BF


def _lerp_color(c1: tuple[int, int, int], c2: tuple[int, int, int], t: float) -> tuple[int, int, int]:
    t = max(0.0, min(1.0, t))
    return (
        int(round(c1[0] + (c2[0] - c1[0]) * t)),
        int(round(c1[1] + (c2[1] - c1[1]) * t)),
        int(round(c1[2] + (c2[2] - c1[2]) * t)),
    )


def _diagonal_gradient(width: int, height: int, top_c: tuple[int, int, int], bot_c: tuple[int, int, int]):
    """Create a smooth diagonal RGBA gradient using C-accelerated Pillow resize."""
    from PIL import Image

    grid = 64
    small = Image.new("RGBA", (grid, grid))
    px = small.load()
    for y in range(grid):
        ty = y / (grid - 1)
        for x in range(grid):
            tx = x / (grid - 1)
            t = ty * 0.8 + tx * 0.2
            px[x, y] = (*_lerp_color(top_c, bot_c, t), 255)
    return small.resize((width, height), Image.Resampling.BILINEAR)


def _stroke_polyline(draw, points, width: float, fill):
    """Stroke a polyline with round caps and joins (quad per segment plus a disc per anchor)."""
    half = width / 2.0
    for (ax, ay), (bx, by) in zip(points, points[1:]):
        length = math.hypot(bx - ax, by - ay) or 1.0
        nx, ny = -(by - ay) / length * half, (bx - ax) / length * half
        draw.polygon([(ax + nx, ay + ny), (bx + nx, by + ny), (bx - nx, by - ny), (ax - nx, ay - ny)], fill=fill)
    for px, py in points:
        draw.ellipse((px - half, py - half, px + half, py + half), fill=fill)


def _squircle_mask(canvas_size: int, inset: float):
    """Continuous-curvature (superellipse) plate mask, the macOS icon silhouette."""
    from PIL import Image, ImageDraw

    center = canvas_size / 2.0
    half = center - inset
    power = 2.0 / SQUIRCLE_EXPONENT
    outline = []
    for step in range(720):
        angle = 2.0 * math.pi * step / 720
        cos_a, sin_a = math.cos(angle), math.sin(angle)
        outline.append((
            center + half * math.copysign(abs(cos_a) ** power, cos_a),
            center + half * math.copysign(abs(sin_a) ** power, sin_a),
        ))
    mask = Image.new("L", (canvas_size, canvas_size), 0)
    ImageDraw.Draw(mask).polygon(outline, fill=255)
    return mask


def render_brand_icon(size: int = 256, *, dark: bool = True, margin: float | None = None):
    """Render the RGBA WangpoHub "Obsidian Crown-W" icon at the requested pixel size.

    The W track and hub node use the same 24-unit geometry as frontend/brand.svg.
    ``dark`` selects the flagship obsidian plate (default) or an ivory plate for
    light print surfaces. ``margin`` is the transparent inset as a fraction of the
    canvas; the default hugs the canvas for tray/taskbar use, and MACOS_ICON_MARGIN
    matches Apple's Dock icon grid.
    """
    from PIL import Image, ImageChops, ImageDraw, ImageFilter

    canvas_size = max(512, min(1024, size * 4)) if size <= 256 else size * 2
    unit = canvas_size / 256.0
    center = canvas_size / 2.0
    compact = size <= 32  # optical size: heavier strokes, no sub-pixel finish
    inset = (8.0 * unit) if margin is None else (canvas_size * margin)
    plate = canvas_size - 2.0 * inset

    # Plate: obsidian micro-metal gradient inside the squircle.
    top_c, bot_c = (OBSIDIAN_TOP, OBSIDIAN_BOTTOM) if dark else (IVORY_TOP, IVORY_BOTTOM)
    plate_mask = _squircle_mask(canvas_size, inset)
    image = Image.new("RGBA", (canvas_size, canvas_size), (0, 0, 0, 0))
    image.paste(_diagonal_gradient(canvas_size, canvas_size, top_c, bot_c), (0, 0), plate_mask)

    falloff = Image.linear_gradient("L").resize((canvas_size, canvas_size))  # 0 at top -> 255 at bottom
    if not compact:
        # Faint ambient reflection on the upper third, clipped to the plate.
        low = max(64, canvas_size // 8)
        glow = Image.new("L", (low, low), 0)
        ratio = low / canvas_size
        glow_cx, glow_cy = center * ratio, (inset - plate * 0.30) * ratio
        ImageDraw.Draw(glow).ellipse(
            (glow_cx - plate * 0.62 * ratio, glow_cy - plate * 0.56 * ratio,
             glow_cx + plate * 0.62 * ratio, glow_cy + plate * 0.56 * ratio),
            fill=15 if dark else 150,
        )
        glow = glow.filter(ImageFilter.GaussianBlur(low * 0.05)).resize((canvas_size, canvas_size), Image.Resampling.BILINEAR)
        image.paste((255, 255, 255, 255), (0, 0), ImageChops.multiply(glow, plate_mask))

    # Inner 1.5px rim: titanium highlight on obsidian, soft graphite on ivory, brighter toward the top.
    rim_width = (2.4 if compact else 1.5) * unit
    rim = ImageChops.subtract(plate_mask, _squircle_mask(canvas_size, inset + rim_width))
    if dark:
        rim_alpha = falloff.point(lambda v: int(64 - v * 0.2))  # ~0.25 -> ~0.05, about 0.15 on average
        image.paste((255, 255, 255, 255), (0, 0), ImageChops.multiply(rim, rim_alpha))
    else:
        image.paste((120, 98, 66, 255), (0, 0), rim.point(lambda v: int(v * 0.34)))

    # Glyph placement: map the 24-unit brand grid onto the plate.
    grid = plate * (0.0345 if compact else 0.0326)
    stroke = (BRAND_STROKE + (0.7 if compact else 0.0)) * grid
    node_radius = (BRAND_NODE_RADIUS + (0.45 if compact else 0.0)) * grid

    def place(point):
        return (center + (point[0] - 12.0) * grid, center + (point[1] - BRAND_OPTICAL_CENTER_Y) * grid)

    track = [place(point) for point in BRAND_W_POINTS]
    glyph = Image.new("L", (canvas_size, canvas_size), 0)
    _stroke_polyline(ImageDraw.Draw(glyph), track, stroke, 255)

    if not compact:
        # Contact shadow that seats the track on the plate (blurred at low resolution for speed).
        low = max(96, canvas_size // 4)
        shadow = ImageChops.offset(glyph, 0, int(round(3.0 * unit))).resize((low, low), Image.Resampling.BILINEAR)
        shadow = shadow.filter(ImageFilter.GaussianBlur(low * 0.014)).resize((canvas_size, canvas_size), Image.Resampling.BILINEAR)
        shadow = ImageChops.multiply(shadow, plate_mask).point(lambda v: int(v * (0.5 if dark else 0.2)))
        image.paste((0, 0, 0, 255), (0, 0), shadow)

    # Warm gold -> amber ember metal gradient across the glyph bounds.
    xs = [point[0] for point in track]
    ys = [point[1] for point in track]
    left, top = int(min(xs) - stroke), int(min(ys) - stroke)
    right, bottom = int(max(xs) + stroke) + 1, int(max(ys) + stroke) + 1
    gold, ember = (GOLD, EMBER) if dark else (GOLD_ON_IVORY, EMBER_ON_IVORY)
    metal = Image.new("RGBA", (canvas_size, canvas_size), (*ember, 255))
    metal.paste(_diagonal_gradient(right - left, bottom - top, gold, ember), (left, top))
    image.paste(metal, (0, 0), glyph)

    if not compact:
        # Hairline specular on the upper edge of the track.
        edge = ImageChops.subtract(glyph, ImageChops.offset(glyph, 0, max(1, int(round(1.6 * unit)))))
        image.paste((255, 246, 214, 255), (0, 0), edge.point(lambda v: int(v * 0.36)))

    # Jade hub node above the centre peak: halo ring, solid core, centred pinpoint highlight.
    node_x, node_y = place(BRAND_NODE_CENTER)
    overlay = Image.new("RGBA", (canvas_size, canvas_size), (0, 0, 0, 0))
    halo = node_radius * 1.55
    ImageDraw.Draw(overlay).ellipse((node_x - halo, node_y - halo, node_x + halo, node_y + halo), fill=(*JADE, 55))
    image.alpha_composite(overlay)
    draw = ImageDraw.Draw(image)
    draw.ellipse((node_x - node_radius, node_y - node_radius, node_x + node_radius, node_y + node_radius), fill=(*JADE, 255))
    if not compact:
        glint = node_radius * 0.3
        draw.ellipse((node_x - glint, node_y - glint, node_x + glint, node_y + glint), fill=(178, 247, 236, 255))

    if size != canvas_size:
        return image.resize((size, size), Image.Resampling.LANCZOS)
    return image


def render_wizard_small_bmp(size: int):
    """Render the obsidian mark on white (#ffffff) for Inno's modern header."""
    from PIL import Image

    base = Image.new("RGBA", (size, size), (255, 255, 255, 255))
    icon_size = max(24, int(round(size * 0.86)))
    icon = render_brand_icon(icon_size)
    offset = (size - icon_size) // 2
    base.alpha_composite(icon, (offset, offset))
    return base.convert("RGB")


def render_wizard_banner_bmp(width: int, height: int):
    """Render the vertical Welcome/Finished sidebar artwork for Inno Setup."""
    from PIL import Image, ImageDraw

    ss = 2
    w, h = width * ss, height * ss
    # Smooth ambient backdrop computed on a compact grid and bilinearly upsampled.
    gw, gh = 64, 128
    backdrop = Image.new("RGBA", (gw, gh))
    px = backdrop.load()
    top_bg = OBSIDIAN_TOP
    bot_bg = OBSIDIAN_BOTTOM
    for y in range(gh):
        ny = y / (gh - 1)
        base_c = _lerp_color(top_bg, bot_bg, ny)
        for x in range(gw):
            nx = x / (gw - 1)
            # One restrained warm top light; no coloured glow pools.
            d_warm = math.hypot(nx - 0.5, (ny - 0.1) * 1.35)
            warm = max(0.0, 1.0 - d_warm / 0.8) ** 2 * 0.07
            px[x, y] = (
                min(255, int(base_c[0] + GOLD[0] * warm)),
                min(255, int(base_c[1] + GOLD[1] * warm)),
                min(255, int(base_c[2] + GOLD[2] * warm)),
                255,
            )
    canvas = backdrop.resize((w, h), Image.Resampling.BILINEAR)

    overlay = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    draw = ImageDraw.Draw(overlay)
    cx, cy = w * 0.5, h * 0.39
    for factor, alpha in ((0.44, 24), (0.60, 16), (0.76, 10)):
        orbit_r = w * factor
        draw.ellipse(
            (cx - orbit_r, cy - orbit_r, cx + orbit_r, cy + orbit_r),
            outline=(255, 255, 255, alpha),
            width=max(2, int(round(w * 0.006))),
        )

    for angle_deg, factor, color in (
        (-56, 0.60, (*JADE, 190)),
        (132, 0.60, (*GOLD, 180)),
        (68, 0.76, (*JADE, 185)),
    ):
        ang = math.radians(angle_deg)
        nx = cx + w * factor * math.cos(ang)
        ny = cy + w * factor * math.sin(ang)
        nr = max(4, w * 0.022)
        draw.ellipse((nx - nr * 2.1, ny - nr * 2.1, nx + nr * 2.1, ny + nr * 2.1), fill=(*color[:3], 38))
        draw.ellipse((nx - nr, ny - nr, nx + nr, ny + nr), fill=color)

    bar_y = int(h * 0.855)
    bar_h = max(4, int(round(w * 0.02)))
    total_w = int(w * 0.44)
    start_x = (w - total_w) // 2
    seg_gap = max(4, int(round(w * 0.025)))
    seg_w = (total_w - seg_gap * 2) // 3
    for idx, col in enumerate(((*GOLD, 175), (*JADE, 165), (*EMBER, 175))):
        x0 = start_x + idx * (seg_w + seg_gap)
        draw.rounded_rectangle((x0, bar_y, x0 + seg_w, bar_y + bar_h), radius=bar_h // 2, fill=col)

    draw.line((w - 1, 0, w - 1, h), fill=(220, 226, 236, 55), width=max(2, ss))
    canvas.alpha_composite(overlay)

    emblem_size = int(round(w * 0.56))
    emblem = render_brand_icon(emblem_size)
    canvas.alpha_composite(emblem, ((w - emblem_size) // 2, int(round(cy - emblem_size / 2))))

    return canvas.resize((width, height), Image.Resampling.LANCZOS).convert("RGB")


def write_installer_assets(output_dir: Path) -> dict[str, Path]:
    """Generate .ico and multi-DPI wizard .bmp assets in output_dir."""
    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    written: dict[str, Path] = {}

    ico_path = output_dir / "CreatorHub.ico"
    # Each ICO frame is rendered at its own optical size instead of scaling the 256px master.
    frames = [render_brand_icon(width) for width, _height in ICO_SIZES if width != 256]
    render_brand_icon(256).save(ico_path, sizes=ICO_SIZES, append_images=frames)
    written["icon"] = ico_path

    for dpi, dim in SMALL_SIZES:
        path = output_dir / f"installer-small-{dpi}.bmp"
        render_wizard_small_bmp(dim).save(path, format="BMP")
        written[f"small_{dpi}"] = path

    for dpi, width, height in BANNER_SIZES:
        path = output_dir / f"installer-banner-{dpi}.bmp"
        render_wizard_banner_bmp(width, height).save(path, format="BMP")
        written[f"banner_{dpi}"] = path

    return written


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Generate WangpoHub Windows icon and Inno Setup wizard bitmaps.")
    parser.add_argument("--output-dir", type=Path, default=ROOT / "build" / "windows")
    args = parser.parse_args(argv)
    paths = write_installer_assets(args.output_dir)
    print(f"Generated {len(paths)} installer brand assets in {args.output_dir}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
