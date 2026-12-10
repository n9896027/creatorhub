"""Deterministic WangpoHub brand graphics for desktop executables and installers.

Renders the "WangpoHub Watermelon Slice" mark (obsidian squircle, emerald rind
arc, clean breather gap, coral-crimson flesh sector, and three warm amber-gold
teardrop seeds) with fast Pillow primitives only (no SVG or Cairo runtime),
including multi-DPI wizard bitmaps for 100%-200% displays.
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
MELON_CENTER = (11.8, 8.7)
MELON_TILT_DEG = -16.0
MELON_RIND_OUTER_R = 9.0
MELON_RIND_INNER_R = 7.35
MELON_FLESH_R = 6.55
MELON_SEEDS_POLAR = ((3.5, 118.0), (4.15, 74.0), (3.5, 30.0))
BRAND_OPTICAL_CENTER_Y = 12.0
SQUIRCLE_EXPONENT = 5.0
MACOS_ICON_MARGIN = 100 / 1024  # Apple's 824px plate on a 1024px canvas

OBSIDIAN_TOP = (24, 30, 44)       # #181E2C
OBSIDIAN_BOTTOM = (11, 14, 21)    # #0B0E15
IVORY_TOP = (252, 250, 245)
IVORY_BOTTOM = (236, 231, 221)
RIND_LIGHT = (52, 211, 153)       # #34D399
RIND_MID = (16, 185, 129)         # #10B981
RIND_DARK = (5, 150, 105)         # #059669
PITH_TINT = (209, 250, 229)       # #D1FAE5
FLESH_LIGHT = (251, 113, 133)     # #FB7185
FLESH_MID = (244, 63, 94)         # #F43F5E
FLESH_DARK = (225, 29, 72)        # #E11D48
SEED_LIGHT = (253, 230, 138)      # #FDE68A
SEED_GOLD = (251, 191, 36)        # #FBBF24


def _lerp_color(c1: tuple[int, int, int], c2: tuple[int, int, int], t: float) -> tuple[int, int, int]:
    t = max(0.0, min(1.0, t))
    return (
        int(round(c1[0] + (c2[0] - c1[0]) * t)),
        int(round(c1[1] + (c2[1] - c1[1]) * t)),
        int(round(c1[2] + (c2[2] - c1[2]) * t)),
    )


def _three_stop_color(
    c0: tuple[int, int, int],
    c1: tuple[int, int, int],
    c2: tuple[int, int, int],
    t: float,
) -> tuple[int, int, int]:
    t = max(0.0, min(1.0, t))
    if t <= 0.5:
        return _lerp_color(c0, c1, t * 2.0)
    return _lerp_color(c1, c2, (t - 0.5) * 2.0)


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


def _directional_gradient(
    width: int,
    height: int,
    c0: tuple[int, int, int],
    c1: tuple[int, int, int],
    c2: tuple[int, int, int],
    angle_deg: float,
):
    """Create a smooth three-stop directional RGBA gradient along angle_deg."""
    from PIL import Image

    grid = 64
    small = Image.new("RGBA", (grid, grid))
    px = small.load()
    rad = math.radians(angle_deg)
    dx, dy = math.cos(rad), math.sin(rad)
    # Normalize projection across the unit square [-0.5, 0.5]^2.
    span = abs(dx) + abs(dy) or 1.0
    for y in range(grid):
        ny = y / (grid - 1) - 0.5
        for x in range(grid):
            nx = x / (grid - 1) - 0.5
            t = (nx * dx + ny * dy) / span + 0.5
            px[x, y] = (*_three_stop_color(c0, c1, c2, t), 255)
    return small.resize((width, height), Image.Resampling.BILINEAR)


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


def _arc_points(cx: float, cy: float, radius: float, start_deg: float, end_deg: float, steps: int = 240):
    pts = []
    for i in range(steps + 1):
        ang = math.radians(start_deg + (end_deg - start_deg) * (i / steps))
        pts.append((cx + radius * math.cos(ang), cy + radius * math.sin(ang)))
    return pts


def _arc_band_polygon(
    cx: float,
    cy: float,
    outer_r: float,
    inner_r: float,
    start_deg: float,
    end_deg: float,
    steps: int = 240,
):
    outer = _arc_points(cx, cy, outer_r, start_deg, end_deg, steps=steps)
    inner = _arc_points(cx, cy, inner_r, end_deg, start_deg, steps=steps)
    return outer + inner


def _cubic_bezier(p0, p1, p2, p3, steps: int = 24):
    pts = []
    for i in range(steps + 1):
        t = i / steps
        mt = 1.0 - t
        x = (
            (mt ** 3) * p0[0]
            + 3.0 * (mt ** 2) * t * p1[0]
            + 3.0 * mt * (t ** 2) * p2[0]
            + (t ** 3) * p3[0]
        )
        y = (
            (mt ** 3) * p0[1]
            + 3.0 * (mt ** 2) * t * p1[1]
            + 3.0 * mt * (t ** 2) * p2[1]
            + (t ** 3) * p3[1]
        )
        pts.append((x, y))
    return pts


def _seed_polygon(
    cx: float,
    cy: float,
    radius_px: float,
    angle_deg: float,
    grid: float,
    scale: float = 1.0,
):
    """Exact teardrop seed polygon matching the cubic Beziers in frontend/brand.svg."""
    rad = math.radians(angle_deg)
    ux, uy = math.cos(rad), math.sin(rad)
    vx, vy = -uy, ux
    scx, scy = cx + radius_px * ux, cy + radius_px * uy
    unit = grid * scale

    def local(s: float, t: float):
        return (scx + (s * ux + t * vx) * unit, scy + (s * uy + t * vy) * unit)

    tip = local(-1.08, 0.0)
    c1r = local(-0.32, 0.58)
    c2r = local(0.86, 0.62)
    bulb = local(0.86, 0.0)
    c2l = local(0.86, -0.62)
    c1l = local(-0.32, -0.58)
    right_curve = _cubic_bezier(tip, c1r, c2r, bulb, steps=24)
    left_curve = _cubic_bezier(bulb, c2l, c1l, tip, steps=24)
    return right_curve + left_curve[1:-1]


def _paste_masked_gradient(canvas, mask, gradient):
    """Composite an RGBA gradient onto canvas restricted to an L mask."""
    from PIL import Image

    bbox = mask.getbbox()
    if not bbox:
        return
    left, top, right, bottom = bbox
    crop_mask = mask.crop(bbox)
    crop_grad = gradient.resize((right - left, bottom - top), Image.Resampling.BILINEAR)
    layer = Image.new("RGBA", (right - left, bottom - top), (0, 0, 0, 0))
    layer.paste(crop_grad, (0, 0), crop_mask)
    canvas.alpha_composite(layer, (left, top))


def render_brand_icon(size: int = 256, *, dark: bool = True, margin: float | None = None):
    """Render the RGBA WangpoHub watermelon slice icon at the requested pixel size.

    All geometry uses the same 24-unit grid constants as frontend/brand.svg with
    4x supersampled anti-aliasing. ``dark`` selects the flagship obsidian plate
    (default) or an ivory plate for light print surfaces. ``margin`` is the
    transparent inset as a fraction of the canvas; the default hugs the canvas
    for tray/taskbar use, and MACOS_ICON_MARGIN matches Apple's Dock icon grid.
    """
    from PIL import Image, ImageChops, ImageDraw, ImageFilter

    canvas_size = max(512, size * 4)
    unit = canvas_size / 256.0
    center = canvas_size / 2.0
    compact = size <= 32  # optical size: bolder details, clean separation without sub-pixel haze
    inset = (8.0 * unit) if margin is None else (canvas_size * margin)
    plate = canvas_size - 2.0 * inset

    # Plate: obsidian micro-metal gradient inside the superellipse squircle.
    top_c, bot_c = (OBSIDIAN_TOP, OBSIDIAN_BOTTOM) if dark else (IVORY_TOP, IVORY_BOTTOM)
    plate_mask = _squircle_mask(canvas_size, inset)
    image = Image.new("RGBA", (canvas_size, canvas_size), (0, 0, 0, 0))
    image.paste(_diagonal_gradient(canvas_size, canvas_size, top_c, bot_c), (0, 0), plate_mask)

    falloff = Image.linear_gradient("L").resize((canvas_size, canvas_size))  # 0 at top -> 255 at bottom
    if not compact:
        # Subtle ambient reflection on the upper third, clipped to the plate.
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

    # Inner 1.5px rim: titanium highlight on obsidian, soft graphite on ivory.
    rim_width = (2.4 if compact else 1.5) * unit
    rim = ImageChops.subtract(plate_mask, _squircle_mask(canvas_size, inset + rim_width))
    if dark:
        rim_alpha = falloff.point(lambda v: int(64 - v * 0.2))
        image.paste((255, 255, 255, 255), (0, 0), ImageChops.multiply(rim, rim_alpha))
    else:
        image.paste((120, 98, 66, 255), (0, 0), rim.point(lambda v: int(v * 0.34)))

    # Map the 24-unit brand grid onto the plate with balanced optical margins.
    grid = plate * (0.0425 if compact else 0.0405)
    melon_cx = center + (MELON_CENTER[0] - 12.0) * grid
    melon_cy = center + (MELON_CENTER[1] - BRAND_OPTICAL_CENTER_Y) * grid
    start_deg = MELON_TILT_DEG
    end_deg = MELON_TILT_DEG + 180.0
    mid_deg = MELON_TILT_DEG + 90.0

    rind_outer_px = MELON_RIND_OUTER_R * grid
    rind_inner_px = MELON_RIND_INNER_R * grid
    flesh_px = MELON_FLESH_R * grid

    rind_poly = _arc_band_polygon(melon_cx, melon_cy, rind_outer_px, rind_inner_px, start_deg, end_deg)
    flesh_poly = _arc_points(melon_cx, melon_cy, flesh_px, start_deg, end_deg)

    rind_mask = Image.new("L", (canvas_size, canvas_size), 0)
    ImageDraw.Draw(rind_mask).polygon(rind_poly, fill=255)

    flesh_mask = Image.new("L", (canvas_size, canvas_size), 0)
    ImageDraw.Draw(flesh_mask).polygon(flesh_poly, fill=255)

    if not compact:
        # Contact shadow seating the watermelon slice onto the obsidian plate.
        silhouette = ImageChops.lighter(rind_mask, flesh_mask)
        low = max(128, canvas_size // 4)
        shadow = ImageChops.offset(silhouette, 0, int(round(3.4 * unit))).resize((low, low), Image.Resampling.BILINEAR)
        shadow = shadow.filter(ImageFilter.GaussianBlur(low * 0.016)).resize((canvas_size, canvas_size), Image.Resampling.BILINEAR)
        shadow = ImageChops.multiply(shadow, plate_mask).point(lambda v: int(v * (0.48 if dark else 0.22)))
        image.paste((0, 0, 0, 255), (0, 0), shadow)

    # 1. Emerald rind arc (#34D399 -> #10B981 -> #059669) with crisp flat ends.
    rind_grad = _directional_gradient(128, 128, RIND_LIGHT, RIND_MID, RIND_DARK, angle_deg=118.0)
    _paste_masked_gradient(image, rind_mask, rind_grad)

    if not compact:
        # Smooth continuous outer-rim emerald specular with top-to-bottom falloff (no hard stop).
        outer_rim_mask = Image.new("L", (canvas_size, canvas_size), 0)
        ImageDraw.Draw(outer_rim_mask).polygon(
            _arc_band_polygon(melon_cx, melon_cy, rind_outer_px, rind_outer_px - 0.32 * grid, start_deg, end_deg),
            fill=255,
        )
        outer_falloff = falloff.point(lambda v: int(max(0, 96 - v * 0.34)))
        image.paste((*RIND_LIGHT, 255), (0, 0), ImageChops.multiply(outer_rim_mask, outer_falloff))

        # Delicate jade-white inner pith glint inside the 0.8-unit breather gap.
        pith_mask = Image.new("L", (canvas_size, canvas_size), 0)
        ImageDraw.Draw(pith_mask).polygon(
            _arc_band_polygon(melon_cx, melon_cy, rind_inner_px, (MELON_RIND_INNER_R - 0.36) * grid, start_deg, end_deg),
            fill=82 if dark else 110,
        )
        image.paste((*PITH_TINT, 255), (0, 0), pith_mask)

    # 2. Coral-crimson flesh sector (#FB7185 -> #F43F5E -> #E11D48) along the slice axis.
    flesh_grad = _directional_gradient(128, 128, FLESH_LIGHT, FLESH_MID, FLESH_DARK, angle_deg=mid_deg)
    _paste_masked_gradient(image, flesh_mask, flesh_grad)

    if not compact:
        # Fresh cut top-edge coral sheen aligned strictly with the flesh sector.
        edge_shift = max(1, int(round(2.4 * unit)))
        rad_mid = math.radians(mid_deg)
        dx_edge = int(round(math.cos(rad_mid) * edge_shift))
        dy_edge = int(round(math.sin(rad_mid) * edge_shift))
        top_edge = ImageChops.subtract(flesh_mask, ImageChops.offset(flesh_mask, dx_edge, dy_edge))
        image.paste((255, 214, 222, 255), (0, 0), top_edge.point(lambda v: int(v * 0.42)))

    # 3. Three warm amber-gold teardrop seeds pointing toward MELON_CENTER.
    seed_scale = 1.32 if size <= 24 else (1.18 if compact else 1.0)
    seed_grad = _directional_gradient(64, 64, SEED_LIGHT, SEED_LIGHT, SEED_GOLD, angle_deg=mid_deg)
    seeds_mask = Image.new("L", (canvas_size, canvas_size), 0)
    seed_draw = ImageDraw.Draw(seeds_mask)
    for seed_r, seed_deg in MELON_SEEDS_POLAR:
        poly = _seed_polygon(melon_cx, melon_cy, seed_r * grid, seed_deg, grid, scale=seed_scale)
        seed_draw.polygon(poly, fill=255)

    if not compact:
        # Micro contact shadow beneath each seed to keep them crisp on crimson flesh.
        low = max(128, canvas_size // 4)
        seed_shadow = ImageChops.offset(seeds_mask, 0, max(1, int(round(1.2 * unit)))).resize((low, low), Image.Resampling.BILINEAR)
        seed_shadow = seed_shadow.filter(ImageFilter.GaussianBlur(low * 0.006)).resize((canvas_size, canvas_size), Image.Resampling.BILINEAR)
        seed_shadow = ImageChops.multiply(seed_shadow, flesh_mask).point(lambda v: int(v * 0.30))
        image.paste((92, 12, 32, 255), (0, 0), seed_shadow)

    _paste_masked_gradient(image, seeds_mask, seed_grad)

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
                min(255, int(base_c[0] + SEED_GOLD[0] * warm)),
                min(255, int(base_c[1] + SEED_GOLD[1] * warm)),
                min(255, int(base_c[2] + SEED_GOLD[2] * warm)),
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
        (-56, 0.60, (*RIND_MID, 190)),
        (132, 0.60, (*SEED_GOLD, 180)),
        (68, 0.76, (*FLESH_MID, 185)),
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
    for idx, col in enumerate(((*RIND_MID, 175), (*FLESH_MID, 170), (*SEED_GOLD, 180))):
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
