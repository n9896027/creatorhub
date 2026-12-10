const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");

const bundle = fs.readFileSync(path.join(__dirname, "../../app/web/workbench.js"), "utf8");

test("built workbench ships the Xiaobu decision hub and direct chat", () => {
  assert.match(bundle, /小布 · 全局总助/);
  assert.match(bundle, /决策中心/);
  assert.match(bundle, /与小布交流/);
  assert.match(bundle, /\/api\/xiaobu\/hub/);
  assert.match(bundle, /\/api\/xiaobu\/messages/);
  assert.match(bundle, /\/api\/xiaobu\/items\//);
  assert.match(bundle, /\/api\/xiaobu\/conversations\/reset/);
  assert.match(bundle, /新开话题/);
});

test("old model credential tab copy is no longer bundled", () => {
  assert.doesNotMatch(bundle, /模型设置/);
  assert.doesNotMatch(bundle, /API 密钥/);
  assert.doesNotMatch(bundle, /获取可用模型/);
});
