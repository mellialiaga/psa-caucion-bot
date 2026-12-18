const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");

const html = fs.readFileSync("docs/index.html", "utf8");
const script = html.match(/<script>([\s\S]*?)<\/script>/)[1];
new vm.Script(script);
const part = script.slice(script.indexOf("    const COMPARISON_PREF"), script.indexOf("    function plotSpread"));
const now = Date.parse("2026-12-18T19:10:00Z");
const stamp = new Date(now - 5 * 60000).toISOString();
let elements = {};
const saved = {};
const ctx = vm.createContext({
  Date: class extends Date { static now() { return now; } },
  STALE_AFTER_MS: 25 * 60000,
  market: {quality: "ok", as_of: {"1D": stamp, "7D": stamp}, last_1d: 20.2, last_7d: 21.3},
  fmtPct: x => x == null ? "—" : x.toFixed(2) + "%",
  localStorage: {getItem: key => saved[key], setItem: (key, value) => {saved[key] = value;}},
  document: {getElementById: key => elements[key] ??= {
    dataset: {}, value: key === "cmpProfile" ? "gross" : "", checked: false,
    addEventListener(name, handler) { this[name] = handler; },
  }},
  payload: {rows: [{term: "1D", tna: 20.2}, {term: "7D", tna: 21.3}], plazo_fijo_tna: 19.5, inflacion_mensual: 2},
});
vm.runInContext(part + "\nrenderComparison(payload, market, false);", ctx);
assert.match(elements.cmpBox.innerHTML, /Bruto 30d/);
assert.doesNotMatch(elements.cmpBox.innerHTML, /Neto 30d/);
elements.cmpProfile.value = "bull";
elements.cmpProfile.change();
assert.match(elements.cmpBox.innerHTML, /Neto 30d/);
assert.match(elements.cmpBox.innerHTML, /Bull Market/);
const result = vm.runInContext("monthlyNet(20.2, 1, BULL_COSTS)", ctx);
assert.ok(Math.abs(result - 1.554) < 0.002);
elements = {}; // Data-refresh rebuilds the dashboard DOM.
vm.runInContext("renderComparison(payload)", ctx);
assert.equal(elements.cmpProfile.value, "bull");
elements.cmpProfile.value = "custom";
elements.cmpProfile.change();
assert.match(elements.cmpBox.textContent, /Ingresá los tres/);
elements.cmpFee.value = "1,5";
elements.cmpMarket.value = "0,045";
elements.cmpVat.value = "21";
elements.cmpVat.change();
assert.match(elements.cmpBox.innerHTML, /Neto 30d/);
elements.cmpFee.value = "-1";
elements.cmpFee.change();
assert.match(elements.cmpBox.textContent, /Ingresá los tres/);
elements.cmpProfile.value = "gross";
elements.cmpProfile.change();
vm.runInContext("renderComparison(payload, {...market, observed_terms: {'1D': 3}}, false)", ctx);
assert.doesNotMatch(elements.cmpBox.innerHTML, /<b>1D/);
assert.match(elements.cmpBox.innerHTML, /<b>7D/);
vm.runInContext("renderComparison(payload, market, false, Date.now() + 25 * 60000)", ctx);
assert.match(elements.cmpBox.textContent, /Sin tasas BYMA recientes/);
vm.runInContext("renderComparison(payload, market, true)", ctx);
assert.match(elements.cmpBox.textContent, /Sin tasas BYMA recientes/);
console.log("Comparador web: bruto, Bull Market, manual inválido/válido y refresco verificados.");
