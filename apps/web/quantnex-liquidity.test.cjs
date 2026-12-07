// Static checks for the Liquidity Heatmap panel: real endpoint only, off by default, no order actions.
const assert = require("assert");
const fs = require("fs");
const path = require("path");
const js = fs.readFileSync(path.join(__dirname, "quantnex-liquidity.js"), "utf8");
const html = fs.readFileSync(path.join(__dirname, "index.html"), "utf8");

assert.match(js, /\/api\/v1\/liquidity\//, "Heatmap must read the backend liquidity endpoint.");
assert.doesNotMatch(js, /wss?:\/\/|fstream\.binance|api\.binance/, "Browser must not open its own exchange connection (reuse backend pipeline).");
assert.match(js, /stale data|not fresh/i, "DISCONNECTED state must refuse to show stale data.");
assert.match(js, /enabled: raw\.enabled === true/, "Liquidity panel must be off by default.");
assert.match(js, /no orders are placed/, "Panel must state that no orders are placed.");
assert.doesNotMatch(js, /\/order|place_?order|submit/i, "Panel must not call any order endpoint.");
assert.match(js, /Math\.min\(0\.35,/, "Heat alpha must be capped so candles stay readable.");
assert.match(js, /USDⓈ-M Futures|BINANCE_USDM_FUTURES|FUTURES/, "Spot markets must be told that liquidity needs Futures.");
assert.match(html, /quantnex-liquidity\.js/, "index.html must load the liquidity module.");
console.log("QUANTNEX liquidity panel: endpoint-only data, off by default, stale-data refusal and no order calls checked.");
