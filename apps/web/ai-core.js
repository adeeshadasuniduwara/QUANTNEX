/* QUANTNEX AI CORE · setup wizard and provider dashboard.
 * Secrets go only to the loopback API. Keys are cleared from the form after a save and are never displayed in full.
 * The wizard blocks the workspace only when the required OpenAI key is missing on the backend. */
(() => {
  "use strict";
  const API = "http://127.0.0.1:8000/api/v1/ai";
  const $ = (id) => document.getElementById(id);
  const esc = (v) => String(v ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

  async function call(path, options = {}) {
    const res = await fetch(API + path, {
      method: options.method || "GET",
      headers: { Accept: "application/json", ...(options.body ? { "Content-Type": "application/json" } : {}) },
      body: options.body ? JSON.stringify(options.body) : undefined,
      cache: "no-store",
    });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) throw new Error(data.detail || "Request failed (" + res.status + ").");
    return data;
  }

  const KIND_TEXT = {
    QUOTA_EXHAUSTED: "Quota used up. Check the provider's billing and usage page for the reset period.",
    RATE_LIMITED: "Rate limited. Wait a moment before trying again.",
    AUTH_FAILED: "Key rejected. Replace it.",
    MODEL_UNAVAILABLE: "Model not available to this project.",
    PROVIDER_ERROR: "Provider server error.",
    NETWORK_ERROR: "Could not reach the provider.",
  };

  /* ---------- Setup wizard (blocking until OpenAI is configured) ---------- */
  const WIZARD_CSS = `
  .qxc-gate{position:fixed;inset:0;z-index:10100;background:rgba(6,9,20,.86);backdrop-filter:blur(6px);display:grid;place-items:center;padding:16px;animation:qxc-fade .35s ease both}
  @keyframes qxc-fade{from{opacity:0}to{opacity:1}}
  .qxc-card{width:min(560px,100%);max-height:92vh;overflow:auto;border-radius:20px;padding:22px;background:linear-gradient(160deg,#171033,#0e1a2b);border:1px solid rgba(167,139,250,.35);box-shadow:0 20px 60px rgba(0,0,0,.5);color:#f3f5ff;font:14px/1.5 system-ui,sans-serif;animation:qxc-rise .45s cubic-bezier(.2,.75,.25,1) both}
  @keyframes qxc-rise{from{opacity:0;transform:translateY(14px)}to{opacity:1;transform:none}}
  .qxc-card h2{margin:0 0 4px;font-size:20px;background:linear-gradient(90deg,#a78bfa,#22d3ee);-webkit-background-clip:text;background-clip:text;color:transparent}
  .qxc-sub{color:#a6adcc;margin:0 0 14px}
  .qxc-step{border:1px solid rgba(255,255,255,.12);border-radius:14px;padding:14px;margin:12px 0;background:rgba(255,255,255,.04)}
  .qxc-step h3{margin:0 0 6px;font-size:15px;display:flex;gap:8px;align-items:center}
  .qxc-num{width:24px;height:24px;border-radius:50%;display:inline-grid;place-items:center;background:linear-gradient(90deg,#a78bfa,#22d3ee);color:#0b0f1f;font-weight:900;font-size:12px}
  .qxc-done .qxc-num{background:#34d399}
  .qxc-card ol{margin:6px 0 0 18px;padding:0;color:#cfd6ee}
  .qxc-card a{color:#67e8f9}
  .qxc-card input{width:100%;margin:8px 0;padding:10px 12px;border-radius:10px;border:1px solid rgba(255,255,255,.18);background:rgba(0,0,0,.25);color:#f3f5ff;font-size:14px}
  .qxc-btn{padding:9px 14px;border-radius:10px;border:0;font-weight:800;cursor:pointer;color:#0b0f1f;background:linear-gradient(90deg,#a78bfa,#22d3ee);transition:transform .15s}
  .qxc-btn:active{transform:scale(.96)}
  .qxc-btn.ghost{background:transparent;color:#cfd6ee;border:1px solid rgba(255,255,255,.2)}
  .qxc-btn:disabled{opacity:.5;cursor:default}
  .qxc-msg{font-size:13px;min-height:18px;margin-top:6px}
  .qxc-ok{color:#34d399}.qxc-bad{color:#fb7185}
  .qxc-legal{font-size:12px;color:#8f98b8;border-top:1px solid rgba(255,255,255,.1);padding-top:10px;margin-top:12px}
  @media (prefers-reduced-motion:reduce){.qxc-gate,.qxc-card{animation:none}}`;

  function injectCss(id, css) {
    if (document.getElementById(id)) return;
    const style = document.createElement("style");
    style.id = id; style.textContent = css; document.head.appendChild(style);
  }

  function legalNote() {
    return `<p class="qxc-legal">API access is billed separately from ChatGPT or Gemini app subscriptions. Free or included API usage depends on provider eligibility, quotas and billing policies. QUANTNEX does not promise unlimited free API usage. Keys stay on this computer.</p>`;
  }

  function stepBox(n, title, body) {
    return `<div class="qxc-step" data-step="${n}"><h3><span class="qxc-num">${n}</span>${title}</h3>${body}</div>`;
  }

  function buildWizard(state) {
    injectCss("qxc-css", WIZARD_CSS);
    const gate = document.createElement("div");
    gate.className = "qxc-gate"; gate.id = "qxcGate";
    gate.setAttribute("role", "dialog"); gate.setAttribute("aria-modal", "true"); gate.setAttribute("aria-labelledby", "qxcTitle");
    gate.innerHTML = `
      <div class="qxc-card">
        <h2 id="qxcTitle">QUANTNEX AI · First-time setup</h2>
        <p class="qxc-sub">OpenAI is the primary AI and is required. Gemini is optional and is used only when you enable it.</p>
        ${stepBox(1, "OpenAI API key (required)", `
          <ol>
            <li>Open <a href="https://platform.openai.com/api-keys" target="_blank" rel="noopener noreferrer">platform.openai.com/api-keys</a></li>
            <li>Sign in or create an OpenAI account.</li>
            <li>Create a new secret key and copy it.</li>
            <li>Paste it below, then press Save and test.</li>
          </ol>
          <input id="qxcOpenAiKey" type="password" autocomplete="new-password" maxlength="512" placeholder="sk-…" aria-label="OpenAI API key">
          <button class="qxc-btn" type="button" id="qxcOpenAiSave">Save and test</button>
          <div class="qxc-msg" id="qxcOpenAiMsg"></div>`)}
        ${stepBox(2, "Gemini API key (optional)", `
          <ol>
            <li>Open <a href="https://aistudio.google.com/apikey" target="_blank" rel="noopener noreferrer">aistudio.google.com/apikey</a></li>
            <li>Sign in with a Google account and create a Gemini API key.</li>
            <li>Paste it below, then press Save and test. You can skip this step.</li>
          </ol>
          <input id="qxcGeminiKey" type="password" autocomplete="new-password" maxlength="256" placeholder="AIza…" aria-label="Gemini API key">
          <button class="qxc-btn" type="button" id="qxcGeminiSave">Save and test</button>
          <button class="qxc-btn ghost" type="button" id="qxcGeminiSkip">Skip for now</button>
          <div class="qxc-msg" id="qxcGeminiMsg"></div>`)}
        <div style="display:flex;justify-content:flex-end;margin-top:8px"><button class="qxc-btn" type="button" id="qxcFinish" disabled>Open QUANTNEX</button></div>
        ${legalNote()}
      </div>`;
    document.body.appendChild(gate);
    document.documentElement.style.overflow = "hidden";
    const finishBtn = $("qxcFinish");
    let openaiDone = state.openai?.configured === true;

    const say = (id, text, ok) => { const el = $(id); el.textContent = text; el.className = "qxc-msg " + (ok ? "qxc-ok" : "qxc-bad"); };
    const geminiState = { done: false };

    function refreshFinish() {
      finishBtn.disabled = !openaiDone;
    }

    $("qxcOpenAiSave").addEventListener("click", async (e) => {
      const btn = e.currentTarget; btn.disabled = true;
      const key = $("qxcOpenAiKey").value.trim();
      try {
        await call("/config", { method: "POST", body: { api_key: key, model: "gpt-5.5", web_search_enabled: false } });
        $("qxcOpenAiKey").value = "";
        await call("/test", { method: "POST" });
        say("qxcOpenAiMsg", "OpenAI key saved and verified.", true);
        $("qxcOpenAiKey").closest(".qxc-step").classList.add("qxc-done");
        openaiDone = true; refreshFinish();
      } catch (err) { say("qxcOpenAiMsg", err.message, false); }
      finally { btn.disabled = false; }
    });

    $("qxcGeminiSave").addEventListener("click", async (e) => {
      const btn = e.currentTarget; btn.disabled = true;
      const key = $("qxcGeminiKey").value.trim();
      try {
        await call("/gemini/config", { method: "POST", body: { api_key: key, enabled: true } });
        $("qxcGeminiKey").value = "";
        await call("/gemini/test", { method: "POST" });
        say("qxcGeminiMsg", "Gemini key saved and verified. Gemini is enabled as a secondary AI.", true);
        geminiState.done = true;
        $("qxcGeminiKey").closest(".qxc-step").classList.add("qxc-done");
      } catch (err) { say("qxcGeminiMsg", err.message, false); }
      finally { btn.disabled = false; }
    });

    $("qxcGeminiSkip").addEventListener("click", async () => {
      try { await call("/gemini/config", { method: "POST", body: { enabled: false } }); } catch (_) { /* optional */ }
      say("qxcGeminiMsg", "Skipped. You can add Gemini later in Connections & Integrations.", true);
      $("qxcGeminiKey").closest(".qxc-step").classList.add("qxc-done");
    });

    finishBtn.addEventListener("click", () => {
      gate.remove();
      document.documentElement.style.overflow = "";
      renderDashboard();
    });
    refreshFinish();
  }

  /* ---------- Provider dashboard (inside Connections & Integrations) ---------- */
  function usageLine(u) {
    if (!u) return "No usage yet.";
    const err = u.last_error_kind ? `${esc(KIND_TEXT[u.last_error_kind] || u.last_error_kind)} (${esc(u.last_error_at || "")})` : "No errors recorded";
    const quota = u.quota_exhausted_at ? `<br>Quota exhausted observed at ${esc(u.quota_exhausted_at)}` : "";
    return `Requests: <b>${Number(u.requests) || 0}</b> · Errors: <b>${Number(u.errors) || 0}</b> · Tokens: <b>${Number(u.tokens) || 0}</b><br>${err}${quota}`;
  }

  async function renderDashboard() {
    const host = $("aiCoreDashboard");
    if (!host) return;
    let data;
    try { data = await call("/providers"); }
    catch (err) { host.innerHTML = `<p class="p7-note">AI status unavailable: ${esc(err.message)}</p>`; return; }
    const g = data.gemini, o = data.openai;
    host.innerHTML = `
      <div class="workspace-page-cards">
        <article class="workspace-page-card" data-provider="openai">
          <span>PRIMARY · OpenAI</span>
          <strong>${o.configured ? "Connected" : "Not connected"}</strong>
          <small>Model: ${esc(o.model)} · Key saved: ${o.api_key_saved ? "yes (encrypted)" : "no"}</small>
          <p class="p7-note">${usageLine(o.usage)}</p>
        </article>
        <article class="workspace-page-card" data-provider="gemini">
          <span>SECONDARY · Gemini (optional)</span>
          <strong>${g.configured ? (g.enabled ? "Enabled" : "Saved, disabled") : "Not connected"}</strong>
          <small>Key: ${esc(g.api_key_masked || "—")} · Model: ${esc(g.model)}</small>
          <p class="p7-note">${usageLine(g.usage)}</p>
          <div class="bn-actions">
            <button class="secondary-btn" type="button" data-gemini="toggle">${g.enabled ? "Disable Gemini" : "Enable Gemini"}</button>
            <button class="secondary-btn" type="button" data-gemini="test">Test</button>
            <button class="secondary-btn" type="button" data-gemini="delete">Delete key</button>
          </div>
          <p class="p7-note" data-gemini="msg"></p>
        </article>
      </div>
      <p class="p7-note">${esc(data.policy.note)} Gemini never takes over OpenAI's primary role, and QUANTNEX never switches providers silently.</p>`;
    host.querySelectorAll("[data-gemini]").forEach((btn) => btn.addEventListener("click", async () => {
      const action = btn.dataset.gemini, msg = host.querySelector('[data-gemini="msg"]');
      btn.disabled = true;
      try {
        if (action === "toggle") await call("/gemini/config", { method: "POST", body: { enabled: !g.enabled } });
        if (action === "test") { await call("/gemini/test", { method: "POST" }); }
        if (action === "delete") {
          if (!window.confirm("Delete the saved Gemini key?")) { btn.disabled = false; return; }
          await call("/gemini/config", { method: "DELETE" });
        }
        msg.textContent = action === "test" ? "Gemini verified." : "Saved.";
        msg.className = "p7-note qxc-ok";
      } catch (err) { msg.textContent = err.message; msg.className = "p7-note qxc-bad"; }
      finally { btn.disabled = false; renderDashboard(); }
    }));
  }

  function mountDashboard() {
    if ($("aiCoreDashboard")) return;
    const anchor = $("qxAiStatus")?.closest(".bn-risk-block") || $("integrationCards")?.closest(".panel");
    if (!anchor) return;
    const wrap = document.createElement("div");
    wrap.className = "bn-risk-block qx-ai-config";
    wrap.innerHTML = `<div class="workspace-page-toolbar"><div><strong>QUANTNEX AI CORE · providers</strong><p>OpenAI is primary. Gemini is optional and secondary.</p></div></div><div id="aiCoreDashboard"></div>`;
    anchor.after(wrap);
  }

  async function start() {
    mountDashboard();
    let state;
    try { state = await call("/providers"); }
    catch (_) { return; } // backend unreachable: do not show a false setup gate
    if (state.openai && state.openai.configured) { renderDashboard(); return; }
    buildWizard(state);
  }
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", start);
  else start();
})();
