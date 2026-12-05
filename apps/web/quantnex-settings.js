/* QUANTNEX global settings: one gear button on every tab, a 10,000-theme picker
   (generated deterministically, no giant lists in memory) and a performance mode. */
(function () {
  "use strict";

  var STORE_KEY = "quantnex.settings.v1";
  var THEME_COUNT = 10000;
  var PERF_MODES = ["low", "balanced", "high"];

  // Pure, deterministic theme generator: index 1..10000 -> palette.
  // hue steps 1 degree (360) x 28 tonal variants = 10080 combinations.
  function makeTheme(index) {
    var i = Math.max(1, Math.min(THEME_COUNT, Math.floor(Number(index) || 1))) - 1;
    var hue = i % 360;
    var v = Math.floor(i / 360);
    var accentSat = 55 + (v % 4) * 10;
    var accentLight = 50 + (Math.floor(v / 4) % 4) * 6;
    var bgLight = 4 + (v % 7) * 1.5;
    var hsl = function (h, s, l) { return "hsl(" + h + " " + s + "% " + Math.round(l * 10) / 10 + "%)"; };
    return {
      index: i + 1,
      name: "Theme " + String(i + 1).padStart(5, "0") + " · hue " + hue + " · tone " + (v + 1),
      bg: hsl(hue, 25, bgLight),
      panel: hsl(hue, 20, bgLight + 4),
      line: hsl(hue, 18, bgLight + 14),
      ink: hsl(hue, 20, 94),
      muted: hsl(hue, 10, 62),
      accent: hsl(hue, accentSat, accentLight),
      accentInk: bgLight < 9 ? "#0a0a0a" : "#ffffff"
    };
  }

  function themeCss(t) {
    return (
      "body{background:radial-gradient(ellipse at 70% -15%," + t.panel + " 0,transparent 40%)," + t.bg + " !important;color:" + t.ink + " !important}" +
      "body .panel,body .metric,body .sidebar{background:linear-gradient(145deg," + t.panel + "," + t.bg + ") !important;border-color:" + t.line + " !important}" +
      "body .sidebar{background:" + t.bg + " !important}" +
      "body .nav-link.active,body .primary-btn{background:" + t.accent + " !important;color:" + t.accentInk + " !important;border-color:" + t.accent + " !important}" +
      "body .hero{background:linear-gradient(120deg," + t.accent + " 0%," + t.panel + " 100%) !important;color:" + t.accentInk + " !important}" +
      "body .hero h2,body .hero p,body .hero .overline{color:" + t.accentInk + " !important}" +
      "body .muted,body .helper,body .side-caption,body .overline{color:" + t.muted + " !important}" +
      "body .qx-settings-btn{border-color:" + t.accent + " !important}"
    );
  }

  // Optimize mode: stretch background intervals and skip ticks while the tab is hidden.
  // Installed at script load (script sits in <head>) so timers created by later modules are covered.
  // Timers keep their ids, so clearInterval in the existing code keeps working.
  var OPT_FACTOR = 3;
  var OPT_MIN_MS = 5000;
  if (!window.__qxIntervalWrapped) {
    window.__qxIntervalWrapped = true;
    var nativeSetInterval = window.setInterval.bind(window);
    window.setInterval = function (fn, ms) {
      var args = Array.prototype.slice.call(arguments, 2);
      if (typeof fn !== "function" || !window.QXSettings || !window.QXSettings.isOptimized()) {
        return nativeSetInterval.apply(null, [fn, ms].concat(args));
      }
      var delay = Number(ms) >= OPT_MIN_MS ? Number(ms) * OPT_FACTOR : Number(ms);
      var wrapped = function () {
        if (document.hidden && Number(ms) >= OPT_MIN_MS) return;
        return fn.apply(this, arguments);
      };
      return nativeSetInterval.apply(null, [wrapped, delay].concat(args));
    };
  }

  var MONO = {
    bg: "#0a0a0a", panel: "#141414", line: "#2a2a2a", ink: "#f2f2f2",
    muted: "#8a8a8a", accent: "#e6e6e6", accentInk: "#0a0a0a"
  };

  function readSettings() {
    try {
      var raw = JSON.parse(localStorage.getItem(STORE_KEY) || "{}");
      return {
        theme: Math.min(THEME_COUNT, Math.max(1, Math.floor(Number(raw.theme) || 1))),
        perf: PERF_MODES.indexOf(raw.perf) >= 0 ? raw.perf : "balanced",
        optimize: raw.optimize === true,
        mono: raw.mono === true
      };
    } catch (e) {
      return { theme: 1, perf: "balanced", optimize: false, mono: false };
    }
  }

  function writeSettings(s) {
    try { localStorage.setItem(STORE_KEY, JSON.stringify(s)); } catch (e) { /* storage blocked: keep in memory */ }
  }

  var state = readSettings();

  function applyTheme(index) {
    var t = makeTheme(index);
    if (state.mono) {
      t = Object.assign({}, t, MONO, { index: t.index, name: "Monochrome" });
    }
    var style = document.getElementById("qx-theme-style");
    if (!style) {
      style = document.createElement("style");
      style.id = "qx-theme-style";
      document.head.appendChild(style);
    }
    style.textContent = themeCss(t);
    return t;
  }

  function applyPerf(mode) {
    document.body.classList.remove("qx-perf-low", "qx-perf-balanced", "qx-perf-high");
    document.body.classList.add("qx-perf-" + mode);
    window.QX_PERF_MODE = mode;
    try { window.dispatchEvent(new CustomEvent("qx:perf-mode", { detail: { mode: mode } })); } catch (e) { /* old browser */ }
  }

  function setTheme(index) {
    state.theme = Math.min(THEME_COUNT, Math.max(1, Math.floor(Number(index) || 1)));
    writeSettings(state);
    return applyTheme(state.theme);
  }

  function setPerf(mode) {
    if (PERF_MODES.indexOf(mode) < 0) return;
    state.perf = mode;
    writeSettings(state);
    applyPerf(mode);
  }

  function buildUi() {
    var style = document.createElement("style");
    style.textContent =
      ".qx-settings-btn{position:fixed;top:14px;right:14px;z-index:9000;width:40px;height:40px;border-radius:50%;border:1px solid #444;background:#151515;color:#f5f5f5;font-size:18px;cursor:pointer;display:grid;place-items:center;box-shadow:0 6px 20px #0006}" +
      ".qx-settings-btn:hover{transform:rotate(30deg);transition:transform .3s}" +
      ".qx-settings-panel{position:fixed;top:64px;right:14px;z-index:9001;width:min(340px,calc(100vw - 28px));background:#121212;color:#f5f5f5;border:1px solid #333;border-radius:14px;padding:18px;box-shadow:0 18px 50px #000a;display:none;font:13px/1.5 Inter,system-ui,sans-serif}" +
      ".qx-settings-panel.is-open{display:block}" +
      ".qx-settings-panel h3{margin:0 0 10px;font-size:13px;letter-spacing:.12em;text-transform:uppercase;color:#bbb}" +
      ".qx-settings-row{display:flex;gap:8px;align-items:center;margin:8px 0}" +
      ".qx-settings-row input[type=number]{width:110px;background:#0b0b0b;color:#f5f5f5;border:1px solid #353535;border-radius:8px;padding:8px;font:inherit}" +
      ".qx-settings-row button,.qx-perf-opt{border:1px solid #444;background:#1b1b1b;color:#eee;border-radius:8px;padding:7px 10px;font:inherit;cursor:pointer}" +
      ".qx-perf-opt.is-active{background:#f2f2f2;color:#090909}" +
      ".qx-swatch{width:100%;height:36px;border-radius:9px;border:1px solid #444;margin:6px 0}" +
      ".qx-settings-name{font-size:11px;color:#999}" +
      ".qx-perf-low *,.qx-perf-low *:before,.qx-perf-low *:after{animation:none !important;transition:none !important}" +
      ".qx-perf-low .sidebar,.qx-perf-low .qx-settings-panel{backdrop-filter:none !important}" +
      ".qx-perf-high .sidebar{backdrop-filter:blur(18px)}" +
      ".qx-mono canvas{filter:grayscale(1)}" +
      ".qx-mem{font-variant-numeric:tabular-nums}";
    document.head.appendChild(style);

    var btn = document.createElement("button");
    btn.className = "qx-settings-btn";
    btn.type = "button";
    btn.setAttribute("aria-label", "Settings");
    btn.setAttribute("aria-expanded", "false");
    btn.textContent = "⚙";

    var panel = document.createElement("div");
    panel.className = "qx-settings-panel";
    panel.setAttribute("role", "dialog");
    panel.setAttribute("aria-label", "QUANTNEX settings");
    panel.innerHTML =
      "<h3>Theme</h3>" +
      "<div class='qx-settings-row'>" +
        "<button type='button' data-act='prev'>‹</button>" +
        "<input type='number' min='1' max='" + THEME_COUNT + "' data-role='num' aria-label='Theme number'>" +
        "<button type='button' data-act='next'>›</button>" +
        "<button type='button' data-act='rand'>Random</button>" +
      "</div>" +
      "<div class='qx-swatch' data-role='swatch'></div>" +
      "<div class='qx-settings-name' data-role='name'></div>" +
      "<h3 style='margin-top:16px'>Performance</h3>" +
      "<div class='qx-settings-row'>" +
        "<button type='button' class='qx-perf-opt' data-perf='low'>Low</button>" +
        "<button type='button' class='qx-perf-opt' data-perf='balanced'>Balanced</button>" +
        "<button type='button' class='qx-perf-opt' data-perf='high'>High</button>" +
      "</div>" +
      "<div class='qx-settings-name'>Low: no animations or blur (least RAM/GPU). Balanced: default. High: full effects.</div>" +
      "<h3 style='margin-top:16px'>Optimize</h3>" +
      "<label class='qx-settings-row'><input type='checkbox' data-role='opt'> Optimize background work (timers 3x slower, skip ticks when tab hidden)</label>" +
      "<label class='qx-settings-row'><input type='checkbox' data-role='mono'> Black &amp; white mode (grayscale UI and charts)</label>" +
      "<div class='qx-settings-name' data-role='optnote'></div>" +
      "<div class='qx-settings-name qx-mem' data-role='mem'></div>";

    document.body.appendChild(btn);
    document.body.appendChild(panel);

    function refresh() {
      var t = makeTheme(state.theme);
      if (state.mono) t = Object.assign({}, t, MONO, { name: "Monochrome" });
      panel.querySelector("[data-role=num]").value = state.theme;
      panel.querySelector("[data-role=swatch]").style.background = "linear-gradient(90deg," + t.bg + "," + t.accent + ")";
      panel.querySelector("[data-role=name]").textContent = t.name;
      panel.querySelectorAll("[data-perf]").forEach(function (b) {
        b.classList.toggle("is-active", b.getAttribute("data-perf") === state.perf);
      });
      panel.querySelector("[data-role=opt]").checked = state.optimize;
      panel.querySelector("[data-role=mono]").checked = state.mono;
      panel.querySelector("[data-role=optnote]").textContent = state.optimize !== bootOptimize || state.mono !== bootMono
        ? "Reload the page to apply optimize/mono changes fully." : "";
      readMem();
    }

    function open(flag) {
      panel.classList.toggle("is-open", flag);
      btn.setAttribute("aria-expanded", String(flag));
      if (flag) refresh();
    }

    btn.addEventListener("click", function () { open(!panel.classList.contains("is-open")); });
    document.addEventListener("keydown", function (e) { if (e.key === "Escape") open(false); });
    document.addEventListener("click", function (e) {
      if (!panel.contains(e.target) && e.target !== btn) open(false);
    });

    panel.addEventListener("click", function (e) {
      var act = e.target.getAttribute && e.target.getAttribute("data-act");
      var perf = e.target.getAttribute && e.target.getAttribute("data-perf");
      if (act === "prev") setTheme(state.theme - 1);
      else if (act === "next") setTheme(state.theme + 1);
      else if (act === "rand") setTheme(1 + Math.floor(Math.random() * THEME_COUNT));
      else if (perf) setPerf(perf);
      else return;
      refresh();
    });
    panel.querySelector("[data-role=num]").addEventListener("change", function (e) {
      setTheme(e.target.value);
      refresh();
    });
    panel.querySelector("[data-role=opt]").addEventListener("change", function (e) {
      state.optimize = !!e.target.checked;
      writeSettings(state);
      refresh();
    });
    panel.querySelector("[data-role=mono]").addEventListener("change", function (e) {
      state.mono = !!e.target.checked;
      writeSettings(state);
      document.body.classList.toggle("qx-mono", state.mono);
      applyTheme(state.theme);
      refresh();
    });

    var memTimer = null;
    function readMem() {
      var el = panel.querySelector("[data-role=mem]");
      var m = performance && performance.memory;
      el.textContent = m
        ? "JS heap: " + (m.usedJSHeapSize / 1048576).toFixed(1) + " MB used of " + (m.jsHeapSizeLimit / 1048576).toFixed(0) + " MB"
        : "JS heap usage not available in this browser.";
    }
    // Poll memory only while the panel is open, so the monitor costs nothing otherwise.
    var observer = new MutationObserver(function () {
      if (panel.classList.contains("is-open")) {
        if (!memTimer) memTimer = nativeSetIntervalForPanel(readMem, 3000);
      } else if (memTimer) {
        clearInterval(memTimer);
        memTimer = null;
      }
    });
    observer.observe(panel, { attributes: true, attributeFilter: ["class"] });
    refresh();
  }

  var nativeSetIntervalForPanel = function (fn, ms) { return window.setInterval.call(window, fn, ms); };

  var bootOptimize = state.optimize;
  var bootMono = state.mono;

  function init() {
    if (state.mono) document.body.classList.add("qx-mono");
    applyTheme(state.theme);
    applyPerf(state.perf);
    buildUi();
  }

  window.QXSettings = {
    makeTheme: makeTheme, THEME_COUNT: THEME_COUNT, PERF_MODES: PERF_MODES, themeCss: themeCss,
    isOptimized: function () { return state.optimize === true; },
    isMono: function () { return state.mono === true; }
  };

  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", init);
  else init();
})();
