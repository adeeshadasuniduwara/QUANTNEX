const assert = require("node:assert/strict");
const fs = require("node:fs");
const html = fs.readFileSync("apps/web/index.html", "utf8");
const css = fs.readFileSync("apps/web/animations.css", "utf8");
const js = fs.readFileSync("apps/web/animations.js", "utf8");

assert.match(html, /animations\.css\?v=/, "Motion stylesheet must be loaded.");
assert.match(html, /animations\.js\?v=/, "Motion script must be loaded.");
assert.ok(html.indexOf("animations.css") > html.indexOf("navigation.css"), "Motion CSS loads after navigation CSS.");
assert.match(css, /prefers-reduced-motion:reduce/, "Motion must honour reduced-motion.");
assert.doesNotMatch(css, /animation[^;{}]*forwards|animation[^;{}]*\bboth\b/, "Entrance animations must not leave residual transforms.");
assert.match(js, /prefers-reduced-motion/, "Script must honour reduced-motion.");
console.log("animations.test.cjs passed");
