/* TradingView-style chart renderer built on TradingView's open-source Lightweight Charts (Apache-2.0).
   Used by the QUANTNEX chart tabs when the library loads; the canvas renderer stays as a fallback.
   Candle data comes from the existing candle array; this module never fetches or alters it. */
(function () {
  "use strict";

  var EMA_SPEC = [{ period: 20, color: "#f5c542" }, { period: 50, color: "#4fc3f7" }, { period: 200, color: "#ce93d8" }];

  function available() {
    return !!(window.LightweightCharts && typeof window.LightweightCharts.createChart === "function");
  }

  function precisionFor(price) {
    var p = Math.abs(Number(price) || 0);
    if (p >= 1000) return 2;
    if (p >= 1) return 3;
    if (p >= 0.01) return 5;
    return 8;
  }

  function ema(values, period) {
    var out = [], k = 2 / (period + 1), prev = null;
    for (var i = 0; i < values.length; i++) {
      var v = values[i];
      prev = prev === null ? v : v * k + prev * (1 - k);
      out.push(i >= period - 1 ? prev : null);
    }
    return out;
  }

  function create() {
  var planLines = [];
  var overlayLines = [];
  var zoneLayer = null, currentPlan = null, lastSentKey = "", lastBarTime = null, lastPlanSig = "";
  var chart = null, host = null, candleSeries = null, volumeSeries = null, emaSeries = {};
  var lastCount = -1, lastFirstTime = null, lastPrecision = null;

  function destroy() {
    if (zoneLayer && zoneLayer.parentNode) zoneLayer.parentNode.removeChild(zoneLayer);
    zoneLayer = null; currentPlan = null; lastBarTime = null;
    if (chart) { try { chart.remove(); } catch (e) { /* already disposed */ } }
    chart = null; candleSeries = null; volumeSeries = null; emaSeries = {}; planLines = [];
    lastCount = -1; lastFirstTime = null; lastPrecision = null;
  }

  function mount(el) {
    if (!available() || !el) return false;
    destroy();
    host = el;
    host.replaceChildren();
    planLines = [];
    host.style.position = "relative";
    zoneLayer = document.createElement("div");
    zoneLayer.style.cssText = "position:absolute;inset:0;pointer-events:none;z-index:2;overflow:hidden";
    host.appendChild(zoneLayer);
    chart = window.LightweightCharts.createChart(host, {
      autoSize: true,
      layout: { background: { type: "solid", color: "#0b0f14" }, textColor: "#cfd6e0", fontSize: 12 },
      grid: { vertLines: { color: "#161d28" }, horzLines: { color: "#161d28" } },
      crosshair: { mode: 1 },
      rightPriceScale: { borderVisible: false, scaleMargins: { top: 0.08, bottom: 0.22 } },
      timeScale: { borderVisible: false, timeVisible: true, secondsVisible: false, rightOffset: 6 },
      handleScroll: { mouseWheel: true, pressedMouseMove: true },
      handleScale: { mouseWheel: true, pinch: true, axisPressedMouseMove: true }
    });
    candleSeries = chart.addCandlestickSeries({
      upColor: "#26a69a", downColor: "#ef5350", borderVisible: false,
      wickUpColor: "#26a69a", wickDownColor: "#ef5350"
    });
    volumeSeries = chart.addHistogramSeries({ priceFormat: { type: "volume" }, priceScaleId: "", lastValueVisible: false });
    volumeSeries.priceScale().applyOptions({ scaleMargins: { top: 0.8, bottom: 0 }, visible: false });
    chart.timeScale().subscribeVisibleLogicalRangeChange(function () { drawZones(); });
    chart.subscribeCrosshairMove(function () { drawZones(); });
    EMA_SPEC.forEach(function (s) {
      emaSeries[s.period] = chart.addLineSeries({
        color: s.color, lineWidth: 1, priceLineVisible: false, lastValueVisible: false, crosshairMarkerVisible: false
      });
    });
    return true;
  }

  function clearPlan() {
    if (!candleSeries) { planLines = []; return; }
    planLines.forEach(function (l) { try { candleSeries.removePriceLine(l); } catch (e) { /* series gone */ } });
    planLines = [];
  }

  // Trade plan lines (ENTRY / SL / TP1-3) shown as TradingView-style price lines with axis labels.
  function setPlan(plan) {
    var sig = JSON.stringify(plan || null);
    if (sig === lastPlanSig) { drawZones(); return; }
    lastPlanSig = sig;
    currentPlan = plan || null;
    drawZones();
    clearPlan();
    if (!candleSeries || !plan) return;
    var entry = Number(plan.entry), sl = Number(plan.stop_loss);
    var rows = [
      ["ENTRY", plan.entry, "#e9edf5", 2, 0],
      ["SL", plan.stop_loss, "#ef5350", 1, 2],
      ["TP1", plan.tp1, "#26a69a", 1, 2],
      ["TP2", plan.tp2, "#26a69a", 1, 2],
      ["TP3", plan.tp3, "#26a69a", 1, 2]
    ];
    rows.forEach(function (r) {
      var price = Number(r[1]);
      if (!Number.isFinite(price)) return;
      var title = r[0] === "ENTRY" && plan.side ? "ENTRY " + String(plan.side).toUpperCase() : r[0];
      if (r[0] !== "ENTRY" && Number.isFinite(entry) && entry !== 0) {
        title += " " + ((price - entry) / entry * 100).toFixed(2) + "%";
      }
      planLines.push(candleSeries.createPriceLine({
        price: price, color: r[2], lineWidth: r[3], lineStyle: r[4],
        axisLabelVisible: true, title: title
      }));
    });
    maybeAutoSend(plan);
  }


  // Position tool: green profit zone (entry to TP2), red risk zone (entry to SL), R:R label.
  function zoneGeometry(plan) {
    if (!chart || !candleSeries || !plan) return null;
    var entry = Number(plan.entry), sl = Number(plan.stop_loss), tp2 = Number(plan.tp2), tp1 = Number(plan.tp1);
    if (![entry, sl, tp1].every(Number.isFinite) || entry === sl) return null;
    var target = Number.isFinite(tp2) ? tp2 : tp1;
    var yE = candleSeries.priceToCoordinate(entry), yS = candleSeries.priceToCoordinate(sl), yT = candleSeries.priceToCoordinate(target);
    if (yE === null || yS === null || yT === null) return null;
    var plotW = chart.timeScale().width();
    var x0 = lastBarTime !== null ? chart.timeScale().timeToCoordinate(lastBarTime) : null;
    if (x0 === null || x0 === undefined) x0 = plotW * 0.6;
    var rr = Math.abs(tp1 - entry) / Math.abs(entry - sl);
    var side = String(plan.side || (sl < entry ? "BUY" : "SELL")).toUpperCase();
    return { x0: x0, x1: plotW, yE: yE, yS: yS, yT: yT, rr: rr, side: side, plotW: plotW };
  }

  function paintZones(ctx, geo, scale) {
    var k = scale || 1;
    var profitTop = Math.min(geo.yE, geo.yT), profitH = Math.abs(geo.yT - geo.yE);
    var riskTop = Math.min(geo.yE, geo.yS), riskH = Math.abs(geo.yS - geo.yE);
    ctx.fillStyle = "rgba(38,166,154,0.18)";
    ctx.fillRect(geo.x0 * k, profitTop * k, (geo.x1 - geo.x0) * k, profitH * k);
    ctx.fillStyle = "rgba(239,83,80,0.18)";
    ctx.fillRect(geo.x0 * k, riskTop * k, (geo.x1 - geo.x0) * k, riskH * k);
    ctx.fillStyle = "#e9edf5";
    ctx.font = (12 * k) + "px system-ui, sans-serif";
    ctx.fillText(geo.side + " · R:R 1:" + geo.rr.toFixed(2), (geo.x0 + 8) * k, (Math.min(geo.yE, geo.yT, geo.yS) + 16) * k);
  }

  function drawZones() {
    if (!zoneLayer) return;
    zoneLayer.replaceChildren();
    var geo = zoneGeometry(currentPlan);
    if (!geo) return;
    var c = document.createElement("canvas");
    var w = host.clientWidth, h = host.clientHeight, dpr = window.devicePixelRatio || 1;
    c.width = w * dpr; c.height = h * dpr;
    c.style.cssText = "width:100%;height:100%";
    var ctx = c.getContext("2d");
    ctx.scale(dpr, dpr);
    paintZones(ctx, geo, 1);
    zoneLayer.appendChild(c);
  }

  // Screenshot of the chart with the position tool painted on top, as PNG base64.
  function captureWithZones() {
    if (!chart || !candleSeries) return null;
    var shot = chart.takeScreenshot();
    var out = document.createElement("canvas");
    out.width = shot.width; out.height = shot.height;
    var ctx = out.getContext("2d");
    ctx.drawImage(shot, 0, 0);
    var geo = zoneGeometry(currentPlan);
    if (geo) {
      var k = shot.width / Math.max(1, host.clientWidth);
      paintZones(ctx, geo, k);
    }
    return out.toDataURL("image/png").split(",")[1];
  }

  function planKey(plan) {
    return [plan.symbol, plan.side, plan.timeframe, plan.entry, plan.stop_loss, plan.tp1].join("|");
  }

  function autoSendEnabled() {
    try { return localStorage.getItem("quantnex.tg.chartSignals") !== "0"; } catch (e) { return true; }
  }

  // Sends the chart screenshot and confirmation note to the connected Telegram chat. Credentials stay in the backend.
  async function sendToTelegram(plan) {
    var png = captureWithZones();
    if (!png) return { ok: false, reason: "no_chart" };
    var confirmations = Array.isArray(plan.confirmations) ? plan.confirmations.slice(0, 6) : [];
    var lines = [
      "QUANTNEX · " + String(plan.symbol || "") + " · " + String(plan.side || "").toUpperCase() + " · " + String(plan.timeframe || ""),
      "Entry: " + plan.entry,
      "Stop loss: " + plan.stop_loss,
      "TP1: " + plan.tp1 + " · TP2: " + plan.tp2 + " · TP3: " + plan.tp3,
      "Confluence score: " + plan.score + "/" + (plan.score_out_of || 20) + " (rule count, not win probability)"
    ];
    if (confirmations.length) lines.push("Confirmations: " + confirmations.map(function (c) { return typeof c === "string" ? c : (c.reason || c.name || ""); }).filter(Boolean).join("; "));
    lines.push("Check the chart and your own risk before trading. Not a guarantee.");
    try {
      var res = await fetch("http://127.0.0.1:8000/api/v1/telegram/chart-signal", {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ png_base64: png, caption: lines.join("\n"), dedupe_key: planKey(plan) })
      });
      return await res.json();
    } catch (e) {
      return { ok: false, reason: "backend_unreachable" };
    }
  }

  function maybeAutoSend(plan) {
    if (!plan || !autoSendEnabled()) return;
    var key = planKey(plan);
    if (key === lastSentKey) return;
    lastSentKey = key;
    sendToTelegram(plan);
  }

  function render(candles) {
    if (!chart || !candleSeries || !Array.isArray(candles) || !candles.length) return;
    var bars = candles.map(function (c) {
      return { time: Number(c.time), open: Number(c.open), high: Number(c.high), low: Number(c.low), close: Number(c.close) };
    }).filter(function (b) { return Number.isFinite(b.time) && Number.isFinite(b.close); });
    if (!bars.length) return;
    var last = bars[bars.length - 1];
    var prec = precisionFor(last.close);
    if (prec !== lastPrecision) {
      lastPrecision = prec;
      var fmt = { type: "price", precision: prec, minMove: Math.pow(10, -prec) };
      candleSeries.applyOptions({ priceFormat: fmt });
      EMA_SPEC.forEach(function (s) { emaSeries[s.period].applyOptions({ priceFormat: fmt }); });
    }
    var volumes = candles.map(function (c, i) {
      var up = bars[i].close >= bars[i].open;
      return { time: bars[i].time, value: Number(c.volume || 0), color: up ? "rgba(38,166,154,0.45)" : "rgba(239,83,80,0.45)" };
    });
    var closes = bars.map(function (b) { return b.close; });
    var structural = bars.length !== lastCount || bars[0].time !== lastFirstTime;
    if (structural) {
      candleSeries.setData(bars);
      volumeSeries.setData(volumes);
      EMA_SPEC.forEach(function (s) {
        var line = ema(closes, s.period), points = [];
        for (var i = 0; i < line.length; i++) if (line[i] !== null) points.push({ time: bars[i].time, value: line[i] });
        emaSeries[s.period].setData(points);
      });
      if (lastCount < 0) chart.timeScale().fitContent();
    } else {
      // Live tick: update only the newest bar so the user's zoom and scroll are kept.
      candleSeries.update(last);
      volumeSeries.update(volumes[volumes.length - 1]);
      EMA_SPEC.forEach(function (s) {
        var v = ema(closes, s.period).pop();
        if (v !== null && v !== undefined) emaSeries[s.period].update({ time: last.time, value: v });
      });
    }
    lastCount = bars.length;
    lastFirstTime = bars[0].time;
    lastBarTime = last.time;
    drawZones();
  }

  function reset() {
    lastCount = -1; lastFirstTime = null;
    if (chart) chart.timeScale().fitContent();
  }

  return {
    priceToY: function (price) { return candleSeries ? candleSeries.priceToCoordinate(price) : null; },
    plotWidth: function () { return chart ? chart.timeScale().width() : 0; },
    addOverlayLine: function (price, color, title) {
      if (!candleSeries) return null;
      var line = candleSeries.createPriceLine({ price: Number(price), color: color, lineWidth: 1, lineStyle: 2, axisLabelVisible: false, title: title || "" });
      overlayLines.push(line);
      return line;
    },
    clearOverlayLines: function () {
      overlayLines.forEach(function (l) { try { candleSeries && candleSeries.removePriceLine(l); } catch (e) { /* gone */ } });
      overlayLines = [];
    },
    onRangeChange: function (fn) { if (chart) chart.timeScale().subscribeVisibleLogicalRangeChange(fn); },
    sendNow: function () { return currentPlan ? sendToTelegram(currentPlan) : Promise.resolve({ ok: false, reason: "no_signal" }); },
    setAutoSend: function (on) { try { localStorage.setItem("quantnex.tg.chartSignals", on ? "1" : "0"); } catch (e) { /* storage blocked */ } },
    active: function () { return !!chart; },
    mount: mount,
    render: render,
    setPlan: setPlan,
    reset: reset,
    destroy: destroy
  };
  }

  window.QxTv = {
    available: available,
    create: create,
    precisionFor: precisionFor
  };
})();
