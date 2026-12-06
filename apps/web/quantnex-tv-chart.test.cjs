// Static checks for the TradingView-style position tool and Telegram chart-signal send.
const assert = require("assert");
const fs = require("fs");
const path = require("path");
const js = fs.readFileSync(path.join(__dirname, "quantnex-tv-chart.js"), "utf8");

assert.match(js, /\/api\/v1\/telegram\/chart-signal/, "Chart signal must post to the local backend endpoint.");
assert.doesNotMatch(js, /api\.telegram\.org|bot[0-9]{5,}:/, "Browser code must never contain Telegram URLs or bot tokens.");
assert.doesNotMatch(js, /sk-[A-Za-z0-9]{8,}|AIza[0-9A-Za-z_-]{20,}/, "No provider keys may appear in browser code.");
assert.match(js, /takeScreenshot\(\)/, "Chart screenshot must come from the chart library.");
assert.match(js, /not win probability/, "Telegram caption must state the score is not a win probability.");
assert.match(js, /Not a guarantee/, "Telegram caption must carry the no-guarantee note.");
assert.match(js, /dedupe_key: planKey\(plan\)/, "Each signal must send with a dedupe key.");
assert.match(js, /quantnex\.tg\.chartSignals/, "Auto-send must be switchable per browser.");
assert.match(js, /profitTop|riskTop/, "Position tool must draw profit and risk zones.");
console.log("QUANTNEX TV chart: position tool and Telegram chart-signal wiring checked.");
