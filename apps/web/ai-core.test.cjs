const assert = require("node:assert/strict");
const fs = require("node:fs");
const html = fs.readFileSync("apps/web/index.html", "utf8");
const js = fs.readFileSync("apps/web/ai-core.js", "utf8");

assert.match(html, /ai-core\.js\?v=/, "AI CORE script must be loaded.");
assert.ok(html.indexOf("ai-core.js") > html.indexOf("ai-assistant.js"), "AI CORE loads after ai-assistant.js.");
assert.match(js, /const API = "http:\/\/127\.0\.0\.1:8000\/api\/v1\/ai"/, "Calls go only to the loopback API.");
assert.doesNotMatch(js, /fetch\(\s*["'`]https?:\/\//, "Browser code must never fetch external providers directly.");
assert.doesNotMatch(js, /api\.openai\.com|generativelanguage\.googleapis/, "Provider API hosts must not appear in browser code.");
assert.doesNotMatch(js, /\$\{\s*key\s*\}/, "The raw key variable must never be interpolated into markup.");
assert.doesNotMatch(js, /textContent\s*=\s*key\b|innerHTML\s*=\s*key\b/, "Keys must never be written into the DOM.");
assert.match(js, /window\.confirm\("Delete the saved Gemini key\?"\)/, "Deleting a key needs confirmation.");
assert.match(js, /catch \(_\) \{ return; \}/, "An unreachable backend must not show a false setup gate.");
assert.match(js, /API access is billed separately/, "Wizard must say API billing is separate from subscriptions.");
assert.match(js, /does not promise unlimited free API usage/, "The wizard must state that unlimited free usage is not promised.");
console.log("ai-core.test.cjs passed");
