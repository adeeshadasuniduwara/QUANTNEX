// Static + pure-logic checks for the global settings module.
const assert = require("assert");
const fs = require("fs");
const path = require("path");
const vm = require("vm");

const dir = __dirname;
const js = fs.readFileSync(path.join(dir, "quantnex-settings.js"), "utf8");
const html = fs.readFileSync(path.join(dir, "index.html"), "utf8");

// Load the module in a minimal sandbox to test the pure generator.
const sandbox = {
  window: {}, document: { readyState: "loading", head: { appendChild() {} }, body: { classList: { add() {}, remove() {} }, appendChild() {} }, getElementById() { return null; }, createElement() { return { style: {}, classList: { toggle() {} }, setAttribute() {}, addEventListener() {}, querySelector() { return { style: {} }; }, querySelectorAll() { return []; } }; }, addEventListener() {} },
  localStorage: { getItem() { return null; }, setItem() {} },
  CustomEvent: function () {}, Math, String, Number, Set,
  setInterval: function () { return 1; }, clearInterval: function () {},
};
sandbox.window = sandbox;
vm.createContext(sandbox);
vm.runInContext(js, sandbox);
const api = sandbox.QXSettings;

assert.strictEqual(api.THEME_COUNT, 10000, "Theme count must be 10,000.");
const seen = new Set();
for (let i = 1; i <= api.THEME_COUNT; i++) {
  const t = api.makeTheme(i);
  assert.strictEqual(t.index, i);
  seen.add(t.accent + "|" + t.bg);
}
assert.ok(seen.size > 9000, "Generated themes must be mostly distinct, got " + seen.size + ".");
assert.deepStrictEqual(api.makeTheme(0).index, 1, "Out-of-range index clamps to 1.");
assert.deepStrictEqual(api.makeTheme(99999).index, 10000, "Out-of-range index clamps to 10000.");
assert.ok(/body\s*\{/.test(api.themeCss(api.makeTheme(5))), "Theme CSS must target body.");

assert.strictEqual(api.PERF_MODES.join(","), "low,balanced,high");
assert.match(js, /try\s*\{\s*var raw = JSON\.parse/, "Settings read must be guarded by try/catch.");
assert.match(js, /try \{ localStorage\.setItem/, "Settings write must be guarded by try/catch.");
assert.match(js, /qx-perf-low \*/, "Low performance mode must disable animations.");
assert.doesNotMatch(js, /fetch\(|https?:\/\//, "Settings module must not call the network.");
assert.match(html, /quantnex-settings\.js/, "index.html must load the settings module.");
console.log("QUANTNEX settings: 10,000 themes generated, performance modes and storage guards checked.");

// Optimize + black & white + memory monitor checks.
assert.match(js, /window\.setInterval = function/, "Optimize mode must wrap window.setInterval.");
assert.match(js, /if \(document\.hidden && Number\(ms\) >= OPT_MIN_MS\) return;/, "Optimize mode must skip background ticks when hidden.");
assert.match(js, /MONO = \{/, "Black & white palette must exist.");
assert.match(js, /performance && performance\.memory/, "Memory readout must guard missing performance.memory.");
assert.match(html, /<head>\s*<script src="quantnex-settings\.js/, "Settings module must load in <head> before other scripts so timers are wrapped.");
console.log("QUANTNEX settings: optimize wrapper, black & white palette and memory readout checked.");
