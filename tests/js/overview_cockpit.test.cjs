const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");

const root = path.join(__dirname, "../..");
const read = file => fs.readFileSync(path.join(root, file), "utf8");
const bundle = read("app/web/workbench.js");
const source = read("frontend/matrix/overview-command.jsx");
const html = read("app/web/index.html");
const baseCss = read("frontend/styles/base.css");
const cockpitCss = (() => {
  const start = baseCss.indexOf("/* ── v0.14 指挥舱");
  const end = baseCss.indexOf("/* ── /v0.14 指挥舱", start);
  assert.ok(start > 0 && end > start, "cockpit CSS block must exist in base.css");
  return baseCss.slice(start, end);
})();

test("built workbench ships the one-screen cockpit on the two real overview endpoints", () => {
  assert.match(bundle, /\/api\/l6\/report\/snapshot\?window_days=7&region=/);
  assert.match(bundle, /\/api\/matrix\/overview\?platform=/);
  for (const name of ["ov14-strip", "ov14-metric", "ov14-row-main", "ov14-row-base", "ov14-card-head", "ov14-layer", "ov14-seat", "ov14-job", "ov14-signal", "ov14-cmp"]) {
    assert.ok(bundle.includes(name), `bundle should contain ${name}`);
  }
  assert.match(bundle, /自动分发运行中/);
  assert.match(bundle, /分发已急停/);
  assert.match(bundle, /全链路 0 阻塞/);
  assert.match(bundle, /\/api\/l5\/rsi\/cycle/);
  assert.match(bundle, /dry_run:!0/);
});

