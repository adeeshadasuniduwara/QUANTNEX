const assert = require("node:assert/strict");
const Kit = require("./quantnex-chart-kit.js");

// Price axis: round numbers, sensible decimals (the old axis printed values like 102,779.09824).
let t = Kit.niceTicks(94372.36, 104437.0, 6);
assert.equal(t.step, 2000);
assert.equal(t.decimals, 0);
assert.deepEqual(t.ticks, [96000, 98000, 100000, 102000, 104000]);
t = Kit.niceTicks(0.2501, 0.2599, 5);
assert.ok(t.decimals >= 3 && t.ticks.every(v => v >= 0.2501 && v <= 0.2599), "sub-dollar assets keep enough decimals");
assert.equal(Kit.formatFixed(96973.78, 2), "96,973.78");
assert.equal(Kit.priceDecimals(96973.78), 2);
assert.equal(Kit.priceDecimals(0.0123), 6);
assert.equal(Kit.formatVolume(1234567), "1.23M");

// Time axis: ticks on round clock times, never closer than the minimum gap, labels unique per tick.
const base = Date.UTC(2026, 11, 4, 0, 0, 0) / 1000;
const rows = Array.from({ length: 200 }, (_, i) => ({ time: base + i * 900 }));
const ticks = Kit.timeTicks(rows, i => 10 + i * 5, 70);
assert.ok(ticks.length >= 3 && ticks.length <= 20);
for (let i = 1; i < ticks.length; i++) assert.ok(ticks[i].x - ticks[i - 1].x >= 70, "time labels must not overlap");
assert.ok(ticks.every(tk => /^\d\d:\d\d$|^\d{1,2}$|^[A-Z][a-z]{2}$/.test(tk.label)));

// Zoom keeps the candle under the pointer in place and respects limits.
const view = { count: 100, start: 0 };
const len = 1000, anchorFrac = 0.25;
const before = len - view.count - view.start + anchorFrac * view.count;
Kit.zoomAround(view, len, 0.5, anchorFrac, { min: 24, max: 500 });
const after = len - view.count - view.start + anchorFrac * view.count;
assert.equal(view.count, 50);
assert.ok(Math.abs(before - after) <= 1, "anchor candle must stay under the cursor");
Kit.zoomAround(view, len, 0.001, 0.5, { min: 24, max: 500 });
assert.equal(view.count, 24, "cannot zoom in past the minimum");
Kit.zoomAround(view, len, 1000, 0.5, { min: 24, max: 500 });
assert.equal(view.count, 500, "cannot zoom out past the maximum");
assert.ok(view.start >= -48 && view.start <= len - view.count, "pan offset stays within allowed bounds");
console.log("quantnex-chart-kit.test.cjs passed");
