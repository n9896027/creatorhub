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

test("version files and assembled shell agree on 0.14.0", () => {
  assert.equal(read("desktop-version.txt").trim(), "0.14.0");
  assert.ok(html.includes('aria-label="当前版本 v0.14.0"'));
  assert.match(read("CHANGELOG.md"), /^## \[0\.14\.0\]/m);
});
