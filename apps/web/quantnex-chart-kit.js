/* QUANTNEX chart kit: shared, dependency-free helpers for the first-party canvas charts.
 * Pure functions (ticks, number/time formatting, zoom math) plus a few small canvas/DOM helpers.
 * Used by QUANTNEX VIEW and QUANTNEX Advanced so both charts look and behave the same. */
(function (root) {
  "use strict";
  var Kit = { AXIS_H: 44, TOP: 18, LEFT: 12 };

  /* ---------- Price axis ---------- */
  /* 1-2-5 "nice" step so ticks land on round numbers (95,000 / 96,000 ...) like a professional terminal. */
  Kit.niceStep = function (range, target) {
    var raw = Math.max(range, 1e-12) / Math.max(1, target);
    var pow = Math.pow(10, Math.floor(Math.log10(raw)));
    var f = raw / pow;
    return (f < 1.5 ? 1 : f < 3.5 ? 2 : f < 7.5 ? 5 : 10) * pow;
  };
  Kit.decimalsForStep = function (step) {
    if (!(step > 0)) return 2;
    return Math.max(0, Math.min(8, Math.ceil(-Math.log10(step) - 1e-9)));
  };
  Kit.niceTicks = function (lo, hi, target) {
    var step = Kit.niceStep(hi - lo, target), decimals = Kit.decimalsForStep(step), ticks = [];
    var first = Math.ceil(lo / step - 1e-9) * step;
    for (var v = first, n = 0; v <= hi + step * 1e-6 && n < 60; v += step, n++) {
      ticks.push(Number(v.toFixed(decimals)));
    }
    return { ticks: ticks, step: step, decimals: decimals };
  };
  Kit.formatFixed = function (v, decimals) {
    if (!Number.isFinite(Number(v))) return "—";
    return Number(v).toLocaleString("en-US", { minimumFractionDigits: decimals, maximumFractionDigits: decimals });
  };
  /* Decimals for exact prices (last-price tag, crosshair, legend), chosen by magnitude. */
  Kit.priceDecimals = function (price) {
    var p = Math.abs(Number(price));
    return p >= 10 ? 2 : p >= 1 ? 4 : p >= 0.1 ? 5 : p >= 0.01 ? 6 : 8;
  };
  Kit.formatPrice = function (v) { return Kit.formatFixed(v, Kit.priceDecimals(v)); };
  Kit.formatVolume = function (v) {
    var n = Number(v) || 0, a = Math.abs(n);
    if (a >= 1e9) return (n / 1e9).toFixed(2) + "B";
    if (a >= 1e6) return (n / 1e6).toFixed(2) + "M";
    if (a >= 1e3) return (n / 1e3).toFixed(2) + "K";
    return n.toFixed(a >= 100 ? 0 : 2);
  };
  /* Axis width follows the widest label, so numbers are never clipped and no space is wasted. */
  var axisWidthPx = 84;
  Kit.measureAxisWidth = function (ctx, labels, totalWidth) {
    var widest = 0;
    labels.forEach(function (t) { widest = Math.max(widest, ctx.measureText(t).width); });
    axisWidthPx = Math.round(Math.max(totalWidth < 520 ? 54 : 64, Math.min(totalWidth * 0.3, widest + 18)));
    return axisWidthPx;
  };
  Kit.axisWidth = function () { return axisWidthPx; };

  /* ---------- Time axis ---------- */
  var MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
  var DAYS = ["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"];
  var STEPS = [60, 300, 900, 1800, 3600, 7200, 14400, 21600, 43200, 86400, 172800, 604800];
  var pad2 = function (n) { return (n < 10 ? "0" : "") + n; };
  Kit.clock = function (sec) { var d = new Date(sec * 1000); return pad2(d.getHours()) + ":" + pad2(d.getMinutes()); };
  Kit.fullTime = function (sec) {
    var d = new Date(sec * 1000);
    return DAYS[d.getDay()] + " " + pad2(d.getDate()) + " " + MONTHS[d.getMonth()] + " '" + String(d.getFullYear()).slice(2) + "  " + Kit.clock(sec);
  };
  /* Ticks on round clock times (00:00, 06:00, 12:00 ...) with day changes labelled by date.
   * rows: visible candles; xOf(i): pixel x of candle i; returns [{x,label,major}] that never overlap. */
  Kit.timeTicks = function (rows, xOf, minGapPx) {
    var out = [];
    if (rows.length < 2) return out;
    var barSec = Math.max(1, rows[1].time - rows[0].time);
    var pxPerSec = Math.abs(xOf(rows.length - 1) - xOf(0)) / Math.max(1, rows[rows.length - 1].time - rows[0].time);
    var want = minGapPx / Math.max(pxPerSec, 1e-9), step = STEPS[STEPS.length - 1];
    for (var s = 0; s < STEPS.length; s++) { if (STEPS[s] >= want && STEPS[s] >= barSec) { step = STEPS[s]; break; } }
    var lastX = -Infinity;
    for (var i = 0; i < rows.length; i++) {
      var t = rows[i].time, tz = new Date(t * 1000).getTimezoneOffset() * 60;
      if ((t - tz) % step !== 0) continue;
      var x = xOf(i);
      if (x - lastX < minGapPx) continue;
      var d = new Date(t * 1000), midnight = d.getHours() === 0 && d.getMinutes() === 0;
      out.push({ x: x, major: midnight, label: midnight ? (d.getDate() === 1 ? MONTHS[d.getMonth()] : String(d.getDate())) : Kit.clock(t) });
      lastX = x;
    }
    if (!out.length) { /* sparse data: fall back to evenly spaced candles */
      var n = Math.max(2, Math.floor(Math.abs(xOf(rows.length - 1) - xOf(0)) / minGapPx));
      for (var k = 0; k <= n; k++) {
        var idx = Math.round(k * (rows.length - 1) / n);
        out.push({ x: xOf(idx), major: false, label: Kit.clock(rows[idx].time) });
      }
    }
    return out;
  };

  /* ---------- Zoom & pan math ---------- */
  /* The visible window is [len - count - start, len - start). Zoom so the candle under the pointer stays put. */
  Kit.zoomAround = function (view, len, factor, anchorFrac, limits) {
    var min = (limits && limits.min) || 24, max = Math.max(min, (limits && limits.max) || 500);
    var count = view.count, firstIdx = len - count - view.start, anchor = firstIdx + anchorFrac * count;
    var next = Math.max(min, Math.min(max, Math.round(count * factor)));
    if (next === count && factor !== 1) next = Math.max(min, Math.min(max, count + (factor > 1 ? 1 : -1)));
    var newFirst = anchor - anchorFrac * next, start = Math.round(len - next - newFirst);
    view.count = next;
    view.start = Math.max(-Math.min(48, next - 1), Math.min(Math.max(0, len - next), start));
    return view;
  };

  /* ---------- Canvas helpers ---------- */
  Kit.roundRect = function (ctx, x, y, w, h, r) {
    ctx.beginPath();
    ctx.moveTo(x + r, y); ctx.lineTo(x + w - r, y); ctx.quadraticCurveTo(x + w, y, x + w, y + r);
    ctx.lineTo(x + w, y + h - r); ctx.quadraticCurveTo(x + w, y + h, x + w - r, y + h);
    ctx.lineTo(x + r, y + h); ctx.quadraticCurveTo(x, y + h, x, y + h - r);
    ctx.lineTo(x, y + r); ctx.quadraticCurveTo(x, y, x + r, y); ctx.closePath();
  };
  /* Pill-shaped axis tag (last price / crosshair). Text is shrunk to fit and never leaves the tag. */
  Kit.drawAxisTag = function (ctx, x, y, w, text, bg, fg) {
    ctx.save();
    var size = 11;
    ctx.font = "700 " + size + "px system-ui";
    while (size > 8 && ctx.measureText(text).width > w - 10) { size--; ctx.font = "700 " + size + "px system-ui"; }
    ctx.fillStyle = bg; Kit.roundRect(ctx, x, y - 9, w, 18, 3); ctx.fill();
    ctx.fillStyle = fg; ctx.textAlign = "left"; ctx.textBaseline = "middle";
    ctx.fillText(text, x + 6, y + 0.5);
    ctx.restore();
  };
  /* OHLC legend (top-left of the plot). Falls back to a compact form on narrow charts. */
  Kit.drawLegend = function (ctx, o) {
    var bar = o.bar; if (!bar) return;
    var prev = o.prev, change = prev ? bar.close - prev.close : bar.close - bar.open;
    var base = prev ? prev.close : bar.open, pct = base ? 100 * change / base : 0;
    var dir = bar.close >= bar.open ? o.up : o.down, muted = o.light ? "#5b6b80" : "#7d8a9c";
    var d = Kit.priceDecimals(bar.close), compact = o.maxWidth < 430;
    var parts = compact
      ? [["C", Kit.formatFixed(bar.close, d)]]
      : [["O", Kit.formatFixed(bar.open, d)], ["H", Kit.formatFixed(bar.high, d)], ["L", Kit.formatFixed(bar.low, d)], ["C", Kit.formatFixed(bar.close, d)]];
    var tail = (change >= 0 ? "+" : "") + Kit.formatFixed(change, d) + " (" + (pct >= 0 ? "+" : "") + pct.toFixed(2) + "%)";
    var vol = "Vol " + Kit.formatVolume(bar.volume);
    ctx.save();
    ctx.font = "600 11px system-ui"; ctx.textBaseline = "middle"; ctx.textAlign = "left";
    var gap = 10, width = 10;
    parts.forEach(function (p) { width += ctx.measureText(p[0] + " ").width + ctx.measureText(p[1]).width + gap; });
    width += ctx.measureText(tail).width + (compact ? 0 : gap + ctx.measureText(vol).width) + 4;
    width = Math.min(width, o.maxWidth);
    ctx.fillStyle = o.light ? "rgba(247,249,252,.88)" : "rgba(8,13,19,.82)";
    Kit.roundRect(ctx, o.x, o.y, width, 22, 4); ctx.fill();
    ctx.beginPath(); ctx.rect(o.x, o.y, width, 22); ctx.clip();
    var cx = o.x + 8, cy = o.y + 11;
    parts.forEach(function (p) {
      ctx.fillStyle = muted; ctx.fillText(p[0] + " ", cx, cy); cx += ctx.measureText(p[0] + " ").width;
      ctx.fillStyle = dir; ctx.fillText(p[1], cx, cy); cx += ctx.measureText(p[1]).width + gap;
    });
    ctx.fillStyle = dir; ctx.fillText(tail, cx, cy); cx += ctx.measureText(tail).width + gap;
    if (!compact) { ctx.fillStyle = muted; ctx.fillText(vol, cx, cy); }
    ctx.restore();
  };

  /* ---------- Touch: two-finger pinch zoom ---------- */
  /* Registered in the capture phase so the existing one-finger pan handlers ignore pinch gestures. */
  Kit.attachPinch = function (canvas, o) {
    var pointers = new Map(), startDist = 0, startCount = 0, pinching = false;
    function dist() { var p = Array.from(pointers.values()); return Math.hypot(p[0].x - p[1].x, p[0].y - p[1].y) || 1; }
    canvas.addEventListener("pointerdown", function (e) {
      if (e.pointerType !== "touch") return;
      pointers.set(e.pointerId, { x: e.clientX, y: e.clientY });
      if (pointers.size === 2) { pinching = true; startDist = dist(); startCount = o.getCount(); o.onStart && o.onStart(); e.stopImmediatePropagation(); }
    }, true);
    canvas.addEventListener("pointermove", function (e) {
      if (!pointers.has(e.pointerId)) return;
      pointers.set(e.pointerId, { x: e.clientX, y: e.clientY });
      if (pinching && pointers.size >= 2) {
        e.stopImmediatePropagation();
        var p = Array.from(pointers.values()), r = canvas.getBoundingClientRect();
        o.zoomTo(Math.max(1, startCount * startDist / dist()), (p[0].x + p[1].x) / 2 - r.left);
      }
    }, true);
    function up(e) {
      if (!pointers.has(e.pointerId)) return;
      pointers.delete(e.pointerId);
      if (pinching) { e.stopImmediatePropagation(); if (pointers.size < 2) { pinching = false; o.onEnd && o.onEnd(); } }
    }
    canvas.addEventListener("pointerup", up, true);
    canvas.addEventListener("pointercancel", up, true);
  };

  /* ---------- On-chart zoom controls (+ / − / fit / jump to latest) ---------- */
  var styleInjected = false;
  Kit.mountControls = function (host, actions) {
    if (!styleInjected) {
      styleInjected = true;
      var s = document.createElement("style");
      s.textContent = ".qx-chart-controls{position:absolute;left:16px;bottom:52px;display:flex;gap:4px;z-index:3;opacity:.0;transition:opacity .2s}" +
        "[data-qx-chart-host]:hover .qx-chart-controls,.qx-chart-controls:focus-within{opacity:1}" +
        "@media(hover:none){.qx-chart-controls{opacity:1}}" +
        ".qx-chart-controls button{min-width:30px;height:28px;padding:0 8px;border:1px solid #2c3541;border-radius:6px;background:rgba(14,19,26,.92);color:#cfd8e3;font:600 13px system-ui;cursor:pointer;transition:background .15s,border-color .15s}" +
        ".qx-chart-controls button:hover{background:#1c2530;border-color:#4a5666}.qx-chart-controls button:active{transform:scale(.94)}" +
        ".qx-chart-controls button[hidden]{display:none}";
      document.head.appendChild(s);
    }
    if (getComputedStyle(host).position === "static") host.style.position = "relative";
    host.setAttribute("data-qx-chart-host", "");
    var bar = document.createElement("div");
    bar.className = "qx-chart-controls";
    [["−", "Zoom out", actions.zoomOut], ["+", "Zoom in", actions.zoomIn], ["Fit", "Reset zoom", actions.fit]].forEach(function (b) {
      var el = document.createElement("button"); el.type = "button"; el.textContent = b[0]; el.title = b[1]; el.setAttribute("aria-label", b[1]);
      el.addEventListener("click", function (e) { e.stopPropagation(); b[2](); }); bar.appendChild(el);
    });
    var latest = document.createElement("button"); latest.type = "button"; latest.textContent = "Latest »"; latest.title = "Jump to the latest candle"; latest.hidden = true;
    latest.addEventListener("click", function (e) { e.stopPropagation(); actions.latest(); }); bar.appendChild(latest);
    host.appendChild(bar);
    return { setLatestVisible: function (v) { latest.hidden = !v; } };
  };

  root.QxChartKit = Kit;
  if (typeof module !== "undefined" && module.exports) module.exports = Kit;
})(typeof window !== "undefined" ? window : globalThis);
