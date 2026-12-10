const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");

const root = path.join(__dirname, "../..");
const read = file => fs.readFileSync(path.join(root, file), "utf8");

function cssSelectors(css) {
  const source = css.replace(/\/\*[\s\S]*?\*\//g, "");
  return [...source.matchAll(/([^{}]+)\{/g)]
    .map(match => match[1].trim())
    .filter(selector => selector && !selector.startsWith("@"))
    .flatMap(selector => selector.split(",").map(part => part.trim()).filter(Boolean));
}

function hasBareHeaderTarget(selector) {
  return /(^|[\s>+~])header(?=\s|$|:|\.|\[)/.test(selector);
}

function isScopedShellHeader(selector) {
  return /(?:^|\s)body\s*>\s*header(?:\s|$)/.test(selector)
    || /(?:^|\s)\.app-shell-header(?:\s|$)/.test(selector);
}

test("global header styles never leak into semantic workspace headers", () => {
  for (const file of ["frontend/styles/base.css", "app/web/appearance.css", "app/web/workbench.css"]) {
    const invalid = cssSelectors(read(file)).filter(selector => hasBareHeaderTarget(selector) && !isScopedShellHeader(selector));
    assert.deepEqual(invalid, [], `${file} contains unscoped header selectors`);
  }
});

test("shell markup and workspace heads keep their explicit layout contracts", () => {
  assert.match(read("frontend/html/01-shell-header.html"), /<header class="app-shell-header">/);
  assert.match(read("app/web/index.html"), /<header class="app-shell-header">/);
  const baseCss = read("frontend/styles/base.css");
  for (const className of ["wp3-task-head", "mx-studio-head", "mx-group-head"]) {
    assert.match(baseCss, new RegExp(`\\.${className}\\s*\\{[^}]*\\bposition\\s*:\\s*static\\s*;`), `${className} must stay in normal document flow`);
  }
});