test("cockpit cards never use bare header or footer tags", () => {
  assert.doesNotMatch(source, /<\s*(header|footer)\b/);
  assert.doesNotMatch(bundle, /createElement\("(?:header|footer)",\{className:"ov14-/);
  assert.doesNotMatch(cockpitCss, /(^|[\s,>+~])(header|footer)\b[^;{}]*\{/m);
});

test("overview no longer concatenates the long phase forms but keeps them for analytics", () => {
  assert.doesNotMatch(source, /phase3-workspaces|phase4-growth|phase5-rsi/);
  assert.doesNotMatch(source, /<(GrowthOverview|RsiControl|L6Funnel)\b/);
  assert.match(read("frontend/matrix/phase3-workspaces.jsx"), /export function L6Funnel/);
  assert.match(read("frontend/matrix/phase4-growth.jsx"), /export function GrowthOverview/);
  assert.match(read("frontend/matrix/phase5-rsi.jsx"), /export function RsiControl/);
});

test("cockpit CSS stays scoped, flat and free of viewport-height locks", () => {
  assert.match(cockpitCss, /@media \(min-width:1200px\)/);
  assert.match(cockpitCss, /\.ov14-row-main \{ height:350px; \}/);
  assert.match(cockpitCss, /\.ov14-row-base \{ height:220px; \}/);
  assert.doesNotMatch(cockpitCss, /100d?vh/);
  assert.doesNotMatch(cockpitCss, /backdrop-filter|linear-gradient|radial-gradient/);
  const selectors = cockpitCss.replace(/\/\*[\s\S]*?\*\//g, "").split("}").map(rule => rule.split("{")[0].trim()).filter(Boolean);
  for (const selector of selectors) {
    if (selector.startsWith("@media")) continue;
    for (const part of selector.replace(/^@media[^{]*\{/, "").split(",")) {
      assert.match(part, /\.ov14\b|\.ov14-|body\.ov14-cockpit/, `selector must be scoped to the cockpit: ${part.trim()}`);
    }
  }
  assert.ok(html.includes(".ov14-strip"), "assembled index.html should inline the cockpit CSS");
});

test("version files and assembled shell agree on 0.15.1", () => {
  assert.equal(read("desktop-version.txt").trim(), "0.15.1");
  assert.ok(html.includes('aria-label="当前版本 v0.15.1"'));
  assert.match(read("CHANGELOG.md"), /^## \[0\.15\.1\] - 2026-12-10$/m);
});

test("twelve platform accents are unique and match the v0.15.0 palette", () => {
  const expected = {
    douyin: "#0d9488", xhs: "#e11d48", shipinhao: "#d97706", wechat_mp: "#059669",
    twitter: "#64748b", tiktok: "#7c3aed", youtube: "#ea580c", facebook: "#2563eb",
    bilibili: "#0284c7", instagram: "#c026d3", kuaishou: "#65a30d", rednote: "#9f1239",
  };
  const constants = read("frontend/matrix/constants.js");
  const entries = [...constants.matchAll(/\{ id: "([^"]+)",[^\n]*? color: "(#[0-9a-f]{6})"/gi)]
    .map(match => [match[1], match[2]]);
  assert.equal(entries.length, 12);
  assert.deepEqual(Object.fromEntries(entries), expected);
  assert.equal(new Set(entries.map(([, color]) => color.toLowerCase())).size, 12);
});

test("watermelon SVG geometry stays strictly in sync with desktop renderer constants", () => {
  const svg = read("frontend/brand.svg");
  const installer = read("desktop/installer_assets.py");
  const desktopIcons = read("desktop/web/icons.svg");
  const desktopHtml = read("desktop/web/index.html");
  const shellHeader = read("frontend/html/01-shell-header.html");

  // Legacy Crown-W constants and paths must be completely gone.
  assert.doesNotMatch(installer, /BRAND_W_POINTS|Crown-W/);
  assert.doesNotMatch(svg, /currentColor|url\(#|M3\.6 7\.4|Crown-W/);
  assert.doesNotMatch(html, /M3\.6 7\.4/);
  assert.doesNotMatch(desktopIcons, /M3\.6 7\.4/);

  const centerMatch = installer.match(/MELON_CENTER = \((\d+(?:\.\d+)?), (\d+(?:\.\d+)?)\)/);
  const tiltMatch = installer.match(/MELON_TILT_DEG = (-?\d+(?:\.\d+)?)/);
  const rindOuterMatch = installer.match(/MELON_RIND_OUTER_R = (\d+(?:\.\d+)?)/);
  const rindInnerMatch = installer.match(/MELON_RIND_INNER_R = (\d+(?:\.\d+)?)/);
  const fleshMatch = installer.match(/MELON_FLESH_R = (\d+(?:\.\d+)?)/);
  const seedsMatch = installer.match(/MELON_SEEDS_POLAR = \(\((.*)\)\)/);
  assert.ok(centerMatch && tiltMatch && rindOuterMatch && rindInnerMatch && fleshMatch && seedsMatch,
    "all watermelon geometry constants must exist in desktop/installer_assets.py");

  const [cx, cy] = [Number(centerMatch[1]), Number(centerMatch[2])];
  const tilt = Number(tiltMatch[1]);
  const rindOuter = Number(rindOuterMatch[1]);
  const rindInner = Number(rindInnerMatch[1]);
  const fleshR = Number(fleshMatch[1]);
  const seeds = [...seedsMatch[1].matchAll(/(\d+(?:\.\d+)?), (\d+(?:\.\d+)?)/g)]
    .map(m => [Number(m[1]), Number(m[2])]);

  assert.deepEqual([cx, cy], [11.8, 8.7]);
  assert.equal(tilt, -16);
  assert.equal(rindOuter, 9);
  assert.equal(rindInner, 7.35);
  assert.equal(fleshR, 6.55);
  assert.deepEqual(seeds, [[3.5, 118], [4.15, 74], [3.5, 30]]);

  const polar = (r, deg) => {
    const rad = (deg * Math.PI) / 180;
    return [cx + r * Math.cos(rad), cy + r * Math.sin(rad)];
  };
  const closeTo = (actual, expected, label) => {
    assert.ok(Math.abs(actual[0] - expected[0]) <= 0.02 && Math.abs(actual[1] - expected[1]) <= 0.02,
      `${label}: expected (${expected[0].toFixed(2)}, ${expected[1].toFixed(2)}), got (${actual[0]}, ${actual[1]})`);
  };

  // Verify rind arc radii and key endpoints.
  const rindTag = svg.match(/<path data-part="rind" d="([^"]+)" fill="#10B981"\/>/);
  assert.ok(rindTag, "rind path must exist with emerald fill #10B981");
  assert.ok(rindTag[1].includes(`A${rindOuter} ${rindOuter} 0 0 1`), "rind outer arc radius must match MELON_RIND_OUTER_R");
  assert.ok(rindTag[1].includes(`A${rindInner} ${rindInner} 0 0 0`), "rind inner arc radius must match MELON_RIND_INNER_R");
  const rindStart = rindTag[1].match(/^M(\d+\.\d+) (\d+\.\d+)/);
  closeTo([Number(rindStart[1]), Number(rindStart[2])], polar(rindOuter, tilt), "rind start");

  // Verify flesh sector radius and key endpoints.
  const fleshTag = svg.match(/<path data-part="flesh" d="([^"]+)" fill="#F43F5E"\/>/);
  assert.ok(fleshTag, "flesh path must exist with coral-crimson fill #F43F5E");
  assert.ok(fleshTag[1].includes(`A${fleshR} ${fleshR} 0 0 1`), "flesh arc radius must match MELON_FLESH_R");
  const fleshStart = fleshTag[1].match(/^M(\d+\.\d+) (\d+\.\d+)/);
  closeTo([Number(fleshStart[1]), Number(fleshStart[2])], polar(fleshR, tilt), "flesh start");

  // Verify all 3 teardrop seeds match MELON_SEEDS_POLAR (tip pointing toward MELON_CENTER).
  const seedPaths = [...svg.matchAll(/<path data-part="seed" d="([^"]+)" fill="#FDE68A"\/>/g)].map(m => m[1]);
  assert.equal(seedPaths.length, seeds.length);
  for (let i = 0; i < seeds.length; i++) {
    const [sr, sdeg] = seeds[i];
    const tipMatch = seedPaths[i].match(/^M(\d+\.\d+) (\d+\.\d+)/);
    assert.ok(tipMatch, `seed ${i} must start at tip`);
    closeTo([Number(tipMatch[1]), Number(tipMatch[2])], polar(sr - 1.08, sdeg), `seed ${i} tip`);
  }

  // Assembled web & desktop sprites and favicons must carry the unified watermelon mark.
  assert.ok(html.includes('data-part="rind"') && html.includes('fill="#F43F5E"') && html.includes('fill="#FDE68A"'),
    "assembled app/web/index.html sprite must contain watermelon mark");
  assert.ok(desktopIcons.includes('data-part="rind"') && desktopIcons.includes('fill="#F43F5E"') && desktopIcons.includes('fill="#FDE68A"'),
    "assembled desktop/web/icons.svg must contain watermelon mark");
  assert.match(shellHeader, /<link rel="icon" type="image\/svg\+xml" href="data:image\/svg\+xml,[^"]*%2310B981[^"]*%23F43F5E[^"]*%23FDE68A/);
  assert.match(html, /<link rel="icon" type="image\/svg\+xml" href="data:image\/svg\+xml,[^"]*%2310B981[^"]*%23F43F5E[^"]*%23FDE68A/);
  assert.match(desktopHtml, /<link rel="icon" type="image\/svg\+xml" href="data:image\/svg\+xml,[^"]*%2310B981[^"]*%23F43F5E[^"]*%23FDE68A/);
});
