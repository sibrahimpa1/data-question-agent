// Opens the built page in jsdom and uses it the way an impatient person would. The engine is this repository's Python in
// a child process, in place of the browser's worker. Prints {case: what was seen}; tests/test_page.py has the expectations.
// Needs: npm install --no-save --prefix tests jsdom@24.1.3
import fs from "node:fs";
import path from "node:path";
import readline from "node:readline";
import { spawn } from "node:child_process";
import { fileURLToPath } from "node:url";
import { JSDOM, VirtualConsole } from "jsdom";

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const html = fs.readFileSync(process.argv[2], "utf8"), KEY = "quarry.v3", seen = {};
const py = spawn(process.argv[3], ["-u", "-c", "import sys,json\nfrom quarry import web\nfor l in sys.stdin:\n  m=json.loads(l); print(json.dumps({'n':m['n'],'out':web.call(m['op'],m['args'])}))"], { cwd: root, stdio: ["pipe", "pipe", "inherit"] });
const waiting = new Map();
let n = 0;
readline.createInterface({ input: py.stdout }).on("line", (l) => { const m = JSON.parse(l); waiting.get(m.n)(m.out); waiting.delete(m.n); });

function open(hash, stored) {
  const errors = [], vc = new VirtualConsole();
  vc.on("jsdomError", (e) => { if (!/Not implemented/.test(e.message)) errors.push(e.message); });
  const dom = new JSDOM(html, { url: "http://localhost/" + hash, runScripts: "dangerously", pretendToBeVisual: true, virtualConsole: vc, beforeParse(w) {
    if (stored) w.localStorage.setItem(KEY, typeof stored === "string" ? stored : JSON.stringify(stored));
    w.CSS = { escape: (s) => String(s).replace(/[^\w-]/g, "\\$&") };
    w.matchMedia = () => ({ matches: false });
    w.scrollTo = () => {};
    w.Element.prototype.scrollIntoView = () => {};
    w.URL.createObjectURL = () => "blob:x";
    w.Worker = class {
      constructor() { setTimeout(() => this.onmessage && this.onmessage({ data: { state: "ready" } })); }
      postMessage(m) { waiting.set(++n, (out) => this.onmessage({ data: { id: m.id, out } })); py.stdin.write(JSON.stringify({ n, op: m.op, args: m.args }) + "\n"); }
      terminate() {}
    };
  } });
  const w = dom.window, d = w.document, $ = (s) => d.querySelector(s);
  const until = async (ok, what) => { for (let i = 0; i < 1200; i++) { if (ok()) return; await new Promise((r) => setTimeout(r, 50)); } throw new Error("waited too long for " + what + "\n" + $("#sheet").textContent.slice(0, 300)); };
  return { w, $, errors, until, click: (s) => $(s).click(), store: () => JSON.parse(w.localStorage.getItem(KEY)), text: () => $("#sheet").textContent, idle: (what) => until(() => $("#sheet").textContent && !$(".wait"), what) };
}
const pick = (p, sel, ev) => { p.$(sel).dispatchEvent(new p.w.Event(ev, { bubbles: true })); };

const cases = {
  async skip_link() {
    const p = open("#/board");
    await p.idle("board");
    p.click("a.skip");
    await new Promise((r) => setTimeout(r, 100));
    return { hash: p.w.location.hash };
  },
  async two_tabs() {
    const p = open("#/board");
    await p.idle("board");
    p.click('[data-do="sharing"]');
    const other = p.store(), was = p.w.localStorage.getItem(KEY);
    other.me = "dana";
    other.board.unshift(Object.assign({}, other.board[0], { id: "other-tab", title: "Saved in the other tab", shared: true, cert: null }));
    p.w.localStorage.setItem(KEY, JSON.stringify(other));
    p.w.dispatchEvent(new p.w.StorageEvent("storage", { key: KEY, oldValue: was, newValue: JSON.stringify(other) }));
    await p.idle("board again");
    p.click('[data-do="sharing"]');
    return { kept: p.store().board.some((b) => b.id === "other-tab"), me: p.store().me };
  },
  async double_click_on_a_load() {
    const p = open("#/board");
    await p.idle("board");
    p.click('[data-do="load"]');
    if (p.$('[data-do="load"]')) p.click('[data-do="load"]');
    return { load: p.store().load };
  },
  async a_store_from_another_time() {
    const out = {};
    for (const [k, v] of Object.entries({ far: { me: "marco", board: [{}], load: 9, changes: "x", log: null }, text: "{not json", nobody: { me: "x", board: [] } })) {
      const p = open("#/board", v);
      await p.idle("board from " + k);
      p.click('[data-do="unload"], [data-do="load"]');
      out[k] = { errors: p.errors, title: p.$("h1").textContent };
    }
    return out;
  },
  async a_proposal_after_a_load() {
    const p = open("#/metrics");
    await p.idle("metrics");
    p.click('[data-do="editmetric"]');
    p.$('[data-status="cancelled"]').checked = true;
    pick(p, '[data-status="cancelled"]', "change");
    p.click('[data-do="impact"]');
    await p.until(() => p.$('[data-do="propose"]'), "the impact");
    p.click('[data-do="propose"]');
    const before = p.store().changes[0].impact.rows[0].before;
    const q = open("#/metrics", Object.assign(p.store(), { load: 1 }));
    await q.idle("metrics after the load");
    await q.until(() => !q.$(".wait"), "impact");
    return { before, after: q.store().changes[0].impact.rows[0].before, metric: q.$(".mrow").textContent };
  },
  async a_target_tried_as_a_what_if() {
    const p = open("#/ask?lens=target");
    await p.idle("target");
    const goal = p.$("#goal").value, discount = p.$(".way .value").textContent;
    p.click('[data-do="try"]');
    await p.until(() => p.$('[data-k="to"]') && !p.$(".wait"), "what if");
    return { goal, discount, lever: p.$('[data-k="to"]').value + "%", shown: p.text().includes(goal + "%") };
  },
  async typing_a_target_then_choosing() {
    const p = open("#/ask?lens=target");
    await p.idle("target");
    p.$("#goal").value = "43";
    pick(p, "#goal", "input");
    p.$("#aimresponse").value = "1.5";
    pick(p, "#aimresponse", "change");
    await p.until(() => p.$(".way"), "the new target");
    return { goal: p.$("#goal").value, shown: p.text().includes("43.0%") };
  },
  async a_view_that_does_not_exist() {
    const p = open("#/ask?lens=nothing");
    await p.idle("ask");
    return { on: (p.$('[data-do="lens"][aria-pressed="true"]') || {}).textContent };
  },
  async an_impact_that_arrives_late() {
    const p = open("#/metrics");
    await p.idle("metrics");
    p.click('[data-do="editmetric"]');
    const box = () => p.$('[data-status="cancelled"]');
    box().checked = true;
    pick(p, '[data-status="cancelled"]', "change");
    p.click('[data-do="impact"]');
    box().checked = false;              // changed their mind while it was working
    pick(p, '[data-status="cancelled"]', "change");
    await new Promise((r) => setTimeout(r, 4000));
    return { offers: !!p.$('[data-do="propose"]') };
  },
};
for (const [k, f] of Object.entries(cases)) { try { seen[k] = await f(); } catch (e) { seen[k] = { failed: String(e.message) }; } }
fs.writeFileSync(process.argv[4], JSON.stringify(seen));
process.exit(0);
