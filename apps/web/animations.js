/* QUANTNEX motion helpers. Purely cosmetic: if this file fails or is removed, the app works the same. */
(function () {
  "use strict";
  var reduce = window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches;

  /* 1. Entrance stagger window. navigation.js adds .is-entering when a view opens; we mirror it with
        .qx-stagger for ~1s, then drop it so live re-renders inside the view never replay the entrance. */
  function watchViews() {
    var views = document.querySelectorAll(".workspace-view");
    views.forEach(function (view) {
      new MutationObserver(function () {
        if (!view.classList.contains("is-entering") || view.classList.contains("qx-stagger")) return;
        view.classList.add("qx-stagger");
        window.setTimeout(function () { view.classList.remove("qx-stagger"); }, 1000);
      }).observe(view, { attributes: true, attributeFilter: ["class"] });
      /* First paint: the view that is already visible when the page loads. */
      if (!view.hidden) {
        view.classList.add("qx-stagger");
        window.setTimeout(function () { view.classList.remove("qx-stagger"); }, 1000);
      }
    });
  }

  /* 2. Flash live numbers green/red when they tick up or down. */
  var last = new WeakMap();
  function parse(text) {
    var n = parseFloat(String(text).replace(/[^0-9.\-]/g, ""));
    return isFinite(n) ? n : null;
  }
  function flash(el) {
    var now = parse(el.textContent);
    var before = last.get(el);
    last.set(el, now);
    if (now === null || before === undefined || before === null || now === before) return;
    var cls = now > before ? "qx-flash-up" : "qx-flash-down";
    el.classList.remove("qx-flash-up", "qx-flash-down");
    void el.offsetWidth;
    el.classList.add(cls);
    window.setTimeout(function () { el.classList.remove(cls); }, 950);
  }
  function watchValues() {
    var selector = ".metric strong, .market-ticker strong";
    document.querySelectorAll(selector).forEach(function (el) { last.set(el, parse(el.textContent)); });
    new MutationObserver(function (records) {
      var seen = new Set();
      records.forEach(function (record) {
        var node = record.target.nodeType === 3 ? record.target.parentElement : record.target;
        var el = node && node.closest ? node.closest(selector) : null;
        if (el && !seen.has(el)) { seen.add(el); flash(el); }
      });
    }).observe(document.body, { childList: true, characterData: true, subtree: true });
  }

  function start() {
    if (reduce) return;
    watchViews();
    watchValues();
  }
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", start);
  else start();
})();
