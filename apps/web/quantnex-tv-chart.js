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
  var chart = null, host = null, candleSeries = null, volumeSeries = null, emaSeries = {};
  var lastCount = -1, lastFirstTime = null, lastPrecision = null;

  function destroy() {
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
  }

  function reset() {
    lastCount = -1; lastFirstTime = null;
    if (chart) chart.timeScale().fitContent();
  }

  return {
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
