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

test("decision cards avoid global header styles and show full option copy", () => {
  const agent = fs.readFileSync(path.join(__dirname, "../../app/web/agent.css"), "utf8");
  assert.match(bundle, /xb-card-head/);
  assert.match(bundle, /xb-opt-detail/);
  assert.match(bundle, /填写你的拍板意见或补充说明/);
  assert.doesNotMatch(bundle, /状态：",(?:[A-Za-z_$][\w$]*)\.status\|\|"needs_you"/);
  assert.match(bundle, /等待触发/);
  assert.match(bundle, /已规划/);
  assert.doesNotMatch(bundle, /该事项没有结构化问题/);
  assert.doesNotMatch(agent, /\.xb-card>header/);
  assert.doesNotMatch(agent, /\.xb-draft footer/);
  assert.match(bundle, /xb-ctx-wrap/);
  assert.match(bundle, /createElement\("div",\{className:"agent-window-header"\}/);
  assert.match(bundle, /createElement\("div",\{className:"agent-window-footer"\}/);
  assert.doesNotMatch(bundle, /createElement\("header",\{className:"agent-window-header"\}/);
  assert.doesNotMatch(bundle, /createElement\("footer",\{className:"agent-window-footer"\}/);
});
