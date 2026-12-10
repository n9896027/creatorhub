const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");

function loadVersionBadge() {
  const source = fs.readFileSync(path.join(__dirname, "../../frontend/app/01-core-modals.js"), "utf8");
  const badge = {
    textContent: "v0.13.1",
    title: "WangpoHub 桌面版 v0.13.1 · 版本号与 desktop-version.txt 同源",
    attributes: {},
    setAttribute(name, value) { this.attributes[name] = value; },
  };
  const context = vm.createContext({
    console,
    URL,
    Headers,
    AbortController,
    setTimeout,
    clearTimeout,
    setInterval,
    clearInterval,
    navigator: { onLine: true },
    location: { href: "http://127.0.0.1:54321/", origin: "http://127.0.0.1:54321" },
    sessionStorage: { getItem: () => "" },
    document: {
      getElementById: id => id === "app-version" ? badge : null,
      documentElement: { dataset: {} },
    },
  });
  context.window = context;
  vm.runInContext(source, context, { filename: "01-core-modals.js" });
  return { context, badge };
}

test("brand version badge renders the backend version and full hover text", async () => {
  const { context, badge } = loadVersionBadge();
  context.fetch = async requestPath => {
    assert.equal(requestPath, "/health");
    return { ok: true, json: async () => ({ status: "ok", version: "0.13.2" }) };
  };

  const updated = await vm.runInContext("syncAppVersion()", context);

  assert.equal(updated, true);
  assert.equal(badge.textContent, "v0.13.2");
  assert.equal(badge.title, "WangpoHub 桌面版 v0.13.2 · 版本号与 desktop-version.txt 同源");
  assert.equal(badge.attributes["aria-label"], "当前版本 v0.13.2");
});

test("brand version badge keeps its build fallback on invalid or failed responses", async () => {
  const { context, badge } = loadVersionBadge();
  context.fetch = async () => ({ ok: true, json: async () => ({ status: "ok", version: "unexpected" }) });
  assert.equal(await vm.runInContext("syncAppVersion()", context), false);
  assert.equal(badge.textContent, "v0.13.1");

  context.fetch = async () => { throw new TypeError("Failed to fetch"); };
  assert.equal(await vm.runInContext("syncAppVersion()", context), false);
  assert.equal(badge.textContent, "v0.13.1");
});
