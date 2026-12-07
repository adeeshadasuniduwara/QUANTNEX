/* Liquidity Heatmap + Order Flow panel for the Advanced Chart.
   Data: the backend /api/v1/liquidity endpoint, built from the validated Binance USDⓈ-M order book
   and aggTrade stream. Nothing here generates market values. Off by default. */
(function () {
  "use strict";

  var STORE = "quantnex.liquidity.v1";
  var API = "http://127.0.0.1:8000/api/v1/liquidity/";
  var TIER_ALPHA = { LOW: 0.03, MEDIUM: 0.07, HIGH: 0.14, EXTREME: 0.26 };
  var state = read();
  var timer = null, inFlight = null, lastData = null, heatCanvas = null, panel = null, host = null;

  function read() {
    try {
      var raw = JSON.parse(localStorage.getItem(STORE) || "{}");
      return {
        enabled: raw.enabled === true,
        heat: raw.heat !== false, zones: raw.zones !== false, events: raw.events !== false,
        intensity: Math.min(2, Math.max(0.5, Number(raw.intensity) || 1))
      };
    } catch (e) { return { enabled: false, heat: true, zones: true, events: true, intensity: 1 }; }
  }
  function write() { try { localStorage.setItem(STORE, JSON.stringify(state)); } catch (e) { /* storage blocked */ } }

  function adv() { return window.qxAdvancedChart; }
  function tv() { var a = adv(); return a ? a.tv() : null; }
  function sel() { var a = adv(); return a ? a.selected() : { symbol: "", interval: "5m", marketType: "" }; }

  function esc(v) { return String(v == null ? "" : v).replace(/[&<>"']/g, function (c) { return { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]; }); }
  function fmt(n, d) { var x = Number(n); return Number.isFinite(x) ? x.toLocaleString("en-US", { maximumFractionDigits: d == null ? 2 : d }) : "—"; }

  function build() {
    host = document.getElementById("qaChartHost");
    if (!host || document.getElementById("qxLiqPanel")) return;
    heatCanvas = document.createElement("canvas");
    heatCanvas.id = "qxLiqHeat";
    heatCanvas.style.cssText = "position:absolute;inset:0;width:100%;height:100%;pointer-events:none;z-index:1";
    host.appendChild(heatCanvas);
    panel = document.createElement("div");
    panel.id = "qxLiqPanel";
    panel.style.cssText = "position:absolute;top:8px;right:72px;z-index:4;width:250px;max-height:calc(100% - 16px);overflow:auto;background:rgba(10,14,20,.92);border:1px solid #243041;border-radius:10px;padding:10px;font:12px/1.45 system-ui,sans-serif;color:#d6dde8;display:none";
    host.appendChild(panel);
    var toggle = document.createElement("button");
    toggle.id = "qxLiqToggle";
    toggle.type = "button";
    toggle.textContent = "Liquidity";
    toggle.style.cssText = "position:absolute;top:8px;right:8px;z-index:5;border:1px solid #2f3d52;background:#111824;color:#d6dde8;border-radius:8px;padding:6px 10px;font:12px system-ui;cursor:pointer";
    toggle.addEventListener("click", function () { setEnabled(!state.enabled); });
    host.appendChild(toggle);
    var a = adv();
    if (a && a.tv() && a.tv().onRangeChange) a.tv().onRangeChange(function () { paintHeat(); });
    setEnabled(state.enabled, true);
  }

  function setEnabled(on, silent) {
    state.enabled = !!on;
    write();
    if (!panel) return;
    panel.style.display = state.enabled ? "block" : "none";
    if (state.enabled) { poll(); }
    else { stop(); clearHeat(); var t = tv(); if (t) t.clearOverlayLines(); }
    if (!silent) render();
  }

  function stop() { if (timer) { clearTimeout(timer); timer = null; } if (inFlight) { inFlight.abort(); inFlight = null; } }

  function poll() {
    stop();
    if (!state.enabled || document.hidden) { timer = setTimeout(poll, 3000); return; }
    var s = sel();
    if (s.marketType !== "BINANCE_USDM_FUTURES" && s.marketType !== "BINANCE_FUTURES" && !/USDM|FUTURES/i.test(s.marketType || "")) {
      lastData = { unsupported: true, symbol: s.symbol };
      render();
      timer = setTimeout(poll, 3000);
      return;
    }
    var tf = ["1m", "5m", "15m"].indexOf(s.interval) >= 0 ? s.interval : "5m";
    inFlight = new AbortController();
    fetch(API + encodeURIComponent(s.symbol) + "?timeframe=" + tf, { signal: inFlight.signal })
      .then(function (r) { return r.json().then(function (j) { return { ok: r.ok, body: j }; }); })
      .then(function (res) {
        lastData = res.ok ? res.body : { error: (res.body && res.body.detail) || "Liquidity data unavailable.", symbol: s.symbol };
        render();
      })
      .catch(function (e) {
        if (e && e.name === "AbortError") return;
        lastData = { error: "Backend unreachable. Start QUANTNEX and try again.", symbol: s.symbol };
        render();
      })
      .finally(function () {
        inFlight = null;
        if (state.enabled) timer = setTimeout(poll, 2000);
      });
  }

  function clearHeat() {
    if (!heatCanvas) return;
    var ctx = heatCanvas.getContext("2d");
    ctx.setTransform(1, 0, 0, 1, 0, 0);
    ctx.clearRect(0, 0, heatCanvas.width, heatCanvas.height);
  }

  function paintHeat() {
    var t = tv();
    if (!heatCanvas || !t || !lastData || !lastData.heatmap || !state.heat || !state.enabled) { clearHeat(); return; }
    var w = host.clientWidth, h = host.clientHeight, dpr = window.devicePixelRatio || 1;
    heatCanvas.width = w * dpr; heatCanvas.height = h * dpr;
    var ctx = heatCanvas.getContext("2d");
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.clearRect(0, 0, w, h);
    var levels = (lastData.heatmap.levels || []).slice().sort(function (a, b) { return a.price - b.price; });
    if (levels.length < 2) return;
    var step = 0; for (var i = 1; i < levels.length; i++) { var d = levels[i].price - levels[i - 1].price; if (d > 0 && (!step || d < step)) step = d; }
    var plotW = t.plotWidth() || w;
    levels.forEach(function (lv) {
      var y = t.priceToY(lv.price), y2 = t.priceToY(lv.price + step);
      if (y === null || y2 === null) return;
      var bandH = Math.max(2, Math.abs(y2 - y));
      var a = Math.min(0.35, (TIER_ALPHA[lv.tier] || 0.02) * state.intensity);
      ctx.fillStyle = lv.side === "BUY" ? "rgba(38,166,154," + a + ")" : "rgba(239,83,80," + a + ")";
      ctx.fillRect(0, y - bandH / 2, plotW, bandH);
    });
  }

  function drawZoneLines() {
    var t = tv();
    if (!t) return;
    t.clearOverlayLines();
    if (!state.enabled || !state.zones || !lastData || !lastData.zones) return;
    var bsl = (lastData.zones.bsl || []).slice(0, 6), ssl = (lastData.zones.ssl || []).slice(0, 6);
    bsl.forEach(function (z) { t.addOverlayLine(z.price, "rgba(239,83,80,0.7)", "BSL"); });
    ssl.forEach(function (z) { t.addOverlayLine(z.price, "rgba(38,166,154,0.7)", "SSL"); });
  }

  function render() {
    if (!panel) return;
    if (!state.enabled) { panel.style.display = "none"; return; }
    panel.style.display = "block";
    var d = lastData;
    var html = "<div style='display:flex;justify-content:space-between;margin-bottom:6px'><strong>Liquidity · " + esc(sel().symbol) + "</strong>";
    if (d && d.data_status) {
      var color = d.data_status === "LIVE" ? "#26a69a" : d.data_status === "DELAYED" ? "#f5c542" : "#ef5350";
      html += "<span style='color:" + color + "'>" + esc(d.data_status) + "</span>";
    }
    html += "</div>";
    if (!d) html += "<div>Loading validated order book…</div>";
    else if (d.unsupported) html += "<div>Liquidity needs a USDⓈ-M Futures market. Choose a Futures market in the chart controls.</div>";
    else if (d.error) html += "<div style='color:#f5c542'>" + esc(d.error) + "</div>";
    else if (d.data_status === "DISCONNECTED") html += "<div style='color:#ef5350'>Order book not fresh. Showing nothing rather than stale data.</div>";
    else {
      var imb = d.imbalance || {};
      var bias = imb.imbalance == null ? "—" : imb.imbalance > 0.1 ? "BID-HEAVY" : imb.imbalance < -0.1 ? "ASK-HEAVY" : "BALANCED";
      var walls = d.largest_buy_wall ? fmt(d.largest_buy_wall.price) + " · " + fmt(d.largest_buy_wall.quantity, 3) : "—";
      var sells = d.largest_sell_wall ? fmt(d.largest_sell_wall.price) + " · " + fmt(d.largest_sell_wall.quantity, 3) : "—";
      var flow = (d.delta && d.delta.trade_flow_60s) || {};
      var absorb = d.absorption || {};
      html += row("Market bias", bias) + row("Bid/Ask imbalance", imb.imbalance == null ? "—" : fmt(imb.imbalance, 3));
      html += row("Largest buy wall", walls) + row("Largest sell wall", sells);
      html += row("Delta 60s", flow.delta == null ? "—" : fmt(flow.delta, 3)) + row("Session delta", d.delta && d.delta.session_delta == null ? "—" : fmt(d.delta && d.delta.session_delta, 3));
      html += row("Absorption", absorb.signal || (absorb.status === "INSUFFICIENT_TRADES" ? "waiting for trades" : "none"));
      html += row("Liquidity levels", (d.zones && d.zones.bsl ? d.zones.bsl.length : 0) + " BSL · " + (d.zones && d.zones.ssl ? d.zones.ssl.length : 0) + " SSL");
      var setups = (d.setups && d.setups.setups) || [];
      if (setups.length) {
        setups.forEach(function (s) {
          html += "<div style='margin-top:6px;border-top:1px solid #243041;padding-top:6px'><strong>" + esc(s.side) + " candidate</strong> · " + s.confirmations + "/5 confirmations · RR " + fmt(s.risk_reward_tp1, 2) + "<br>SL " + fmt(s.stop_loss, 4) + " · TP1 " + fmt(s.tp1, 4) + " · TP2 " + fmt(s.tp2, 4) + " · TP3 " + fmt(s.tp3, 4) + "<br><span style='color:#8a96a8'>Invalidation: " + esc(s.invalidation) + "</span></div>";
        });
      } else {
        html += "<div style='margin-top:6px;color:#8a96a8'>No scalp candidate. Needs at least 4 of 5 confirmations.</div>";
      }
      if (state.events) {
        var ev = (d.large_order_events || []).slice(-5).reverse();
        html += "<div style='margin-top:6px;border-top:1px solid #243041;padding-top:6px'><strong>Latest large-order events</strong></div>";
        if (!ev.length) html += "<div style='color:#8a96a8'>None observed yet.</div>";
        ev.forEach(function (e) {
          html += "<div>" + esc(e.side) + " " + fmt(e.price, 4) + " · " + esc(e.event) + " · " + esc(e.status) + (e.explanation ? " (" + esc(e.explanation) + ")" : "") + "</div>";
        });
        if ((d.spoof_flags || []).length) html += "<div style='color:#f5c542;margin-top:4px'>" + d.spoof_flags.length + " suspicious pattern(s): not confirmed manipulation</div>";
      }
    }
    html += "<div style='margin-top:8px;border-top:1px solid #243041;padding-top:6px;color:#8a96a8;font-size:11px'>Displayed order-book liquidity, not confirmed positions. Research candidates only; no orders are placed.</div>";
    html += "<div style='margin-top:6px'><label><input type='checkbox' data-k='heat' " + (state.heat ? "checked" : "") + "> Heatmap</label> <label><input type='checkbox' data-k='zones' " + (state.zones ? "checked" : "") + "> Zones</label> <label><input type='checkbox' data-k='events' " + (state.events ? "checked" : "") + "> Events</label></div>";
    html += "<div>Intensity <input type='range' min='0.5' max='2' step='0.1' value='" + state.intensity + "' data-k='intensity' style='width:120px'></div>";
    panel.innerHTML = html;
    panel.querySelectorAll("input[data-k]").forEach(function (el) {
      el.addEventListener("change", function () {
        var k = el.getAttribute("data-k");
        if (k === "intensity") state.intensity = Number(el.value);
        else state[k] = el.checked;
        write(); paintHeat(); drawZoneLines(); render();
      });
    });
    paintHeat();
    drawZoneLines();
  }

  function row(label, value) {
    return "<div style='display:flex;justify-content:space-between;gap:8px'><span style='color:#8a96a8'>" + esc(label) + "</span><strong>" + esc(value) + "</strong></div>";
  }

  window.QxLiquidity = { state: state, poll: poll, render: render, paintHeat: paintHeat, setEnabled: setEnabled,
    _setData: function (d) { lastData = d; render(); } };

  function start() { build(); }
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", start);
  else setTimeout(start, 0);
  window.addEventListener("resize", function () { paintHeat(); });
})();
