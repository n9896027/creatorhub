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

test("version files and assembled shell agree on 0.15.0", () => {
  assert.equal(read("desktop-version.txt").trim(), "0.15.0");
  assert.ok(html.includes('aria-label="当前版本 v0.15.0"'));
  assert.match(read("CHANGELOG.md"), /^## \[0\.15\.0\] - 2026-12-10$/m);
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

test("Crown-W SVG geometry stays in sync with the desktop renderer constants", () => {
  const svg = read("frontend/brand.svg");
  const installer = read("desktop/installer_assets.py");
  const pointsDeclaration = installer.match(/BRAND_W_POINTS = \(\((.*)\)\)/);
  assert.ok(pointsDeclaration, "desktop W points constant must exist");
  const desktopPoints = [...pointsDeclaration[1].matchAll(/(\d+(?:\.\d+)?), (\d+(?:\.\d+)?)/g)]
    .map(match => [Number(match[1]), Number(match[2])]);
  const pathData = svg.match(/<path d="([^"]+)"/);
  assert.ok(pathData, "SVG W path must exist");
  const svgPoints = [...pathData[1].matchAll(/[ML](\d+(?:\.\d+)?) (\d+(?:\.\d+)?)/g)]
    .map(match => [Number(match[1]), Number(match[2])]);
  assert.deepEqual(svgPoints, desktopPoints);

  const stroke = installer.match(/BRAND_STROKE = (\d+(?:\.\d+)?)/);
  const nodeCenter = installer.match(/BRAND_NODE_CENTER = \((\d+(?:\.\d+)?), (\d+(?:\.\d+)?)\)/);
  assert.ok(stroke && nodeCenter, "desktop stroke and node constants must exist");
  assert.ok(svg.includes(`stroke-width="${stroke[1]}"`));
  const coreNode = svg.match(/<circle cx="(\d+(?:\.\d+)?)" cy="(\d+(?:\.\d+)?)" r="1.55"/);
  assert.ok(coreNode, "SVG core node must exist");
  assert.equal(Number(coreNode[1]), Number(nodeCenter[1]));
  assert.equal(Number(coreNode[2]), Number(nodeCenter[2]));
  assert.match(svg, /<path[^>]*fill="none"[^>]*stroke="#F59E0B"/);
  assert.match(svg, /r="2.75" fill="#2DD4BF" fill-opacity="0.22"/);
  assert.doesNotMatch(svg, /currentColor|url\(#/);
  assert.ok(html.includes('stroke="#F59E0B" stroke-width="2.6"'), "assembled sprite must contain the new W path");
});
